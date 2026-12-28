"""programs/ps2_keyboard.rfx against an independent PS/2 host model
(models/ps2.py): scancodes with the parity from the parity bit, the
clock's timing, host commands with ACK, a bad parity bit, and the host
inhibiting the keyboard before and during a frame. Lockstep with the
reference model is on."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from models import ps2 as P

CLK, DAT = 0, 1


async def setup(dut):
    b = Bench(dut)
    await b.start()
    await b.load(program("ps2_keyboard.rfx"))
    h = P.Ps2HostModel(dut.uio_line, lambda: b.line(CLK), lambda: b.line(DAT), b.pull)
    cocotb.start_soon(h.run())
    return b, h


async def frames(b, h, n, timeout_us=20_000):
    for _ in range(timeout_us // 10):
        if len(h.frames) >= n:
            return h.frames[:n]
        await Timer(10, unit="us")
    raise AssertionError(f"{len(h.frames)} of {n} frames, {h.errors}")


def check_timing(h):
    assert not h.errors, h.errors
    assert h.halves_ns and 30_000 <= min(h.halves_ns) and max(h.halves_ns) <= 50_000, \
        (min(h.halves_ns), max(h.halves_ns))
    assert min(h.setup_ns) >= 5_000, f"DATA setup {min(h.setup_ns)} ns"


@cocotb.test()
async def ps2_scancodes_with_odd_parity(dut):
    """'A' pressed and released (1C F0 1C), then 00 and FF: both parities,
    a 12.5 kHz clock, DATA changing only while CLK is high."""
    b, h = await setup(dut)
    codes = [0x1C, 0xF0, 0x1C, 0x00, 0xFF, 0x5A]
    await b.tx_push(*codes)
    assert await frames(b, h, len(codes)) == codes
    assert not h.parity_errors, h.parity_errors
    check_timing(h)
    assert b.error == 0
    # sigrok's ps2 decoder (libsigrokdecode 0.5.3) takes 12 falling CLK edges
    # a frame, the 12th being the next frame's start bit, so only the first
    # of back-to-back frames decodes; it has no host-to-device side either
    b.sigrok("ps2", {"clk": f"uio{CLK}", "data": f"uio{DAT}"}, "ps2=start-bit:word:parity-ok:parity-err:stop-bit",
             ["Start bit", "Data: 1c", "Parity OK", "Stop bit"], parse=None,
             combine=lambda got: got[:4])


@cocotb.test()
async def ps2_host_commands_are_acked(dut):
    """The host resets the keyboard (FF): REFLEX clocks the byte in, ACKs it
    and raises EVT; the keyboard answers FA AA. Then set LEDs (ED 02)."""
    b, h = await setup(dut)
    await h.send(0xFF)
    await b.wait_evt()
    await b.clear_flags()
    assert await b.rx_drain() == [0xFF]
    await b.tx_push(0xFA, 0xAA)
    assert await frames(b, h, 2) == [0xFA, 0xAA]
    for cmd in (0xED, 0x02):
        await h.send(cmd)
        await b.wait_evt()
        await b.clear_flags()
        assert await b.rx_drain() == [cmd]
    assert h.acks == [True] * 3
    check_timing(h)
    assert b.error == 0 and await b.errors() == 0


@cocotb.test()
async def ps2_bad_parity_from_the_host(dut):
    """A command with a wrong parity bit is still clocked in and ACKed, and
    ERROR is set, so the host program can answer FE (resend)."""
    b, h = await setup(dut)
    await h.send(0xF4, bad_parity=True)
    await b.wait_evt()
    assert b.error == 1
    assert await b.rx_drain() == [0xF4]
    await b.clear_flags()
    await h.send(0xF4)
    await b.wait_evt()
    assert b.error == 0
    assert await b.rx_drain() == [0xF4]
    assert h.acks == [True, True]


@cocotb.test()
async def ps2_host_inhibit(dut):
    """While the host holds CLK low a byte waits in the TX FIFO, and goes
    once CLK is released. A host that inhibits mid-frame stops it: REFLEX
    lets go of both lines, sets ERROR and EVT, and the next byte is whole."""
    b, h = await setup(dut)
    h.inhibit(True)
    await b.tx_push(0x1C)
    await Timer(500, unit="us")
    assert b.line(DAT) == 1 and h.frames == [], "nothing sent while inhibited"
    h.inhibit(False)
    assert await frames(b, h, 1) == [0x1C]
    await b.wait_evt()
    await b.clear_flags()

    await b.tx_push(0x55)
    await Timer(400, unit="us")                       # a few bits into the frame
    h.inhibit(True)
    await b.wait_evt()
    assert b.error == 1
    await Timer(100, unit="us")
    assert b.line(DAT) == 1 and (int(dut.uio_oe.value) & 3) == 0, "both lines let go"
    h.inhibit(False)
    await b.clear_flags()
    await b.tx_push(0x29)
    assert await frames(b, h, 2) == [0x1C, 0x29]
    assert not h.errors and not h.parity_errors, (h.errors, h.parity_errors)
