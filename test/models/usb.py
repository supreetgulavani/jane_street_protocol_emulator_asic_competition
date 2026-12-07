"""An independent USB low-speed host (1.5 Mbit/s), written from the USB 2.0
specification: chapter 7 (signalling) and chapter 8 (packets, transactions),
and chapter 9 for the control requests the tests send.

  line: J = D- high, D+ low (low speed: the device's 1.5 kohm pull-up is on
      D-); K = D+ high, D- low; SE0 = both low. Idle is J. D+ has the host's
      15 kohm pull-down: on the bench's wired-AND lines (pull-ups) the model
      holds D+ low whenever neither it nor REFLEX drives it.
  bits: NRZI (a 0 changes the state, a 1 keeps it), a 0 stuffed after six
      1s, LSB first. A packet: SYNC 0x80, PID (low nibble, then its
      complement), the fields, the CRC; then EOP: SE0 for 2 bits, J for 1.
  CRC5 (tokens): x^5 + x^2 + 1, register preset to ones, over ADDR and ENDP,
      complemented, sent MSB first. CRC16 (data): x^16 + x^15 + x^2 + 1, the
      same way over the data bytes. Both written here in the spec's
      shift-register form (the lane uses the reflected form).
  timing: between packets at least 2 bit times; the device answers within
      7.5 bit times (measured at the host from the end of its EOP to the
      device's first K); the host gives up after 18 bit times. Keep-alive:
      an EOP at the start of every 1 ms frame with no other traffic. Reset:
      SE0 for at least 10 ms (shortened in the tests; the device must see it
      after 2.5 us).

The receiver decodes by edge spacing: it times each line state and divides
by the bit time, so it shares nothing with the lane's mid-bit sampler.
"""

from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

DP, DM = 0, 1
J, K, SE0, SE1 = "J", "K", "SE0", "SE1"

OUT, IN, SETUP = 0xE1, 0x69, 0x2D
DATA0, DATA1 = 0xC3, 0x4B
ACK, NAK, STALL = 0xD2, 0x5A, 0x1E


def crc5(bits):
    r = 0x1F
    for b in bits:
        fb = ((r >> 4) & 1) ^ b
        r = (r << 1) & 0x1F
        if fb:
            r ^= 0x05
    return r ^ 0x1F


def crc16(bits):
    r = 0xFFFF
    for b in bits:
        fb = ((r >> 15) & 1) ^ b
        r = (r << 1) & 0xFFFF
        if fb:
            r ^= 0x8005
    return r ^ 0xFFFF


def lsb_bits(bs):
    return [(v >> i) & 1 for v in bs for i in range(8)]


def token(pid, addr, ep):
    f = [(addr >> i) & 1 for i in range(7)] + [(ep >> i) & 1 for i in range(4)]
    c = crc5(f)
    f += [(c >> (4 - i)) & 1 for i in range(5)]            # MSB first
    return [pid] + [sum(f[8 * k + i] << i for i in range(8)) for k in range(2)]


def data_packet(pid, data):
    c = crc16(lsb_bits(data))
    cb = [(c >> (15 - i)) & 1 for i in range(16)]           # MSB first
    return [pid] + list(data) + [sum(cb[8 * k + i] << i for i in range(8)) for k in range(2)]


def crc16_ok(pkt):
    """pkt: PID, data, 2 CRC bytes."""
    return len(pkt) >= 3 and data_packet(pkt[0], pkt[1:-2]) == list(pkt)


class Timeout(Exception):
    pass


class UsbHost:
    def __init__(self, dut, pull, gap_bits=4):
        self.dut, self.pull = dut, pull
        self.T = 1e9 / 1.5e6                    # ns per bit
        self.gap_bits = gap_bits                # host's gap before each packet it sends
        self.driving = False
        self.frame_t = 0.0
        self.turnaround = []                    # bit times, device answers
        self.eop_ns = []                        # device's EOP SE0 widths
        self.errors = []
        self.log = []                           # (kind, detail)
        self.nak = 0

    # ---------------------------------------------------------------- line
    def now(self):
        return get_sim_time("ns")

    def state(self):
        v = int(self.dut.uio_line.value)
        dp, dm = v >> DP & 1, v >> DM & 1
        return {(0, 1): J, (1, 0): K, (0, 0): SE0, (1, 1): SE1}[(dp, dm)]

    def _drive(self, s):
        self.pull(DP, s in (J, SE0))
        self.pull(DM, s in (K, SE0))

    def _release(self):
        self.driving = False
        self._follow()

    def _follow(self):
        """D+'s pull-down: low unless REFLEX drives D+."""
        if not self.driving:
            self.pull(DM, False)
            self.pull(DP, not (int(self.dut.uio_oe.value) >> DP & 1))

    async def run(self):
        """Background: keeps D+'s pull-down in step with REFLEX's driver."""
        self._follow()
        while True:
            await self.dut.uio_oe.value_change
            self._follow()

    async def _wait_bits(self, n):
        await Timer(round(n * self.T * 1000), unit="ps")

    # ------------------------------------------------------------ packets
    async def send(self, pkt):
        """Send one packet (PID first; SYNC added here) after the host's gap."""
        await self._wait_bits(self.gap_bits)
        bits, ones, raw = lsb_bits([0x80] + list(pkt)), 0, []
        for b in bits:
            raw.append(b)
            ones = ones + 1 if b else 0
            if ones == 6:
                raw.append(0)
                ones = 0
        self.driving = True
        s = J
        for b in raw:
            if b == 0:
                s = K if s == J else J
            self._drive(s)
            await self._wait_bits(1)
        self._drive(SE0)
        await self._wait_bits(2)
        self._drive(J)
        self.eop_end = self.now()               # turnaround counts from SE0 -> J
        await self._wait_bits(1)
        self._release()
        self.log.append(("tx", [hex(v) for v in pkt]))

    async def recv(self, limit_bits=18):
        """Receive the device's packet. Returns its bytes (PID first) or
        raises Timeout if no K comes within limit_bits after our EOP."""
        t0 = self.eop_end
        while self.state() != K:
            left = t0 + limit_bits * self.T - self.now()
            if left < 1:
                raise Timeout()
            await First(self.dut.uio_line.value_change, Timer(int(left) + 1, unit="ns"))
        sop = self.now()
        self.turnaround.append((sop - t0) / self.T)
        trans = [(sop, K)]                       # (time, state) at every change
        while True:
            await First(self.dut.uio_line.value_change, Timer(round(20 * self.T), unit="ns"))
            s, t = self.state(), self.now()
            if s != trans[-1][1]:
                trans.append((t, s))
                if s == J and trans[-2][1] == SE0 and t - trans[-2][0] > self.T / 4:
                    break
            elif t - trans[-1][0] >= 19 * self.T:
                self.errors.append("device packet without EOP")
                raise Timeout()
        segs = []                                # (state, ns), glitches merged away
        for (ta, sa), (tb, _) in zip(trans, trans[1:]):
            d = tb - ta
            if d < self.T / 4 and segs:
                segs[-1] = (segs[-1][0], segs[-1][1] + d)
            elif segs and segs[-1][0] == sa:
                segs[-1] = (sa, segs[-1][1] + d)
            else:
                segs.append((sa, d))
        self.eop_end = self.now()
        *body, (last, w) = segs
        if last != SE0:
            self.errors.append(f"packet ends in {last}, not SE0")
        self.eop_ns.append(w)
        prev, raw = J, []
        for s, d in body:
            n = round(d / self.T)
            if s not in (J, K) or n < 1:
                self.errors.append(f"bad line state {s} for {d:.0f} ns")
                return []
            raw += [0] + [1] * (n - 1) if s != prev else [1] * n
            prev = s
        bits, ones = [], 0
        for b in raw:
            if ones == 6:
                if b != 0:
                    self.errors.append("bit stuffing error")
                ones = 0
                continue
            bits.append(b)
            ones = ones + 1 if b else 0
        if len(bits) % 8 or bits[:8] != lsb_bits([0x80]):
            self.errors.append(f"bad SYNC or length: {len(bits)} bits")
            return []
        pkt = [sum(bits[8 * k + i] << i for i in range(8)) for k in range(1, len(bits) // 8)]
        if pkt and (pkt[0] & 0xF) != (~pkt[0] >> 4) & 0xF:
            self.errors.append(f"PID check failed: {pkt[0]:#04x}")
        self.log.append(("rx", [hex(v) for v in pkt]))
        return pkt

    # --------------------------------------------------------- bus states
    async def reset(self, us=50):
        self.driving = True
        self._drive(SE0)
        await Timer(us, unit="us")
        self._drive(J)
        await self._wait_bits(1)
        self._release()
        await Timer(20, unit="us")
        self.frame_t = self.now()

    async def keep_alive(self):
        """The EOP that marks a 1 ms frame start on a low-speed port."""
        self.driving = True
        self._drive(SE0)
        await self._wait_bits(2)
        self._drive(J)
        self.eop_end = self.now()
        await self._wait_bits(1)
        self._release()

    async def frame_tick(self):
        if self.now() - self.frame_t >= 1e6:
            self.frame_t = self.now()
            await self._wait_bits(self.gap_bits)
            await self.keep_alive()

    # ------------------------------------------------------- transactions
    async def setup(self, addr, req):
        for _ in range(3):
            await self.frame_tick()
            await self.send(token(SETUP, addr, 0))
            await self.send(data_packet(DATA0, req))
            try:
                r = await self.recv()
            except Timeout:
                continue
            if r == [ACK]:
                return
            self.errors.append(f"SETUP answered {r}")
        raise AssertionError("SETUP not acknowledged")

    async def in_(self, addr, ep, toggle, tries=2000):
        """IN until data (NAKs retried). Returns (pid, data)."""
        for _ in range(tries):
            await self.frame_tick()
            await self.send(token(IN, addr, ep))
            try:
                r = await self.recv()
            except Timeout:
                continue
            if r == [NAK]:
                self.nak += 1
                await self._wait_bits(20)
                continue
            if r and r[0] in (DATA0, DATA1):
                if not crc16_ok(r):
                    self.errors.append(f"data CRC16 bad: {r}")
                    continue                     # no handshake: device resends
                await self.send([ACK])
                if r[0] != toggle:               # a resend after a lost ACK: drop it
                    self.log.append(("dup", hex(r[0])))
                    continue
                return r[0], r[1:-2]
            self.errors.append(f"IN answered {r}")
        raise AssertionError(f"IN ep{ep}: no data after {tries} tries")

    async def out(self, addr, ep, pid, data, tries=2000):
        for _ in range(tries):
            await self.frame_tick()
            await self.send(token(OUT, addr, ep))
            await self.send(data_packet(pid, data))
            try:
                r = await self.recv()
            except Timeout:
                continue
            if r == [ACK]:
                return
            if r == [NAK]:
                self.nak += 1
                await self._wait_bits(20)
                continue
            self.errors.append(f"OUT answered {r}")
        raise AssertionError("OUT not acknowledged")

    async def control_in(self, addr, req, mps=8):
        """SETUP, IN data stage (DATA1, DATA0, ...) until wLength or a short
        packet, then the OUT status stage (zero-length DATA1)."""
        await self.setup(addr, req)
        want, got, tog = req[6] | req[7] << 8, [], DATA1
        while len(got) < want:
            _, d = await self.in_(addr, 0, tog)
            got += d
            tog = DATA0 if tog == DATA1 else DATA1
            if len(d) < mps:
                break
        await self.out(addr, 0, DATA1, [])
        return got

    async def control_out(self, addr, req, data=()):
        """SETUP, an OUT data stage if there is data, then the IN status
        stage (zero-length DATA1)."""
        await self.setup(addr, req)
        tog = DATA1
        for k in range(0, len(data), 8):
            await self.out(addr, 0, tog, list(data[k:k + 8]))
            tog = DATA0 if tog == DATA1 else DATA1
        _, d = await self.in_(addr, 0, DATA1)
        if d:
            self.errors.append(f"status stage carried data {d}")
