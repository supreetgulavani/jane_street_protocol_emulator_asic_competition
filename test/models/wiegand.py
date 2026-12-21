"""Wiegand reader output (SIA AC-01, 26-bit format), from the specification.

D0 and D1 idle high. A 0 is a low pulse on D0, a 1 a low pulse on D1, MSB
first. 26-bit format: bit 1 even parity over bits 2-13, bits 2-9 facility
code, bits 10-25 card number, bit 26 odd parity over bits 14-25.
"""


def frame26(facility, card):
    data = [(facility >> (7 - i)) & 1 for i in range(8)] + \
           [(card >> (15 - i)) & 1 for i in range(16)]
    even = sum(data[:12]) & 1
    odd = 1 - (sum(data[12:]) & 1)
    return [even] + data + [odd]


def parse26(bits):
    """(facility, card) if both parities hold, else None."""
    if len(bits) != 26:
        return None
    if sum(bits[:13]) & 1 or not sum(bits[13:]) & 1:
        return None
    fac = sum(b << (7 - i) for i, b in enumerate(bits[1:9]))
    card = sum(b << (15 - i) for i, b in enumerate(bits[9:25]))
    return fac, card
