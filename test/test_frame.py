"""Frame buffer (src/reflex_frame.sv): 2 KB beside the serial lane.

Host access with wrap-around, the rule operations (ptr, load_mem,
store_mem), and a full-size Ethernet-style frame sent from the buffer and
received back into it, longer than either FIFO. Lockstep with the reference
model is on.
"""

import zlib

import cocotb

from bench import Bench
from reflex_c import compile_text, isa as I


@cocotb.test()
async def fbuf_host_write_read_wraps(dut):
    """The host writes 40 bytes from address 2024: they wrap past 2047 to 0."""
    b = Bench(dut)
    await b.start()
    data = [(37 * k + 11) & 0xFF for k in range(40)]
    await b.fbuf_write(2024, data)
    assert await b.csr_read(I.CSR_FBUF_ADDR) == (2024 + 40) % 2048
    assert await b.fbuf_read(2024, 40) == data
    assert await b.fbuf_read(0, 16) == data[24:]
    assert b.error == 0


RULES = """
clock 60MHz
pin y = out[0] idle 0
const SRC = 100
const DST = 200
state S:
  on host_go: ptr = SRC -> C
state C:
  on always: cnt = 4 -> L
state L:
  on always: load_mem -> P
state P:
  on always: store_rx; cnt-- -> L | cnt==0 -> W
state W:
  on always: ptr = DST -> X
state X:
  on always: load 0xA5; store_mem; event -> S
"""


@cocotb.test()
async def fbuf_rule_ops(dut):
    """Rules copy 4 bytes from the buffer to the RX FIFO (ptr, load_mem), then
    write a constant into the buffer (store_mem)."""
    b = Bench(dut)
    await b.start()
    await b.fbuf_write(100, [0x11, 0x22, 0x33, 0x44])
    await b.load(compile_text(RULES))
    await b.go()
    await b.wait_evt(timeout=5000)
    assert await b.rx_drain() == [0x11, 0x22, 0x33, 0x44]
    assert await b.fbuf_read(200, 1) == [0xA5]
    assert b.error == 0


ETH = """
clock 60MHz
pin td = uio[2] idle 0
lane code manchester rate 10MHz order lsb tx td rx td crc 32 poly 0xEDB88320 init 0xFFFFFFFF residue 0xDEBB20E3 reflect invert sync 0xD5 skip 8 0 end hold
state IDLE:
  on host_go: lane rx -> GO
state GO:
  on always: lane tx_crc -> RX
state RX:
  on lane end: -> CHECK
state CHECK:
  on crc ok: event -> IDLE
  on crc bad: error; event -> IDLE
"""


@cocotb.test()
async def fbuf_ethernet_minimum_frame(dut):
    """A minimum-size Ethernet frame (60 bytes + 4-byte FCS), with a full
    7-byte preamble and SFD, sent by the lane from the buffer and received
    back into it at address 1024: 8 times what a FIFO holds."""
    b = Bench(dut)
    await b.start()
    frame = ([0xFF] * 6 + [0x02, 0x00, 0x00, 0x00, 0x00, 0x01] + [0x08, 0x06]
             + [(k * 7 + 1) & 0xFF for k in range(46)])
    wire = [0x55] * 7 + [0xD5] + frame
    await b.fbuf_write(0, wire)
    await b.load(compile_text(ETH))
    await b.csr_write(I.CSR_FBUF_RX, I.FBUF_LANE | 1024)
    await b.csr_write(I.CSR_FBUF_TX, I.FBUF_LANE | (len(wire) << I.FBUF_LEN_SHIFT) | 0)
    await b.go()
    await b.wait_evt(timeout=20000)
    assert b.error == 0 and await b.errors() == 0, "FCS check on receive failed"
    n = await b.csr_read(I.CSR_FBUF_RXCNT)
    assert n == len(frame) + 4, f"received {n} bytes, expected {len(frame) + 4}"
    got = await b.fbuf_read(1024, n)
    fcs = zlib.crc32(bytes(frame))
    assert got == frame + list(fcs.to_bytes(4, "little")), "frame or FCS differ"
