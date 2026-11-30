"""############################################################
# Filename: spi.py
# Description:  SPI timing checker
#
# Counters: time since MOSI/MISO last changed, time since the last sampling
# edge, time since chip select fell. Checks, per edge:
#
#  * data setup : data stable for t_su before every sampling edge
#  * data hold  : data does not change for t_h after every sampling edge
#  * CS setup   : first clock edge at least t_css after chip select falls
#
# SPI has no single standard; the limits are parameters. The defaults are
# deliberately generic placeholders: replace them with the numbers from the
# datasheet of the device on the other end and cite its table here.
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

from cocotb.triggers import Edge
from cocotb.utils import get_sim_time


class SpiTimingChecker:
    def __init__(self, sig, get, mode, t_su=10.0, t_h=10.0, t_css=20.0, data="mosi"):
        self.sig, self.get = sig, get
        self.cpol, self.cpha = (mode >> 1) & 1, mode & 1
        self.t_su, self.t_h, self.t_css = t_su, t_h, t_css
        self.data = data
        self.samples = 0
        self.min_su = float("inf")
        self.min_h = float("inf")
        self.violations = []

    async def run(self):
        cs, sclk, d = self.get("cs"), self.get("sclk"), self.get(self.data)
        t_data = t_sample = t_cs = None
        while True:
            await Edge(self.sig)
            now = get_sim_time("ns")
            n_cs, n_sclk, n_d = self.get("cs"), self.get("sclk"), self.get(self.data)
            if cs == 1 and n_cs == 0:
                t_cs, t_sample = now, None
            if n_cs == 0 and n_sclk != sclk:
                leading = n_sclk != self.cpol
                if t_cs is not None and now - t_cs < self.t_css:
                    self.violations.append(f"t={now:.0f}ns: clock {now - t_cs:.0f}ns "
                                           "after chip select")
                if leading == (self.cpha == 0):
                    self.samples += 1
                    if t_data is not None and n_d == d:
                        su = now - t_data
                        self.min_su = min(self.min_su, su)
                        if su < self.t_su:
                            self.violations.append(
                                f"t={now:.0f}ns: {self.data} setup {su:.0f}ns")
                    elif n_d != d:
                        self.violations.append(
                            f"t={now:.0f}ns: {self.data} changed on the sampling edge")
                    t_sample = now
            if n_d != d:
                if n_cs == 0 and cs == 0 and t_sample is not None and now > t_sample:
                    h = now - t_sample
                    self.min_h = min(self.min_h, h)
                    if h < self.t_h:
                        self.violations.append(
                            f"t={now:.0f}ns: {self.data} hold {h:.0f}ns")
                t_data = now
            cs, sclk, d = n_cs, n_sclk, n_d

    def check(self):
        assert self.samples > 0, "SPI checker saw no sampling edges"
        assert not self.violations, "SPI timing: " + "; ".join(self.violations[:5])
