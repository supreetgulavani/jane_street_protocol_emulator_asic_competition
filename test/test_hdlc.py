"""HDLC (ISO/IEC 13239) on REFLEX: a protocol it was not designed for.

The programs (programs/hdlc_tx.rfx, programs/hdlc_rx.rfx) were written from
the standard after the RTL was finished. Each test checks the wire against
the decoder or encoder in test/models/hdlc.py, which knows nothing of the
chip, in lockstep with the reference model as every test does.
"""

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from bench import CLOCK_HZ, Bench, program
from reflex_c import isa as I
from models import hdlc

BIT = round(CLOCK_HZ / 1e6)   # cycles per bit at 1 Mbit/s: 60 at 60 MHz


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
    assert worst <= 6, f"a bit is {worst} cycles off its nominal length ({BIT})"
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


GOOD, BAD, ABORT = 0x00, 0x01, 0x02     # hdlc_rx's status bytes


class FifoReader:
    """Reads the RX FIFO while frames arrive, as a host would, and splits
    what it gets into frames at the status byte tagged last."""

    def __init__(self, b):
        self.b, self.entries, self.stop = b, [], False

    async def run(self):
        while not self.stop:
            v = await self.b.csr_read(I.CSR_RX_FIFO)
            if v & I.RX_VALID:
                self.entries.append((v & 0xFF, bool(v & I.RX_LAST)))
            else:
                await self.b.cycles_wait(BIT)

    def frames(self):
        out, cur = [], []
        for byte, last in self.entries:
            if last:
                out.append((cur, byte))
                cur = []
            else:
                cur.append(byte)
        assert not cur, f"bytes after the last status byte: {cur}"
        return out


async def start_rx(dut):
    b = Bench(dut)
    b.set_in(0, 1)                                  # the line idles at 1
    await b.start()
    await b.load(program("hdlc_rx.rfx"))
    await b.go()
    await b.cycles_wait(20)
    rd = FifoReader(b)
    cocotb.start_soon(rd.run())
    return b, rd


async def receive(dut, bits):
    """Drive `bits` (idle marks around them) into hdlc_rx; return the frames
    the host read: (bytes, status) each."""
    b, rd = await start_rx(dut)
    await drive_bits(b, [1] * 10 + bits + [1] * 10)
    await b.cycles_wait(20 * BIT)
    rd.stop = True
    await b.cycles_wait(4 * BIT)
    return b, rd.frames()


def body(data):
    """A frame's bits without flags: data and FCS, stuffed."""
    return hdlc.stuff(hdlc.lsb_bits(hdlc.with_fcs(data)))


@cocotb.test()
async def hdlc_rx_frames(dut):
    """Frames from the model, each behind its own flags with idle marks
    between them, and one with a corrupted FCS: each good frame's bytes
    and FCS come out followed by the good status, the bad one by the bad
    status, and ERROR is raised for it. No CTRL.go between frames."""
    datas = ([0xFF, 0x03, 0x7E, 0xFF, 0x00], [0x01, 0x13, 0xF8])
    bad = hdlc.with_fcs([0x55, 0xAA])
    bad[-1] ^= 0x10
    bits = []
    for data in datas:
        bits += hdlc.encode(data, flags=2) + [1] * 10
    bits += hdlc.FLAG_BITS + hdlc.stuff(hdlc.lsb_bits(bad)) + hdlc.FLAG_BITS
    b, got = await receive(dut, bits)
    want = [(hdlc.with_fcs(d), GOOD) for d in datas] + [(bad, BAD)]
    assert got == want, f"frames {got}\nwant {want}"
    assert b.evt == 1 and b.error == 1


@cocotb.test()
async def hdlc_rx_shared_and_idle_flags(dut):
    """Back-to-back frames that share one flag, then a run of idle flags
    before the next frame: all three arrive, nothing for the idle flags."""
    a, c, d = [0x01, 0x03, 0x41], [0xFF, 0x7E, 0x7D], [0x03, 0x00]
    bits = (hdlc.FLAG_BITS + body(a) + hdlc.FLAG_BITS + body(c)
            + hdlc.FLAG_BITS * 5 + body(d) + hdlc.FLAG_BITS)
    assert hdlc.decode(bits) == [hdlc.with_fcs(x) for x in (a, c, d)]
    b, got = await receive(dut, bits)
    assert got == [(hdlc.with_fcs(x), GOOD) for x in (a, c, d)], f"frames {got}"
    assert b.evt == 1 and b.error == 0


@cocotb.test()
async def hdlc_rx_abort(dut):
    """A frame aborted after two bytes (seven 1s, then idle 1s), then a
    good frame: the aborted bytes come out with the abort status and
    ERROR; the next frame is received as if nothing had happened."""
    good = [0x22, 0x13, 0x9C]
    bits = (hdlc.FLAG_BITS + hdlc.stuff(hdlc.lsb_bits([0x12, 0x34])) + [1] * 7 + [1] * 12
            + hdlc.encode(good))
    assert hdlc.decode(bits) == [hdlc.with_fcs(good)]
    b, got = await receive(dut, bits)
    assert got == [([0x12, 0x34], ABORT), (hdlc.with_fcs(good), GOOD)], f"frames {got}"
    assert b.evt == 1 and b.error == 1


def ends_in_stuffed_zero(data):
    t = body(data)
    return t[-6:] == [1] * 5 + [0]


@cocotb.test()
async def hdlc_rx_stuffed_zero_before_flag(dut):
    """A frame whose FCS ends in five 1s: the stuffed 0 is the last bit
    before the closing flag, whose own 0 and six 1s follow it."""
    data = next([0x10, k] for k in range(256) if ends_in_stuffed_zero([0x10, k]))
    other = next([0x03, k] for k in range(256) if ends_in_stuffed_zero([0x03, k]))
    bits = hdlc.FLAG_BITS + body(data) + hdlc.FLAG_BITS + body(other) + hdlc.FLAG_BITS
    b, got = await receive(dut, bits)
    assert got == [(hdlc.with_fcs(data), GOOD), (hdlc.with_fcs(other), GOOD)], f"frames {got}"
    assert b.error == 0


@cocotb.test()
async def hdlc_loopback(dut):
    """hdlc_tx's wire, captured, replayed into hdlc_rx: what one program
    sends, the other accepts."""
    data = [0x7E, 0x7D, 0xFF, 0xFF, 0xC0]
    _, box = await send_frame(dut, data)
    bits, _ = to_bits(box[box.index(0):], BIT)
    b, got = await receive(dut, bits)
    assert got == [(hdlc.with_fcs(data), GOOD)], f"frames {got}"
    assert b.evt == 1 and b.error == 0
