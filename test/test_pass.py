"""Pass-through (review item 12): the chip as a wire, with one bit flipped.

'pass SRC -> DST' copies a pin to a channel through the synchronizer only:
2 clock edges, under the rule engine's 4-cycle reaction. The destination's
own output flop is XORed in, so a rule that drives it inverts the route and
'toggle' flips it. Two routes, so both directions of a link can pass. Lockstep
with the reference model is on.
"""

import random

import cocotb
from cocotb.triggers import RisingEdge

from bench import Bench, bit
from reflex_c import compile_text, isa as I
from test_core import edge_to_response


WIRE = """
clock 60MHz
pin a  = in[0]
pin b  = in[1]
pin ya = out[0] idle 0
pin yb = uio[3] push-pull idle 0
pass a -> ya
pass b -> yb
const W = 2us
state IDLE:
  on host_go: drive ya 1; timer A = W -> FLIP
state FLIP:
  on timer A: drive ya 0; event -> IDLE
"""


@cocotb.test()
async def pass_through_in_two_edges(dut):
    """Both routes copy their pin 2 clock edges later, every time: half the
    rule engine's 4."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(WIRE))
    await b.cycles_wait(20)
    assert await b.csr_read(I.CSR_PASS) == ((1 << 8 | 8 << 4 | 8)
                                            | (1 << 8 | 3 << 4 | 9) << 16)
    rnd = random.Random(12)
    seen = set()
    for i in range(40):
        await b.cycles_wait(rnd.randint(0, 6))
        lvl = (i + 1) & 1
        seen.add(await edge_to_response(b, dut, lambda v: b.set_in(0, v),
                                        lambda: b.out(0), lvl, lvl))
        seen.add(await edge_to_response(b, dut, lambda v: b.set_in(1, v),
                                        lambda: bit(dut.uio_out, 3), lvl, lvl))
        assert bit(dut.uio_oe, 3) == 1
    assert seen == {2}, f"pass-through latency must be 2 edges, saw {sorted(seen)}"


async def wiggle(b, stop):
    rnd = random.Random(5)
    while not stop:
        b.set_in(0, rnd.getrandbits(1))
        await b.cycles_wait(rnd.randint(1, 9))


@cocotb.test()
async def pass_through_flip_window(dut):
    """A rule drives the destination 1 for 2 us: the copy is inverted for
    exactly that window, then plain again (the input wiggles throughout)."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(WIRE))
    stop = []
    cocotb.start_soon(wiggle(b, stop))
    ins, outs = [], []

    async def record():
        while not stop:
            await RisingEdge(dut.clk)
            ins.append((int(dut.ui_in.value) >> 3) & 1)
            outs.append(b.out(0))
    cocotb.start_soon(record())
    await b.go()
    await b.wait_evt(timeout=2000)
    await b.cycles_wait(20)
    stop.append(1)
    # At the route's delay d, the cycles where ya differs from a (d samples
    # earlier) are exactly the flip window: one unbroken run of 2 us.
    runs = {}
    for d in range(1, 5):
        diff = [t for t in range(5, len(ins)) if outs[t] != ins[t - d]]
        if diff and diff[-1] - diff[0] + 1 == len(diff):
            runs[d] = len(diff)
    assert len(runs) == 1, f"no single delay gives one flip window: {runs}"
    (d, n), = runs.items()
    assert 118 <= n <= 122, f"flip window {n} cycles, expected 120 (2 us at 60 MHz)"
    dut._log.info(f"route delay {d} samples; flip window {n} cycles")


@cocotb.test()
async def uart_man_in_the_middle_flips_one_bit(dut):
    """programs/uart_bitflip.rfx: six UART bytes from device A pass through
    the chip to device B; only data bit 3 of the 5th one arrives flipped,
    and every byte is a valid 8N1 frame on the far side. Both ends are the
    independent UART models of test/models/uart.py."""
    from pathlib import Path
    from models.uart import UartRx, uart_send
    b = Bench(dut)
    await b.start()
    src = (Path(__file__).resolve().parent.parent / "programs" / "uart_bitflip.rfx").read_text()
    await b.load(compile_text(src))
    b.set_in(0, 1)
    await b.cycles_wait(20)
    rx = UartRx(dut.uo_out, 3, 115200)
    cocotb.start_soon(rx.run())
    await b.go()
    sent = [0x41, 0x52, 0x46, 0x4C, 0x58, 0x21]
    for byte in sent:
        await uart_send(lambda v: b.set_in(0, v), 115200, byte)
    await b.cycles_wait(2000)
    want = list(sent)
    want[4] ^= 1 << 3
    assert rx.bytes == want, f"device B got {[hex(x) for x in rx.bytes]}"
    assert rx.framing_errors == 0 and b.evt == 1
