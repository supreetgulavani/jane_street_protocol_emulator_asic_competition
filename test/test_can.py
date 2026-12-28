"""programs/can_node.rfx against an independent CAN 2.0A node (models/can.py)
on a shared wired-AND line: a data frame sent (stuffing and CRC15 by the
lane, checked by the model), frames received and acknowledged (data, remote,
no data), arbitration lost and retried, a frame nobody acknowledges, a frame
with a bad CRC, frames that end in a stuff bit after the CRC, an extended
frame and a stuff error (both ignored), and the same at 1 Mbit/s. Lockstep
with the reference model is on."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program, until
from models import can as C
from reflex_c import isa as I

CH = 0
FAST = {"T_IDLE": "10.5us", "T_ACK": "1.5us", "T_BIT": "1us", "T_HALF": "0.5us"}


async def setup(dut, fast=False):
    b = Bench(dut)
    await b.start()
    img = (program("can_node.rfx", consts=FAST, subs=[("rate 500kHz", "rate 1MHz")])
           if fast else program("can_node.rfx"))
    await b.load(img)
    await log_reset(b)
    node = C.CanNode(lambda: b.line(CH), lambda low: b.pull(CH, bool(low)),
                     1000 if fast else 2000)
    cocotb.start_soon(node.run())
    await Timer(30, unit="us")                    # both see an idle bus
    return b, img, node


LOG = 0x100                                     # the bus log in the frame buffer

# sigrok's can decoder (libsigrokdecode 0.5.3), its annotations shortened:
# ID:123 DATA DLC:2 0A 0B ACK, plus WARN:<text> for any warning it gives (a
# bad delimiter, a reserved ID). It does not check the CRC (is_valid_crc is a
# stub that returns True). Not used on a remote frame with DLC above 0 or a
# DLC above 8: this decoder then expects a data field (FD lengths for a DLC
# above 8), where ISO 11898-1 has none or 8 bytes.
CAN_ANN = "can=id:rtr:dlc:data:ack-slot:warnings"


def can_token(t):
    if t.startswith("Identifier: "):
        return f"ID:{int(t.split('0x')[1].rstrip(')'), 16):03X}"
    if t.startswith("Remote transmission request: "):
        return "RTR" if "remote" in t else "DATA"
    if t.startswith("Data length code: "):
        return "DLC:" + t.split(": ")[1]
    if t.startswith("Data byte "):
        return t.split("0x")[1].upper()
    if t.startswith("ACK slot: "):
        return t.split(": ")[1]
    return "WARN:" + t


def can_frame(ident, data=(), ack=True):
    return ([f"ID:{ident:03X}", "DATA", f"DLC:{len(data)}"] + [f"{d:02X}" for d in data]
            + ["ACK" if ack else "NACK"])


def sigrok_can(b, *frames, fast=False, since=0):
    """sigrok reads the frames on the bus line, in order (both nodes')."""
    b.sigrok("can", {"can_rx": f"uio{CH}"}, CAN_ANN, [t for f in frames for t in f],
             {"nominal_bitrate": 1_000_000 if fast else 500_000}, parse=can_token,
             since=since)


async def log_reset(b):
    """Received bytes go to the frame buffer from LOG on (FBUF_RX), frame
    after frame, not to the 8-byte RX FIFO: an 11-byte frame would overflow
    it unless the host drained it while the frame arrives."""
    await b.csr_write(I.CSR_FBUF_RX, (1 << 31) | LOG)


async def bus_log(b):
    n = await b.csr_read(I.CSR_FBUF_RXCNT)
    got = await b.fbuf_read(LOG, n)
    await log_reset(b)
    return got


async def stage(b, img, ident, data=(), rtr=False):
    """Put a frame in the buffer at 0x000 and set FRAME's length."""
    fr = C.reflex_bytes(ident, data, rtr)
    await b.fbuf_write(0, fr)
    await b.csr_write(I.CSR_CONST_ADDR, img.const_names.index("FRAME"))
    await b.csr_write(I.CSR_CONST_DATA, len(fr) << 11)


async def send(b, img, ident, data=(), rtr=False):
    await stage(b, img, ident, data, rtr)
    await b.go()


async def event(b):
    await b.wait_evt(timeout=4_000_000)
    err = b.error
    await b.clear_flags()
    return err


@cocotb.test()
async def can_send_data_frame(dut):
    """REFLEX sends ID 0x123 with 8 bytes full of long runs (stuff bits in
    the data and the CRC); the model receives it with a good CRC and ACKs."""
    b, img, node = await setup(dut)
    data = [0x00, 0xFF, 0x0F, 0xF0, 0x55, 0xAA, 0x00, 0x01]
    await send(b, img, 0x123, data)
    assert await event(b) == 0, "acknowledged"
    await until(lambda: node.received)          # the model records a frame after EOF
    assert node.received == [(0x123, 0, data)]
    assert not node.errors, node.errors
    assert await bus_log(b) == C.reflex_bytes(0x123, data), "REFLEX's own frame, echoed"
    sigrok_can(b, can_frame(0x123, data))


@cocotb.test()
async def can_receive_and_acknowledge(dut):
    """The model sends a data frame, a remote frame with DLC 4 (no data
    follows) and a frame with no data: REFLEX receives each into the bus
    log, checks the CRC and drives the ACK slot."""
    b, img, node = await setup(dut)
    # (0x7EF: CAN 2.0A forbids IDs with the top seven bits recessive, 0x7F0 up)
    frames = [(0x456, [0xDE, 0xAD, 0xBE], False), (0x7EF, [], True), (0x001, [], False)]
    for ident, data, rtr in frames:
        mark = b.cycles
        node.pending.append((ident, data, rtr, 4 if rtr else None))
        assert await event(b) == 0
        assert await bus_log(b) == C.reflex_bytes(ident, [], rtr)[:2] + \
            [((ident & 1) << 7) | (int(rtr) << 6) | (4 if rtr else len(data))] + data
        if not rtr:                             # see CAN_ANN
            sigrok_can(b, can_frame(ident, data), since=mark)
    assert [f[0] for f in node.sent] == [f[0] for f in frames], "every frame acknowledged"
    assert not node.ack_errors and not node.errors, (node.ack_errors, node.errors)


@cocotb.test()
async def can_arbitration_lost_and_retried(dut):
    """REFLEX (ID 0x200) and the model (ID 0x100) start together. The model
    wins at the ID's top bit; REFLEX lets go, receives and acknowledges the
    winner, then sends its own frame once the bus is idle again."""
    b, img, node = await setup(dut)
    await stage(b, img, 0x200, [0xAB])
    b.record_fired = True
    await b.go()                                # REFLEX starts its SOF ...
    node.pending.append((0x100, [0x01, 0x02], False))   # ... and the model joins it
    assert await event(b) == 0                  # the winner's frame, received
    assert node.sent and node.sent[0][0] == 0x100, "REFLEX acknowledged the winner"
    send_state = img.state_num["SEND"]
    lost = [c for c, st, r in b.fired if st == send_state and r == 0]
    assert len(lost) == 1, "REFLEX's lane stopped once, on reading back a dominant bit"
    assert await event(b) == 0                  # REFLEX's frame, sent
    await until(lambda: len(node.received) == 2)
    assert node.received == [(0x100, 0, [0x01, 0x02]), (0x200, 0, [0xAB])]
    assert await bus_log(b) == C.reflex_bytes(0x100, [1, 2]) + C.reflex_bytes(0x200, [0xAB])
    assert not node.errors, node.errors
    sigrok_can(b, can_frame(0x100, [1, 2]), can_frame(0x200, [0xAB]))


@cocotb.test()
async def can_arbitration_won(dut):
    """REFLEX (ID 0x0F0) and the model (ID 0x700) start together. The model
    reads back a dominant bit where it sent recessive and yields; REFLEX's
    frame goes through untouched, then the model's follows."""
    b, img, node = await setup(dut)
    await stage(b, img, 0x0F0, [0x5A, 0xA5])
    await b.go()
    node.pending.append((0x700, [0x77], False))
    assert await event(b) == 0                  # REFLEX's frame, sent
    assert await event(b) == 0                  # the model's, received
    await until(lambda: len(node.received) == 2)
    assert node.lost == 1, "the model lost arbitration"
    assert node.received == [(0x0F0, 0, [0x5A, 0xA5]), (0x700, 0, [0x77])]
    assert await bus_log(b) == C.reflex_bytes(0x0F0, [0x5A, 0xA5]) + C.reflex_bytes(0x700, [0x77])
    assert not node.errors, node.errors
    sigrok_can(b, can_frame(0x0F0, [0x5A, 0xA5]), can_frame(0x700, [0x77]))


@cocotb.test()
async def can_no_acknowledge(dut):
    """Nobody acknowledges: REFLEX reads the ACK slot recessive, ERROR."""
    b, img, node = await setup(dut)
    node.ack = False
    await send(b, img, 0x055, [0x42])
    assert await event(b) == 1
    await until(lambda: node.received)
    assert node.received == [(0x055, 0, [0x42])]
    sigrok_can(b, can_frame(0x055, [0x42], ack=False))


@cocotb.test()
async def can_bad_crc_not_acknowledged(dut):
    """A frame whose CRC is wrong: REFLEX sets ERROR and stays off the ACK
    slot, so the sender sees no acknowledgement."""
    b, img, node = await setup(dut)
    node.corrupt_crc = True
    node.pending.append((0x321, [0x10, 0x20], False))
    assert await event(b) == 1
    await until(lambda: node.ack_errors)
    assert node.ack_errors[0] == 0x321 and not node.sent
    sigrok_can(b, can_frame(0x321, [0x10, 0x20], ack=False))   # (sigrok: no CRC check)


@cocotb.test()
async def can_1mbit(dut):
    """The same program at 1 Mbit/s (the rate and four times changed): a
    frame each way."""
    b, img, node = await setup(dut, fast=True)
    await send(b, img, 0x6A5, [0xC3, 0x3C, 0xFF, 0xFF])
    assert await event(b) == 0
    node.pending.append((0x0F0, [0x00] * 8, False))
    assert await event(b) == 0
    await until(lambda: len(node.received) == 2)
    assert node.received == [(0x6A5, 0, [0xC3, 0x3C, 0xFF, 0xFF]), (0x0F0, 0, [0] * 8)]
    assert node.sent and node.sent[0][0] == 0x0F0
    assert not node.errors, node.errors
    sigrok_can(b, can_frame(0x6A5, [0xC3, 0x3C, 0xFF, 0xFF]), can_frame(0x0F0, [0] * 8),
               fast=True)


def ends_in_stuff(ident, data):
    """The frame's last five CRC bits are equal, so a stuff bit follows them."""
    fb = C.frame_bits(ident, data)
    return len(C.stuff(fb)) == len(C.stuff(fb[:-1])) + 2


@cocotb.test()
async def can_stuff_bit_after_crc(dut):
    """The only stuff bit outside the frame's data: when the CRC's last five
    bits are equal, a stuff bit follows before the CRC delimiter. The
    receiver must take it as part of the frame, not as the delimiter. REFLEX
    sends one such frame and receives another."""
    b, img, node = await setup(dut)
    tx = (0x123, [next(d for d in range(256) if ends_in_stuff(0x123, [d]))])
    rx = (0x456, [next(d for d in range(256) if ends_in_stuff(0x456, [d]))])
    await send(b, img, *tx)
    assert await event(b) == 0, "acknowledged"
    await until(lambda: node.received)
    assert node.received == [(tx[0], 0, tx[1])]
    node.pending.append((rx[0], rx[1], False))
    assert await event(b) == 0
    await until(lambda: node.sent)
    assert node.sent == [(rx[0], rx[1], False)], "REFLEX acknowledged it"
    assert await bus_log(b) == C.reflex_bytes(*tx) + C.reflex_bytes(*rx)
    assert not node.errors and not node.ack_errors, (node.errors, node.ack_errors)
    sigrok_can(b, can_frame(*tx), can_frame(*rx))


async def ignored_then_good(b, node, frame, want_log):
    """The model sends `frame` with a fault set: REFLEX's lane stops with
    lane error, no EVT and no ACK, and REFLEX waits for an idle bus. The bus
    log keeps the bytes that arrived before the fault. Then the same frame
    without the fault is received normally."""
    node.pending.append(frame)
    await until(lambda: node.faulted)
    await Timer(60, unit="us")                  # past T_IDLE: REFLEX listens again
    assert not b.evt and not b.error, "an ignored frame raises neither EVT nor ERROR"
    assert await bus_log(b) == want_log
    node.pending.append(frame)
    assert await event(b) == 0
    await until(lambda: node.sent)
    assert node.sent == [frame], "the good frame acknowledged"
    assert await bus_log(b) == C.reflex_bytes(frame[0], frame[1])
    assert not node.ack_errors, node.ack_errors


@cocotb.test()
async def can_extended_frame_ignored(dut):
    """IDE recessive: an extended (29-bit ID) frame, which this program does
    not receive. The lane stops at the third header byte, which it still
    stores: the bus log has the header with IDE set. (The model stops
    sending after the header too, so the bus goes idle early.)"""
    b, img, node = await setup(dut)
    node.ide = True
    frame = (0x2A5, [0x11], False)
    hdr = C.reflex_bytes(*frame)[:3]
    await ignored_then_good(b, node, frame, hdr[:2] + [hdr[2] | 0x20])
    assert node.errors == ["extended frame"], node.errors   # the model's own view


@cocotb.test()
async def can_stuff_error_ignored(dut):
    """ID 0x000 starts with SOF and five more dominant bits; the model leaves
    out the stuff bit, so six equal bits arrive: a stuff error in the
    second header byte. The program stops the receiver (the lane would go on
    and log the idle line as data): only the first byte (SOF, ID[10:9]) is
    in the bus log."""
    b, img, node = await setup(dut)
    node.drop_stuff = True
    frame = (0x000, [0x00], False)
    await ignored_then_good(b, node, frame, [0x00])
    assert node.errors == ["stuff error at raw bit 5"], node.errors


@cocotb.test()
async def can_dlc_above_8(dut):
    """CAN 2.0: a DLC of 9 to 15 still means 8 data bytes. The model sends
    a frame with DLC 12: REFLEX takes 8 bytes, checks the CRC after them and
    acknowledges; the bus log keeps the DLC as sent. Then REFLEX sends one
    with DLC 15 and 8 bytes, which the model receives."""
    b, img, node = await setup(dut)
    data = [0x10, 0x32, 0x54, 0x76, 0x98, 0xBA, 0xDC, 0xFE]
    ident = 0x3A5
    hdr = C.reflex_bytes(ident, data)[:2] + [((ident & 1) << 7) | 12]
    node.pending.append((ident, data, False, 12))
    assert await event(b) == 0
    await until(lambda: node.sent)
    assert node.sent[0][0] == ident, "REFLEX acknowledged it"
    assert await bus_log(b) == hdr + data

    ident2 = 0x0C3
    fr = C.reflex_bytes(ident2, data)[:2] + [((ident2 & 1) << 7) | 15] + data
    await b.fbuf_write(0, fr)
    await b.csr_write(I.CSR_CONST_ADDR, img.const_names.index("FRAME"))
    await b.csr_write(I.CSR_CONST_DATA, len(fr) << 11)
    await b.go()
    assert await event(b) == 0, "acknowledged"
    await until(lambda: len(node.received) == 2)
    assert node.received[1] == (ident2, 0, data)
    assert not node.errors and not node.ack_errors, (node.errors, node.ack_errors)
