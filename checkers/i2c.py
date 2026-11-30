"""############################################################
# Filename: i2c.py
# Description:  I2C bus timing checker
#
# One counter per spec parameter ("time since SCL rose", "time since SDA
# changed", ...), one check per bus edge. Numbers are the minimums from the
# I2C-bus specification and user manual, NXP UM10204, table "Characteristics of
# the SDA and SCL bus lines for Standard, Fast, and Fast-mode Plus I2C-bus
# devices" (Table 10 in Rev. 6; the table number moves between revisions).
#
#                      Standard-mode   Fast-mode
#  fSCL     max        100 kHz         400 kHz
#  tHD;STA  min        4.0 us          0.6 us
#  tLOW     min        4.7 us          1.3 us
#  tHIGH    min        4.0 us          0.6 us
#  tSU;STA  min        4.7 us          0.6 us
#  tHD;DAT  min        0               0
#  tSU;DAT  min        250 ns          100 ns
#  tSU;STO  min        4.0 us          0.6 us
# tBUF     min        4.7 us          1.3 us
#
# The checker watches the bus itself, so it holds whoever drives it: the engine
# as controller, the engine as target, or the testbench models.
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

from cocotb.triggers import Edge
from cocotb.utils import get_sim_time

LIMITS_NS = {
    "standard": dict(tHD_STA=4000, tLOW=4700, tHIGH=4000, tSU_STA=4700, tHD_DAT=0,
                     tSU_DAT=250, tSU_STO=4000, tBUF=4700, period=10000),
    "fast": dict(tHD_STA=600, tLOW=1300, tHIGH=600, tSU_STA=600, tHD_DAT=0,
                 tSU_DAT=100, tSU_STO=600, tBUF=1300, period=2500),
}


class I2cTimingChecker:
    def __init__(self, sig, scl, sda, mode="standard"):
        self.sig, self.scl, self.sda = sig, scl, sda
        self.lim = LIMITS_NS[mode]
        self.min = {k: float("inf") for k in self.lim}
        self.violations = []
        self.starts = self.stops = self.clocks = 0

    def _chk(self, name, value, now):
        self.min[name] = min(self.min[name], value)
        if value < self.lim[name]:
            self.violations.append(
                f"t={now:.0f}ns: {name} = {value:.0f}ns < {self.lim[name]}ns")

    async def run(self):
        scl, sda = self.scl(), self.sda()
        t_scl_rise = t_scl_fall = t_sda = t_start = t_stop = None
        t_prev_rise = None
        in_frame = False
        first_fall = False
        while True:
            await Edge(self.sig)
            now = get_sim_time("ns")
            n_scl, n_sda = self.scl(), self.sda()
            if n_scl != scl and n_sda != sda:
                self.violations.append(f"t={now:.0f}ns: SCL and SDA changed together")
            if scl and n_scl and sda and not n_sda:                 # START
                self.starts += 1
                if in_frame and t_scl_rise is not None:             # repeated START
                    self._chk("tSU_STA", now - t_scl_rise, now)
                if not in_frame and t_stop is not None:
                    self._chk("tBUF", now - t_stop, now)
                t_start, in_frame, first_fall = now, True, True
                t_prev_rise = None
            elif scl and n_scl and not sda and n_sda:               # STOP
                self.stops += 1
                if t_scl_rise is not None:
                    self._chk("tSU_STO", now - t_scl_rise, now)
                t_stop, in_frame = now, False
            elif not scl and n_scl:                                  # SCL rise
                if in_frame:
                    self.clocks += 1
                    if t_scl_fall is not None:
                        self._chk("tLOW", now - t_scl_fall, now)
                    if t_sda is not None:
                        self._chk("tSU_DAT", now - t_sda, now)
                    if t_prev_rise is not None:
                        self._chk("period", now - t_prev_rise, now)
                    t_prev_rise = now
                t_scl_rise = now
            elif scl and not n_scl:                                  # SCL fall
                if in_frame:
                    if first_fall:
                        self._chk("tHD_STA", now - t_start, now)
                        first_fall = False
                    elif t_scl_rise is not None:
                        self._chk("tHIGH", now - t_scl_rise, now)
                t_scl_fall = now
            if n_sda != sda:
                if in_frame and not n_scl and t_scl_fall is not None:
                    self._chk("tHD_DAT", now - t_scl_fall, now)
                t_sda = now
            scl, sda = n_scl, n_sda

    def check(self):
        assert self.clocks > 0, "I2C checker saw no clock pulses"
        assert not self.violations, "I2C timing: " + "; ".join(self.violations[:6])

    def summary(self):
        return ", ".join(f"{k} {v:.0f}" for k, v in self.min.items()
                         if v != float("inf"))
