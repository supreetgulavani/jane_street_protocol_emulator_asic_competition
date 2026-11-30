"""1-Wire device model, written from the standard-speed slot definitions
(Maxim/ADI application note 126 and the DS18B20 datasheet timing section):

  reset     : controller holds the line low >= 480 us; the device answers
              15..60 us after release with a presence pulse of 60..240 us
  write slot: the device samples 15..60 us after the falling edge
  read slot : the device, when sending a 0, holds the line low for 15..60 us
              from the falling edge; for a 1 it does nothing

After reset the device takes one command byte. 0x33 (Read ROM) makes it send
its 8-byte ROM code; everything else is just recorded.
"""

from cocotb.triggers import Timer
from cocotb.utils import get_sim_time


class OneWireDevice:
    def __init__(self, dq, pull, rom):
        self.dq, self.pull = dq, pull
        self.rom = list(rom)
        self.resets = 0
        self.received = []
        self.low_times = []          # every controller low pulse, ns
        self.slot_periods = []

    async def _until(self, level, step=100):
        while self.dq() != level:
            await Timer(step, unit="ns")
        return get_sim_time("ns")

    async def run(self):
        sending = []
        nbits, cur = 0, 0
        last_fall = None
        while True:
            t0 = await self._until(0)
            if last_fall is not None and t0 - last_fall < 200_000:
                self.slot_periods.append(t0 - last_fall)
            last_fall = t0
            if sending:                                   # read slot
                bit_ = sending.pop(0)
                if bit_ == 0:
                    self.pull(True)
                    await Timer(30_000, unit="ns")
                    self.pull(False)
                    t1 = await self._until(1)
                    continue
                t1 = await self._until(1)
                self.low_times.append(t1 - t0)
                continue
            v, t1 = None, None                            # sample 30 us into the slot
            while t1 is None or v is None:
                await Timer(500, unit="ns")
                now = get_sim_time("ns")
                if t1 is None and self.dq() == 1:
                    t1 = now
                if v is None and now - t0 >= 30_000:
                    v = self.dq()
            low = t1 - t0
            self.low_times.append(low)
            if low >= 480_000:                            # reset
                self.resets += 1
                nbits, cur, sending = 0, 0, []
                last_fall = None
                await Timer(30_000, unit="ns")
                self.pull(True)
                await Timer(120_000, unit="ns")
                self.pull(False)
                await Timer(1000, unit="ns")
                continue
            cur |= v << nbits
            nbits += 1
            if nbits == 8:
                self.received.append(cur)
                if cur == 0x33 and len(self.received) == 1:
                    sending = [(b >> i) & 1 for b in self.rom for i in range(8)]
                nbits, cur = 0, 0
