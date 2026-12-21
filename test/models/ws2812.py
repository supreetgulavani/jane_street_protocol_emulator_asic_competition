"""WS2812B one-wire LED protocol, from the WorldSemi datasheet.

A bit is a high pulse then a low: T0H 0.4 us (a 0) or T1H 0.8 us (a 1),
each +-150 ns, with a bit time T0H+T0L = T1H+T1L of 1.25 us +-600 ns. A low
of more than 50 us is RESET (the LEDs latch). Data: 24 bits per LED, G R B,
MSB first.
"""

T0H, T1H, TOL, PERIOD, PER_TOL, RESET = 400, 800, 150, 1250, 600, 50_000   # ns


def decode(line, ns_per_sample):
    """Bytes from a sampled line, and the list of timing violations."""
    runs, start = [], 0
    for i in range(1, len(line) + 1):
        if i == len(line) or line[i] != line[start]:
            runs.append((line[start], (i - start) * ns_per_sample))
            start = i
    bits, bad, frames = [], [], []
    for k, (lvl, t) in enumerate(runs):
        if lvl != 1:
            continue
        if abs(t - T0H) <= TOL:
            bits.append(0)
        elif abs(t - T1H) <= TOL:
            bits.append(1)
        else:
            bad.append(f"high pulse {t:.0f} ns")
            continue
        low = runs[k + 1][1] if k + 1 < len(runs) else float("inf")
        if low > RESET:
            frames.append(bits)
            bits = []
        elif abs(t + low - PERIOD) > PER_TOL:
            bad.append(f"bit time {t + low:.0f} ns")
    if bits:
        bad.append("data not followed by RESET")
    out = []
    for f in frames:
        if len(f) % 8:
            bad.append(f"{len(f)} bits is not whole bytes")
        out.append([sum(f[8 * j + i] << (7 - i) for i in range(8)) for j in range(len(f) // 8)])
    return out, bad
