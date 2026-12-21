"""HDLC (ISO/IEC 13239) on REFLEX: a protocol it was not designed for.

The programs (programs/hdlc_tx.rfx, programs/hdlc_rx.rfx) were written from
the standard after the RTL was finished. Each test checks the wire against
the decoder or encoder in test/models/hdlc.py, which knows nothing of the
chip, in lockstep with the reference model as every test does.
"""

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from bench import Bench, program
from reflex_c import isa as I
from models import hdlc

BIT = 60                      # cycles per bit at 1 Mbit/s and 60 MHz


async def capture(dut, box, idx):
    while True:
        await RisingEdge(dut.clk)
        box.append((int(dut.uo_out.value) >> (3 + idx)) & 1)


def runs(line):
    """(level, length in cycles) of every run of equal samples."""
    out, start = [], 0
    for i in range(1, len(line) + 1):
        if i == len(line) or line[i] != line[start]:
            out.append((line[start], i - start))
            start = i
    return out


def to_bits(line, period):
    """Bits from a sampled NRZ line: each run is round(length / period) bits.
    Returns the bits and the worst run-length error, in cycles."""
    bits, worst = [], 0
    for lvl, n in runs(line):
        k = max(1, round(n / period))
        worst = max(worst, abs(n - k * period))
        bits += [lvl] * k
    return bits, worst


async def send_frame(dut, data):
    b = Bench(dut)
    await b.start()
    await b.load(program("hdlc_tx.rfx"))
    box = []
    cocotb.start_soon(capture(dut, box, 0))
    await b.tx_push(*data)
    await b.wait_evt(timeout=BIT * (8 * len(data) * 2 + 80))
    await b.cycles_wait(3 * BIT)
    return b, box


@cocotb.test()
async def hdlc_tx_frame(dut):
    """A frame whose data and FCS need stuffing (runs of 1s, a 0x7E and a
    0xFF in the information field): one frame between two flags, FCS good,
    and every bit within a few cycles of 1 us."""
    data = [0xFF, 0x03, 0x7E, 0xFF, 0x00, 0x5F]
    b, box = await send_frame(dut, data)
    bits, worst = to_bits(box[box.index(0):], BIT)      # from the first 0 (a flag)
    frames = hdlc.decode([1] + bits)
    assert frames == [hdlc.with_fcs(data)], f"decoded {frames}, sent {hdlc.with_fcs(data)}"
    assert hdlc.fcs_ok(frames[0])
    assert bits[:8] == hdlc.FLAG_BITS, "the frame must open with a flag"
    assert worst <= 6, f"a bit is {worst} cycles off its nominal length (60)"
    assert b.error == 0
    dut._log.info(f"HDLC TX: {len(bits)} bits on the wire, worst bit length error {worst} cycles")


@cocotb.test()
async def hdlc_tx_needs_no_stuffing(dut):
    """A frame with no runs of five 1s: the wire is exactly flag, bits, FCS
    (stuffed where the FCS needs it), flag."""
    data = [0x12, 0x34]
    b, box = await send_frame(dut, data)
    bits, worst = to_bits(box[box.index(0):], BIT)
    want = hdlc.encode(data)
    assert bits[:len(want)] == want, f"wire {bits[:len(want)]}\nwant {want}"
    assert all(v == 1 for v in bits[len(want):]), "the line must idle at 1 after the frame"
    assert worst <= 6, f"a bit is {worst} cycles off its nominal length"


async def drive_bits(b, bits):
    for v in bits:
        b.set_in(0, v)
        await ClockCycles(b.dut.clk, BIT)


async def rx_frame(b):
    """The frame in slot 0: FBUF_RXCNT bytes, the first one the flag's last bit."""
    n = await b.csr_read(I.CSR_FBUF_RXCNT)
    got = await b.fbuf_read(0, n)
    assert n >= 1 and got[0] == 0, f"slot starts {got[:1]}, expected the 1-bit 0"
    return got[1:]


async def start_rx(dut):
    b = Bench(dut)
    b.set_in(0, 1)                                  # the line idles at 1
    await b.start()
    await b.load(program("hdlc_rx.rfx"))
    await b.go()
    await b.cycles_wait(20)
    return b


@cocotb.test()
async def hdlc_rx_frames(dut):
    """Frames from the model: each behind two flags, with stuffed data and
    FCS and idle marks between them. Each good frame raises EVT with its
    bytes in the frame buffer; a corrupted FCS raises ERROR."""
    b = await start_rx(dut)
    for data in ([0xFF, 0x03, 0x7E, 0xFF, 0x00], [0x01, 0x13, 0xF8]):
        await drive_bits(b, [1] * 10 + hdlc.encode(data, flags=2) + [1] * 10)
        await b.cycles_wait(40)
        got = await rx_frame(b)
        assert got == hdlc.with_fcs(data), f"RX got {[hex(x) for x in got]}"
        assert b.evt == 1 and b.error == 0, "a good frame must raise EVT only"
        await b.clear_flags()
        await b.go()
    bad = hdlc.with_fcs([0x55, 0xAA])
    bad[-1] ^= 0x10
    bits = hdlc.FLAG_BITS + hdlc.stuff(hdlc.lsb_bits(bad)) + hdlc.FLAG_BITS
    await drive_bits(b, [1] * 10 + bits + [1] * 10)
    await b.cycles_wait(40)
    assert b.error == 1 and b.evt == 0, "a bad FCS must raise ERROR, not EVT"


@cocotb.test()
async def hdlc_loopback(dut):
    """hdlc_tx's wire, captured, replayed into hdlc_rx: what one program
    sends, the other accepts."""
    data = [0x7E, 0x7D, 0xFF, 0xFF, 0xC0]
    _, box = await send_frame(dut, data)
    bits, _ = to_bits(box[box.index(0):], BIT)
    b = await start_rx(dut)
    await drive_bits(b, [1] * 10 + bits + [1] * 10)
    await b.cycles_wait(40)
    got = await rx_frame(b)
    assert got == hdlc.with_fcs(data), f"RX got {[hex(x) for x in got]}"
    assert b.evt == 1 and b.error == 0
