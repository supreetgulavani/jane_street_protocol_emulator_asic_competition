"""IR NEC remote receiver on REFLEX: the PIN_INV and TIMER_SCALE example.

programs/ir_nec_rx.rfx reads the output of an IR receiver module, which is
active low; the pin is declared `invert`, so PIN_INV flips it at the pad and
the rules work in the protocol's terms. Its 8 ms leader threshold does not
fit a 16-bit constant, so timer A is scaled (TIMER_SCALE). The remote and
the module are test/models/ir_nec.py, from the protocol description.

To keep the simulation short the program is compiled for a 15 MHz clock
while the simulation runs at 60 MHz, and the remote is driven 4 times
faster: the chip sees the cycle counts a 15 MHz chip sees with real NEC
timing (the leader threshold is 120 000 cycles, still scaled). Lockstep
with the reference model, as in every test.
"""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from reflex_c import isa as I
from models import ir_nec

K = 4                                      # 60 MHz simulation, 15 MHz program


async def drive(b, runs):
    """The module's output, run by run, K times faster; idle (high) after."""
    for level, us in runs:
        b.set_in(0, level)
        await Timer(round(us / K * 1000), unit="ns")
    b.set_in(0, 1)


async def rx_entries(b):
    """Every RX FIFO entry as (byte, last)."""
    out = []
    while True:
        v = await b.csr_read(I.CSR_RX_FIFO)
        if not v & I.RX_VALID:
            return out
        out.append((v & 0xFF, bool(v & I.RX_LAST)))


@cocotb.test()
async def ir_nec_rx_frames_repeat_and_loss(dut):
    """A frame, a repeat code (ignored), a frame cut off mid-way (ERROR), then
    a frame with marks 100 us long and spaces 100 us short, as receiver
    modules deliver them."""
    b = Bench(dut)
    await b.start()
    b.set_in(0, 1)                                     # the module idles high
    img = program("ir_nec_rx.rfx", subs=[("clock 60MHz", "clock 15MHz")])
    assert img.pin_inv == 1 << 8, "in[0] must be inverted at the pad"
    assert img.tscale & 0xF, "timer A must be scaled"
    await b.load(img)
    assert await b.csr_read(I.CSR_PIN_INV) == 1 << 8
    await b.cycles_wait(100)

    # 1. a frame at the nominal timing
    a = [0x04, 0xFB, 0x08, 0xF7]
    await drive(b, ir_nec.module_output(ir_nec.frame_marks(a)))
    await b.cycles_wait(100)
    assert b.evt == 1 and b.error == 0
    assert await rx_entries(b) == [(0x04, False), (0xFB, False), (0x08, False), (0xF7, True)]
    await b.clear_flags()

    # 2. a repeat code: no data, no event
    await drive(b, ir_nec.module_output(ir_nec.repeat_marks()))
    await Timer(round(5000 / K), unit="us")
    assert b.evt == 0 and b.error == 0 and await rx_entries(b) == [], "a repeat code carries no data"

    # 3. the remote goes out of range after 12 bits: ERROR, and the first
    #    byte (already stored) is the host's to drop
    cut = ir_nec.frame_marks([0x10, 0xEF, 0x20, 0xDF])[:13]
    cut[-1] = (cut[-1][0], None)
    await drive(b, ir_nec.module_output(cut))
    await Timer(round(4000 / K), unit="us")
    assert b.error == 1 and b.evt == 0, "a frame cut off must raise ERROR"
    assert await rx_entries(b) == [(0x10, False)]
    await b.clear_flags()

    # 4. a frame as a real module delivers it: marks +100 us, spaces -100 us
    c = [0x00, 0xFF, 0x45, 0xBA]
    await drive(b, ir_nec.module_output(ir_nec.frame_marks(c), stretch_us=100))
    await b.cycles_wait(100)
    assert b.evt == 1 and b.error == 0
    got = await rx_entries(b)
    assert got == [(0x00, False), (0xFF, False), (0x45, False), (0xBA, True)], f"RX {got}"
    dut._log.info("NEC RX: two frames, a repeat code ignored, a cut-off frame flagged")
