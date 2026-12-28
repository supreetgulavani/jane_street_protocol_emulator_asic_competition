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


# sigrok's i2c decoder, its annotations shortened: "S W AW:50 A DW:A5 A P"
# (the R/W bit's own annotation starts before the address's)
I2C_ANN = ("i2c=start:repeat-start:stop:ack:nack:address-read:address-write:"
           "data-read:data-write")
_I2C_SHORT = {"Start": "S", "Start repeat": "Sr", "Stop": "P", "ACK": "A",
              "NACK": "N", "Address read": "AR", "Address write": "AW",
              "Data read": "DR", "Data write": "DW", "Read": "R", "Write": "W"}


def i2c_token(text):
    name, _, val = text.partition(": ")
    return _I2C_SHORT[name] + (":" + val if val else "")


def sigrok_i2c(b, expect):
    b.sigrok("i2c", {"scl": f"uio{SCL}", "sda": f"uio{SDA}"}, I2C_ANN,
             expect.split(), parse=i2c_token)


def wr(addr, data):
    """sigrok tokens of an address-write and its data bytes."""
    t = [f"W AW:{addr:02X} A"] + [f"DW:{d:02X} A" for d in data]
    return " ".join(t)


def rd(addr, data):
    """... of an address-read whose last byte the controller NACKs."""
    t = [f"R AR:{addr:02X} A"] + [f"DR:{d:02X} {'A' if i < len(data) - 1 else 'N'}"
                                for i, d in enumerate(data)]
    return " ".join(t)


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
    sigrok_i2c(b, f"S {wr(ADDR, data)} P")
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
    rd_data = [0x12, 0x80, 0xFE]
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_read.rfx", False, read_data=rd_data)
    await b.tx_push((ADDR << 1) | 1, 0, 0, 0)      # address + one byte per read
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(400)
    got = await b.rx_drain()
    assert got == rd_data, f"engine read {got}"
    assert (tgt.starts, tgt.stops) == (1, 1) and b.error == 0
    chk.check()
    sigrok_i2c(b, f"S {rd(ADDR, rd_data)} P")


@cocotb.test()
async def i2c_controller_read_400k(dut):
    """Fast mode (400 kHz): the same read of two bytes."""
    rd_data = [0xC3, 0x01]
    b, tgt, chk = await ctrl_setup(dut, "i2c_ctrl_read.rfx", True, read_data=rd_data)
    await b.tx_push((ADDR << 1) | 1, 0, 0)
    await b.run()
    await b.wait_evt()
    await b.cycles_wait(200)
    assert await b.rx_drain() == rd_data and b.error == 0
    chk.check()
    sigrok_i2c(b, f"S {rd(ADDR, rd_data)} P")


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
    sigrok_i2c(b, "S W AW:22 N P")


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
    sigrok_i2c(b, f"S {wr(ADDR, data)} P S {rd(ADDR, [0xA7, 0x18])} P "
                  f"S {wr(ADDR, [0x99])} Sr {rd(ADDR, [0x6D])} P")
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
