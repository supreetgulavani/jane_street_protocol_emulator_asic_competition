"""NEC infrared remote protocol, receiver side, from the protocol description.

The LED is modulated at 38 kHz while a burst (mark) is on. A frame: a 9 ms
mark and a 4.5 ms space, then 32 bits LSB first (address, inverted address,
command, inverted command): a 562.5 us mark, then a 562.5 us space for a 0
or a 1687.5 us space for a 1; a final 562.5 us mark. Receivers accept
roughly +-10 %; this decoder uses that.
"""

CARRIER_HZ, LEAD, LSPC, T = 38_000, 9000.0, 4500.0, 562.5    # us
TOL = 0.10


def marks(edges, us_per_cycle):
    """Group carrier edges (cycle numbers) into marks: (start_us, end_us)."""
    gap = 2.5 * 1e6 / CARRIER_HZ                  # more than two carrier periods
    out, start, last = [], None, None
    for e in edges:
        t = e * us_per_cycle
        if start is None:
            start = t
        elif t - last > gap:
            out.append((start, last))
            start = t
        last = t
    if start is not None:
        out.append((start, last))
    return out


def near(t, want):
    return abs(t - want) <= TOL * want


def decode(edges, us_per_cycle):
    """(bytes, errors) for one frame."""
    m = marks(edges, us_per_cycle)
    errors = []
    if len(m) != 34:
        return [], [f"{len(m)} marks, a frame has 34"]
    durs = [b - a for a, b in m]
    spaces = [m[k + 1][0] - m[k][1] for k in range(len(m) - 1)]
    if not near(durs[0], LEAD):
        errors.append(f"leader mark {durs[0]:.0f} us")
    if not near(spaces[0], LSPC):
        errors.append(f"leader space {spaces[0]:.0f} us")
    bits = []
    for k in range(1, 33):
        if not near(durs[k], T):
            errors.append(f"bit {k - 1} mark {durs[k]:.1f} us")
        s = spaces[k]
        if near(s, T):
            bits.append(0)
        elif near(s, 3 * T):
            bits.append(1)
        else:
            errors.append(f"bit {k - 1} space {s:.1f} us")
            bits.append(0)
    if not near(durs[33], T):
        errors.append(f"final mark {durs[33]:.1f} us")
    data = [sum(bits[8 * j + i] << i for i in range(8)) for j in range(4)]
    return data, errors


def carrier_hz(edges, us_per_cycle):
    """Carrier frequency from the first mark's edges (two edges per period)."""
    first = marks(edges, us_per_cycle)[0]
    inside = [e for e in edges if e * us_per_cycle <= first[1]]
    span = (inside[-1] - inside[0]) * us_per_cycle
    return (len(inside) - 1) / 2 / span * 1e6
