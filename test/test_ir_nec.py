"""IR NEC remote transmitter on REFLEX: a protocol it was not designed for.

programs/ir_nec_tx.rfx was written from the NEC protocol description after
the RTL was done. It needs both timers (carrier and envelope) and a scaled
timer for the 9 ms leader. The LED output is checked by test/models/ir_nec.py
(demodulate, then classify marks and spaces within +-10 %), in lockstep with
the reference model.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import CLOCK_HZ, Bench, program
from models import ir_nec

US = 1e6 / CLOCK_HZ


async def edges(dut, out):
    prev, n = 0, 0
    while True:
        await RisingEdge(dut.clk)
        n += 1
        v = (int(dut.uo_out.value) >> 3) & 1
        if v != prev:
            out.append(n)
            prev = v


@cocotb.test()
async def ir_nec_frame(dut):
    """Address 0x04, command 0x08 (a common remote's button): 34 marks, the
    leader, 32 bits and the final mark, carrier at 38 kHz."""
    addr, cmd = 0x04, 0x08
    frame = [addr, addr ^ 0xFF, cmd, cmd ^ 0xFF]
    b = Bench(dut)
    await b.start()
    await b.load(program("ir_nec_tx.rfx"))
    e = []
    cocotb.start_soon(edges(dut, e))
    await b.tx_push(*frame)
    await b.wait_evt(timeout=60 * 80_000)
    data, errors = ir_nec.decode(e, US)
    assert errors == [], f"NEC timing: {errors[:6]}"
    assert data == frame, f"decoded {[hex(x) for x in data]}"
    f = ir_nec.carrier_hz(e, US)
    assert abs(f - 38_000) < 38_000 * 0.01, f"carrier {f:.0f} Hz"
    assert b.error == 0
    # sigrok's ir_nec decoder, finding the 38 kHz carrier itself; NEC's
    # timing within its +-5 %
    b.sigrok("ir_nec", {"ir": "out0"}, "ir_nec=addr:addr-inv:cmd:cmd-inv:warnings",
             [f"Address: 0x{addr:02X}", f"Address#: 0x{addr ^ 0xFF:02X}",
              f"Command: 0x{cmd:02X}", f"Command#: 0x{cmd ^ 0xFF:02X}"],
             {"polarity": "active-high", "cd_freq": 38000}, parse=None)
    dut._log.info(f"NEC: {[hex(x) for x in data]}, carrier {f:.0f} Hz")
