"""programs/can_node.rfx against an independent CAN 2.0A node (models/can.py)
on a shared wired-AND line: a data frame sent (stuffing and CRC15 by the
lane, checked by the model), frames received and acknowledged (data, remote,
no data), arbitration lost and retried, a frame nobody acknowledges, a frame
with a bad CRC, and the same at 1 Mbit/s. Lockstep with the reference model
is on."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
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


async def until(cond, us=2000):
    for _ in range(us):
        if cond():
            return
        await Timer(1, unit="us")
    raise AssertionError("timed out")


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


@cocotb.test()
async def can_receive_and_acknowledge(dut):
    """The model sends a data frame, a remote frame with DLC 4 (no data
    follows) and a frame with no data: REFLEX receives each into the bus
    log, checks the CRC and drives the ACK slot."""
    b, img, node = await setup(dut)
    frames = [(0x456, [0xDE, 0xAD, 0xBE], False), (0x7F0, [], True), (0x001, [], False)]
    for ident, data, rtr in frames:
        node.pending.append((ident, data, rtr, 4 if rtr else None))
        assert await event(b) == 0
        assert await bus_log(b) == C.reflex_bytes(ident, [], rtr)[:2] + \
            [((ident & 1) << 7) | (int(rtr) << 6) | (4 if rtr else len(data))] + data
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


@cocotb.test()
async def can_no_acknowledge(dut):
    """Nobody acknowledges: REFLEX reads the ACK slot recessive, ERROR."""
    b, img, node = await setup(dut)
    node.ack = False
    await send(b, img, 0x055, [0x42])
    assert await event(b) == 1
    await until(lambda: node.received)
    assert node.received == [(0x055, 0, [0x42])]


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
