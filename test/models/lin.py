"""LIN master (ISO 17987 / LIN 2.2A), from the specification.

Header: BREAK (13 dominant bits), delimiter (1 recessive bit), SYNC 0x55,
protected identifier. Response: data bytes, then the checksum. Bytes are
8N1, LSB first. Dominant is 0.
"""


def pid(ident):
    b = [(ident >> i) & 1 for i in range(6)]
    p0 = b[0] ^ b[1] ^ b[2] ^ b[4]
    p1 = 1 - (b[1] ^ b[3] ^ b[4] ^ b[5])
    return ident | (p0 << 6) | (p1 << 7)


def checksum(data, pid_byte=None):
    """Enhanced checksum (LIN 2.x) when pid_byte is given, classic without:
    the inverted eight-bit sum with carry wrap-around."""
    s = 0 if pid_byte is None else pid_byte
    for d in data:
        s += d
        if s > 0xFF:
            s -= 0xFF
    return (~s) & 0xFF


def byte_bits(v):
    return [0] + [(v >> i) & 1 for i in range(8)] + [1]


def header_bits(ident, break_bits=13):
    return [0] * break_bits + [1] + byte_bits(0x55) + byte_bits(pid(ident))


def read_bytes(line, start, per_bit, count):
    """UART-decode `count` bytes from a sampled line, from index `start`."""
    out, i = [], start
    for _ in range(count):
        while i < len(line) and line[i] == 1:
            i += 1
        if i >= len(line):
            break
        mid = [i + round((b + 0.5) * per_bit) for b in range(10)]
        if mid[-1] >= len(line):
            break
        assert line[mid[0]] == 0 and line[mid[9]] == 1, "framing error"
        out.append(sum(line[mid[1 + b]] << b for b in range(8)))
        i = mid[9]
    return out
