"""Streaming host frames and the 'last' tag (review items 5 and 6).

A normal host frame moves one byte in 40 TCK. A streaming frame stays open and
moves one byte per 10-TCK slot, so the host link no longer limits SPI to about
1 MHz. The 'last' tag lets a program tell "the host is slow" (FIFO empty) from
"the message is over", so a slow host no longer splits a frame.

All of this runs in lockstep with the reference model, like every other test.
"""

import cocotb
from cocotb.triggers import Edge

from bench import Bench, bit
from reflex_c import compile_text, isa as I
from models.spi import SpiTargetModel
from checkers.spi import SpiTimingChecker
from test_spi import ctrl_program

# echo every TX byte into the RX FIFO, keeping its 'last' tag
ECHO = """
clock 50MHz
pin y = out[0] idle 0
state S:
  on tx_ready: load_tx -> T
state T:
  on tx_last: store_rx_last -> S
  on always: store_rx -> S
"""

V, L = 0x200, 0x100        # valid and last bits of a 10-bit stream word


@cocotb.test()
async def stream_tx_then_rx_loses_nothing(dut):
    """Bytes go in through a TX stream and come back through two RX streams.
    Ending an RX frame early never loses a byte: the head is only popped once
    the host has clocked its whole slot."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(ECHO))
    full = await b.stream(I.STREAM_TX, [(0x11, 0), (0x22, 0), (0x33, 1), (0x44, 0), (0x55, 1)])
    assert full == [0] * 5
    await b.cycles_wait(200)
    got = await b.stream(I.STREAM_RX, [None] * 3)
    assert got == [V | 0x11, V | 0x22, V | L | 0x33], [hex(x) for x in got]
    got = await b.stream(I.STREAM_RX, [None] * 3)
    assert got == [V | 0x44, V | L | 0x55, 0], [hex(x) for x in got]
    assert b.error == 0


@cocotb.test()
async def stream_tx_shows_tx_full_on_tdo(dut):
    """In a TX stream, TDO is tx_full: a host can throttle on it. The engine is
    stopped here, so nothing drains the FIFO."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(ECHO), run=False)
    full = await b.stream(I.STREAM_TX, [(k, 0) for k in range(8)] + [None])
    assert full == [0] * 8 + [1], full
    assert (await b.status())["tx_full"] == 1
    assert b.error == 0


@cocotb.test()
async def stream_duplex_64_bytes_one_frame(dut):
    """64 bytes each way in one full-duplex frame, 'last' tags preserved."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(ECHO))
    sent = [((7 * k + 3) & 0xFF, 1 if k % 16 == 15 else 0) for k in range(64)]
    words = await b.stream(I.STREAM_DX, sent + [None] * 4)
    back = [(w & 0xFF, (w >> 8) & 1) for w in words if w & V]
    assert back == sent, f"{len(back)} of 64 came back; first difference at " \
        f"{next((i for i, (x, y) in enumerate(zip(back, sent)) if x != y), len(back))}"
    assert b.error == 0


async def count_falls(get, name, sig, box):
    q = get(name)
    while True:
        await Edge(sig)
        v = get(name)
        if q == 1 and v == 0:
            box[0] += 1
        q = v


@cocotb.test()
async def spi_controller_waits_for_last(dut):
    """A host that stalls mid-message no longer splits the SPI frame: the
    controller keeps CS low and waits until the byte tagged last."""
    b = Bench(dut)
    await b.start()
    await b.load(ctrl_program(0), run=False)
    get = lambda n: bit(dut.uo_out, {"sclk": 3, "mosi": 4, "cs": 5}[n])
    data = [0x10, 0x20, 0x30, 0x40, 0x50, 0x60]
    reply = [0xA0 + k for k in range(6)]
    tgt = SpiTargetModel(dut.uo_out, get, lambda v: b.set_in(0, v), 0, reply)
    frames = [0]
    cocotb.start_soon(tgt.run())
    cocotb.start_soon(count_falls(get, "cs", dut.uo_out, frames))
    await b.tx_push(*data[:3], last=False)
    await b.run()
    await b.cycles_wait(4000)                 # 3 bytes take about 1250 cycles at 1 MHz
    assert get("cs") == 0, "the frame must stay open while the host is late"
    await b.tx_push(*data[3:])                # the rest, tagged last
    await b.wait_evt()
    await b.cycles_wait(20)
    assert frames[0] == 1, f"{frames[0]} chip-select frames, expected 1"
    assert tgt.received == data, tgt.received
    got = [await b.csr_read(I.CSR_RX_FIFO) for _ in range(6)]
    assert [g & 0xFF for g in got] == reply
    assert [bool(g & I.RX_LAST) for g in got] == [False] * 5 + [True]
    assert b.error == 0


@cocotb.test()
async def spi_controller_24_bytes_at_3p57mhz_one_frame(dut):
    """The review's evidence for defect 12: 24 bytes at 3.57 MHz used to become
    14 to 16 chip-select frames. Through one duplex stream, with the host
    keeping at most 8 bytes outstanding, they go out in one frame, MOSI and
    MISO correct, setup and hold met."""
    b = Bench(dut)
    await b.start()
    await b.load(ctrl_program(0, "3571kHz"))
    get = lambda n: bit(dut.uo_out, {"sclk": 3, "mosi": 4, "cs": 5}[n])
    data = [(13 * k + 5) & 0xFF for k in range(24)]
    reply = [(29 * k + 1) & 0xFF for k in range(24)]
    tgt = SpiTargetModel(dut.uo_out, get, lambda v: b.set_in(0, v), 0, reply)
    chk = SpiTimingChecker(dut.uo_out, get, 0)
    frames = [0]
    cocotb.start_soon(tgt.run())
    cocotb.start_soon(chk.run())
    cocotb.start_soon(count_falls(get, "cs", dut.uo_out, frames))
    state = {"sent": 0}

    def next_slot(words):
        received = sum(1 for w in words if w & V)
        if received == len(data) or len(words) > 400:
            raise StopIteration
        if state["sent"] < len(data) and state["sent"] - received < 8:
            k = state["sent"]
            state["sent"] += 1
            return (data[k], 1 if k == len(data) - 1 else 0)
        return None

    words = await b.stream(I.STREAM_DX, next_slot)
    back = [w for w in words if w & V]
    assert [w & 0xFF for w in back] == reply, [hex(w) for w in back]
    assert back[-1] & L and not any(w & L for w in back[:-1])
    assert tgt.received == data
    assert frames[0] == 1, f"{frames[0]} chip-select frames, expected 1"
    chk.check()
    assert b.error == 0
    dut._log.info(f"24 bytes at 3.57 MHz in 1 frame, {len(words)} slots; "
                  f"MOSI setup {chk.min_su:.0f} ns, hold {chk.min_h:.0f} ns")
