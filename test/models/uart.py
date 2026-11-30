"""Independent UART models, written from the 8N1 definition, not from the
REFLEX programs: a receiver that decodes a line and a transmitter that drives
one. Timing comes from the nominal baud rate in nanoseconds."""

from cocotb.triggers import Timer, FallingEdge, First


def bit_ns(baud):
    return 1e9 / baud


async def _wait_ns(ns):
    await Timer(round(ns * 1000), unit="ps")


class UartRx:
    """Decode 8N1 frames from a single-bit signal handle + bit index."""

    def __init__(self, sig, bit, baud):
        self.sig, self.bit, self.baud = sig, bit, baud
        self.bytes = []
        self.framing_errors = 0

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
            if self._level() != 1:
                self.framing_errors += 1
            else:
                self.bytes.append(v)


async def uart_send(set_level, baud, byte, stop_ok=True):
    """Drive one 8N1 frame. set_level(0/1) drives the line."""
    t = bit_ns(baud)
    set_level(0)
    await _wait_ns(t)
    for i in range(8):
        set_level((byte >> i) & 1)
        await _wait_ns(t)
    set_level(1 if stop_ok else 0)
    await _wait_ns(t)
    set_level(1)
