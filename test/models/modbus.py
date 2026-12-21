"""Modbus RTU (Modbus over Serial Line V1.02), from the specification.

Characters are 11 bits: start, 8 data LSB first, parity (even by default),
stop. The CRC-16 is reflected 0xA001 with preset 0xFFFF, sent low byte first.
"""


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def with_crc(data):
    c = crc16(data)
    return list(data) + [c & 0xFF, c >> 8]


def char_bits(v, parity="even", bad_parity=False):
    d = [(v >> i) & 1 for i in range(8)]
    p = sum(d) & 1 if parity == "even" else 1 - (sum(d) & 1)
    if bad_parity:
        p ^= 1
    return [0] + d + [p, 1]
