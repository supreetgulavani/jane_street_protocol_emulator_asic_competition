"""An independent SWD target (Arm ADIv5 SW-DP), written from the protocol
definition: the target samples SWDIO on the rising edge of SWCLK and changes
its own output just after a rising edge.

  - starts in JTAG mode: it needs a line reset (50 or more ones), the 16-bit
    JTAG-to-SWD sequence 0xE79E (LSB first), another line reset, and a 0
    before it takes a request;
  - request: start 1, APnDP, RnW, A[2:3], parity, stop 0, park 1; a bad one
    is a protocol error and the target stays silent until a line reset;
  - after the request: one turnaround clock, 3 ACK bits (OK 001, WAIT 010,
    FAULT 100, LSB first); a read then sends 32 data bits and parity and
    releases the line after a turnaround; a write takes a turnaround clock,
    then 32 data bits and parity; WAIT and FAULT end after a turnaround.

DP registers: DPIDR (read A=0), ABORT (write A=0), CTRL/STAT (A=4),
SELECT (write A=8), RDBUFF (read A=0xC). AP accesses read 0.
"""

from cocotb.triggers import Edge

DPIDR = 0x2BA01477
OK, WAIT, FAULT = 0b001, 0b010, 0b100
JTAG_TO_SWD = 0xE79E


def parity(v):
    return bin(v).count("1") & 1


def request(apndp, rnw, addr):
    a = (addr >> 2) & 3
    p = parity(apndp | (rnw << 1) | (a << 2))
    return 1 | (apndp << 1) | (rnw << 2) | (a << 3) | (p << 5) | (0 << 6) | (1 << 7)


class SwdTargetModel:
    """swclk() and swdio() read the lines; drive(low) pulls SWDIO low (True),
    releases it (False, the pull-up gives 1) or stops driving (None); host_oe()
    tells whether REFLEX is driving SWDIO, for the contention check."""

    def __init__(self, sig, swclk, swdio, drive, host_oe):
        self.sig, self.swclk, self.swdio = sig, swclk, swdio
        self._drive, self.host_oe = drive, host_oe
        self.mode = "jtag"
        self.ones = 0
        self.hist = 0                       # last 16 bits, newest in bit 15
        self.armed = False                  # a 0 seen since the last line reset
        self.ctrl, self.select, self.abort = 0, 0, None
        self.wait_next = 0                  # answer the next n requests WAIT
        self.driving = False
        self.transfers = []                 # (request byte, ack, data)
        self.errors = []
        self.line_resets = 0
        self.plan = None                    # per-rise actions of a transfer

    def drive(self, bit):
        self.driving = bit is not None
        self._drive(None if bit is None else bit == 0)

    # --------------------------------------------------- one rising edge
    def _rise(self, b):
        if self.plan is not None:
            self._transfer_step(b)
            return
        self.ones = self.ones + 1 if b else 0
        self.hist = (self.hist >> 1) | (b << 15)
        if self.ones == 50:
            self.line_resets += 1
            self.armed = False
            if self.mode in ("switched", "lockout"):
                self.mode = "swd"
        if self.mode == "jtag" and self.hist == JTAG_TO_SWD and self.line_resets:
            self.mode = "switched"
        if self.mode == "swd" and not b:
            self.armed = True
        if self.mode == "swd" and self.armed and b:
            self.req, self.req_n = 1, 1
            self.plan = "req"

    def _transfer_step(self, b):
        if self.plan == "req":
            self.req |= b << self.req_n
            self.req_n += 1
            if self.req_n == 8:
                r = self.req
                ok = (r & 1 and not (r >> 6) & 1 and (r >> 7) & 1
                      and parity((r >> 1) & 0xF) == (r >> 5) & 1)
                if not ok:
                    self.errors.append(f"bad request {r:#04x}")
                    self.mode, self.plan = "lockout", None
                    return
                self.rnw = (r >> 2) & 1
                ack = WAIT if self.wait_next else OK
                if self.wait_next:
                    self.wait_next -= 1
                self.ack = ack
                data = self._read() if (ack == OK and self.rnw) else None
                # actions per rising edge after the request: rise 1 is the
                # turnaround, after which the target drives ACK bit 0
                seq = [("out", (ack >> k) & 1) for k in range(3)]
                if ack != OK:
                    seq += [("release",), ("trn",)]
                elif self.rnw:
                    seq += [("out", (data >> k) & 1) for k in range(32)]
                    seq += [("out", parity(data)), ("release",), ("trn",)]
                else:
                    seq += [("release",), ("trn",)]
                    seq += [("in", k) for k in range(33)]
                self.seq, self.k, self.wdata = seq, 0, 0
                self.rdata = data
                self.plan = "xfer"
            return
        # self.plan == "xfer": the host's bit b was sampled at this edge
        act = self.seq[self.k]
        self.k += 1
        if act[0] == "out":
            self.drive(act[1])
        elif act[0] == "release":
            self.drive(None)
        elif act[0] == "in":
            if act[1] < 32:
                self.wdata |= b << act[1]
            elif b != parity(self.wdata):
                self.errors.append(f"write parity for {self.wdata:#010x}")
        if self.k == len(self.seq):
            if not self.rnw and self.ack == OK:
                self._write(self.wdata)
            self.transfers.append((self.req, self.ack,
                                   self.rdata if self.rnw else self.wdata))
            self.plan, self.ones, self.armed = None, 0, True   # the next request may follow at once

    def _read(self):
        r = self.req
        if (r >> 1) & 1:
            return 0
        a = ((r >> 3) & 3) << 2
        return {0x0: DPIDR, 0x4: self.ctrl, 0xC: 0}.get(a, 0)

    def _write(self, v):
        r = self.req
        if (r >> 1) & 1:
            return
        a = ((r >> 3) & 3) << 2
        if a == 0x0:
            self.abort = v
        elif a == 0x4:
            self.ctrl = v
        elif a == 0x8:
            self.select = v

    async def run(self):
        self.drive(None)
        clk = self.swclk()
        while True:
            await Edge(self.sig)
            n = self.swclk()
            if self.driving and self.host_oe():
                self.errors.append("contention: REFLEX drives SWDIO while the target does")
            if clk == 0 and n == 1:
                if self.plan == "req" and not self.host_oe():
                    self.errors.append("request bit while REFLEX is not driving SWDIO")
                self._rise(self.swdio())
            clk = n
