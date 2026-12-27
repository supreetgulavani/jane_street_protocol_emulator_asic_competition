"""Serial lane (docs/lane.md): USB-style, Ethernet-style and CAN-style frames.

Each test transmits a frame with the lane and receives it back on the same
wire with the lane's receiver (loopback), and also decodes the transmitted
waveform with an independent decoder written here from the standards, so a
bug that transmit and receive share cannot hide. CRCs are checked against
zlib and against a CRC written here. Lockstep with the reference model is on,
as everywhere.
"""

import random
import zlib

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from bench import Bench
from models.util import lsb_bits
from reflex_c import compile_text


def crc_refl(bits, poly, init, w):
    c, m = init, (1 << w) - 1
    for d in bits:
        c = ((c >> 1) ^ (poly if (c ^ d) & 1 else 0)) & m
    return c


def crc_norm(bits, poly, init, w):
    c, m = init, (1 << w) - 1
    for d in bits:
        c = (((c << 1) & 0xFFFFFFFF) ^ (poly if ((c >> (w - 1)) & 1) ^ d else 0)) & m
    return c


def msb_bits(bs):
    return [(b >> (7 - i)) & 1 for b in bs for i in range(8)]


def to_bytes_lsb(bits):
    return [sum(bits[8 * k + i] << i for i in range(8)) for k in range(len(bits) // 8)]


async def capture(dut, box):
    """Record (uo_out, uio_line) on every rising edge."""
    while True:
        await RisingEdge(dut.clk)
        box.append((int(dut.uo_out.value), int(dut.uio_line.value)))


async def run(dut, src, push):
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src))
    await b.tx_push(*push)
    box = []
    cocotb.start_soon(capture(dut, box))
    await b.go()
    await b.wait_evt(timeout=20000)
    await b.cycles_wait(20)
    return b, box


# --------------------------------------------------------------- USB style
USB = """
clock 60MHz
pin dp = uio[0] idle 0
pin dm = uio[1] idle 1
lane code nrzi rate 1.5MHz stuff ones 6 order lsb tx dm dp rx dp crc 16 poly 0xA001 init 0xFFFF residue 0xB001 reflect invert sync 0x80 skip 2 1 end usb
state IDLE:
  on host_go: lane rx -> GO
state GO:
  on always: lane tx_crc -> RX
state RX:
  on dp low if dm low: lane rx_stop -> CHECK
state CHECK:
  on crc ok: event -> IDLE
  on crc bad: error; event -> IDLE
"""


@cocotb.test()
async def lane_usb_style_frame(dut):
    """NRZI, a stuff bit after six 1s, CRC16 over the data only, SE0 SE0 J at
    the end: a low-speed USB DATA0 packet. The data has a run of 1s, so
    stuffing is exercised."""
    data = [0x01, 0xFF, 0x7E, 0x80]
    b, box = await run(dut, USB, [0x80, 0xC3] + data)
    c = crc_refl(lsb_bits(data), 0xA001, 0xFFFF, 16) ^ 0xFFFF
    want = [0xC3] + data + [c & 0xFF, c >> 8]
    got = await b.rx_drain()
    assert got == want, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in want]}"
    assert b.error == 0 and await b.errors() == 0, "CRC check on receive failed"

    # independent decode of the wire: 40 cycles per bit; J = dm high, dp low.
    # The line idles at J, and the first SYNC bit (a 0) is a K.
    dp = [line & 1 for _, line in box]
    dm = [(line >> 1) & 1 for _, line in box]
    k0 = next(i for i in range(len(dp)) if dp[i] == 1 and dm[i] == 0)   # first K
    bits, prev, i, ones = [], 0, k0 + 20, 0                              # prev = J
    while not (dp[i] == 0 and dm[i] == 0):                               # until SE0
        state = 1 if (dp[i] == 1 and dm[i] == 0) else 0                  # 1 = K
        raw = 1 if state == prev else 0                                  # NRZI
        prev = state
        if ones == 6:
            assert raw == 0, "a stuff bit must be 0"
            ones = 0
        else:
            ones = ones + 1 if raw else 0
            bits.append(raw)
        i += 40
    wire = to_bytes_lsb(bits)
    assert wire == [0x80, 0xC3] + data + [c & 0xFF, c >> 8], \
        f"wire decode {[hex(x) for x in wire]}"
    s_se0 = i - 20                                                       # SE0 slot start
    se0 = sum(1 for j in range(s_se0, s_se0 + 120) if dp[j] == 0 and dm[j] == 0)
    assert se0 == 80, f"SE0 lasted {se0} cycles, expected 2 bits (80)"
    assert dm[s_se0 + 100] == 1 and dp[s_se0 + 100] == 0, "EOP must end in J"


# ---------------------------------------------------------- Ethernet style
ETH = """
clock 60MHz
pin td = uio[2] idle 0
lane code manchester rate 10MHz order lsb tx td rx td crc 32 poly 0xEDB88320 init 0xFFFFFFFF residue 0xDEBB20E3 reflect invert sync 0xD5 skip 4 0 end hold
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
async def lane_ethernet_style_frame(dut):
    """Manchester at 3 cycles per half-bit (10 Mbit/s at 60 MHz), preamble,
    SFD hunt, CRC32 (the Ethernet FCS) appended inverted, line held high
    after the frame, receiver ends on line idle."""
    payload = [0xDE, 0xAD, 0xBE, 0xEF]
    b, box = await run(dut, ETH, [0x55, 0x55, 0x55, 0xD5] + payload)
    fcs = zlib.crc32(bytes(payload))
    want = payload + list(fcs.to_bytes(4, "little"))
    got = await b.rx_drain()
    assert got == want, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in want]}"
    assert b.error == 0 and await b.errors() == 0, "FCS check on receive failed"

    # independent decode: 6 cycles per bit; IEEE 802.3: a bit is the level in
    # its second half, with a transition in the middle. The line idles low,
    # and the first bit (a 1) starts low too, so the first change on the line
    # is the middle of bit 0.
    td = [(line >> 2) & 1 for _, line in box]
    e0 = next(i for i in range(1, len(td)) if td[i] != td[i - 1])
    n_bits = 8 * (4 + len(payload) + 4)
    bits = [td[e0 + 6 * k + 1] for k in range(n_bits)]
    assert all(td[e0 + 6 * k - 2] != td[e0 + 6 * k + 1] for k in range(n_bits)), \
        "every bit must have its mid-bit transition"
    wire = to_bytes_lsb(bits)
    assert wire == [0x55, 0x55, 0x55, 0xD5] + payload + list(fcs.to_bytes(4, "little")), \
        f"wire decode {[hex(x) for x in wire]}"
    end = e0 + 6 * (n_bits - 1) + 3                                    # end of the last bit
    assert all(td[end + j] == 1 for j in range(18)), "line held high after the frame"


# --------------------------------------------------------------- CAN style
CAN = """
clock 60MHz
pin can = uio[3] open-drain idle z
lane code nrz rate 1MHz stuff equal 5 order msb tx can rx can crc 15 poly 0x4599 init 0 residue 0
state IDLE:
  on host_go: lane rx -> GO
state GO:
  on always: lane tx_crc -> RX
state RX:
  on lane done: lane rx_stop -> CHECK
state CHECK:
  on crc ok: event -> IDLE
  on crc bad: error; event -> IDLE
"""


@cocotb.test()
async def lane_can_style_frame(dut):
    """NRZ on an open-drain wire, a complementary stuff bit after five equal
    bits (CAN), CRC15 MSB first. The data has long runs, so stuffing is
    exercised; the line is shared, so this is also wired-AND loopback."""
    data = [0x00, 0x7F, 0xFF, 0x81]
    b, box = await run(dut, CAN, data)
    c = crc_norm(msb_bits(data), 0x4599, 0, 15)
    got = await b.rx_drain()
    assert got[:len(data)] == data, f"lane RX got {[hex(x) for x in got]}"
    assert b.error == 0 and await b.errors() == 0, "CRC15 check on receive failed"

    # independent decode: 60 cycles per bit, sample mid-bit, remove stuff bits
    line = [(ln >> 3) & 1 for _, ln in box]
    s0 = next(i for i in range(len(line)) if line[i] == 0)
    bits, rl, last, i = [], 0, None, s0 + 30          # rl: current run length
    need = 8 * len(data) + 15
    while len(bits) < need:
        v = line[i]
        if rl == 5:
            assert v != last, "stuff bit must be the complement"
            rl, last = 1, v
        else:
            rl = rl + 1 if v == last else 1
            last = v
            bits.append(v)
        i += 60
    assert bits == msb_bits(data) + [(c >> (14 - k)) & 1 for k in range(15)]


# ------------------------------------------------------ biphase mark (BMC)
def bmc_halves(bits, lvl=0):
    """Half-bit levels of BMC from line level lvl: the line changes at every
    bit boundary and, for a 1, at mid-bit; one more change closes the last
    bit."""
    out = []
    for b in bits:
        lvl ^= 1
        out.append(lvl)
        if b:
            lvl ^= 1
        out.append(lvl)
    return out + [lvl ^ 1]


def bmc_decode(line, n_bits, half):
    """Independent decoder: from the first change, a whole bit between
    changes is a 0, two halves a 1. Every gap must be exactly half or whole."""
    e = [i for i in range(1, len(line)) if line[i] != line[i - 1]]
    bits, k = [], 0
    while len(bits) < n_bits:
        gap = e[k + 1] - e[k]
        if gap == 2 * half:
            bits.append(0)
            k += 1
        else:
            assert gap == half and e[k + 2] - e[k + 1] == half, \
                f"BMC gap {gap} at cycle {e[k]}: must be {half} or {2 * half}"
            bits.append(1)
            k += 2
    return bits


BMC = """
clock 60MHz
pin cc = uio[2] idle 0
lane code bmc rate 1MHz order lsb tx cc rx cc crc 32 poly 0xEDB88320 init 0xFFFFFFFF residue 0xDEBB20E3 reflect invert sync 0xD5 skip 3 0 end none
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
async def lane_bmc_frame(dut):
    """Biphase mark at 30 cycles per half-bit (1 Mbit/s), as USB-PD and
    S/PDIF use: preamble, sync hunt, CRC32 appended, no end pattern (the
    lane still sends the change that closes the last bit), receiver ends on
    line idle. Data with runs of 0s and 1s."""
    payload = [0x00, 0xFF, 0xA5, 0x3C]
    head = [0x55, 0x55, 0xD5]
    b, box = await run(dut, BMC, head + payload)
    fcs = zlib.crc32(bytes(payload))
    want = payload + list(fcs.to_bytes(4, "little"))
    got = await b.rx_drain()
    assert got == want, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in want]}"
    assert b.error == 0 and await b.errors() == 0, "CRC check on receive failed"

    cc = [(line >> 2) & 1 for _, line in box]
    n_bits = 8 * (len(head) + len(payload) + 4)
    bits = bmc_decode(cc, n_bits, 30)
    assert to_bytes_lsb(bits) == head + want, f"wire decode {[hex(x) for x in to_bytes_lsb(bits)]}"


BMC_RX = """
clock 60MHz
pin rd = in[0]
lane code bmc rate 1MHz order lsb rx rd sync 0xD5
state IDLE:
  on host_go: lane rx -> RX
state RX:
  on lane error: error -> RX
  on lane end: event -> IDLE
"""


async def drive_halves(b, halves, half, rng):
    for lv in halves:
        b.set_in(0, lv)
        await ClockCycles(b.dut.clk, half + rng.randint(-8, 8))


@cocotb.test()
async def lane_bmc_receive_with_jitter(dut):
    """BMC from outside with every half-bit 22 to 38 cycles (nominal 30):
    the receiver classifies gaps, so it decodes the frame. A second frame
    with one violation (half a 1, then a whole bit) is reported as an
    error, and the receiver finds the phase again at the next whole bit."""
    rng = random.Random(7)
    data = [0x12, 0x00, 0xFF, 0xC9]
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(BMC_RX))
    await b.go()
    await b.cycles_wait(10)
    await drive_halves(b, bmc_halves(lsb_bits([0x55, 0xD5] + data)), 30, rng)
    await b.wait_evt(timeout=2000)
    got = await b.rx_drain()
    assert got == data, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in data]}"
    assert b.error == 0, "a clean jittered frame must not report an error"

    await b.go()
    await b.cycles_wait(10)
    h = bmc_halves(lsb_bits([0x55, 0xD5, 0x00]))[:-1]
    lv = h[-1] ^ 1
    h += [lv, lv ^ 1, lv ^ 1, lv]                # half a 1, a whole bit, a change
    h += bmc_halves([0] * 8 + lsb_bits([0x77]), lv)
    await drive_halves(b, h, 30, rng)
    await b.wait_evt(timeout=2000)
    assert b.error == 1, "a BMC violation must raise lane error"


# ------------------------------------------------ HDLC flags on lane RX
# 'stuff ones 4 flags' at 8 cycles per bit: a flag here is 0, five 1s, 0;
# six 1s are an abort. The rules add a status byte tagged last after each
# frame: 0x00 good CRC, 0x0B bad CRC, 0x0A aborted.
FLAGS4 = """
clock 60MHz
pin rd = in[0]
const OK  = 0x00
const BAD = 0x0B
const AB  = 0x0A
lane code nrz rate 7.5MHz stuff ones 4 flags order lsb rx rd crc 16 poly 0x8408 init 0xFFFF residue 0xF0B8 reflect
state IDLE:
  on host_go: lane rx -> EMPTY
state EMPTY:
  on lane byte: -> FRAME
state FRAME:
  on lane flag: -> CHECK
  on lane error: load AB -> MARK
state CHECK:
  on crc ok: load OK -> MARK
  on crc bad: load BAD -> MARK
state MARK:
  on always: store_rx_last -> EMPTY
"""
FLAG4 = [0, 1, 1, 1, 1, 1, 0]


def x25(data):
    c = crc_refl(lsb_bits(data), 0x8408, 0xFFFF, 16) ^ 0xFFFF
    return list(data) + [c & 0xFF, c >> 8]


def stuff4(bits):
    out, ones = [], 0
    for v in bits:
        out.append(v)
        ones = ones + 1 if v else 0
        if ones == 4:
            out.append(0)
            ones = 0
    return out


async def flags4_run(dut, bits):
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(compile_text(FLAGS4))
    await b.go()
    await b.cycles_wait(10)
    for v in [1] * 4 + bits + [1] * 4:
        b.set_in(0, v)
        await ClockCycles(dut.clk, 8)
    await b.cycles_wait(40)
    out = []
    while True:
        v = await b.csr_read(0x08)                    # RX_FIFO: [9] last, [8] valid
        if not v & 0x100:
            return b, out
        out.append((v & 0xFF) | (0x100 if v & 0x200 else 0))


@cocotb.test()
async def lane_hdlc_flags_shared_flag(dut):
    """Two frames sharing one flag, run-of-1s data that needs stuffing: both
    come out whole, each followed by the good status, and a byte that is
    all flag bits never reaches the FIFO."""
    a, c = x25([0x0F]), x25([0xF7])
    bits = FLAG4 + stuff4(lsb_bits(a)) + FLAG4 + stuff4(lsb_bits(c)) + FLAG4
    b, got = await flags4_run(dut, bits)
    assert got == a + [0x100] + c + [0x100], f"RX FIFO {[hex(x) for x in got]}"
    assert b.error == 0 and await b.errors() == 0


@cocotb.test()
async def lane_hdlc_flags_abort_and_bad_crc(dut):
    """An abort after a byte (six 1s and idle 1s: one error, not one per run
    of ones), then idle flags and a frame with a bad CRC."""
    bad = x25([0x21])
    bad[1] ^= 0x01
    bits = (FLAG4 + stuff4(lsb_bits([0x3C])) + [1] * 6 + [1] * 11
            + FLAG4 * 3 + stuff4(lsb_bits(bad)) + FLAG4)
    b, got = await flags4_run(dut, bits)
    want = [0x3C, 0x10A] + bad + [0x10B]
    assert len(want) <= 8
    assert got == want, f"RX FIFO {[hex(x) for x in got]}, want {[hex(x) for x in want]}"


# ------------------------------------- receive errors and short first byte
# Found unrun by code coverage (docs/verification.md, Code coverage).

MAN_RX = """
clock 60MHz
pin rd = in[0]
lane code manchester rate 10MHz order lsb rx rd sync 0xD5
state IDLE:
  on host_go: lane rx -> RX
state RX:
  on lane end: event -> IDLE
  on lane error: error; event -> IDLE
"""


def man_halves(bits):
    """IEEE 802.3 Manchester: a bit is the level of its second half."""
    return [h for v in bits for h in (1 - v, v)]


async def man_drive(b, halves):
    for lv in halves + [0] * 40:            # then idle low: the receiver ends
        b.set_in(0, lv)
        await ClockCycles(b.dut.clk, 3)     # 3 cycles per half bit: 10 Mbit/s


@cocotb.test()
async def lane_manchester_missing_mid_bit_edge(dut):
    """Manchester receive from outside: a clean frame ends with lane end and
    its bytes; the same frame with one mid-bit edge missing (after a
    boundary edge, a whole bit with no edge) raises lane error."""
    data = [0xFF, 0x3C]
    pre = [0x55, 0x55, 0x55, 0xD5]
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(MAN_RX))
    await b.go()
    await b.cycles_wait(10)
    await man_drive(b, man_halves(lsb_bits(pre + data)))
    await b.wait_evt(timeout=2000)
    assert b.error == 0, "a clean Manchester frame must not report an error"
    got = await b.rx_drain()
    assert got == data, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in data]}"

    await b.clear_flags()
    await b.go()
    await b.cycles_wait(10)
    h = man_halves(lsb_bits(pre + data))
    k = 8 * len(pre) + 3                    # bit 3 of 0xFF: 1 after 1, so its
    h[2 * k + 1] = h[2 * k]                 # start is a boundary edge; drop its mid edge
    await man_drive(b, h)
    await b.wait_evt(timeout=2000)
    assert b.error == 1, "a missing mid-bit edge must raise lane error"


ONES_RX = """
clock 60MHz
pin rd = in[0]
lane code nrz rate 7.5MHz stuff ones 4 order lsb rx rd
state IDLE:
  on host_go: lane rx -> RX
state RX:
  on lane error: lane rx_stop; error; event -> IDLE
"""


@cocotb.test()
async def lane_ones_stuffing_error(dut):
    """'stuff ones 4' without HDLC flags (USB-style): a 0 must follow every
    four 1s. Two correctly stuffed bytes arrive whole; then five 1s in a row
    raise lane error. The receiver keeps going after an error (the idle-high
    line would fill the FIFO with 0xFF), so the program stops it."""
    data = [0x5A, 0xF0]
    b = Bench(dut)
    b.set_in(0, 1)
    await b.start()
    await b.load(compile_text(ONES_RX))
    await b.go()
    await b.cycles_wait(10)
    for v in stuff4(lsb_bits(data)) + [1] * 5 + [1] * 4:
        b.set_in(0, v)
        await ClockCycles(dut.clk, 8)
    await b.wait_evt(timeout=2000)
    assert b.error == 1, "five 1s where a stuff 0 must follow must raise lane error"
    got = await b.rx_drain()
    assert got == data, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in data]}"


FIRST5 = """
clock 60MHz
pin w = uio[2] idle 0
lane code nrz rate 1MHz order lsb tx w rx w first 5
state IDLE:
  on host_go: lane rx -> GO
state GO:
  on always: lane tx -> RX
state RX:
  on lane done: lane rx_stop; event -> IDLE
"""


@cocotb.test()
async def lane_short_first_byte_lsb_first(dut):
    """'first 5' with LSB first: the frame's first byte sends only its low 5
    bits, LSB first, and the receiver gives them back right-aligned; the
    bytes after it are whole. (CAN does the same MSB first.)"""
    data = [0x15, 0x3C, 0xA5]               # 0x15: the first bit sent is a 1,
    b, box = await run(dut, FIRST5, data)    # so the idle-low line has an edge
    got = await b.rx_drain()
    assert got == data, f"lane RX got {[hex(x) for x in got]}, want {[hex(x) for x in data]}"

    # independent decode: 60 cycles per bit, sampled mid-bit
    line = [(ln >> 2) & 1 for _, ln in box]
    s0 = next(i for i in range(len(line)) if line[i] == 1)
    want = lsb_bits([data[0]])[:5] + lsb_bits(data[1:])
    bits = [line[s0 + 30 + 60 * k] for k in range(len(want))]
    assert bits == want, f"wire {bits}, want {want}"
