"""Biphase mark code (BMC), as USB Power Delivery's physical layer uses it.

The line changes at the start of every bit; a 1 changes again in the
middle. After the last bit one more change closes it. The polarity of the
line carries no information.
"""


def encode(bits, level=0):
    """Half-bit levels for `bits`, starting from line level `level`."""
    out = []
    for b in bits:
        level ^= 1
        out.append(level)
        if b:
            level ^= 1
        out.append(level)
    return out + [level ^ 1]


def decode(line, half):
    """Bits from a sampled line: from the first change, a gap of a whole bit
    is a 0, two half-bit gaps a 1. Returns (bits, worst gap error in samples).
    Stops at the first gap longer than 1.5 bits (the end of the frame)."""
    e = [i for i in range(1, len(line)) if line[i] != line[i - 1]]
    bits, worst, k = [], 0, 0
    while k + 1 < len(e):
        gap = e[k + 1] - e[k]
        if gap > 3 * half:
            break
        if gap > 1.5 * half:
            worst = max(worst, abs(gap - 2 * half))
            bits.append(0)
            k += 1
        else:
            if k + 2 >= len(e) or e[k + 2] - e[k + 1] > 1.5 * half:
                break
            worst = max(worst, abs(gap - half), abs(e[k + 2] - e[k + 1] - half))
            bits.append(1)
            k += 2
    return bits, worst
