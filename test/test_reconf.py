"""Post-silicon reconfiguration registers: VERSION, TIMER_SCALE, PIN_INV.

Every test runs in lockstep with the model (bench.py), so a pad that
differs from the model in any cycle fails the test on its own; the checks
here are about intent: a scaled timer really waits const << shift cycles,
a scaled measure really reads cycles >> shift, an inverted pin really
flips.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import Bench
from reflex_c import compile_text, isa as I

DELAY = """
clock 60MHz
pin g  = in[0]
pin y0 = out[0] idle 0
const N = {n}cycles
state W:
  on g rise: timer A = N -> T
state T:
  on timer A: toggle y0 -> W
"""


async def edge_to_toggle(b, dut, limit):
    """Raise in[0], return the cycles until out[0] changes."""
    q = b.out(0)
    b.set_in(0, 1)
    for t in range(limit):
        await RisingEdge(dut.clk)
        if b.out(0) != q:
            b.set_in(0, 0)
            return t
    raise AssertionError("out[0] never changed")


@cocotb.test()
async def version_register(dut):
    """VERSION reads the revision and the feature bits the compiler expects."""
    b = Bench(dut)
    await b.start()
    v = await b.csr_read(I.CSR_VERSION)
    assert v == I.VERSION_VALUE, f"VERSION {v:#x}, expected {I.VERSION_VALUE:#x}"
    assert v & I.FEAT_TSCALE and v & I.FEAT_PIN_INV
    assert await b.csr_read(I.CSR_ID) == I.ID_VALUE


@cocotb.test()
async def timer_scale_multiplies_exactly(dut):
    """timer A = N waits N << shift cycles, to the cycle, for shifts 0, 6, 15
    (the last one is 8 << 13 = 65 536 cycles, past the 16-bit range)."""
    base = None
    for n, sh in ((1000, 0), (1000, 6), (8, 13)):
        b = Bench(dut)
        await b.start()
        await b.load(compile_text(DELAY.format(n=n)))
        await b.csr_write(I.CSR_TIMER_SCALE, sh)
        assert await b.csr_read(I.CSR_TIMER_SCALE) == sh
        await b.cycles_wait(20)
        d = await edge_to_toggle(b, dut, (n << sh) + 200)
        if base is None:
            base = d - n                        # pipeline offset at shift 0
        assert d - base == n << sh, f"shift {sh}: waited {d - base}, expected {n << sh}"
        assert b.error == 0
    dut._log.info(f"edge to toggle = const << shift + {base} cycles")


@cocotb.test()
async def timer_scale_b_is_independent(dut):
    """Timer B has its own shift; A's shift does not touch it."""
    src = DELAY.replace("timer A", "timer B")
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src.format(n=300)))
    await b.csr_write(I.CSR_TIMER_SCALE, 0x0F)          # A shifted, B not
    await b.cycles_wait(20)
    d0 = await edge_to_toggle(b, dut, 1000)
    await b.csr_write(I.CSR_TIMER_SCALE, 0x40)          # B << 4
    await b.cycles_wait(20)
    d1 = await edge_to_toggle(b, dut, 10000)
    assert d1 - d0 == (300 << 4) - 300, (d0, d1)


@cocotb.test()
async def scaled_periodic_timer_does_not_drift(dut):
    """timer A += N with a shift: every period is exactly N << shift.
    (12 << 8 = 3072 cycles.)"""
    src = """
clock 60MHz
pin g  = in[0]
pin y0 = out[0] idle 0
const P = 12cycles
state W:
  on g rise: timer A = P -> S
state S:
  on timer A: toggle y0; timer A += P
"""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src))
    await b.csr_write(I.CSR_TIMER_SCALE, 8)
    await b.cycles_wait(20)
    b.set_in(0, 1)
    edges, q = [], b.out(0)
    for t in range(3072 * 7 + 100):
        await RisingEdge(dut.clk)
        if b.out(0) != q:
            edges.append(t)
            q = b.out(0)
    gaps = [y - x for x, y in zip(edges, edges[1:])]
    assert len(gaps) >= 5 and all(g == 3072 for g in gaps), gaps
    assert b.error == 0


MEASURE = """
clock 60MHz
pin g  = in[0]
state W:
  on g rise: capture -> F
state F:
  on g fall: capture -> L
state L:
  on always: load_meas -> S
state S:
  on always: store_rx; event; timer A = meas -> E
state E:
  on timer A: event -> W
"""


async def measure(b, dut, high, sh):
    """Hold in[0] high for `high` cycles; return (meas, cycles the timer
    loaded from meas took)."""
    await b.load(compile_text(MEASURE))
    await b.csr_write(I.CSR_TIMER_SCALE, sh << 8)
    await b.cycles_wait(20)
    b.set_in(0, 1)
    await b.cycles_wait(high)
    b.set_in(0, 0)
    while not b.evt:
        await RisingEdge(dut.clk)
    t0 = b.cycles                         # the rule that loads the timer from meas
    await b.clear_flags()
    while not b.evt:
        await RisingEdge(dut.clk)
    took = b.cycles - t0
    meas = (await b.csr_read(I.CSR_TIMESTAMP)) & 0xFFFF
    byte = (await b.rx_pop()) & 0xFF
    assert byte == meas & 0xFF
    return meas, took


@cocotb.test()
async def measure_scale_and_saturation(dut):
    """The measure is cycles >> shift; a timer loaded from it counts it
    back in cycles; an interval too long for 16 bits reads 0xFFFF instead
    of wrapping."""
    b = Bench(dut)
    await b.start()
    m0, _ = await measure(b, dut, 3000, 0)
    assert abs(m0 - 3000) <= 2, m0
    m4, took = await measure(b, dut, 3000, 4)
    assert m4 == m0 >> 4, (m0, m4)
    # the timer loaded from the measure runs m4 << 4 cycles (plus the fixed
    # rule latency, the same at any shift)
    assert abs(took - (m4 << 4)) <= 12, (m4, took)
    m_sat, _ = await measure(b, dut, 70000, 0)
    assert m_sat == 0xFFFF, f"70 000 cycles at shift 0 read {m_sat:#x}"


@cocotb.test()
async def pin_inversion(dut):
    """PIN_INV flips inputs before the synchronizer and push-pull outputs at
    the pad: the same program reacts to the opposite edge and drives the
    opposite level. Open-drain channels are never inverted."""
    src = """
clock 60MHz
pin g  = in[0]
pin y0 = out[0] idle 0
pin p  = uio[2] push-pull idle 0
pin d  = uio[3] open-drain
state W:
  on g rise: drive y0 1; drive p 1 -> H
state H:
  on g fall: drive y0 0; drive d 0 -> W
"""
    OUTS = ((1 << 8) | (1 << 2) | (1 << 3)) << 16    # out[0], uio[2], uio[3] (open drain)
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src))
    await b.cycles_wait(20)
    assert (b.out(0), b.line(2), b.line(3)) == (0, 0, 1)
    # outputs only: the push-pull pads flip at once, the open-drain line
    # stays released
    await b.csr_write(I.CSR_PIN_INV, OUTS)
    assert await b.csr_read(I.CSR_PIN_INV) == OUTS
    assert (b.out(0), b.line(2), b.line(3)) == (1, 1, 1)
    # now in[0] too: the low pin reads high, which the program sees as a
    # rise, so it drives 1 and the pads show 0
    await b.csr_write(I.CSR_PIN_INV, OUTS | (1 << 8))
    await b.cycles_wait(20)
    assert (b.out(0), b.line(2), b.line(3)) == (0, 0, 1)
    # a raw rise is a fall for the program: it drives y0 0 (pad 1) and
    # pulls the open-drain line low, which inversion leaves alone
    b.set_in(0, 1)
    await b.cycles_wait(20)
    assert (b.out(0), b.line(2), b.line(3)) == (1, 0, 0)
    # clearing the inversion with in[0] high is a rise for the program
    # again: it drives 1, and the pads now show the program's own values
    await b.csr_write(I.CSR_PIN_INV, 0)
    await b.cycles_wait(20)
    assert (b.out(0), b.line(2), b.line(3)) == (1, 1, 0)
    assert b.error == 0


@cocotb.test()
async def fbuf_config_reads_back_only_used_bits(dut):
    """FBUF_TX keeps [31] and [22:0], FBUF_RX [31] and [10:0]: the other
    bits are not stored (28 flops fewer)."""
    b = Bench(dut)
    await b.start()
    await b.csr_write(I.CSR_FBUF_TX, 0x7F800000)       # only unused bits
    assert await b.csr_read(I.CSR_FBUF_TX) == 0
    await b.csr_write(I.CSR_FBUF_RX, 0xFFFFFFFF)
    assert await b.csr_read(I.CSR_FBUF_RX) == 0x800007FF
    await b.csr_write(I.CSR_FBUF_RX, 0)
