"""Frame buffer (src/reflex_frame.sv): 2 KB beside the serial lane.

Host access with wrap-around, the rule operations (ptr, load_mem,
store_mem), and a full-size Ethernet-style frame sent from the buffer and
received back into it, longer than either FIFO. Lockstep with the reference
model is on.
"""

import zlib

import cocotb
from cocotb.triggers import RisingEdge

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


SLOTS = """
clock 60MHz
pin td = uio[2] idle 0
lane code manchester rate 10MHz order lsb tx td rx td crc 32 poly 0xEDB88320 init 0xFFFFFFFF residue 0xDEBB20E3 reflect invert sync 0xD5 skip 3 0 end hold
match 0xC3
const PKT = slot 0x100 len 6
const ACK = slot 0x700 len 4
const NAK = slot 0x710 len 4
const RXS = slot 0x400
const R2  = slot 0x500
state IDLE:
  on host_go: lane rx into RXS -> GO
state GO:
  on always: lane tx_crc from PKT -> RX
state RX:
  on lane end: ptr = RXS -> PID
state PID:
  on always: load_mem -> ARM
state ARM:
  on always: lane rx into R2 -> CHK
state CHK:
  on always if match: lane tx from ACK -> DONE
  on always: lane tx from NAK -> DONE
state DONE:
  on lane end: event -> IDLE
"""


@cocotb.test()
async def fbuf_rule_chosen_slots(dut):
    """Rules pick the frame-buffer slot for each packet, with no host in the
    loop: a packet is sent from one slot and received into another; its first
    byte (the PID) is read back with load_mem, and the answer comes from the
    ACK slot or the NAK slot depending on it. The host only stages the slots;
    FBUF_TX / FBUF_RX are never written. This is what a USB device needs to
    answer inside the bus turnaround time."""
    b = Bench(dut)
    await b.start()
    pre = [0x55, 0x55, 0xD5]
    await b.fbuf_write(0x700, pre + [0xD2])          # ACK
    await b.fbuf_write(0x710, pre + [0x5A])          # NAK
    await b.load(compile_text(SLOTS))
    for pid, answer in ((0xC3, 0xD2), (0x4B, 0x5A)):
        await b.fbuf_write(0x100, pre + [pid, 0x11, 0x22])
        await b.clear_flags()
        await b.go()
        await b.wait_evt(timeout=20000)
        assert b.error == 0 and await b.errors() == 0
        got = await b.fbuf_read(0x400, 7)
        fcs = zlib.crc32(bytes([pid, 0x11, 0x22]))
        assert got == [pid, 0x11, 0x22] + list(fcs.to_bytes(4, "little")), \
            f"packet received into the RX slot: {got}"
        assert await b.csr_read(I.CSR_FBUF_RXCNT) == 1, "the answer is one byte after the SFD"
        assert await b.fbuf_read(0x500, 1) == [answer], f"PID {pid:#04x}: wrong answer slot"
    assert await b.csr_read(I.CSR_FBUF_TX) == 0 and await b.csr_read(I.CSR_FBUF_RX) == 0


STALE = """
clock 60MHz
pin td = uio[2] idle 0
lane code nrz rate 1MHz order lsb tx td
const PKT = slot 0x100 len 3
state START:
  on always: cnt = 1 -> S
state S:
  on host_go: lane tx from PKT; cnt--
  on cnt==0: lane tx -> W
state W:
  on lane done: event -> START
"""


@cocotb.test()
async def fbuf_fifo_tx_cancels_waiting_slot_start(dut):
    """A slot TX waits for its first byte before the lane starts. If a newer
    plain 'lane tx' comes first (a rule that stays in its state fires again 2
    cycles later), the newer one wins: one FIFO byte goes out, and the slot's
    3 bytes do not follow it. Found by the frame buffer proof
    (formal/reflex_frame.sby, mutant F6); before the fix the waiting start
    restarted the lane with the slot frame."""
    b = Bench(dut)
    await b.start()
    await b.fbuf_write(0x100, [0x11, 0x22, 0x33])
    await b.load(compile_text(STALE))
    await b.tx_push(0xA5)                     # the byte the plain 'lane tx' sends
    b.record_fired = True
    await b.go()
    t0 = b.cycles
    try:
        await b.wait_evt(timeout=5000)
    except AssertionError:
        raise AssertionError(f"no EVT; rules fired (cycle, state, rule): {b.fired[:12]}")
    took = b.cycles - t0
    fired = [(c, r) for c, s, r in b.fired]
    assert len(fired) >= 2 and fired[0][1] == 0 and fired[1][1] == 1, fired
    assert fired[1][0] - fired[0][0] == 2, f"the two lane ops must be 2 cycles apart: {fired}"
    # one byte at 1 Mbit/s is 480 cycles; the slot's 3 bytes would add 1440
    assert 480 <= took < 900, f"lane done after {took} cycles: the slot frame was sent too"
    assert b.error == 0 and await b.errors() == 0


AFTER = """
clock 60MHz
pin td = uio[2] idle 0
lane code nrz rate 1MHz order lsb tx td
const PKT = slot 0x100 len 3
state S:
  on host_go: lane tx from PKT -> W1
state W1:
  on lane done: event -> F
state F:
  on host_go: lane tx -> W2
state W2:
  on lane done: event -> S
"""


@cocotb.test()
async def fbuf_fifo_tx_after_slot_tx(dut):
    """A plain 'lane tx' from the TX FIFO after a frame sent from a slot: the
    lane must take its first byte from the FIFO, not from the buffer the
    slot frame used (the slot choice is cleared by the same rule)."""
    b = Bench(dut)
    await b.start()
    await b.fbuf_write(0x100, [0x11, 0x22, 0x33])
    await b.load(compile_text(AFTER))
    await b.clear_flags()
    await b.go()
    await b.wait_evt(timeout=5000)                    # 3 slot bytes sent
    await b.tx_push(0xA5)
    await b.clear_flags()
    await b.go()
    await b.wait_evt(timeout=5000)                    # 1 FIFO byte sent
    assert b.error == 0 and await b.errors() == 0


BUSY = """
clock 60MHz
pin td = uio[2] idle 0
const T_DRAIN = 1us
lane code nrz rate 20MHz order lsb tx td rx td sync 0xD5
state IDLE:
  on host_go: lane rx -> GO
state GO:
  on always: lane tx -> TX
state TX:
  on lane done: timer A = T_DRAIN -> STOP
state STOP:
  on timer A: lane rx_stop; event -> IDLE
"""


@cocotb.test()
async def fbuf_host_access_during_lane_traffic(dut):
    """The host reads and writes the buffer while the lane sends an 800-byte
    frame from it and receives it back into it, at 3 cycles a bit, the
    fastest NRZ receive: a byte each way every 24 cycles. The host makes 24
    writes and 24 reads, each started at a different one of the 24 phases
    of the lane's byte cycle, so host requests meet lane reads and lane
    writes in the same cycle. Every byte must still be right: the frame
    received, the bytes the host read, the bytes it wrote."""
    b = Bench(dut)
    await b.start()
    payload = [(k * 29 + 7) & 0xFF for k in range(800)]
    wire = [0x55, 0x55, 0xD5] + payload
    TX, RX, HOST = 0, 1024, 1900                    # host area: 1900..2047
    host = [(k * 13 + 101) & 0xFF for k in range(2048 - HOST)]
    await b.fbuf_write(TX, wire)
    await b.fbuf_write(HOST, host)
    await b.load(compile_text(BUSY))
    await b.csr_write(I.CSR_FBUF_RX, I.FBUF_LANE | RX)
    await b.csr_write(I.CSR_FBUF_TX, I.FBUF_LANE | (len(wire) << I.FBUF_LEN_SHIFT) | TX)
    await b.csr_write(I.CSR_FBUF_ADDR, HOST)

    pairs = {}                                      # (port, port) -> cycles
    names = ["rule", "rx write", "tx read", "host write", "host read"]

    async def watch():
        while True:
            await RisingEdge(dut.clk)
            req = b.model.frame.req
            on = [names[i] for i in range(5) if req[i]]
            for i in range(len(on)):
                for j in range(i + 1, len(on)):
                    pairs[(on[i], on[j])] = pairs.get((on[i], on[j]), 0) + 1
    w = cocotb.start_soon(watch())

    await b.go()
    c0, ptr = b.cycles, HOST
    for phase in range(24):
        for write in (True, False):
            await b.cycles_wait((phase - (b.cycles - c0)) % 24 or 24)
            if write:
                v = (phase * 71 + 3) & 0xFF
                await b.csr_write(I.CSR_FBUF_DATA, v)
                host[ptr - HOST] = v
            else:
                v = (await b.csr_read(I.CSR_FBUF_DATA)) & 0xFF
                assert v == host[ptr - HOST], f"host read {ptr}: {v:#04x}, want {host[ptr - HOST]:#04x}"
            ptr += 1
    assert not b.evt, "the frame ended before the host was done"
    await b.wait_evt(timeout=40000)
    w.cancel()
    assert b.error == 0 and await b.errors() == 0
    n = await b.csr_read(I.CSR_FBUF_RXCNT)
    assert n >= len(payload), f"received {n} bytes, sent {len(payload)}"
    assert await b.fbuf_read(RX, len(payload)) == payload, "the frame came back wrong"
    assert await b.fbuf_read(HOST, len(host)) == host, "a host write was lost"
    for p in (("rx write", "host write"), ("rx write", "host read"),
              ("tx read", "host write"), ("tx read", "host read")):
        assert pairs.get(p, 0) > 0, f"{p[0]} and {p[1]} never met: {pairs}"
    dut._log.info(f"requests in the same cycle: {pairs}")
