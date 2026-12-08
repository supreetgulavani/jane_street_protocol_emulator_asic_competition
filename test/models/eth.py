"""An independent 10BASE-T link partner, written from IEEE 802.3: clause 14
(the twisted-pair MAU: Manchester signalling, TP_IDL, link test pulses,
collision presence) and clauses 3 and 4 (the frame, the FCS, CSMA/CD).

  REFLEX's TX pair (td+ = uio[0], td- = uio[1]): + when td+ is high and td-
      low, - the other way, 0 (idle) when both are equal. Manchester: the
      level in the second half of a bit is its value, with a transition at
      every mid-bit; LSB first. A frame: 7 x 0x55, SFD 0xD5, DA to data,
      FCS (CRC-32, least significant byte first). After the last bit,
      TP_IDL: + for at least 250 ns, then idle. A link test pulse: + for
      100 ns, alone.
  The receiver here recovers the bit clock from the mid-bit transitions
      (each one found within a quarter-bit of where it is expected re-times
      the next), so it shares nothing with the lane's edge-spacing decoder.
      Segments shorter than 5 ns are dropped first (the two outputs of a
      gate-level netlist do not switch at the same instant).
  REFLEX's RX input (rd = in[0]): what a comparator on the RX pair gives,
      1 for +, 0 for - or idle. The partner can send with a clock offset
      (ppm) and random edge jitter. As a half-duplex station it stops a
      frame when it hears REFLEX transmitting, and jams 32 bits.
"""

import random
import zlib

from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

TDP, TDN = 0, 1
PREAMBLE = [0x55] * 7 + [0xD5]


def fcs(frame):
    return list(zlib.crc32(bytes(frame)).to_bytes(4, "little"))


def lsb_bits(bs):
    return [(v >> i) & 1 for v in bs for i in range(8)]


def to_bytes(bits):
    return [sum(bits[8 * k + i] << i for i in range(8)) for k in range(len(bits) // 8)]


class Burst:
    """One stretch of non-idle on REFLEX's TX pair."""

    def __init__(self, segs):
        self.segs = segs                     # [(level +1/-1, start ns, length ns)]
        self.t0 = segs[0][1]
        self.t_end = segs[-1][1] + segs[-1][2]
        self.kind, self.bits, self.bytes = None, [], []
        self.width = self.tpidl = None
        self.problems = []
        self.preamble_ok = self.fcs_ok = False
        self.data = []

    def decode(self):
        segs = self.segs
        if len(segs) == 1:
            self.kind, self.width = "nlp", segs[0][2]
            if segs[0][0] != 1:
                self.problems.append("a lone pulse that is not positive")
            return self
        self.kind = "frame"
        edges = [(s[1], s[0]) for s in segs[1:]]         # (time, level after)
        T = 100.0
        mid = edges[0][0]                                # the first transition: mid of bit 0
        i, bits = 0, []
        while True:
            # the edge nearest the expected mid-bit, within a quarter bit
            while i < len(edges) and edges[i][0] < mid - T / 4:
                i += 1
            if i >= len(edges) or edges[i][0] > mid + T / 4:
                break
            t, lvl = edges[i]
            bits.append(1 if lvl > 0 else 0)
            mid = t + T
            i += 1
        self.bits = bits
        last_mid = mid - T
        # every segment inside the data is a half or a whole bit
        for lvl, s, ln in segs[1:-1]:
            if s < last_mid and not (40 <= ln <= 60 or 90 <= ln <= 110):
                self.problems.append(f"segment of {ln:.1f} ns at {s:.0f} ns")
        lvl, s, ln = segs[-1]
        self.tpidl = self.t_end - max(s, last_mid)
        if lvl != 1:
            self.problems.append("the burst does not end positive (no TP_IDL)")
        self.bytes = to_bytes(bits)
        n = len(PREAMBLE)
        self.preamble_ok = (len(bits) % 8 == 0 and self.bytes[:n] == PREAMBLE)
        if self.preamble_ok and len(self.bytes) >= n + 4:
            self.data = self.bytes[n:-4]
            self.fcs_ok = fcs(self.data) == self.bytes[-4:]
        return self


class EthPartner:
    def __init__(self, dut, bench, ppm=0.0, jitter_ns=0.0, seed=1):
        self.dut, self.b = dut, bench
        self.H = 50.0 * (1 + ppm * 1e-6)        # ns per half-bit
        self.jitter = jitter_ns
        self.rng = random.Random(seed)
        self.bursts = []                        # decoded, in order
        self.sending = False
        self.carrier_end = None                 # ns: our last transmission ended
        self.sent = []                          # (start ns, end ns, kind)
        self._segs, self._lvl, self._t = [], 0, None

    # ------------------------------------------------------------ REFLEX's TX
    def now(self):
        return get_sim_time("ns")

    def level(self):
        out, oe = int(self.dut.uio_out.value), int(self.dut.uio_oe.value)
        line = ~(oe & ~out) & 0xFF               # undriven lines are pulled up
        p, n = line >> TDP & 1, line >> TDN & 1
        return 0 if p == n else (1 if p else -1)

    def active(self):
        return self.level() != 0

    async def run(self):
        """Background: time REFLEX's TX pair, cut it into bursts, decode them."""
        self._lvl, self._t = self.level(), self.now()
        while True:
            trig = First(self.dut.uio_out.value_change, self.dut.uio_oe.value_change,
                         Timer(20, unit="ns")) if self._lvl == 0 and self._segs else \
                First(self.dut.uio_out.value_change, self.dut.uio_oe.value_change)
            await trig
            now, lvl = self.now(), self.level()
            if lvl == self._lvl:
                if lvl == 0 and self._segs and now - self._t >= 5:
                    self._close()
                continue
            ln = now - self._t
            if self._lvl != 0:
                if ln < 5 and self._segs:          # a glitch: merge it away
                    pass
                else:
                    self._push(self._lvl, self._t, ln)
            elif self._segs and ln >= 5:
                self._close()
            self._lvl, self._t = lvl, now

    def _push(self, lvl, t, ln):
        if self._segs and self._segs[-1][0] == lvl:
            l0, t0, ln0 = self._segs[-1]
            self._segs[-1] = (l0, t0, t + ln - t0)
        else:
            self._segs.append((lvl, t, ln))

    def _close(self):
        segs, self._segs = self._segs, []
        if segs:
            self.bursts.append(Burst(segs).decode())

    def frames(self):
        return [x for x in self.bursts if x.kind == "frame"]

    def nlps(self):
        return [x for x in self.bursts if x.kind == "nlp"]

    # ----------------------------------------------------------- partner TX
    def _rd(self, v):
        self.b.set_in(0, v)

    async def _wait(self, ns):
        ps = round(ns * 1000)
        if ps > 0:
            await Timer(ps, unit="ps")

    async def send_levels(self, levels, kind="frame", defer_check=None):
        """levels: one 0/1 per half-bit. Drives rd with the offset and jitter."""
        self.sending = True
        t_start = self.now()
        t_ideal, t_now, cur = 0.0, 0.0, 0
        collided = False
        for k, v in enumerate(levels):
            if defer_check and k % 2 == 0 and defer_check(k // 2):
                collided = True
                break
            if v != cur:
                j = self.rng.uniform(-self.jitter, self.jitter) if self.jitter else 0.0
                await self._wait(t_ideal + j - t_now)
                t_now = t_ideal + j
                self._rd(v)
                cur = v
            t_ideal += self.H
        await self._wait(t_ideal - t_now)
        return t_start, collided, cur

    async def _finish(self, cur, tpidl_ns, t_start, kind):
        if not cur:
            self._rd(1)
        await self._wait(tpidl_ns)
        self._rd(0)
        self.sending = False
        self.carrier_end = self.now()
        self.sent.append((t_start, self.carrier_end, kind))

    @staticmethod
    def manchester(bits):
        out = []
        for b in bits:
            out += [1 - b, b]
        return out

    async def send(self, frame, good_fcs=True, preamble=PREAMBLE, tpidl_ns=300,
                   csma=False):
        """One frame (DA to data; the FCS is added here). csma: stop and jam
        32 bits if REFLEX is heard transmitting (half-duplex collision)."""
        f = fcs(frame)
        if not good_fcs:
            f[0] ^= 0x01
        bits = lsb_bits(list(preamble) + list(frame) + f)
        check = (lambda k: self.active()) if csma else None
        t0, collided, cur = await self.send_levels(self.manchester(bits), "frame", check)
        if collided:
            t1, _, cur = await self.send_levels(self.manchester([1, 0] * 16), "jam")
            await self._finish(cur, tpidl_ns, t0, "collided")
            return False
        await self._finish(cur, tpidl_ns, t0, "frame")
        return True

    async def send_carrier(self, ns):
        """Preamble only, for 'ns': carrier with no SFD (a fragment)."""
        n = int(ns / 100)
        t0, _, cur = await self.send_levels(self.manchester([1, 0] * (n // 2)), "carrier")
        await self._finish(cur, 300, t0, "carrier")

    async def nlp(self, width_ns=100):
        t0 = self.now()
        self.sending = True
        self._rd(1)
        await self._wait(width_ns)
        self._rd(0)
        self.sending = False
        self.carrier_end = self.now()
        self.sent.append((t0, self.carrier_end, "nlp"))

    async def nlp_loop(self, period_ns):
        """Link test pulses whenever the partner is not sending."""
        while True:
            await self._wait(period_ns)
            if not self.sending:
                await self.nlp()
