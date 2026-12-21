"""DMX512 (ANSI E1.11) receiver, from the standard.

BREAK: low for at least 88 us. MARK AFTER BREAK: high for at least 8 us.
Then slots: 8N2 at 250 kbit/s (4 us per bit), LSB first; a stop bit that is
low is a framing error.
"""

BIT_NS, BREAK_NS, MAB_NS = 4000, 88_000, 8000


def _low_run(line, i):
    j = i
    while j < len(line) and line[j] == 0:
        j += 1
    return j - i


def decode(line, ns_per_sample):
    """Packets (lists of slot bytes, start code first) and a list of errors.
    A low at least BREAK long starts a packet; any shorter low after the MAB
    is a slot's start bit."""
    ns, n = ns_per_sample, len(line)
    per_bit = BIT_NS / ns
    packets, errors, i = [], [], 0
    while i < n:
        if line[i] == 1:
            i += 1
            continue
        brk = _low_run(line, i)
        if brk * ns < BREAK_NS:
            errors.append(f"low of {brk * ns:.0f} ns outside a packet")
            i += brk
            continue
        i += brk
        mab = i
        while i < n and line[i] == 1:
            i += 1
        if i < n and (i - mab) * ns < MAB_NS:
            errors.append(f"mark after break {(i - mab) * ns:.0f} ns")
        slots = []
        while i < n and _low_run(line, i) * ns < BREAK_NS:
            mid = [i + round((b + 0.5) * per_bit) for b in range(11)]
            if mid[-1] >= n:
                errors.append("slot cut off")
                break
            slots.append(sum(line[mid[1 + b]] << b for b in range(8)))
            if not (line[mid[9]] and line[mid[10]]):
                errors.append(f"framing error in slot {len(slots) - 1}")
            i = mid[10]
            while i < n and line[i] == 1:            # mark between slots, or the end
                i += 1
        packets.append(slots)
    return packets, errors
