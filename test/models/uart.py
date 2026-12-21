"""Independent UART models, written from the 8N1 definition (and 8E1 / 8O1,
with a parity bit after the data), not from the REFLEX programs: a receiver
that decodes a line and a transmitter that drives one. Timing comes from the
nominal baud rate in nanoseconds."""

from cocotb.triggers import Timer


def bit_ns(baud):
    return 1e9 / baud


async def _wait_ns(ns):
    await Timer(round(ns * 1000), unit="ps")


class UartRx:
    """Decode 8N1 frames from a single-bit signal handle + bit index."""

    def __init__(self, sig, bit, baud, parity=None):
        self.sig, self.bit, self.baud = sig, bit, baud
        self.parity = parity              # None, "even" or "odd"
        self.bytes = []
        self.framing_errors = 0
        self.parity_errors = 0

    def _level(self):
        return (int(self.sig.value) >> self.bit) & 1

    async def run(self):
        t = bit_ns(self.baud)
        while True:
            # wait for a start bit (high -> low)
            while self._level() == 0:
                await _wait_ns(t / 16)
            while self._level() == 1:
                await _wait_ns(t / 16)
            await _wait_ns(t * 1.5 - t / 32)
            v = 0
            for i in range(8):
                v |= self._level() << i
                await _wait_ns(t)
            if self.parity is not None:
                if self._level() != parity_bit(v, self.parity):
                    self.parity_errors += 1
                await _wait_ns(t)
            if self._level() != 1:
                self.framing_errors += 1
            else:
                self.bytes.append(v)


def parity_bit(byte, parity):
    """The parity bit that makes the number of 1s even ("even") or odd."""
    p = bin(byte & 0xFF).count("1") & 1
    return p if parity == "even" else 1 - p


async def uart_send(set_level, baud, byte, stop_ok=True, parity=None, bad_parity=False):
    """Drive one 8N1 frame (8E1 / 8O1 with parity="even" / "odd"; bad_parity
    sends the wrong parity bit). set_level(0/1) drives the line."""
    t = bit_ns(baud)
    set_level(0)
    await _wait_ns(t)
    for i in range(8):
        set_level((byte >> i) & 1)
        await _wait_ns(t)
    if parity is not None:
        set_level(parity_bit(byte, parity) ^ (1 if bad_parity else 0))
        await _wait_ns(t)
    set_level(1 if stop_ok else 0)
    await _wait_ns(t)
    set_level(1)
