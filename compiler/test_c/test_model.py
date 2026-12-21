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


# ------------------------------------------------- HDLC flags on lane RX
FLAG = [0, 1, 1, 1, 1, 1, 1, 0]


def fcs16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    f = crc ^ 0xFFFF
    return list(data) + [f & 0xFF, f >> 8]


def stuffed(data):
    out, ones = [], 0
    for b in data:
        for i in range(8):
            v = (b >> i) & 1
            out.append(v)
            ones = ones + 1 if v else 0
            if ones == 5:
                out.append(0)
                ones = 0
    return out


def run_lane_rx(bits, period=4):
    """The model's lane alone, receiving `bits` (NRZ, LSB first, HDLC flags
    after five ones, CRC-16/X.25). Returns what it reported, in order:
    ('byte', b), ('flag', crc ok), ('abort',)."""
    from reflex_c.model import Lane
    cfg = I.lane_cfg_word(code=I.LC_NRZ, stuff=I.LS_FLAGS, stuff_n=5, lsb=1,
                          crc_width=16, crc_refl=1)
    args = (cfg, period, 0x8408, 0xFFFF, 0xF0B8, 0)
    ln, out = Lane(), []
    ln.step(*args, True, I.L_RX, False, True, 0, 1)
    ln.commit()
    for v in [1] * 3 + bits + [1] * 3:
        for _ in range(period):
            _, push, byte, ev = ln.step(*args, False, 0, False, True, 0, v)
            ln.commit()
            if push:
                out.append(("byte", byte))
            if ev[2]:
                out.append(("flag", ln.crc_ok(cfg, 0xF0B8)))
            if ev[3]:
                out.append(("abort",))
    return out


def frames(events):
    """Frames between flags: (bytes, crc ok at the closing flag), skipping
    empty ones; an abort drops the frame in progress."""
    got, cur = [], []
    for e in events:
        if e[0] == "byte":
            cur.append(e[1])
        elif e[0] == "flag":
            if cur:
                got.append((cur, e[1]))
            cur = []
        else:
            cur = []
    return got


def test_lane_hdlc_flags_in_the_model():
    a, b = fcs16([0x01, 0x13, 0xF8]), fcs16([0xFF, 0x7E, 0x00])
    # a frame whose FCS ends in five 1s: a stuffed 0, then the flag
    tail = next(fcs16([0x10, k]) for k in range(256)
                if stuffed(fcs16([0x10, k]))[-6:] == [1] * 5 + [0])
    bad = fcs16([0x55, 0xAA])
    bad[-1] ^= 0x10
    bits = (FLAG + stuffed(a) + FLAG + stuffed(b) + FLAG + FLAG + FLAG        # shared, idle
            + stuffed([0x12, 0x34]) + [1] * 7 + [1] * 8                     # an abort, idle
            + FLAG + stuffed(tail) + FLAG + stuffed(bad) + FLAG)
    assert stuffed(tail)[-1] == 0 and stuffed(tail)[-6:-1] == [1] * 5
    ev = run_lane_rx(bits)
    assert frames(ev) == [(a, 1), (b, 1), (tail, 1), (bad, 0)], frames(ev)
    assert ev.count(("abort",)) == 1           # 15 ones in a row: one abort, not two
    # nothing between a flag and the next frame's first byte
    assert all(not (ev[k][0] == "flag" and ev[k + 1] == ("byte", 0x7E))
               for k in range(len(ev) - 1))


def test_parity_bit_in_the_model():
    """Shifting from a pin counts the bit shifted in; shifting a constant in
    counts the bit shifted out; a counter load clears the bit first."""
    m = Model()
    m.msb_first = 0
    m.sr, m.cnt, m.par = 0xA5, 3, 1

    def ex(**kw):
        f = I.unpack(I.pack(**kw))
        n, x = __import__("reflex_c.model", fromlist=["_Next"])._Next(m), type("W", (), {})()
        x.step_p = False
        m._exec_data(n, x, f)
        for k, v in vars(n).items():
            if k != "_cur":
                setattr(m, k, v)

    ex(cnt_op=I.C_LOAD8)                                   # clear
    assert m.par == 0
    m.snap = 1                                             # pin 0 high
    ex(data_op=I.D_SHIFT, smp_src=0)                       # a 1 shifted in
    ex(data_op=I.D_SHIFT, smp_src=0)
    ex(data_op=I.D_SHIFT, smp_src=0)
    assert m.par == 1                                      # three 1s
    m.sr = 0b1011
    ex(cnt_op=I.C_LOAD8, data_op=I.D_SHIFT, smp_src=I.SMP_ONE)   # clear, then bit 0 (a 1) out
    assert m.par == 1
    for _ in range(3):
        ex(data_op=I.D_SHIFT, smp_src=I.SMP_ONE)           # 1, 0, 1 out
    assert m.par == 1                                      # 0b1011 has three 1s
