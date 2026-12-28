"""Wiegand 26-bit card reader input on REFLEX: a protocol it was not
designed for.

programs/wiegand_rx.rfx was written from SIA AC-01 after the RTL was done.
The reader is modelled from the specification (test/models/wiegand.py):
50 us pulses, 250 us apart. Lockstep with the reference model.
"""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from models import wiegand


async def send(b, bits, pulse_us=50, interval_us=250):
    for v in bits:
        line = 1 if v else 0                      # D1 for a 1, D0 for a 0
        b.set_in(line, 0)
        await Timer(pulse_us, unit="us")
        b.set_in(line, 1)
        await Timer(interval_us - pulse_us, unit="us")


@cocotb.test()
async def wiegand_26_bit_card(dut):
    """Facility 0x7B, card 0xBEEF: the host gets 3 whole bytes and the last
    2 bits, rebuilds the 26 bits and both parities hold."""
    b = Bench(dut)
    b.set_in(0, 1)
    b.set_in(1, 1)
    await b.start()
    await b.load(program("wiegand_rx.rfx"))
    await b.cycles_wait(50)
    bits = wiegand.frame26(0x7B, 0xBEEF)
    await send(b, bits)
    await b.wait_evt(timeout=60 * 30_000)
    got = await b.rx_drain()
    assert len(got) == 4, f"RX FIFO {[hex(x) for x in got]}"
    rebuilt = [(v >> (7 - i)) & 1 for v in got[:3] for i in range(8)] + \
              [(got[3] >> 1) & 1, got[3] & 1]
    assert rebuilt == bits, f"bits {rebuilt}\nsent {bits}"
    assert wiegand.parse26(rebuilt) == (0x7B, 0xBEEF)
    assert b.error == 0
    # sigrok's wiegand decoder: the 26 bits it saw on D0/D1, in order
    b.sigrok("wiegand", {"d0": "in0", "d1": "in1"}, "wiegand",
             [f"26 bits {''.join(map(str, bits))}"], parse=None,
             combine=lambda got: [t for t in got if " bits " in t])
