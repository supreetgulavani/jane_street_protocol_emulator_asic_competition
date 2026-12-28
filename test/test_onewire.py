"""1-Wire controller program against an independent device model."""

import cocotb

from bench import Bench, program
from models.onewire import OneWireDevice
from checkers.onewire import check_onewire

DQ = 2
ROM = [0x28, 0xFF, 0x4B, 0x10, 0x93, 0x16, 0x04, 0x7C]


def onewire_bytes(texts):
    """sigrok onewire_link annotations -> the non-bit ones, then the bits
    grouped into bytes, LSB first."""
    bits = [int(t[5:]) for t in texts if t.startswith("Bit: ")]
    other = [t for t in texts if not t.startswith("Bit: ")]
    return other + [sum(bits[i + k] << k for k in range(8)) for i in range(0, len(bits), 8)]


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
    # sigrok's onewire_link decoder: reset, presence and the 64 slots, as
    # bytes LSB first. Its one warning is a false positive: it times the
    # recovery before the first slot from where its own 480 us RSTH timer
    # ran out, not from a rising edge, and this program's RSTH is AN126's
    # 70 + 410 = 480 us, so the first slot starts 0.1 us after that timer.
    rec = "Recovery time not long enoughRecovery too short"   # (sic, sigrok's text)
    b.sigrok("onewire_link", {"owr": f"uio{DQ}"}, "onewire_link",
             ["Reset", "Presence: true", rec, 0x33] + ROM[:7], parse=None,
             combine=onewire_bytes)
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
