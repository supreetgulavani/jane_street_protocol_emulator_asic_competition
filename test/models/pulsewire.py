"""PULSEWIRE requester model, written from docs/pulsewire.md only."""

from cocotb.triggers import Timer
from cocotb.utils import get_sim_time


class PulsewireRequester:
    """pull_d(bool) / pull_f(bool) pull a wire low; d() reads the D wire."""

    def __init__(self, d, pull_d, pull_f, period_ns):
        self.d, self.pull_d, self.pull_f = d, pull_d, pull_f
        self.P = period_ns
        self.reply_delay_ns = None      # last request rise -> first reply fall
        self.reply_periods = []         # fall-to-fall distances in the reply
        self.reply_widths = []

    async def _wait_level(self, level, timeout_ns):
        t0 = get_sim_time("ns")
        while self.d() != level:
            await Timer(10, unit="ns")
            if get_sim_time("ns") - t0 > timeout_ns:
                raise AssertionError(f"PULSEWIRE: D never went {level}")
        return get_sim_time("ns")

    async def exchange(self, byte):
        """Send one request byte, return the reply byte."""
        self.pull_f(True)
        await Timer(1000, unit="ns")
        t_rise = None
        for i in range(7, -1, -1):
            w = 3000 if (byte >> i) & 1 else 1000
            self.pull_d(True)
            await Timer(w, unit="ns")
            self.pull_d(False)
            t_rise = get_sim_time("ns")
            if i:
                await Timer(self.P - w, unit="ns")
        await Timer(100, unit="ns")          # let our own release reach the wire
        reply = 0
        falls = []
        self.reply_widths = []
        for i in range(8):
            t_fall = await self._wait_level(0, 4 * self.P)
            falls.append(t_fall)
            t_up = await self._wait_level(1, 10_000)
            self.reply_widths.append(t_up - t_fall)
            reply = (reply << 1) | (1 if t_up - t_fall >= 2000 else 0)
        self.reply_delay_ns = falls[0] - t_rise
        self.reply_periods = [b - a for a, b in zip(falls, falls[1:])]
        await Timer(2000, unit="ns")
        self.pull_f(False)
        await Timer(2000, unit="ns")
        return reply
