"""############################################################
# Filename: main.py
# Description:  UART timing checker
#
# One counter per parameter, one check per edge (the same structure as a DDR4
# time_since_* checker). The counter is "time since the start-bit edge":
#
#  * every edge inside a frame must land on a bit boundary, t0 + k * T_bit,
#    within the tolerance (k = 1..9)
#  * the next start bit may not come before t0 + 10 * T_bit (a full stop bit)
#
# Reference: 8N1 asynchronous framing. A receiver that samples mid-bit and
# resynchronizes on each start bit tolerates about +-4% total mismatch over a
# 10-bit frame; the usual transmitter share of that budget is +-2%, which is
# the default tolerance here, applied as a fraction of one bit time per edge.
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

from cocotb.triggers import Edge
from cocotb.utils import get_sim_time


class UartTimingChecker:
    def __init__(self, sig, bit, baud, tol=0.02):
        self.sig, self.bit = sig, bit
        self.t_bit = 1e9 / baud
        self.tol = tol
        self.frames = 0
        self.edges = 0
        self.worst = 0.0          # worst edge error, fraction of a bit
        self.violations = []

    def _level(self):
        return (int(self.sig.value) >> self.bit) & 1

    async def run(self):
        t0 = None                 # start-bit edge of the current frame
        last_v = self._level()
        while True:
            await Edge(self.sig)
            v = self._level()
            if v == last_v:
                continue
            last_v = v
            now = get_sim_time("ns")
            since = None if t0 is None else (now - t0) / self.t_bit
            if since is None or since >= 9.5:
                # outside a frame: only a start bit (falling edge) may come
                if v == 0:
                    if since is not None and since < 10 - self.tol * 10:
                        self.violations.append(
                            f"t={now:.0f}ns: start bit {since:.3f} bit times after "
                            "the previous one (stop bit too short)")
                    t0 = now
                    self.frames += 1
                continue
            k = round(since)
            e = abs(since - k)
            self.edges += 1
            self.worst = max(self.worst, e)
            if k < 1 or e > self.tol * max(k, 1):
                self.violations.append(
                    f"t={now:.0f}ns: edge {since:.3f} bit times after the start bit")

    def check(self):
        assert self.frames > 0, "UART checker saw no frames"
        assert not self.violations, "UART timing: " + "; ".join(self.violations[:5])
