"""Independent SPI models, written from the definition of the four SPI modes
(CPOL = idle clock level, CPHA = 0: sample on the leading edge, CPHA = 1:
sample on the trailing edge), MSB first."""

from cocotb.triggers import Edge, Timer


class SpiTargetModel:
    """A device on the far side of a REFLEX SPI controller.

    get(name) returns the current level of 'cs', 'sclk', 'mosi';
    set_miso(level) drives MISO. Replies with reply[i] for the i-th byte.
    """

    def __init__(self, sig, get, set_miso, mode, reply):
        self.sig, self.get, self.set_miso = sig, get, set_miso
        self.cpol, self.cpha = (mode >> 1) & 1, mode & 1
        self.reply = list(reply)
        self.received = []

    async def run(self):
        cs, sclk = self.get("cs"), self.get("sclk")
        out = 0
        nbits = 0
        cur = 0
        idx = 0
        while True:
            await Edge(self.sig)
            n_cs, n_sclk = self.get("cs"), self.get("sclk")
            if cs == 1 and n_cs == 0:
                idx, nbits, cur = 0, 0, 0
                out = self.reply[0] if self.reply else 0xFF
                if self.cpha == 0:
                    self.set_miso((out >> 7) & 1)
            if n_cs == 0 and n_sclk != sclk:
                leading = n_sclk != self.cpol
                if leading == (self.cpha == 0):
                    cur = ((cur << 1) | self.get("mosi")) & 0xFF      # sample
                    nbits += 1
                    if nbits == 8:
                        self.received.append(cur)
                        nbits, cur = 0, 0
                        idx += 1
                        out = self.reply[idx] if idx < len(self.reply) else 0xFF
                        out_ready = True
                    else:
                        out = (out << 1) & 0xFF
                else:
                    self.set_miso((out >> 7) & 1)                      # shift out
            cs, sclk = n_cs, n_sclk


class SpiControllerModel:
    """Drives a REFLEX SPI target. set(name, level) drives 'cs', 'sclk',
    'mosi'; get_miso() reads MISO."""

    def __init__(self, set_, get_miso, mode, sclk_hz, cs_setup_ns=200):
        self.set, self.get_miso = set_, get_miso
        self.cpol, self.cpha = (mode >> 1) & 1, mode & 1
        self.half_ps = round(0.5e12 / sclk_hz)
        self.cs_setup_ns = cs_setup_ns
        self.miso_setup_ns = []      # filled by the caller's probe, if any

    def idle(self):
        self.set("cs", 1)
        self.set("sclk", self.cpol)
        self.set("mosi", 0)

    async def transfer(self, data):
        """One chip-select frame. Returns the bytes read from MISO."""
        got = []
        self.set("sclk", self.cpol)
        self.set("cs", 0)
        await Timer(self.cs_setup_ns, unit="ns")
        for byte in data:
            rx = 0
            for i in range(7, -1, -1):
                if self.cpha == 0:
                    self.set("mosi", (byte >> i) & 1)
                    await Timer(self.half_ps, unit="ps")
                    rx = (rx << 1) | self.get_miso()          # sample just before
                    self.set("sclk", 1 - self.cpol)           # the leading edge
                    await Timer(self.half_ps, unit="ps")
                    self.set("sclk", self.cpol)               # trailing edge
                else:
                    self.set("sclk", 1 - self.cpol)           # leading edge
                    self.set("mosi", (byte >> i) & 1)
                    await Timer(self.half_ps, unit="ps")
                    rx = (rx << 1) | self.get_miso()
                    self.set("sclk", self.cpol)               # trailing edge samples
                    await Timer(self.half_ps, unit="ps")
            got.append(rx)
        await Timer(self.cs_setup_ns, unit="ns")
        self.set("cs", 1)
        await Timer(self.cs_setup_ns, unit="ns")
        return got
