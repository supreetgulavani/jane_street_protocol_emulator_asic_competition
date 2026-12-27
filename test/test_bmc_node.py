"""programs/bmc_node.rfx: a BMC link node in the style of USB-PD's physical
layer, checked against test/models/bmc.py and zlib's CRC-32, in lockstep
with the reference model."""

import zlib

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from bench import CLOCK_HZ, Bench, program
from reflex_c import isa as I
from models import bmc
from models.util import lsb_bits

HALF = round(CLOCK_HZ / 600e3)   # cycles per half-bit at 300 kbit/s: 100 at 60 MHz
HEAD = [0x55] * 8 + [0xD5]       # 64-bit preamble (1010... on the wire), sync


def to_bytes(bits):
    return [sum(bits[8 * k + i] << i for i in range(8)) for k in range(len(bits) // 8)]


@cocotb.test()
async def bmc_node_sends(dut):
    """The frame on cc_tx decodes to preamble, sync, payload and CRC-32, and
    every change on the line is exactly a half or a whole bit apart."""
    payload = [0x41, 0x10, 0x00, 0xFF, 0x2C]
    b = Bench(dut)
    b.set_in(0, 0)
    await b.start()
    await b.load(program("bmc_node.rfx"))
    box = []

    async def cap():
        while True:
            await RisingEdge(dut.clk)
            box.append((int(dut.uio_line.value) >> 2) & 1)
    cocotb.start_soon(cap())
    frame = HEAD + payload
    await b.fbuf_write(0x100, frame)
    await b.csr_write(I.CSR_FBUF_TX, 0x100 | (len(frame) << I.FBUF_LEN_SHIFT) | I.FBUF_LANE)
    await b.go()
    await b.wait_evt(timeout=2 * HALF * 8 * 30)
    await b.cycles_wait(20 * HALF)
    bits, worst = bmc.decode(box, HALF)
    crc = list(zlib.crc32(bytes(payload)).to_bytes(4, "little"))
    assert to_bytes(bits) == HEAD + payload + crc, f"wire {[hex(x) for x in to_bytes(bits)]}"
    assert worst == 0, f"a change is {worst} cycles off"
    assert b.error == 0


@cocotb.test()
async def bmc_node_receives(dut):
    """A frame from the model on cc_rx: EVT, payload and CRC in the RX FIFO.
    The same frame with one bit flipped: ERROR."""
    payload = [0x61, 0x02, 0x9A]
    crc = list(zlib.crc32(bytes(payload)).to_bytes(4, "little"))
    b = Bench(dut)
    b.set_in(0, 0)
    await b.start()
    await b.load(program("bmc_node.rfx"))
    await b.cycles_wait(50)
    for flip in (False, True):
        frame = HEAD + payload + crc
        if flip:
            frame[10] ^= 0x04
        for v in bmc.encode(lsb_bits(frame)):
            b.set_in(0, v)
            await ClockCycles(dut.clk, HALF)
        await ClockCycles(dut.clk, 6 * HALF)
        if not flip:
            assert b.evt == 1 and b.error == 0
            got = await b.rx_drain()
            assert got == payload + crc, f"RX {[hex(x) for x in got]}"
            await b.clear_flags()
        else:
            assert b.error == 1, "a bad CRC must raise ERROR"
