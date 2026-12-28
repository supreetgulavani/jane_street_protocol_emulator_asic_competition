"""SPI controller and target programs, all four modes, against independent
models, with the setup/hold checker attached."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program, swap_edges, bit
from models.spi import SpiTargetModel, SpiControllerModel
from checkers.spi import SpiTimingChecker

# controller pins: sclk out[0], mosi out[1], cs out[2] (uo_out[3..5]); miso in[0]
# target pins    : sclk in[1], mosi in[2], cs in[3]; miso uio[0]


def sigrok_spi(b, mode, pins, mosi, miso):
    """sigrok's spi decoder reads the same MOSI and MISO bytes."""
    opts = {"cpol": mode >> 1, "cpha": mode & 1}
    b.sigrok("spi", pins, "spi=mosi-data", mosi, opts)
    b.sigrok("spi", pins, "spi=miso-data", miso, opts)


def ctrl_program(mode, sclk="1MHz"):
    name = "spi_ctrl_cpha1.rfx" if mode & 1 else "spi_ctrl_cpha0.rfx"
    subs = (("pin sclk = out[0] idle 0", "pin sclk = out[0] idle 1"),) if mode & 2 else ()
    return program(name, consts={"HALF": f"{sclk} / 2"}, subs=subs)


def target_program(mode):
    if mode in (0, 2):
        return program("spi_target_cpha0.rfx", subs=swap_edges() if mode == 2 else ())
    return program("spi_target_cpha1.rfx", subs=swap_edges() if mode == 1 else ())


async def run_ctrl(dut, mode, sclk="1MHz"):
    b = Bench(dut)
    await b.start()
    await b.load(ctrl_program(mode, sclk), run=False)
    get = lambda n: bit(dut.uo_out, {"sclk": 3, "mosi": 4, "cs": 5}[n])
    reply = [0x9C, 0x01, 0xFE, 0x55]
    tgt = SpiTargetModel(dut.uo_out, get, lambda v: b.set_in(0, v), mode, reply)
    chk = SpiTimingChecker(dut.uo_out, get, mode)
    data = [0xA5, 0x3C, 0x00, 0xFF]
    await b.tx_push(*data)               # queued before the start: one 4-byte frame
    cocotb.start_soon(tgt.run())
    cocotb.start_soon(chk.run())
    await b.run()
    await b.wait_evt()
    assert get("cs") == 1 and get("sclk") == (mode >> 1), "idle levels"
    await b.clear_flags()
    await b.tx_push(0x77)                # and a second, 1-byte frame
    await b.wait_evt()
    await b.cycles_wait(20)
    got = await b.rx_drain()
    assert tgt.received == data + [0x77], f"mode {mode}: target model got {tgt.received}"
    assert got == reply + [reply[0]], f"mode {mode}: engine read {got}"
    chk.check()
    assert get("cs") == 1 and b.error == 0
    sigrok_spi(b, mode, {"clk": "out0", "mosi": "out1", "cs": "out2", "miso": "in0"},
               data + [0x77], reply + [reply[0]])
    dut._log.info(f"SPI controller mode {mode}: MOSI setup {chk.min_su:.0f} ns, "
                  f"hold {chk.min_h:.0f} ns")


@cocotb.test()
async def spi_controller_mode0(dut):
    await run_ctrl(dut, 0)


@cocotb.test()
async def spi_controller_mode1(dut):
    await run_ctrl(dut, 1)


@cocotb.test()
async def spi_controller_mode2(dut):
    await run_ctrl(dut, 2)


@cocotb.test()
async def spi_controller_mode3(dut):
    await run_ctrl(dut, 3)


@cocotb.test()
async def spi_controller_3p5mhz(dut):
    """Fastest SCLK this two-state structure allows: half period 7 cycles."""
    await run_ctrl(dut, 0, sclk="3571kHz")


async def run_target(dut, mode, sclk_hz, frames=2, phase_ns=0):
    b = Bench(dut)
    pins = {"sclk": 1, "mosi": 2, "cs": 3}
    ctl = SpiControllerModel(lambda n, v: b.set_in(pins[n], v),
                             lambda: b.line(0), mode, sclk_hz)
    ctl.idle()
    await b.start()
    await b.load(target_program(mode))
    # the checker looks at MISO as the controller would sample it
    levels = lambda n: (b.line(0) if n == "miso" else bit(dut.ui_raw, 3 + pins[n]))
    chk = SpiTimingChecker(dut.uio_line, levels, mode, t_su=5.0, t_h=0.0, data="miso")
    cocotb.start_soon(_watch(dut, chk))
    await b.cycles_wait(20)
    await Timer(phase_ns + 1, unit="ns")      # where the SPI edges fall inside a clock cycle
    sent, replies = [], []
    for k in range(frames):
        reply = [0xC5 ^ k, 0x0F, 0x80]
        await b.tx_push(*reply)
        data = [0x96, 0x00 + k, 0xFF]
        got = await ctl.transfer(data)
        assert got == reply, (f"mode {mode} at {sclk_hz / 1e6:g} MHz: controller model "
                              f"read {got}, expected {reply}")
        sent += data
        replies += reply
        await b.cycles_wait(20)
        rx = await b.rx_drain()
        assert rx == data, f"mode {mode}: engine received {rx}, sent {data}"
    assert b.error == 0
    chk.check()
    sigrok_spi(b, mode, {"clk": "in1", "mosi": "in2", "cs": "in3", "miso": "uio0"},
               sent, replies)
    # stop the watcher with a flag (it returns at its next edge): cocotb 2.1
    # rejects cancelling the task
    chk.done = True
    return chk.min_su


async def _watch(dut, chk):
    # MISO lives on uio_line, clock and CS on ui_raw: wake on either
    from cocotb.triggers import Edge, First
    cs, sclk, d = chk.get("cs"), chk.get("sclk"), chk.get("miso")
    from cocotb.utils import get_sim_time
    t_data = None
    chk.done = False
    while not chk.done:
        await First(Edge(dut.ui_raw), Edge(dut.uio_line))
        now = get_sim_time("ns")
        n_cs, n_sclk, n_d = chk.get("cs"), chk.get("sclk"), chk.get("miso")
        if n_cs == 0 and cs == 0 and n_sclk != sclk:
            leading = n_sclk != chk.cpol
            if leading == (chk.cpha == 0):
                chk.samples += 1
                if t_data is not None:
                    su = now - t_data
                    chk.min_su = min(chk.min_su, su)
                    if su < chk.t_su:
                        chk.violations.append(f"t={now:.0f}ns: miso setup {su:.0f}ns")
        if n_d != d:
            t_data = now
        cs, sclk, d = n_cs, n_sclk, n_d


@cocotb.test()
async def spi_target_mode0(dut):
    await run_target(dut, 0, 1e6)


@cocotb.test()
async def spi_target_mode1(dut):
    await run_target(dut, 1, 1e6)


@cocotb.test()
async def spi_target_mode2(dut):
    await run_target(dut, 2, 1e6)


@cocotb.test()
async def spi_target_mode3(dut):
    await run_target(dut, 3, 1e6)


@cocotb.test()
async def spi_target_max_sclk(dut):
    """State the maximum SCLK and test it: 5 MHz in all four modes."""
    worst = 1e9
    for mode in range(4):
        for phase in ((0, 4, 9, 14, 19) if mode == 0 else (6, 16)):
            su = await run_target(dut, mode, 5e6, frames=1, phase_ns=phase)
            worst = min(worst, su)
    dut._log.info(f"SPI target at 5 MHz, 4 modes, 5 clock phases: MISO valid at least "
                  f"{worst:.0f} ns before the controller samples")
