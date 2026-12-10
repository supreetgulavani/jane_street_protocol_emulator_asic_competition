"""Helpers shared by the bus models and the tests."""


def lsb_bits(bs):
    """Bytes to a bit list, each byte least significant bit first."""
    return [(v >> i) & 1 for v in bs for i in range(8)]
