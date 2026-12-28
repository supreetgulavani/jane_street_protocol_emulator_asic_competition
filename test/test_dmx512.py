"""DMX512 controller on REFLEX: a protocol it was not designed for.

programs/dmx512.rfx was written from ANSI E1.11 after the RTL was done; the
wire is checked by test/models/dmx.py (BREAK, MAB, 8N2 slots at 250 kbit/s),
in lockstep with the reference model.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import CLOCK_HZ, Bench, program
from models import dmx

NS = 1e9 / CLOCK_HZ


async def capture(dut, box):
    while True:
        await RisingEdge(dut.clk)
        box.append((int(dut.uo_out.value) >> 3) & 1)


def lows_and_highs(line):
    runs, start = [], 0
    for i in range(1, len(line) + 1):
        if i == len(line) or line[i] != line[start]:
            runs.append((line[start], (i - start) * NS))
            start = i
    return runs


@cocotb.test()
async def dmx512_two_packets(dut):
    """Two packets: start code 0x00 and 6 dimmer levels, then a second with
    different levels. BREAK and MAB at least as long as the standard asks,
    every slot 8N2 with no framing error."""
    b = Bench(dut)
    await b.start()
    await b.load(program("dmx512.rfx"))
    box = []
    cocotb.start_soon(capture(dut, box))
    pkts = [[0x00, 0, 64, 128, 192, 255, 17], [0x00, 255, 0, 1, 2]]
    marks = []
    for p in pkts:
        marks.append(b.cycles)
        await b.tx_push(*p)
        await b.wait_evt(timeout=200_000)
        await b.clear_flags()
    await b.cycles_wait(500)
    got, errors = dmx.decode(box, NS)
    assert errors == [], f"DMX errors: {errors}"
    assert got == pkts, f"decoded {got}"
    runs = lows_and_highs(box)
    brk = max(t for lvl, t in runs if lvl == 0)
    assert brk >= 88_000, f"BREAK {brk:.0f} ns"
    assert b.error == 0
    # sigrok's dmx512 decoder, one packet at a time: it looks for the next
    # BREAK only after slot 512 or a bad stop bit, so with short packets it
    # would take the start of the next BREAK as a slot and miss the rest
    marks.append(b.cycles)
    for k, p in enumerate(pkts):
        want = []
        for slot, v in enumerate(p):
            want += ["Start code" if slot == 0 else f"Channel {slot}", f"{v} / {v:#x}"]
        b.sigrok("dmx512", {"dmx": "out0"}, "dmx512=startcode:channel:data:error", want,
                 parse=None, since=marks[k], until=marks[k + 1])
    dut._log.info(f"DMX512: {len(pkts)} packets, BREAK {brk / 1000:.1f} us")
