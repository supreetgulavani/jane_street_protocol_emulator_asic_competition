"""The invented protocol: the same silicon, a protocol it was never designed
for, checked against a model written from the spec in docs/pulsewire.md."""

import cocotb

from bench import Bench, program
from models.pulsewire import PulsewireRequester

D, F = 4, 4       # D on uio[4], F on in[4]


async def run(dut, period_ns, reqs, replies):
    b = Bench(dut)
    b.set_in(F, 1)
    await b.start()
    await b.load(program("pulsewire.rfx"))
    await b.cycles_wait(20)
    req = PulsewireRequester(lambda: b.line(D), lambda low: b.pull(D, low),
                             lambda low: b.set_in(F, not low), period_ns)
    for byte, rep in zip(reqs, replies):
        if rep is not None:
            await b.tx_push(rep)
        got = await req.exchange(byte)
        exp = byte if rep is None else rep            # nothing queued: echo
        assert got == exp, f"reply {got:#04x}, expected {exp:#04x}"
        P = period_ns
        tol = P / 20 + 200
        assert abs(req.reply_delay_ns - 2 * P) <= tol, (
            f"turnaround {req.reply_delay_ns:.0f} ns, spec 2P = {2 * P} +-{tol:.0f} ns")
        for p in req.reply_periods:
            assert abs(p - P) <= 0.02 * P, f"reply period {p:.0f} ns, spec {P} +-2%"
        for w in req.reply_widths:
            assert abs(w - 1000) <= 150 or abs(w - 3000) <= 150, f"pulse width {w:.0f} ns"
        dut._log.info(f"PULSEWIRE P={P} ns: turnaround {req.reply_delay_ns:.0f} ns "
                      f"(spec {2 * P}), reply periods {min(req.reply_periods):.0f}.."
                      f"{max(req.reply_periods):.0f} ns")
    await b.cycles_wait(20)
    assert await b.rx_drain() == list(reqs)
    assert b.error == 0


@cocotb.test()
async def pulsewire_5us(dut):
    await run(dut, 5000, [0xA5, 0x00, 0xFF], [0x3C, None, 0x81])


@cocotb.test()
async def pulsewire_8p3us(dut):
    """A period the program has never been told about."""
    await run(dut, 8300, [0x5A, 0xC7], [0xF0, 0x0F])


@cocotb.test()
async def pulsewire_40us(dut):
    await run(dut, 40000, [0x69], [0x96])
