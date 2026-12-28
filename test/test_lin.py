"""LIN slave on REFLEX: a protocol it was not designed for.

programs/lin_slave.rfx was written from ISO 17987 after the RTL was done. The
master and the transceiver are modelled from the specification
(test/models/lin.py): the bus is the AND of the master's and the slave's TXD,
and RXD echoes it, as on a real LIN transceiver. Lockstep with the reference
model as everywhere.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import CLOCK_HZ, Bench, program
import sigrok
from models import lin

PER_BIT = CLOCK_HZ / 19200       # 3125 cycles at 60 MHz


class Bus:
    """Wired-AND LIN bus: master TX and REFLEX's TXD; RXD reads the bus."""

    def __init__(self, b):
        self.b, self.master, self.line = b, 1, []

    async def run(self):
        dut = self.b.dut
        while True:
            await RisingEdge(dut.clk)
            txd = (int(dut.uo_out.value) >> 3) & 1
            v = self.master & txd
            self.b.set_in(0, v)
            self.line.append(v)

    async def send(self, bits):
        for v in bits:
            self.master = v
            for _ in range(round(PER_BIT)):
                await RisingEdge(self.b.dut.clk)
        self.master = 1


async def setup(dut):
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(program("lin_slave.rfx"))
    bus = Bus(b)
    cocotb.start_soon(bus.run())
    await b.cycles_wait(100)
    return b, bus


@cocotb.test()
async def lin_slave_answers_its_id(dut):
    """Header for ID 0x01 (PID 0xC1): the slave answers with the staged data
    and enhanced checksum; the master reads it back off the bus."""
    b, bus = await setup(dut)
    data = [0x11, 0x22, 0xF0, 0x0F]
    cs = lin.checksum(data, lin.pid(0x01))
    await b.tx_push(*data, cs)
    start = len(bus.line)
    await bus.send(lin.header_bits(0x01))
    await b.wait_evt(timeout=round(PER_BIT * 10 * 7))
    await b.cycles_wait(round(PER_BIT))
    got = lin.read_bytes(bus.line, start + round(PER_BIT * (14 + 20)), PER_BIT, 5)
    assert got == data + [cs], f"master read {[hex(x) for x in got]}"
    assert b.error == 0
    if sigrok.ENABLED:          # sigrok's lin closes a frame after two idle frame times
        await b.cycles_wait(round(PER_BIT * 25))
    # (sigrok's lin, version 2: the enhanced checksum; it says when it is wrong)
    b.sigrok("uart", {"rx": "in0"}, "lin",
             ["Break condition", "Sync", f"ID: 01 Parity: {lin.pid(0x01) >> 6} (ok)"]
             + [f"Data: 0x{d:02X}" for d in data] + [f"Checksum: 0x{cs:02X}"],
             {"baudrate": 19200}, stack=[("lin", None)], parse=None)


@cocotb.test()
async def lin_slave_ignores_other_ids(dut):
    """Header for ID 0x02: the bus stays recessive after the PID, nothing
    is taken from the TX FIFO; then our own ID is still answered."""
    b, bus = await setup(dut)
    data = [0xA5]
    cs = lin.checksum(data, lin.pid(0x01))
    await b.tx_push(*data, cs)
    start = len(bus.line)
    await bus.send(lin.header_bits(0x02) + [1] * 30)
    assert all(bus.line[start + round(PER_BIT * 34):]), "a slave must not answer another ID"
    assert b.evt == 0 and b.error == 0
    start = len(bus.line)
    await bus.send(lin.header_bits(0x01, break_bits=15))
    await b.wait_evt(timeout=round(PER_BIT * 10 * 4))
    await b.cycles_wait(round(PER_BIT))
    got = lin.read_bytes(bus.line, start + round(PER_BIT * (16 + 20)), PER_BIT, 2)
    assert got == data + [cs], f"master read {[hex(x) for x in got]}"
