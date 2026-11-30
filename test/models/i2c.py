"""Independent I2C models, written from the I2C-bus specification (UM10204):
a memory-like target and a bit-banged controller. Both drive the bus only by
pulling a line low or letting it go, like real open-drain devices."""

from cocotb.triggers import Edge, Timer


class I2cTargetModel:
    """A target at one 7-bit address.

    scl()/sda() read the bus, pull_scl(bool)/pull_sda(bool) pull a line low.
    Bytes written to it are collected in .written; reads return read_data.
    stretch_ns: hold SCL low this long after every byte (clock stretching).
    """

    def __init__(self, sig, scl, sda, pull_scl, pull_sda, addr, read_data=(),
                 stretch_ns=0, hold_ns=300):
        self.sig, self.scl, self.sda = sig, scl, sda
        self.pull_scl, self.pull_sda = pull_scl, pull_sda
        self.addr = addr
        self.read_data = list(read_data)
        self.stretch_ns, self.hold_ns = stretch_ns, hold_ns
        self.written = []
        self.starts = self.stops = 0
        self.addressed = 0

    async def run(self):
        scl, sda = self.scl(), self.sda()
        phase = "idle"       # idle | addr | wdata | rdata | rack | ignore
        nbits = 0
        cur = 0
        out = None           # byte being sent
        ridx = 0
        pending = None       # what to put on SDA after the next SCL fall
        while True:
            await Edge(self.sig)
            n_scl, n_sda = self.scl(), self.sda()
            if scl and n_scl and sda and not n_sda:            # START
                self.starts += 1
                phase, nbits, cur = "addr", 0, 0
                pending = None
            elif scl and n_scl and not sda and n_sda:          # STOP
                self.stops += 1
                phase = "idle"
            elif not scl and n_scl:                            # SCL rise: sample
                if phase in ("addr", "wdata"):
                    cur = (cur << 1) | n_sda
                    nbits += 1
                    if nbits == 8:
                        if phase == "addr":
                            if cur >> 1 == self.addr:
                                self.addressed += 1
                                pending = ("ack", "rdata" if cur & 1 else "wdata")
                            else:
                                phase = "ignore"
                        else:
                            self.written.append(cur)
                            pending = ("ack", "wdata")
                elif phase == "rdata":
                    nbits += 1
                    if nbits == 8:
                        pending = ("release", "rack")
                    else:
                        pending = ("bit", (out >> (7 - nbits)) & 1)
                elif phase == "rack":
                    if n_sda:                                   # NACK: done
                        phase = "ignore"
                    else:
                        pending = ("nextbyte", None)
            elif scl and not n_scl:                            # SCL fall: drive
                if pending is not None:
                    kind, arg = pending
                    pending = None
                    if self.stretch_ns and kind in ("ack", "release"):
                        self.pull_scl(True)
                    await Timer(self.hold_ns, unit="ns")
                    if kind == "ack":
                        self.pull_sda(True)
                        pending = ("afterack", arg)
                    elif kind == "afterack":
                        nbits, cur = 0, 0
                        phase = arg
                        if arg == "rdata":
                            out = self.read_data[ridx] if ridx < len(self.read_data) else 0xFF
                            ridx += 1
                            self.pull_sda(not (out >> 7) & 1)
                        else:
                            self.pull_sda(False)
                    elif kind == "bit":
                        self.pull_sda(not arg)
                    elif kind == "release":
                        self.pull_sda(False)
                        phase = "rack"
                    elif kind == "nextbyte":
                        out = self.read_data[ridx] if ridx < len(self.read_data) else 0xFF
                        ridx += 1
                        nbits = 0
                        phase = "rdata"
                        self.pull_sda(not (out >> 7) & 1)
                    if self.stretch_ns and kind in ("ack", "release"):
                        await Timer(self.stretch_ns, unit="ns")
                        self.pull_scl(False)
                    n_scl, n_sda = self.scl(), self.sda()
            scl, sda = n_scl, n_sda


class I2cControllerModel:
    """Bit-banged controller with spec-legal timing for the chosen speed."""

    def __init__(self, scl, sda, pull_scl, pull_sda, fast=False):
        self.scl, self.sda = scl, sda
        self.pull_scl, self.pull_sda = pull_scl, pull_sda
        # ns: low half A, low half B, high, start hold, stop setup, bus free
        if fast:
            self.t = dict(la=650, lb=1200, hi=700, hd_sta=700, su_sto=700, buf=1400,
                          su_sta=700)
        else:
            self.t = dict(la=2400, lb=3600, hi=4100, hd_sta=4100, su_sto=4100, buf=4800,
                          su_sta=4800)

    async def _w(self, key):
        await Timer(self.t[key], unit="ns")

    async def start(self):
        self.pull_sda(True)
        await self._w("hd_sta")
        self.pull_scl(True)

    async def repeated_start(self):
        await self._w("la")
        self.pull_sda(False)
        await self._w("lb")
        self.pull_scl(False)
        await self._w("su_sta")
        await self.start()

    async def stop(self):
        await self._w("la")
        self.pull_sda(True)
        await self._w("lb")
        self.pull_scl(False)
        await self._w("su_sto")
        self.pull_sda(False)
        await self._w("buf")

    async def _bit(self, out):
        """Clock one bit; out=None releases SDA. Returns the level sampled."""
        await self._w("la")
        self.pull_sda(out == 0)
        await self._w("lb")
        self.pull_scl(False)
        while not self.scl():                      # honour clock stretching
            await Timer(50, unit="ns")
        await Timer(self.t["hi"] // 2, unit="ns")
        v = self.sda()
        await Timer(self.t["hi"] - self.t["hi"] // 2, unit="ns")
        self.pull_scl(True)
        return v

    async def write_byte(self, byte):
        """Returns True when the target ACKed."""
        for i in range(7, -1, -1):
            await self._bit((byte >> i) & 1)
        return await self._bit(None) == 0

    async def read_byte(self, ack):
        v = 0
        for _ in range(8):
            v = (v << 1) | await self._bit(None)
        await self._bit(0 if ack else 1)
        return v
