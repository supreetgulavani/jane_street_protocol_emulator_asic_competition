"""MIDI 1.0 on REFLEX with no new program: the UART programs, one constant
changed (31250 baud). MIDI's own rules (status bytes, running status) are
the host's; the wire is 8N1 at 31.25 kbit/s, current loop through an
opto-isolator in hardware. Checked against the 8N1 model in test/models.
"""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program
from models.uart import UartRx, uart_send, bit_ns

BAUD = 31250


def midi_messages(stream):
    """Split a MIDI byte stream into messages, honouring running status."""
    msgs, status, cur = [], None, []
    sizes = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}
    for v in stream:
        if v & 0x80:
            status, cur = v, []
            continue
        cur.append(v)
        if status is not None and len(cur) == sizes[status & 0xF0]:
            msgs.append((status, *cur))
            cur = []
    return msgs


@cocotb.test()
async def midi_in_running_status(dut):
    """Note on, a second note with running status, note off: the chip
    receives every byte; the messages come out right."""
    stream = [0x90, 0x3C, 0x64, 0x40, 0x64, 0x80, 0x3C, 0x00]
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(program("uart_rx.rfx", {"BIT": f"{BAUD} baud", "HALF": f"{BAUD} baud / 2"}))
    await b.cycles_wait(20)
    for v in stream:
        await uart_send(lambda x: b.set_in(0, x), BAUD, v)
    await b.cycles_wait(100)
    got = await b.rx_drain()
    assert got == stream, f"RX {got}"
    assert midi_messages(got) == [(0x90, 0x3C, 0x64), (0x90, 0x40, 0x64), (0x80, 0x3C, 0x00)]
    assert b.error == 0
    b.sigrok("uart", {"rx": "in0"}, "midi",
             ["Channel 1: note on (note = 60 'C4', velocity = 100)",
              "Channel 1: note on (note = 64 'E4', velocity = 100)",       # running status
              "Channel 1: note off (note = 60 'C4', velocity = 0)"],
             {"baudrate": BAUD}, stack=[("midi", None)], parse=None)


@cocotb.test()
async def midi_out(dut):
    """A program change and a control change, sent at 31250 baud."""
    stream = [0xC0, 0x05, 0xB0, 0x07, 0x7F]
    b = Bench(dut)
    await b.start()
    await b.load(program("uart_tx.rfx", {"BIT": f"{BAUD} baud"}))
    rx = UartRx(dut.uo_out, 3, BAUD)
    cocotb.start_soon(rx.run())
    await b.tx_push(*stream)
    await Timer(round(bit_ns(BAUD) * (10 * len(stream) + 3)), unit="ns")
    assert rx.bytes == stream and rx.framing_errors == 0, f"wire {rx.bytes}"
    b.sigrok("uart", {"rx": "out0"}, "midi",
             ["Channel 1: program change to instrument 6 (assuming Electric Piano 2)",
              "Channel 1: control change 'channel volume MSB (formerly main volume)' "
              "(param = 0x7f)"],
             {"baudrate": BAUD}, stack=[("midi", None)], parse=None)
