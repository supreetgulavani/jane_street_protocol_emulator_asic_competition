"""programs/swd_probe.rfx against an independent SW-DP model (models/swd.py):
the JTAG-to-SWD switch and line resets, a DPIDR read, a CTRL/STAT write and
read-back, back-to-back transfers, and WAIT (no data phase; the write's bytes
dropped; the retry works). The model checks that REFLEX never drives SWDIO
while the target does. Lockstep with the reference model is on."""

import cocotb

from bench import Bench, program, bit
from models import swd as S

SWCLK = 3                                    # out[0] = uo_out[3]; SWDIO = uio[0]
SWITCH = [0xFF] * 7 + [0x9E, 0xE7] + [0xFF] * 7 + [0x00]


async def setup(dut):
    b = Bench(dut)
    await b.start()
    await b.load(program("swd_probe.rfx"))
    t = S.SwdTargetModel(dut.uo_out, lambda: bit(dut.uo_out, SWCLK), lambda: b.line(0),
                         lambda low: b.pull(0, bool(low)),
                         lambda: int(dut.uio_oe.value) & 1)
    cocotb.start_soon(t.run())
    return b, t


async def message(b, *data):
    await b.tx_push(*data)
    await b.wait_evt()
    await b.clear_flags()
    return await b.rx_drain()


async def connect(b, t):
    assert await message(b, *SWITCH) == []
    assert t.mode == "swd" and t.line_resets == 2, (t.mode, t.line_resets)


def word(bs):
    return bs[0] | bs[1] << 8 | bs[2] << 16 | bs[3] << 24


async def read(b, addr, apndp=0):
    rx = await message(b, S.request(apndp, 1, addr))
    ack = (rx[0] >> 5) & 7
    if ack != S.OK:
        assert len(rx) == 1
        return ack, None
    assert len(rx) == 6, rx
    v = word(rx[1:5])
    assert rx[5] >> 7 == S.parity(v), "read parity"
    return ack, v


async def write(b, addr, v, apndp=0):
    rx = await message(b, S.request(apndp, 0, addr), *[(v >> (8 * i)) & 0xFF for i in range(4)],
                       S.parity(v))
    assert len(rx) == 1, rx
    return (rx[0] >> 5) & 7


@cocotb.test()
async def swd_switch_and_read_dpidr(dut):
    """JTAG-to-SWD, line reset, then DPIDR: ACK OK, the ID, good parity."""
    b, t = await setup(dut)
    await connect(b, t)
    assert await read(b, 0x0) == (S.OK, S.DPIDR)
    assert not t.errors, t.errors
    assert b.error == 0


@cocotb.test()
async def swd_write_and_read_back(dut):
    """CTRL/STAT written (power-up request bits), then read back; SELECT
    and ABORT written back to back with no idle between transfers."""
    b, t = await setup(dut)
    await connect(b, t)
    assert await write(b, 0x4, 0x5000_0000) == S.OK
    assert t.ctrl == 0x5000_0000
    assert await write(b, 0x8, 0x0000_00F0) == S.OK
    assert await write(b, 0x0, 0x0000_001E) == S.OK
    assert (t.select, t.abort) == (0xF0, 0x1E)
    assert await read(b, 0x4) == (S.OK, 0x5000_0000)
    assert [x[1] for x in t.transfers] == [S.OK] * 4
    assert not t.errors, t.errors
    # sigrok's swd decoder: the switch sequence, then each request (DP
    # register by name), its ACK and its data
    b.sigrok("swd", {"swclk": "out0", "swdio": "uio0"}, "swd",
             ["LINERESET", "JTAG->SWD", "LINERESET",
              "W CTRL/STAT", "OK", "0x50000000", "W SELECT", "OK", "0x000000f0",
              "W ABORT", "OK", "0x0000001e", "R CTRL/STAT", "OK", "0x50000000"],
             parse=None)


@cocotb.test()
async def swd_wait_skips_the_data_phase(dut):
    """A target that answers WAIT gets no data phase: the read returns only
    the ACK, the write's 5 bytes are dropped from the TX FIFO, and both
    retries then work."""
    b, t = await setup(dut)
    await connect(b, t)
    t.wait_next = 1
    assert await read(b, 0x0) == (S.WAIT, None)
    t.wait_next = 1
    assert await write(b, 0x4, 0x1234_5678) == S.WAIT
    assert t.ctrl == 0
    assert (await b.status())["tx_empty"] == 1, "the write's data bytes dropped"
    assert await write(b, 0x4, 0x1234_5678) == S.OK
    assert await read(b, 0x4) == (S.OK, 0x1234_5678)
    assert not t.errors, t.errors
    assert b.error == 0
    # a WAIT ends the transfer: sigrok sees no data phase after either one
    b.sigrok("swd", {"swclk": "out0", "swdio": "uio0"}, "swd",
             ["LINERESET", "JTAG->SWD", "LINERESET", "IDCODE", "WAIT",
              "W CTRL/STAT", "WAIT", "W CTRL/STAT", "OK", "0x12345678",
              "R CTRL/STAT", "OK", "0x12345678"], parse=None)
