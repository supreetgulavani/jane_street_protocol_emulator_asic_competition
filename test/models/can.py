"""An independent CAN 2.0A node, written from the Bosch CAN 2.0 specification
(part A): standard data and remote frames on a wired-AND bus (0 dominant).

  frame: SOF 0, ID[10:0], RTR, IDE 0, r0 0, DLC[3:0], data (MSB first),
      CRC15 (poly 0x4599, init 0, over SOF to the end of data), then CRC
      delimiter 1, ACK slot, ACK delimiter 1, EOF 7 x 1. From SOF to the end
      of the CRC a complement stuff bit follows every 5 equal bits (stuff
      bits count in the next run).
  arbitration: a transmitter reads every bit back; reading 0 after sending
      1 in the ID or RTR bit it has lost and goes on as a receiver.
  ACK: every receiver with a good CRC drives the ACK slot dominant; a
      transmitter that reads it recessive has an ACK error.
  timing: hard sync on the SOF edge, resynchronisation on every recessive to
      dominant edge, sample at 75 % of the bit. After EOF, 3 bits of
      intermission; a node with a frame waiting may start after that, and
      one that sees a SOF while it waits joins in (both arbitrate).
"""

from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

POLY = 0x4599


def crc15(bits):
    c = 0
    for b in bits:
        fb = ((c >> 14) & 1) ^ b
        c = (c << 1) & 0x7FFF
        if fb:
            c ^= POLY
    return c


def frame_bits(ident, data=(), rtr=False, dlc=None):
    """The unstuffed bits from SOF to the end of the CRC."""
    dlc = len(data) if dlc is None else dlc
    b = [0] + [(ident >> (10 - k)) & 1 for k in range(11)] + [int(rtr), 0, 0]
    b += [(dlc >> (3 - k)) & 1 for k in range(4)]
    if not rtr:
        for v in data:
            b += [(v >> (7 - k)) & 1 for k in range(8)]
    c = crc15(b)
    return b + [(c >> (14 - k)) & 1 for k in range(15)]


def stuff(bits):
    out, run, last = [], 0, None
    for v in bits:
        out.append(v)
        run = run + 1 if v == last else 1
        last = v
        if run == 5:
            out.append(1 - v)
            run, last = 1, 1 - v
    return out


def drop_first_stuff(bits):
    """stuff(bits) without its first stuff bit: six equal bits in a row."""
    out, run, last, dropped = [], 0, None, False
    for v in bits:
        out.append(v)
        run = run + 1 if v == last else 1
        last = v
        if run == 5:
            if dropped:
                out.append(1 - v)
                run, last = 1, 1 - v
            dropped = True
    return out


def reflex_bytes(ident, data=(), rtr=False):
    """The frame as REFLEX's program takes and gives it: 3 header bytes."""
    dlc = len(data)
    return [(ident >> 9) & 3, (ident >> 1) & 0xFF,
            ((ident & 1) << 7) | (int(rtr) << 6) | dlc] + ([] if rtr else list(data))


class CanNode:
    def __init__(self, line, pull, bit_ns, ack=True):
        self.line, self.pull, self.T = line, pull, bit_ns
        self.ack = ack                   # acknowledge good frames
        self.corrupt_crc = False         # send frames with the last CRC bit flipped
        # one-shot faults for the next frame sent; it is not sent again
        self.ide = False                 # IDE recessive: an extended frame header
        self.drop_stuff = False          # leave out the first stuff bit
        self.faulted = []                # frames sent with one of those faults
        self.pending = []                # (id, data, rtr[, dlc]) to send, in order;
                                         # unacknowledged frames are sent again
        self.received = []               # (id, rtr, data) of every good frame seen
        self.sent = []                   # frames this node sent and saw acknowledged
        self.lost = 0                    # arbitrations lost
        self.ack_errors = []
        self.errors = []
        self.acked_by_other = []         # ACK slot dominant while this node did not drive it
        self.step = max(bit_ns // 40, 10)

    def now(self):
        return get_sim_time("ns")

    async def _wait_until(self, t):
        d = int(t - self.now())
        if d > 0:
            await Timer(d, unit="ns")

    # ------------------------------------------------------------ main loop
    async def run(self):
        self.pull(False)
        idle_from, quiet = self.now(), 11        # 11 recessive bits at start-up
        while True:
            # idle: start a waiting frame after the intermission (3 bits after
            # EOF), or follow another node's SOF
            while self.line() == 1:
                if self.pending and self.now() - idle_from >= quiet * self.T:
                    break
                await Timer(self.step, unit="ns")
            t0 = self.now()
            tx = fault = None
            if self.pending:
                ident, data, rtr, *dlc = self.pending[0]
                fb = frame_bits(ident, data, rtr, dlc[0] if dlc else None)
                if self.corrupt_crc:
                    fb[-1] ^= 1
                if self.ide:
                    fb[13] = 1
                tx = stuff(fb)
                if self.drop_stuff:
                    tx = drop_first_stuff(fb)
                if self.ide or self.drop_stuff:
                    fault = self.pending[0]
                    self.ide = self.drop_stuff = False
            await self._frame(t0, tx)
            if fault is not None and self.pending and self.pending[0] is fault:
                self.faulted.append(self.pending.pop(0))
            # a frame cut short by an error can end on a dominant bit: let this
            # node's release reach the line, and wait out a dominant bus, so
            # the idle loop does not take it for the next SOF
            await Timer(self.step, unit="ns")
            while self.line() == 0:
                await Timer(self.step, unit="ns")
            idle_from, quiet = self.now(), 3

    async def _sample(self, t0):
        """Wait for the sample point of the bit that starts at t0, moving the
        bit start to a recessive-to-dominant edge seen before it. Returns
        (level, bit start)."""
        t_s, prev = t0 + 0.75 * self.T, self.line()
        while self.now() < t_s:
            await Timer(self.step, unit="ns")
            v = self.line()
            if prev == 1 and v == 0 and self.now() - t0 > self.step:
                t0, t_s = self.now(), self.now() + 0.75 * self.T
            prev = v
        return self.line(), t0

    async def _bit_end(self, t0):
        """Wait for the end of the bit; a falling edge after the sample point
        starts the next bit early. Returns the next bit's start."""
        prev = self.line()
        while self.now() < t0 + self.T:
            await Timer(self.step, unit="ns")
            v = self.line()
            if prev == 1 and v == 0:
                return self.now()
            prev = v
        return t0 + self.T

    async def _frame(self, t0, tx):
        """One frame from its SOF (bit start t0). tx: the stuffed bits from
        SOF to the end of the CRC that this node sends, or None."""
        bits, run, last = [], 0, None
        need = end = None              # unstuffed length; raw index of the frame's last stuffed bit
        sending = tx is not None
        acking = crc_good = False
        i = 0
        while True:
            if sending and i < len(tx):
                self.pull(tx[i] == 0)
            else:
                self.pull(acking)
            v, t0 = await self._sample(t0)
            if end is None:
                stuff_bit = run == 5
                if sending and tx[i] != v:
                    if tx[i] == 1 and not stuff_bit and 1 <= len(bits) <= 12:
                        self.lost += 1                 # lost arbitration: go on receiving
                    else:
                        self.errors.append(f"bit error at raw bit {i}")
                    sending = False
                    self.pull(False)
                if stuff_bit:
                    if v == last:
                        self.errors.append(f"stuff error at raw bit {i}")
                        self.pull(False)
                        return
                    run, last = 1, v
                    if need is not None and len(bits) == need:
                        end = i                        # the stuff bit after the CRC
                else:
                    run = run + 1 if v == last else 1
                    last = v
                    bits.append(v)
                    if len(bits) == 19:
                        if bits[13]:
                            self.errors.append("extended frame")
                            self.pull(False)
                            return
                        dlc = sum(b << (3 - k) for k, b in enumerate(bits[15:19]))
                        need = 19 + (0 if bits[12] else 8 * min(dlc, 8)) + 15
                    if need is not None and len(bits) == need and run != 5:
                        end = i
            else:
                k = i - end                            # 1 CRC delim, 2 ACK, 3 ACK delim, 4..10 EOF
                if k == 1:
                    if v != 1:
                        self.errors.append("CRC delimiter dominant")
                    c = sum(b << (14 - j) for j, b in enumerate(bits[need - 15:need]))
                    crc_good = crc15(bits[:need - 15]) == c
                    if not crc_good:
                        self.errors.append("CRC error")
                    acking = crc_good and self.ack and not sending
                elif k == 2:
                    if sending:
                        if v != 0:
                            self.ack_errors.append(ident_of(bits))
                        else:
                            self.sent.append(self.pending.pop(0))
                    elif v == 0 and not acking:
                        self.acked_by_other.append(ident_of(bits))
                    acking = False
                elif k == 3 and v != 1:
                    self.errors.append("ACK delimiter dominant")
                elif 4 <= k <= 10 and v != 1:
                    self.errors.append(f"EOF bit {k - 3} dominant")
                if k == 10:
                    if crc_good:
                        dlc = min(sum(b << (3 - j) for j, b in enumerate(bits[15:19])), 8)
                        rtr = bits[12]
                        data = [] if rtr else [sum(bits[19 + 8 * n + j] << (7 - j) for j in range(8))
                                               for n in range(dlc)]
                        self.received.append((ident_of(bits), rtr, data))
                    self.pull(False)
                    await self._wait_until(t0 + self.T)
                    return
            t0 = await self._bit_end(t0)
            i += 1


def ident_of(bits):
    return sum(b << (10 - k) for k, b in enumerate(bits[1:12]))
