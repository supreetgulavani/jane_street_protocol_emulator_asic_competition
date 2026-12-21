"""I2C controller and target programs against independent bus models, with
the UM10204 timing checker on the bus."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from models.i2c import I2cTargetModel, I2cControllerModel
from checkers.i2c import I2cTimingChecker

SCL, SDA = 0, 1          # uio channels
ADDR = 0x50

FAST = {"T_HD_STA": "0.7us", "T_LOW_A": "0.6us", "T_LOW_B": "1.2us",
        "T_HIGH": "0.7us", "T_SU_STO": "0.7us", "T_BUF": "1.4us"}


def bus(b, dut):
    return (dut.uio_line, lambda: b.line(SCL), lambda: b.line(SDA),
            lambda low: b.pull(SCL, low), lambda low: b.pull(SDA, low))


async def ctrl_setup(dut, name, fast, **target_kw):
    b = Bench(dut)
    await b.start()
    await b.load(program(name, consts=FAST if fast else None), run=False)
    sig, scl, sda, pscl, psda = bus(b, dut)
    tgt = I2cTargetModel(sig, scl, sda, pscl, psda, ADDR, **target_kw)
    chk = I2cTimingChecker(sig, scl, sda, "fast" if fast else "standard")
    cocotb.start_soon(tgt.run())
    cocotb.start_soon(chk.run())
    return b, tgt, chk


async def ctrl_write(dut, fast, stretch_ns=0):
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_write.rfx", fast, stretch_ns=stretch_ns)
    data = [0x00, 0xA5, 0x5A, 0xFF]
    await b.tx_push(ADDR << 1, *data)
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(400)
    assert tgt.written == data, f"target model got {tgt.written}"
    assert (tgt.starts, tgt.stops) == (1, 1)
    assert b.error == 0
    assert b.line(SCL) == 1 and b.line(SDA) == 1, "bus released after STOP"
    chk.check()
    f = 1e6 / chk.min["period"]
    dut._log.info(f"I2C controller write, {'fast' if fast else 'standard'} mode"
                  f"{', target stretching' if stretch_ns else ''}: "
                  f"{f:.0f} kHz max; minimums in ns: {chk.summary()}")


@cocotb.test()
async def i2c_controller_write_100k(dut):
    await ctrl_write(dut, fast=False)


@cocotb.test()
async def i2c_controller_write_400k(dut):
    await ctrl_write(dut, fast=True)


@cocotb.test()
async def i2c_controller_clock_stretch(dut):
    """The target holds SCL low for 30 us after every byte; the engine waits
    for the SCL edge it really sees and all timing still holds."""
    await ctrl_write(dut, fast=False, stretch_ns=30_000)


@cocotb.test()
async def i2c_controller_read_100k(dut):
    """Standard mode: the engine reads three bytes from the target model, one
    START and one STOP, every timing limit checked."""
    rd = [0x12, 0x80, 0xFE]
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_read.rfx", False, read_data=rd)
    await b.tx_push((ADDR << 1) | 1, 0, 0, 0)      # address + one byte per read
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(400)
    got = await b.rx_drain()
    assert got == rd, f"engine read {got}"
    assert (tgt.starts, tgt.stops) == (1, 1) and b.error == 0
    chk.check()


@cocotb.test()
async def i2c_controller_read_400k(dut):
    """Fast mode (400 kHz): the same read of two bytes."""
    rd = [0xC3, 0x01]
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_read.rfx", True, read_data=rd)
    await b.tx_push((ADDR << 1) | 1, 0, 0)
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(200)
    assert await b.rx_drain() == rd and b.error == 0
    chk.check()


@cocotb.test()
async def i2c_controller_nack(dut):
    """Nobody at the address: ERROR is raised and the bus still gets a STOP."""
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_write.rfx", False)
    await b.tx_push(0x22 << 1)
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(400)
    assert b.error == 1 and (await b.errors()) == 1
    assert (tgt.starts, tgt.stops) == (1, 1) and tgt.addressed == 0
    assert b.line(SCL) == 1 and b.line(SDA) == 1
    chk.check()


@cocotb.test()
async def i2c_controller_arbitration_lost(dut):
    """Another controller pulls SDA low while the engine sends a 1.
    The engine must see it, let go of both lines and report."""
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_write.rfx", False)
    b.record_fired = True
    await b.tx_push(0xF0, 0x11)          # first bit sent is a 1
    await b.run()
    # wait for the first SCL fall (after START), then take SDA before SCL rises
    while b.line(SCL):
        await Timer(100, unit="ns")
    await Timer(500, unit="ns")
    b.pull(SDA, True)                    # the other controller's 0
    await b.wait_evt()
    await b.cycles_wait(50)
    assert b.error == 1
    assert int(dut.uio_oe.value) & 3 == 0, "engine must release SCL and SDA"
    st = await b.status()
    assert st["state"] == 18, f"expected state LOST, got {st['state']}"
    b.pull(SDA, False)


async def target_setup(dut, fast):
    b = Bench(dut)
    await b.start()
    await b.load(program("i2c_target.rfx"))
    sig, scl, sda, pscl, psda = bus(b, dut)
    ctl = I2cControllerModel(scl, sda, pscl, psda, fast=fast)
    chk = I2cTimingChecker(sig, scl, sda, "fast" if fast else "standard")
    cocotb.start_soon(chk.run())
    await b.cycles_wait(20)
    return b, ctl, chk


async def target_rw(dut, fast):
    b, ctl, chk = await target_setup(dut, fast)
    # write three bytes
    data = [0x3C, 0x00, 0xFF]
    await ctl.start()
    assert await ctl.write_byte(ADDR << 1), "target must ACK its address"
    for d in data:
        assert await ctl.write_byte(d), "target must ACK data"
    await ctl.stop()
    await b.cycles_wait(20)
    assert await b.rx_drain() == data
    # read two bytes, the second NACKed by the controller
    await b.tx_push(0xA7, 0x18)
    await ctl.start()
    assert await ctl.write_byte((ADDR << 1) | 1)
    got = [await ctl.read_byte(ack=True), await ctl.read_byte(ack=False)]
    await ctl.stop()
    assert got == [0xA7, 0x18], f"controller model read {[hex(x) for x in got]}"
    # write, repeated START, read
    await b.tx_push(0x6D)
    await ctl.start()
    assert await ctl.write_byte(ADDR << 1)
    assert await ctl.write_byte(0x99)
    await ctl.repeated_start()
    assert await ctl.write_byte((ADDR << 1) | 1)
    assert await ctl.read_byte(ack=False) == 0x6D
    await ctl.stop()
    await b.cycles_wait(20)
    assert await b.rx_drain() == [0x99]
    assert b.error == 0
    assert int(dut.uio_oe.value) & 3 == 0, "target lets go of the bus when idle"
    chk.check()
    dut._log.info(f"I2C target {'fast' if fast else 'standard'} mode: bus minimums in ns: "
                  f"{chk.summary()}")


@cocotb.test()
async def i2c_target_100k(dut):
    await target_rw(dut, fast=False)


@cocotb.test()
async def i2c_target_400k(dut):
    await target_rw(dut, fast=True)


@cocotb.test()
async def i2c_target_other_address(dut):
    """Traffic for another address: no ACK, nothing stored, bus untouched."""
    b, ctl, chk = await target_setup(dut, fast=True)
    await ctl.start()
    assert not await ctl.write_byte(0x51 << 1)
    assert not await ctl.write_byte(0xAA)
    await ctl.stop()
    await b.cycles_wait(20)
    assert await b.rx_drain() == [] and b.error == 0
    await ctl.start()                         # and it still answers its own
    assert await ctl.write_byte(ADDR << 1)
    await ctl.stop()
