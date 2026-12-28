"""programs/jtag_probe.rfx against an independent TAP model (models/jtag.py):
TAP reset, IDCODE, an IR scan, a write and read-back of a 32-bit data
register, BYPASS, and a scan whose bytes the host is slow to supply.
Lockstep with the reference model is on."""

import re

import cocotb

from bench import Bench, program, bit
from models import jtag as J

# probe pins: tck out[0], tms out[1], tdi out[2] (uo_out[3..5]); tdo in[0]
PINS = {"tck": 3, "tms": 4, "tdi": 5}
IR_SCAN, DR_SCAN = 0x01, 0x00


async def setup(dut):
    b = Bench(dut)
    await b.start()
    await b.load(program("jtag_probe.rfx"))
    tap = J.JtagTargetModel(dut.uo_out, lambda n: bit(dut.uo_out, PINS[n]),
                            lambda v: b.set_in(0, v))
    cocotb.start_soon(tap.run())
    return b, tap


async def scan(b, kind, data):
    await b.tx_push(kind, *data)
    await b.wait_evt()
    await b.clear_flags()
    return await b.rx_drain()


def jtag_token(t):
    """sigrok's jtag: "IR TDI: 10000000 (0x80), 8 bits" -> "IR TDI 0x80/8";
    a TAP state name stays as it is."""
    m = re.fullmatch(r"(IR|DR) (TDI|TDO): [01]+ \(0x([0-9a-fA-F]+)\), (\d+) bits", t)
    return f"{m[1]} {m[2]} {int(m[3], 16):#x}/{m[4]}" if m else t


def runs(seq):
    """Consecutive repeats collapsed (sigrok names the state on every TCK)."""
    return [x for i, x in enumerate(seq) if i == 0 or seq[i - 1] != x]


def le(v, n=4):
    return [(v >> (8 * i)) & 0xFF for i in range(n)]


async def reset(b, tap):
    tap.state = J.SH_DR                     # anywhere: the reset must not care
    await b.go()
    await b.wait_evt()
    await b.clear_flags()
    assert tap.state == J.IDLE and tap.ir == J.I_IDCODE, "TAP reset into Run-Test/Idle"


@cocotb.test()
async def jtag_reset_and_idcode(dut):
    """Host go resets the TAP; a 32-bit DR scan then reads IDCODE, LSB first."""
    b, tap = await setup(dut)
    await reset(b, tap)
    assert J.RESET in tap.visited
    got = await scan(b, DR_SCAN, [0, 0, 0, 0])
    assert got == le(J.IDCODE), f"IDCODE {got}"
    assert tap.state == J.IDLE
    assert not tap.violations, tap.violations
    assert min(tap.setup_ns) >= 200, f"TMS/TDI setup {min(tap.setup_ns)} ns"
    assert min(tap.hold_ns) >= 400, f"TMS/TDI hold {min(tap.hold_ns)} ns"
    assert b.error == 0


@cocotb.test()
async def jtag_ir_scan_write_and_read_back(dut):
    """IR scan selects USER (instruction in bits 7:4 of the byte; the byte
    read back is the IR capture value, then the first 4 bits sent). A DR scan
    writes 0xDEADBEEF and reads the old value; the next reads 0xDEADBEEF."""
    b, tap = await setup(dut)
    await reset(b, tap)
    assert await scan(b, IR_SCAN, [J.I_USER << 4]) == [J.IR_CAPTURE]
    assert tap.ir == J.I_USER and tap.state == J.IDLE
    assert await scan(b, DR_SCAN, le(0xDEADBEEF)) == le(0)
    assert tap.user == 0xDEADBEEF
    assert await scan(b, DR_SCAN, le(0x0BADF00D)) == le(0xDEADBEEF)
    assert tap.user == 0x0BADF00D
    # visited path of the last scan: Run-Test/Idle .. Shift-DR .. Exit1 .. Update .. Idle
    path = [s for i, s in enumerate(tap.visited) if i == 0 or tap.visited[i - 1] != s]
    assert path[-6:] == [J.SEL_DR, J.CAP_DR, J.SH_DR, J.EX1_DR, J.UPD_DR, J.IDLE], path[-6:]
    assert not tap.violations, tap.violations
    # sigrok's jtag decoder follows the TAP from TMS alone and reads every
    # scan: the 8-bit IR scan (USER in bits 7:4; out comes the capture value
    # 0101, then the first 4 bits sent) and both 32-bit DR scans
    b.sigrok("jtag", {"tck": "out0", "tms": "out1", "tdi": "out2", "tdo": "in0"},
             "jtag=test-logic-reset:bitstring-tdi:bitstring-tdo",
             ["TEST-LOGIC-RESET",
              f"IR TDI {J.I_USER << 4:#x}/8", f"IR TDO {J.IR_CAPTURE:#x}/8",
              "DR TDI 0xdeadbeef/32", "DR TDO 0x0/32",
              "DR TDI 0xbadf00d/32", "DR TDO 0xdeadbeef/32"],
             parse=jtag_token, combine=runs)


@cocotb.test()
async def jtag_bypass_delays_by_one_bit(dut):
    """BYPASS is one bit long: a 16-bit DR scan comes back shifted by one."""
    b, tap = await setup(dut)
    await reset(b, tap)
    await scan(b, IR_SCAN, [J.I_BYPASS << 4])
    assert tap.ir == J.I_BYPASS
    got = await scan(b, DR_SCAN, [0xA5, 0x3C])
    assert got == le((0x3CA5 << 1) & 0xFFFF, 2), [hex(x) for x in got]


@cocotb.test()
async def jtag_slow_host_stalls_tck(dut):
    """The host supplies a scan's bytes one at a time, with gaps: TCK stops
    low between bytes (TMS low, the TAP waits in Shift-DR) and the scan is
    the same as an unbroken one."""
    b, tap = await setup(dut)
    await reset(b, tap)
    await scan(b, IR_SCAN, [J.I_USER << 4])
    data = le(0xC0FFEE42)
    await b.tx_push(DR_SCAN, data[0], last=False)
    for k, v in enumerate(data[1:]):
        await b.cycles_wait(500)
        assert tap.state == J.SH_DR, "waiting in Shift-DR"
        await b.tx_push(v, last=(k == 2))
    await b.wait_evt()
    await b.clear_flags()
    assert await b.rx_drain() == le(0)
    assert tap.user == 0xC0FFEE42 and tap.state == J.IDLE
    assert not tap.violations, tap.violations
