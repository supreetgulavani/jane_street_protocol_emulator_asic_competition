"""Modbus RTU receiver on REFLEX: a protocol it was not designed for.

programs/modbus_rtu_rx.rfx was written from Modbus over Serial Line V1.02
after the RTL was done. The master is modelled from the specification
(test/models/modbus.py). Lockstep with the reference model.
"""

import cocotb
from cocotb.triggers import ClockCycles

from bench import CLOCK_HZ, Bench, program
from models import modbus

PER_BIT = round(CLOCK_HZ / 19200)      # 3125 cycles at 60 MHz


async def send_frame(b, frame, bad=None):
    for k, v in enumerate(frame):
        for bit in modbus.char_bits(v, bad_parity=(k == bad)):
            b.set_in(0, bit)
            await ClockCycles(b.dut.clk, PER_BIT)


@cocotb.test()
async def modbus_rtu_frames(dut):
    """The specification's example request (read 3 holding registers from
    0x006B on slave 0x11; CRC 0x8776): EVT after the 3.5-character silence,
    the frame in the RX FIFO with a good CRC. Then a frame with a parity
    error in one character: ERROR."""
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(program("modbus_rtu_rx.rfx"))
    await b.cycles_wait(100)
    req = modbus.with_crc([0x11, 0x03, 0x00, 0x6B, 0x00, 0x03])
    assert req[-2:] == [0x76, 0x87], "CRC of the specification's example"
    mark = b.cycles
    await send_frame(b, req)
    await ClockCycles(dut.clk, PER_BIT * 4)              # 2.08 ms, inside the 2.005 ms window
    assert b.evt == 0, "EVT came before 3.5 characters of silence"
    await b.wait_evt(timeout=PER_BIT * 60)
    got = await b.rx_drain()
    assert got == req, f"RX FIFO {[hex(x) for x in got]}"
    assert modbus.crc16(got) == 0, "the host's CRC check over the frame"
    assert b.error == 0
    # sigrok's uart (8E1) + modbus decoders read the request and check its CRC
    b.sigrok("uart", {"rx": "in0"}, "modbus",
             ["Slave ID: 17", "Function 3: Read Holding Registers",
              "Start at address 0x6B / 30108", "Read 3 units of data", "CRC correct"],
             {"baudrate": 19200, "parity": "even"},
             stack=[("modbus", {"cschannel": "RX", "scchannel": "TX"})], parse=None,
             since=mark)
    await b.clear_flags()
    await send_frame(b, modbus.with_crc([0x01, 0x06, 0x00, 0x01, 0x00, 0x03]), bad=2)
    await ClockCycles(dut.clk, PER_BIT * 50)
    assert b.error == 1, "a parity error must raise ERROR"
