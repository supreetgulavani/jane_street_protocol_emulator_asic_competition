"""############################################################
# Filename: test_model.py
# Description:  Reference-model tests that need no simulator:
#               load a compiled program through the model's own 
#               host pins and watch its outputs
#
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

from pathlib import Path

from reflex_c import Model, compile_file, isa as I

PROGRAMS = Path(__file__).resolve().parents[2] / "programs"


class Host:
    """Bit-bangs the loader pins of a Model"""

    def __init__(self, model):
        self.m = model
        self.ui = 0b010
        self.trace = []

    def clock(self, n=1):
        for _ in range(n):
            self.m.step(self.ui, 0xFF)
            self.trace.append(self.m.uo_out)

    def _pins(self, tck=None, tms=None, tdi=None):
        for b, v in ((0, tck), (1, tms), (2, tdi)):
            if v is not None:
                self.ui = (self.ui | (1 << b)) if v else (self.ui & ~(1 << b))

    def write(self, addr, data):
        word = (1 << 39) | (addr << 32) | data
        self._pins(tck=0, tms=0)
        self.clock(4)
        for i in range(39, -1, -1):
            self._pins(tck=0, tdi=(word >> i) & 1)
            self.clock(4)
            self._pins(tck=1)
            self.clock(4)
        self._pins(tck=0)
        self.clock(2)
        self._pins(tms=1)
        self.clock(4)

    def read(self, addr):
        self._pins(tck=0, tms=0)
        self.clock(4)
        v = 0
        for i in range(39, -1, -1):
            self._pins(tck=0, tdi=(addr >> (i - 32)) & 1 if i >= 32 else 0)
            self.clock(4)
            if i < 32:
                v = (v << 1) | (self.m.uo_out & 1)
            self._pins(tck=1)
            self.clock(4)
        self._pins(tck=0)
        self.clock(2)
        self._pins(tms=1)
        self.clock(4)
        return v


def test_id_and_rule_readback():
    h = Host(Model())
    assert h.read(I.CSR_ID) == I.ID_VALUE
    h.write(I.CSR_RULE_ADDR, 9)
    h.write(I.CSR_RULE_LO, 0x89ABCDEF)
    h.write(I.CSR_RULE_HI, 0x01234567)
    assert h.m.mem[9] == 0x0123456789ABCDEF
    h.write(I.CSR_RULE_ADDR, 9 | (1 << 31))
    assert (h.read(I.CSR_RULE_HI) << 32) | h.read(I.CSR_RULE_LO) == 0x0123456789ABCDEF


def test_uart_tx_waveform_from_the_model():
    img = compile_file(PROGRAMS / "uart_tx.rfx")
    bit = img.consts[0]
    h = Host(Model())
    for addr, data in img.csr_writes():
        h.write(addr, data)
    start = len(h.trace)
    h.write(I.CSR_TX_FIFO, 0xA3)
    h.clock(bit * 11)
    tx = [(v >> 3) & 1 for v in h.trace[start:]]
    t0 = tx.index(0)                              # start bit
    frame = [tx[t0 + bit * k + bit // 2] for k in range(10)]
    assert frame[0] == 0 and frame[9] == 1
    assert sum(b << i for i, b in enumerate(frame[1:9])) == 0xA3
    # every edge sits exactly on a bit boundary: timing is in cycles, exactly
    edges = [i - t0 for i in range(t0, len(tx)) if tx[i] != tx[i - 1]]
    assert all(e % bit == 0 for e in edges), edges
    assert h.m.evt == 1 and h.m.err == 0
