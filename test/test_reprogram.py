"""Reprogramming: one chip, one reset, three protocols loaded one after another.

The chip is reset once. Then:

1. Ethernet-style frame through the frame buffer (the lane sends from it and
   receives into it, FBUF_TX and FBUF_RX set by the host).
2. HDLC transmit from the TX FIFO (programs/hdlc_tx.rfx), loaded over the
   running chip. A load writes FBUF_TX and FBUF_RX as 0, so the lane sends
   from the FIFO; with the old load, which left them alone, it sent the
   Ethernet frame still sitting in the buffer.
3. UART transmit (programs/uart_tx.rfx), a program with no lane: its load
   writes the lane registers as 0, so nothing of the HDLC or Ethernet setup
   is left.

Each step is checked against its own bus model, and the reference model
runs in lockstep throughout, as in every test.
"""

import zlib

import cocotb
from cocotb.triggers import RisingEdge, Timer

from bench import Bench, program
from reflex_c import compile_text, isa as I
from models import hdlc
from models.uart import UartRx, bit_ns
from test_frame import ETH
from test_hdlc import BIT, to_bits

BAUD = 115200


async def capture_out0(dut, box, stop):
    while not stop:
        await RisingEdge(dut.clk)
        box.append((int(dut.uo_out.value) >> 3) & 1)


@cocotb.test()
async def three_protocols_without_reset(dut):
    b = Bench(dut)
    await b.start()

    # 1. Ethernet frame out of the frame buffer and back into it
    frame = [0xFF] * 6 + [0x02, 0, 0, 0, 0, 0x01] + [0x08, 0x06] + [(7 * k + 1) & 0xFF for k in range(46)]
    wire = [0x55] * 7 + [0xD5] + frame
    await b.fbuf_write(0, wire)
    await b.load(compile_text(ETH))
    await b.csr_write(I.CSR_FBUF_RX, I.FBUF_LANE | 1024)
    await b.csr_write(I.CSR_FBUF_TX, I.FBUF_LANE | (len(wire) << I.FBUF_LEN_SHIFT))
    await b.go()
    await b.wait_evt(timeout=20000)
    assert b.error == 0 and await b.errors() == 0, "Ethernet: FCS check on receive failed"
    n = await b.csr_read(I.CSR_FBUF_RXCNT)
    fcs = list(zlib.crc32(bytes(frame)).to_bytes(4, "little"))
    assert await b.fbuf_read(1024, n) == frame + fcs, "Ethernet: frame or FCS differ"

    # 2. HDLC over the running chip: the lane must use the TX FIFO now
    await b.load(program("hdlc_tx.rfx"))
    assert await b.csr_read(I.CSR_FBUF_TX) == 0 and await b.csr_read(I.CSR_FBUF_RX) == 0, \
        "the load must take the lane off the frame buffer"
    data = [0x12, 0x34, 0x7E]
    box, stop = [], []
    cocotb.start_soon(capture_out0(dut, box, stop))
    await b.tx_push(*data)
    await b.wait_evt(timeout=BIT * (8 * len(data) * 2 + 80))
    await b.cycles_wait(3 * BIT)
    stop.append(1)
    bits, _ = to_bits(box[box.index(0):], BIT)
    frames = hdlc.decode([1] + bits)
    assert frames == [hdlc.with_fcs(data)], f"HDLC: decoded {frames}, sent {hdlc.with_fcs(data)}"
    assert b.error == 0

    # 3. UART, a program with no lane: the lane registers are cleared
    await b.load(program("uart_tx.rfx"))
    for reg in (I.CSR_LANE_CFG, I.CSR_LANE_BIT, I.CSR_CRC_POLY, I.CSR_LANE_SYNC):
        assert await b.csr_read(reg) == 0, f"lane register {reg} kept the HDLC setting"
    rx = UartRx(dut.uo_out, 3, BAUD)
    cocotb.start_soon(rx.run())
    msg = [0x52, 0x46, 0x4C, 0x58]
    await b.tx_push(*msg)
    await Timer(round(bit_ns(BAUD) * (10 * len(msg) + 3)), unit="ns")
    assert rx.bytes == msg and rx.framing_errors == 0, f"UART: sent {msg}, received {rx.bytes}"
    assert int(dut.uio_oe.value) & (1 << 2) == 0, "the Ethernet lane pin is still driven"
    assert b.evt == 1 and b.error == 0
