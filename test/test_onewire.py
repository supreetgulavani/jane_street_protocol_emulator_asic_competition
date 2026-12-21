"""1-Wire controller program against an independent device model."""

import cocotb

from bench import Bench, program
from models.onewire import OneWireDevice
from checkers.onewire import check_onewire

DQ = 2
ROM = [0x28, 0xFF, 0x4B, 0x10, 0x93, 0x16, 0x04, 0x7C]


@cocotb.test()
async def onewire_reset_and_read_rom(dut):
    """Reset and presence, then Read ROM: the device model sees one reset and
    the 0x33 command, the engine reads back the ROM bytes, and every slot
    meets the 1-Wire timing checker."""
    b = Bench(dut)
    await b.start()
    await b.load(program("onewire.rfx"))
    dev = OneWireDevice(lambda: b.line(DQ), lambda low: b.pull(DQ, low), ROM)
    cocotb.start_soon(dev.run())
    await b.cycles_wait(20)
    # Read ROM command, then 7 read bytes (the FIFO is 8 deep)
    await b.tx_push(0x33, *([0xFF] * 7))
    await b.go()
    await b.wait_evt(timeout=400_000)
    await b.cycles_wait(20)
    got = await b.rx_drain()
    assert dev.resets == 1
    assert dev.received[:1] == [0x33], f"device model got {dev.received}"
    assert got == [0x33] + ROM[:7], f"engine read {[hex(x) for x in got]}"
    assert b.error == 0
    kinds = check_onewire(dev.low_times, dev.slot_periods)
    dut._log.info(f"1-Wire: {kinds}, slots {min(dev.slot_periods) / 1000:.1f}.."
                  f"{max(dev.slot_periods) / 1000:.1f} us")


@cocotb.test()
async def onewire_no_presence(dut):
    """Empty bus: the reset finds no presence pulse and raises ERROR."""
    b = Bench(dut)
    await b.start()
    await b.load(program("onewire.rfx"))
    await b.tx_push(0x33)
    await b.go()
    await b.wait_evt(timeout=100_000)
    assert b.error == 1 and (await b.errors()) == 1
    st = await b.status()
    assert st["state"] == 0 and st["tx_empty"] == 0, "nothing may be sent"
