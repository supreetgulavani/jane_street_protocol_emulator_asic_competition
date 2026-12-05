"""An independent PS/2 host (the PC side of a keyboard port), written from the
protocol definition (IBM PS/2 technical reference; the usual summary by
Adam Chapweske). Both lines are open collector with pull-ups.

  device to host: the device clocks 11 bits, start 0, 8 data bits LSB first,
      odd parity, stop 1; the host reads DATA on each falling edge of CLK.
      DATA may change only while CLK is high, and at least 5 us before the
      falling edge. Clock 10 to 16.7 kHz: each half 30 to 50 us.
  inhibit: the host holds CLK low; a device mid-frame must give up if it
      finds CLK held low when it releases it.
  host to device: the host holds CLK low for at least 100 us, pulls DATA
      low (the start bit, read by the device before it clocks), releases
      CLK. The device clocks 11 times and reads DATA while CLK is high; the
      host changes DATA after each falling edge: after fall 1 data bit 0,
      ..., after fall 8 bit 7, after fall 9 parity, after fall 10 it
      releases DATA (stop). The device then pulls DATA low for the 11th
      clock: the ACK, low at fall 11.
"""

from cocotb.triggers import Edge, Timer
from cocotb.utils import get_sim_time


def odd_parity(v):
    return 1 - (bin(v).count("1") & 1)


class Ps2HostModel:
    """clk() and dat() read the lines; pull(ch, low) pulls line ch (0 CLK,
    1 DATA) low or lets it go."""

    def __init__(self, sig, clk, dat, pull):
        self.sig, self.clk, self.dat, self.pull = sig, clk, dat, pull
        self.frames = []              # bytes received from the device
        self.parity_errors = []
        self.errors = []              # protocol and timing violations
        self.halves_ns = []           # CLK low and high times, device clocked
        self.setup_ns = []            # DATA stable before each falling edge
        self.acks = []                # host to device: was each byte ACKed
        self.holding = False          # the host holds CLK low
        self.out_bits = None          # host to device: bits still to put
        self.falls = 0                # falling edges of the current transfer
        self.bits = []

    # -------------------------------------------------------- host actions
    def inhibit(self, on=True):
        self.holding = on
        self.pull(0, on)
        if on:
            self.bits = []            # a frame in progress is abandoned

    async def send(self, byte, hold_ns=110_000, bad_parity=False):
        """Request to send, then the byte; returns after the ACK clock."""
        self.inhibit(True)
        await Timer(hold_ns, unit="ns")
        self.pull(1, True)                                   # start bit
        par = odd_parity(byte) ^ bad_parity
        self.out_bits = [(byte >> k) & 1 for k in range(8)] + [par, 1]
        self.falls = 0
        await Timer(5_000, unit="ns")
        self.inhibit(False)
        while self.out_bits is not None:
            await Edge(self.sig)

    # ---------------------------------------------------------- watching
    async def run(self):
        clk, dat = self.clk(), self.dat()
        self.t_clk, t_dat = None, get_sim_time("ns")
        while True:
            await Edge(self.sig)
            now = get_sim_time("ns")
            n_clk, n_dat = self.clk(), self.dat()
            if n_dat != dat:
                if clk == 0 and n_clk == 0 and self.out_bits is None and not self.holding:
                    self.errors.append(f"DATA changed while CLK low at {now} ns")
                t_dat = now
            if n_clk != clk:
                if self.holding or (clk == 0 and self.t_clk is None):
                    self.t_clk = None                # the host's own edge
                else:
                    if self.t_clk is not None:
                        self.halves_ns.append(now - self.t_clk)
                    self.t_clk = now
                if clk == 1 and n_clk == 0 and not self.holding:
                    self._fall(n_dat, now - t_dat)
            clk, dat = n_clk, n_dat

    def _fall(self, d, setup):
        if self.out_bits is not None:
            self.falls += 1
            if self.falls <= 10:
                self.pull(1, self.out_bits[self.falls - 1] == 0)
            elif self.falls == 11:
                self.acks.append(d == 0)
                self.out_bits = None
                self.t_clk = None
            return
        self.setup_ns.append(setup)
        self.bits.append(d)
        if len(self.bits) == 11:
            b, self.bits = self.bits, []
            self.t_clk = None                        # the gap to the next frame is not a half
            if b[0] != 0 or b[10] != 1:
                self.errors.append(f"framing: {b}")
                return
            v = sum(x << k for k, x in enumerate(b[1:9]))
            if b[9] != odd_parity(v):
                self.parity_errors.append(v)
            self.frames.append(v)
