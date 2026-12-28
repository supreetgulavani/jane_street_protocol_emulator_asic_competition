"""UART programs against an independent 8N1 / 8E1 model and the timing checker."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from models.uart import UartRx, uart_send, bit_ns, parity_bit
from checkers.uart import UartTimingChecker


def with_baud(path, baud):
    """Same program, one constant changed."""
    return program(path, subs=[("115200 baud", f"{baud} baud")])


async def run_tx(dut, baud, data):
    b = Bench(dut)
    await b.start()
    await b.load(with_baud("uart_tx.rfx", baud))
    rx = UartRx(dut.uo_out, 3, baud)
    chk = UartTimingChecker(dut.uo_out, 3, baud)
    cocotb.start_soon(rx.run())
    cocotb.start_soon(chk.run())
    await b.tx_push(*data)
    await Timer(round(bit_ns(baud) * (10 * len(data) + 3)), unit="ns")
    assert rx.bytes == list(data), f"sent {data}, model received {rx.bytes}"
    assert rx.framing_errors == 0
    chk.check()
    assert b.evt == 1 and b.error == 0
    b.sigrok("uart", {"rx": "out0"}, "uart=rx-data", data, {"baudrate": baud})
    dut._log.info(f"UART TX {baud}: {len(data)} bytes, worst edge error "
                  f"{chk.worst * 100:.2f}% of a bit")


@cocotb.test()
async def uart_tx_115200(dut):
    await run_tx(dut, 115200, [0x55, 0xA3, 0x00, 0xFF])


@cocotb.test()
async def uart_tx_1mbaud(dut):
    await run_tx(dut, 1_000_000, [0x55, 0xA3, 0x00, 0xFF, 0x80, 0x01])


@cocotb.test()
async def uart_tx_9600(dut):
    await run_tx(dut, 9600, [0x5A])


async def run_rx(dut, name, prog_baud, line_baud, data, sync=False):
    b = Bench(dut)
    b.set_in(0, 1)                       # line idles high
    await b.start()
    img = with_baud(name, prog_baud) if prog_baud else program(name)
    await b.load(img)
    await b.cycles_wait(20)
    frames = ([0x55] if sync else []) + list(data)
    for byte in frames:
        await uart_send(lambda v: b.set_in(0, v), line_baud, byte)
        await Timer(round(bit_ns(line_baud) * 0.5), unit="ns")
    await b.cycles_wait(50)
    got = await b.rx_drain()
    assert got == list(data), f"sent {data}, engine received {got}"
    assert b.error == 0
    b.sigrok("uart", {"rx": "in0"}, "uart=rx-data", frames, {"baudrate": line_baud})
    return b


@cocotb.test()
async def uart_rx_115200(dut):
    await run_rx(dut, "uart_rx.rfx", 115200, 115200, [0x00, 0xFF, 0x5A, 0xC3])


@cocotb.test()
async def uart_rx_1mbaud(dut):
    await run_rx(dut, "uart_rx.rfx", 1_000_000, 1_000_000, [0x81, 0x7E, 0x33])


@cocotb.test()
async def uart_rx_tolerates_3_percent(dut):
    """Mid-bit sampling: a sender 3% fast or slow is still received."""
    await run_rx(dut, "uart_rx.rfx", 115200, round(115200 * 1.03), [0xA5, 0x0F])
    b = await run_rx(dut, "uart_rx.rfx", 115200, round(115200 * 0.97), [0xA5, 0xF0])
    assert b.error == 0


@cocotb.test()
async def uart_rx_framing_error(dut):
    """A byte with a missing stop bit raises ERROR (a rule error) and is not
    stored; after the flags are cleared, a good byte is received."""
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(with_baud("uart_rx.rfx", 1_000_000))
    await uart_send(lambda v: b.set_in(0, v), 1_000_000, 0x42, stop_ok=False)
    await b.cycles_wait(100)
    assert b.error == 1, "a missing stop bit must raise ERROR"
    assert (await b.errors()) == 1          # ERR_RULE only
    assert await b.rx_drain() == []
    await b.clear_flags()
    await uart_send(lambda v: b.set_in(0, v), 1_000_000, 0x42)
    await b.cycles_wait(100)
    assert b.error == 0 and await b.rx_drain() == [0x42]


@cocotb.test()
async def uart_autobaud(dut):
    """The baud rate appears nowhere in the program: it is measured from 0x55."""
    for baud in (57600, 250000, 921600):
        await run_rx(dut, "uart_autobaud.rfx", None, baud, [0x12, 0xEF, 0x80], sync=True)
        dut._log.info(f"auto-baud locked at {baud}")


# ------------------------------------------------------ 8E1: the parity bit
@cocotb.test()
async def uart_tx_8e1(dut):
    """uart_tx_8e1: the hardware parity bit gives each byte its even parity
    bit; the model receiver checks it (bytes with 0 to 8 ones)."""
    data = [0x00, 0x01, 0x03, 0x07, 0xA5, 0x7F, 0xFF, 0x80]
    b = Bench(dut)
    await b.start()
    await b.load(program("uart_tx_8e1.rfx"))
    rx = UartRx(dut.uo_out, 3, 115200, parity="even")
    cocotb.start_soon(rx.run())
    await b.tx_push(*data)
    await Timer(round(bit_ns(115200) * (11 * len(data) + 3)), unit="ns")
    assert rx.bytes == data, f"sent {data}, model received {rx.bytes}"
    assert rx.parity_errors == 0 and rx.framing_errors == 0
    assert b.evt == 1 and b.error == 0
    b.sigrok("uart", {"rx": "out0"}, "uart=rx-data", data,
             {"baudrate": 115200, "parity": "even"})


@cocotb.test()
async def uart_rx_8e1_parity(dut):
    """uart_rx_8e1: good bytes (even and odd numbers of 1s) are stored; a
    byte with the wrong parity bit raises ERROR and is dropped; the next
    good byte is stored again."""
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(program("uart_rx_8e1.rfx"))
    await b.cycles_wait(20)
    send = lambda v, bad=False: uart_send(lambda x: b.set_in(0, x), 115200, v,
                                          parity="even", bad_parity=bad)
    good = [0x00, 0x01, 0xFF, 0x7F, 0x5A]
    assert [parity_bit(v, "even") for v in good] == [0, 1, 0, 1, 0]
    for v in good:
        await send(v)
    await b.cycles_wait(100)
    assert await b.rx_drain() == good
    assert b.error == 0
    for v in (0x01, 0x03):                      # odd and even data, wrong bit each
        await send(v, bad=True)
        await b.cycles_wait(100)
        assert b.error == 1, f"a wrong parity bit on {v:#x} must raise ERROR"
        assert await b.rx_drain() == []
        await b.clear_flags()
    await send(0xC3)
    await b.cycles_wait(100)
    assert b.error == 0 and await b.rx_drain() == [0xC3]
