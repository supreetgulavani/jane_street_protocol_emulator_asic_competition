"""programs/eth_10baset.rfx against an independent 10BASE-T link partner
(models/eth.py). The host program here builds and reads frames through the
CSR port only; the rules and the lane do everything on the wire: link test
pulses and link integrity, transmit with the FCS and TP_IDL, receive with
the SFD hunt and the FCS check, deferral to carrier, collisions and jam.
The partner sends with a clock offset and edge jitter. Most tests run the
link timers faster (T_TICK is 10 us instead of 1.07 ms) so that link pulses
interleave with the frames; eth_link_timing_real checks the real values.
Lockstep with the reference model is on."""

import cocotb
from cocotb.triggers import Lock, Timer
from cocotb.utils import get_sim_time

from bench import CLOCK_HZ, Bench, program
from models import eth as E
from reflex_c import isa as I

RXB = 0x200
LNK = 0x1FF
UP, DOWN, FRAME, TXDONE, COL = 0xFF, 0x00, 0x01, 0x02, 0x03
TICK_US = 10                                   # the tests' T_TICK


def now_ns():
    return get_sim_time("ns")


def frame(n, seed=0, dst=None):
    """An Ethernet frame without its FCS: DA, SA, EtherType, n - 14 data bytes."""
    dst = dst or [0xFF] * 6
    src = [0x02, 0x00, 0x00, 0x52, 0x46, 0x58]
    return dst + src + [0x88, 0xB5] + [(seed * 7 + 3 * k) & 0xFF for k in range(n - 14)]


class Host:
    """The host program: waits for EVT, takes the reports from the RX FIFO,
    reads each received frame from RXB and releases it with CTRL.go. One
    port: every access holds the lock (a test's own reads go through read)."""

    def __init__(self, b):
        self.b = b
        self.lock = Lock()
        self.t_run = None                      # ns: the program started
        self.reports, self.rx, self.crash = [], [], None
        self.read_all = 200                    # longer frames: only head and tail are read

    async def init(self):
        await self.b.fbuf_write(0, E.PREAMBLE)

    async def stage(self, f):
        async with self.lock:
            await self.b.fbuf_write(len(E.PREAMBLE), f)
            await self.b.csr_write(I.CSR_FBUF_TX, (1 << 31) | ((len(E.PREAMBLE) + len(f)) << 11))

    async def request(self):
        async with self.lock:
            await self.b.tx_push(0x00)

    async def read(self, addr, n):
        async with self.lock:
            return await self.b.fbuf_read(addr, n)

    async def errors(self):
        async with self.lock:
            return await self.b.errors()

    async def send(self, f):
        await self.stage(f)
        await self.request()

    async def run(self):
        try:
            b = self.b
            while True:
                while not b.evt:
                    await Timer(1, unit="us")
                await self.lock.acquire()
                await b.clear_flags()
                for r in await b.rx_drain():
                    t = now_ns()
                    if r == FRAME:
                        n = (await b.csr_read(I.CSR_FBUF_RXCNT)) & 0xFFF
                        if n <= self.read_all:
                            data = await b.fbuf_read(RXB, n)
                        else:
                            data = (await b.fbuf_read(RXB, 16)) + [None] * (n - 24) + \
                                   (await b.fbuf_read(RXB + n - 8, 8))
                        self.rx.append(data)
                        await b.go()                   # RXB back to the rules
                    self.reports.append((t, r))        # (a frame's once it is read and released)
                self.lock.release()
        except BaseException as e:                     # noqa: BLE001 (reported by check)
            self.crash = e
            raise

    def codes(self, *only):
        return [r for _, r in self.reports if not only or r in only]

    async def wait_report(self, code, n=1, us=3000):
        for _ in range(us):
            if self.codes(code).count(code) >= n:
                return
            assert self.crash is None, self.crash
            await Timer(1, unit="us")
        raise AssertionError(f"no report {code:#04x} (x{n}) in {us} us; got {self.codes()}")


async def setup(dut, tick=f"{TICK_US}us", ppm=0.0, jitter=0.0, nlp_us=None):
    b = Bench(dut)
    await b.start()
    img = program("eth_10baset.rfx", consts={"T_TICK": tick} if tick else None)
    await b.load(img, run=False)
    host = Host(b)
    await host.init()
    await b.run()
    host.t_run = now_ns()
    p = E.EthPartner(dut, b, ppm=ppm, jitter_ns=jitter)
    cocotb.start_soon(p.run())
    cocotb.start_soon(host.run())
    if nlp_us:
        cocotb.start_soon(p.nlp_loop(nlp_us * 1000))
    return b, host, p


async def check(b, host, p):
    assert host.crash is None, f"host program crashed: {host.crash!r}"
    for x in p.bursts:
        if x.kind == "nlp":
            assert 95 <= x.width <= 120 and not x.problems, \
                f"link pulse at {x.t0:.0f} ns: {x.width:.1f} ns {x.problems}"
    err = await host.errors()
    assert b.error == 0 and err == 0, f"ERROR set: {err:#x}"


def same(got, want):
    """A frame the host read (None: a byte it skipped) against the one sent."""
    return len(got) == len(want) and all(g is None or g == w for g, w in zip(got, want))


def check_frame(x, want):
    assert x.preamble_ok, f"preamble/SFD {x.bytes[:8]}"
    assert x.data == want, f"frame data differs ({len(x.data)} bytes, want {len(want)})"
    assert x.fcs_ok, "FCS"
    assert not x.problems, x.problems
    assert 250 <= x.tpidl <= 450, f"TP_IDL {x.tpidl:.0f} ns"


# --------------------------------------------------------------------- link
@cocotb.test()
async def eth_link_pulses_and_integrity(dut):
    """Our link pulses: positive, about 100 ns, every 15 ticks. The partner's
    pulses bring the link up (report 0xFF); when they stop, the link goes
    down (0x00) after eight of ours, and comes back with the next pulse."""
    b, host, p = await setup(dut)
    await Timer(1200, unit="us")
    nl = p.nlps()
    assert len(nl) >= 6 and not p.frames(), f"{len(nl)} link pulses, {len(p.frames())} frames"
    gaps = [(y.t0 - x.t0) / 1000 for x, y in zip(nl, nl[1:])]
    assert all(15 * TICK_US <= g <= 15 * TICK_US + 1 for g in gaps), f"pulse spacing {gaps} us"
    assert host.codes() == [], f"reports before the partner spoke: {host.codes()}"

    loop = cocotb.start_soon(p.nlp_loop(130_000))     # the partner: every 130 us
    await host.wait_report(UP)
    await Timer(1500, unit="us")
    assert host.codes() == [UP], host.codes()          # refreshed, stays up
    loop.cancel()
    t_last = p.sent[-1][1]
    await host.wait_report(DOWN, us=3000)
    t_down = [t for t, r in host.reports if r == DOWN][0]
    lost = (t_down - t_last) / 1000
    per = 15 * TICK_US
    assert 7 * per <= lost <= 8 * per + 10, f"link down {lost:.0f} us after the last pulse"
    await p.nlp()
    await host.wait_report(UP, n=2)
    assert host.codes() == [UP, DOWN, UP], host.codes()
    await check(b, host, p)
    dut._log.info(f"link pulse width {min(x.width for x in nl):.1f}-{max(x.width for x in nl):.1f} ns, "
                  f"spacing {min(gaps):.1f}-{max(gaps):.1f} us at T_TICK {TICK_US} us; "
                  f"link down {lost:.0f} us after the last partner pulse")


@cocotb.test()
async def eth_link_timing_real(dut):
    """The real link timers, from the program as written: a pulse every
    16 ms (8 to 24 ms), link loss 112 to 128 ms (50 to 150 ms); and the
    first real pulse on the wire after 8 ticks."""
    img = program("eth_10baset.rfx")
    c = dict(zip(img.const_names, img.consts))
    tick_ms = c["T_TICK"] / (CLOCK_HZ / 1e3)
    period = tick_ms * c["N_TICK"]
    assert 15.9 <= period <= 16.1, f"link pulse period {period} ms"
    assert 50 <= 7 * period and 8 * period + tick_ms <= 150, "link loss outside 50..150 ms"
    b, host, p = await setup(dut, tick=None)
    await Timer(int(8 * tick_ms * 1000) + 300, unit="us")
    nl = p.nlps()
    assert len(nl) == 1, f"{len(nl)} pulses"
    t1 = (nl[0].t0 - host.t_run) / 1e6
    assert abs(t1 - 8 * tick_ms) < 0.05, f"first pulse {t1} ms after the start"
    await check(b, host, p)


# ----------------------------------------------------------------- transmit
@cocotb.test()
async def eth_transmit_frames(dut):
    """Frames from the buffer: preamble, SFD, data, FCS, TP_IDL; report 0x02
    each. Link pulses go on between them."""
    b, host, p = await setup(dut, nlp_us=170)
    sizes = [60, 61, 100, 64]
    for k, n in enumerate(sizes):
        await host.send(frame(n, k))
        await host.wait_report(TXDONE, n=k + 1)
    await Timer(400, unit="us")
    fr = p.frames()
    assert len(fr) == len(sizes), f"{len(fr)} frames on the wire"
    for k, (x, n) in enumerate(zip(fr, sizes)):
        check_frame(x, frame(n, k))
    assert len(p.nlps()) >= 3
    await check(b, host, p)
    dut._log.info("TP_IDL " + ", ".join(f"{x.tpidl:.0f}" for x in fr) + " ns")


# ------------------------------------------------------------------ receive
@cocotb.test()
async def eth_receive_frames(dut):
    """Frames from a partner +-100 ppm off, with 5 ns of edge jitter: each
    good one is reported and read from RXB (FCS included). A bad FCS is
    dropped silently; so is a frame that comes while the host still holds
    RXB; a short preamble is fine."""
    b, host, p = await setup(dut, ppm=100, jitter=5, nlp_us=170)
    await host.wait_report(UP)
    f1, f2 = frame(60, 1), frame(300, 2)
    await p.send(f1)
    await host.wait_report(FRAME, 1)
    p.H = 50.0 * (1 - 100e-6)
    await p.send(f2)
    await host.wait_report(FRAME, 2)
    await p.send(frame(80, 3), good_fcs=False)          # dropped
    await Timer(20, unit="us")
    await p.send(frame(70, 4), preamble=[0x55] * 3 + [0xD5])
    await host.wait_report(FRAME, 3)
    # back to back at the minimum gap: the second comes while RXB is held
    f5, f6 = frame(60, 5), frame(60, 6)
    await p.send(f5)
    await Timer(9600, unit="ns")
    await p.send(f6)
    await host.wait_report(FRAME, 4)
    await Timer(600, unit="us")
    f7 = frame(90, 7)
    await p.send(f7)
    await host.wait_report(FRAME, 5)
    want = [f1, f2, frame(70, 4), f5, f7]
    assert len(host.rx) == len(want), f"{len(host.rx)} frames received"
    for got, f in zip(host.rx, want):
        assert same(got, f + E.fcs(f)), f"received {len(got)} bytes, want {len(f) + 4}"
    assert host.codes(FRAME).count(FRAME) == 5 and UP in host.codes()
    await check(b, host, p)


@cocotb.test()
async def eth_receive_long_frames(dut):
    """A 1518-byte frame (the largest) is received whole; a 1600-byte one is
    cut off and dropped, and nothing outside RXB is written."""
    b, host, p = await setup(dut, jitter=3, nlp_us=170)
    await host.wait_report(UP)
    big = frame(1514, 9)
    await p.send(big)
    await host.wait_report(FRAME, 1)
    got = host.rx[0]
    want = big + E.fcs(big)
    assert same(got, want), f"received {len(got)} bytes"
    await p.send(frame(1596, 10))
    await Timer(30, unit="us")
    await p.send(frame(64, 11))
    await host.wait_report(FRAME, 2)
    assert host.codes(FRAME).count(FRAME) == 2
    assert host.rx[1] == frame(64, 11) + E.fcs(frame(64, 11))
    assert await host.read(0, 8) == E.PREAMBLE, "the TX area was overwritten"
    assert await host.read(LNK, 1) == [0xFF], "LNK was overwritten"
    await check(b, host, p)


# ------------------------------------------------------- deferral, collision
@cocotb.test()
async def eth_defer_and_collision(dut):
    """A request during carrier waits for the interframe gap after it. A
    partner that starts while REFLEX sends: REFLEX stops, jams 32 bits and
    reports 0x03; the retry goes through. A lone link pulse from the partner
    during a frame is not a collision."""
    b, host, p = await setup(dut)
    # deferral: carrier with no SFD for 40 us; the request comes during it
    f = frame(60, 20)
    await host.stage(f)
    carrier = cocotb.start_soon(p.send_carrier(40_000))
    await Timer(5, unit="us")
    await host.request()
    await carrier
    await host.wait_report(TXDONE, 1)
    x = p.frames()[-1]
    check_frame(x, f)
    gap = x.t0 - p.carrier_end
    assert 9600 <= gap <= 10_000, f"sent {gap:.0f} ns after carrier"

    # collision: the partner starts 3 us into our frame
    f = frame(120, 21)
    await host.send(f)
    while not p.active():
        await Timer(100, unit="ns")
    t_ours = now_ns()
    await Timer(3, unit="us")
    t_part = now_ns()
    await p.send(frame(60, 22), csma=True)
    await host.wait_report(COL, 1)
    await Timer(5, unit="us")
    cut, jam = p.bursts[-2], p.bursts[-1]
    assert abs(cut.t0 - t_ours) < 200 and not cut.fcs_ok, "the cut frame"
    stop = cut.t_end - (t_part + 50)                     # from the partner's first edge
    assert stop <= 900, f"stopped {stop:.0f} ns after the partner started"
    assert jam.bytes == [0x55] * 4 and len(jam.bits) == 32 and 250 <= jam.tpidl <= 450, \
        f"jam {jam.bits}"
    await Timer(50, unit="us")                           # the host's backoff
    await host.send(f)
    await host.wait_report(TXDONE, 2)
    check_frame(p.frames()[-1], f)

    # a link pulse from the partner during our frame: no collision
    f = frame(100, 23)
    await host.send(f)
    while not p.active():
        await Timer(100, unit="ns")
    await Timer(4, unit="us")
    await p.nlp()
    await host.wait_report(TXDONE, 3)
    await Timer(5, unit="us")
    check_frame(p.frames()[-1], f)
    assert host.codes(COL).count(COL) == 1
    await check(b, host, p)
    dut._log.info(f"deferred {gap:.0f} ns after carrier; collision: stopped {stop:.0f} ns "
                  f"after the partner's first edge, jam {len(jam.bits)} bits")
