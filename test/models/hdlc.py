"""HDLC framing (ISO/IEC 13239), written from the standard, not from REFLEX.

A frame on the wire: flag 0x7E, then address, control, information and FCS
with a 0 inserted after every five consecutive 1s, then a flag. Bytes go LSB
first. The FCS is CRC-16/X.25 (CCITT polynomial, preset 0xFFFF, the
complement sent, low byte first). Seven or more 1s in a row abort a frame.
"""

FLAG_BITS = [0, 1, 1, 1, 1, 1, 1, 0]          # 0x7E, LSB first


def fcs16(data):
    """CRC-16/X.25 (the HDLC FCS) of `data`, already complemented."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def with_fcs(data):
    f = fcs16(data)
    return list(data) + [f & 0xFF, f >> 8]


def lsb_bits(data):
    return [(b >> i) & 1 for b in data for i in range(8)]


def stuff(bits):
    out, ones = [], 0
    for b in bits:
        out.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            out.append(0)
            ones = 0
    return out


def encode(data, flags=1):
    """Bits of one frame (FCS appended) between flags."""
    return FLAG_BITS * flags + stuff(lsb_bits(with_fcs(data))) + FLAG_BITS


def decode(bits):
    """Frames found in a bit stream: a list of byte lists (FCS included) with
    a flag on each side. Bits outside frames are ignored; an abort (seven
    1s) drops the frame in progress."""
    frames, cur, ones, in_frame, window = [], [], 0, False, []
    for b in bits:
        window = (window + [b])[-8:]
        if window == FLAG_BITS:
            if in_frame and len(cur) >= 8 + 6:        # flag tail: 0111111 entered cur
                body = cur[:-7]
                if len(body) % 8 == 0 and body:
                    frames.append([sum(body[8 * k + i] << i for i in range(8))
                                   for k in range(len(body) // 8)])
            in_frame, cur, ones = True, [], 0
            continue
        if not in_frame:
            continue
        if b:
            ones += 1
            if ones >= 7:                             # abort
                in_frame, cur, ones = False, [], 0
                continue
            cur.append(1)
        else:
            if ones == 5:                             # a stuffed 0: drop it
                ones = 0
                continue
            ones = 0
            cur.append(0)
    return frames


def fcs_ok(frame):
    """True when the last two bytes are the FCS of the rest."""
    return len(frame) >= 3 and with_fcs(frame[:-2]) == list(frame)
