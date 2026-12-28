"""Shared cocotb bench for REFLEX: clock/reset, host port driver, lockstep.

Every test that uses Bench runs the RTL (or gate netlist) in lockstep with the
Python reference model: at every rising clock edge the chip's outputs are
compared with the model's, then the model is stepped with the chip's inputs.
Set REFLEX_LOCKSTEP=0 to switch the comparison off (faster, less checking).
Set REFLEX_CLOCK_MHZ (e.g. 40) to run the chip at another clock: the bench
clock changes and every program loaded with program() is compiled for it.
Set REFLEX_SIGROK=1 to record the pins and check the bus traffic with sigrok's
decoders where a test calls b.sigrok() (see sigrok.py).
"""

import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compiler"))
sys.path.insert(0, str(ROOT))

from reflex_c import isa as I  # noqa: E402
from reflex_c.model import Model  # noqa: E402
import fcov  # noqa: E402
import sigrok as SR  # noqa: E402

CLOCK_MHZ = os.environ.get("REFLEX_CLOCK_MHZ")
# 60 MHz is 16666 ps (60.002 MHz): cocotb needs an even number of 1 ps steps
CLK_PS = 16666 if not CLOCK_MHZ else 2 * round(1e6 / float(CLOCK_MHZ) / 2)
CLOCK_HZ = float(CLOCK_MHZ) * 1e6 if CLOCK_MHZ else 60e6   # what tests convert cycles with
TCK_HALF = 4          # clk cycles per TCK half period

# ui_in bit positions
TCK, TMS, TDI = 0, 1, 2


class Bench:
    _active = None            # the bench whose monitor is running

    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk
        self.model = Model()
        self.lockstep = os.environ.get("REFLEX_LOCKSTEP", "1") != "0"
        self.ui = 0b010           # TMS idles high
        self.ext_low = 0
        self.cycles = 0
        self.fired = []           # (cycle, state, rule) from the model
        self.record_fired = False
        self._mon = None
        self.fcov = fcov.get()    # functional coverage, when REFLEX_FCOV is set
        self.cap = bytearray() if SR.ENABLED else None   # pins, 4 bytes a cycle

    # ------------------------------------------------------------- plumbing
    def _apply(self):
        self.dut.ui_raw.value = self.ui
        self.dut.ext_low.value = self.ext_low

    def set_in(self, idx, val):
        """Drive protocol input in[idx] (ui_in[3+idx])."""
        bit = 1 << (3 + idx)
        self.ui = (self.ui | bit) if val else (self.ui & ~bit)
        self.dut.ui_raw.value = self.ui

    def pull(self, ch, low):
        """Pull uio line ch low (True) or let it go (False)."""
        bit = 1 << ch
        self.ext_low = (self.ext_low | bit) if low else (self.ext_low & ~bit)
        self.dut.ext_low.value = self.ext_low

    def line(self, ch):
        return (int(self.dut.uio_line.value) >> ch) & 1

    def out(self, idx):
        """Protocol output out[idx] (uo_out[3+idx])."""
        return (int(self.dut.uo_out.value) >> (3 + idx)) & 1

    @property
    def evt(self):
        return (int(self.dut.uo_out.value) >> 1) & 1

    @property
    def error(self):
        return (int(self.dut.uo_out.value) >> 2) & 1

    async def start(self):
        if Bench._active is not None:        # a test may restart the chip
            Bench._active._mon.cancel()
            Bench._active._clk_task.cancel()
        Bench._active = self
        self._clk_task = cocotb.start_soon(Clock(self.clk, CLK_PS, unit="ps").start())
        self.dut.ena.value = 1
        self._apply()
        self.dut.rst_n.value = 0
        await ClockCycles(self.clk, 5)
        self.dut.rst_n.value = 1
        self.model.reset()
        # no clock edge may pass between releasing reset and the first model step
        self._mon = cocotb.start_soon(self._monitor())
        await ClockCycles(self.clk, 3)

    async def _monitor(self):
        dut, m = self.dut, self.model
        while True:
            await RisingEdge(self.clk)
            self.cycles += 1
            if self.cap is not None:
                self.cap += bytes((int(dut.uio_line.value), int(dut.ui_raw.value),
                                   int(dut.uo_out.value), 0))
            if self.lockstep:
                got = (int(dut.uo_out.value), int(dut.uio_out.value), int(dut.uio_oe.value))
                exp = (m.uo_out, m.uio_out, m.uio_oe)
                assert got == exp, (
                    f"lockstep mismatch at cycle {self.cycles}: "
                    f"chip uo_out={got[0]:08b} uio_out={got[1]:08b} uio_oe={got[2]:08b}, "
                    f"model uo_out={exp[0]:08b} uio_out={exp[1]:08b} uio_oe={exp[2]:08b} "
                    f"(model state {m.state}, phase {m.phase}, host bit {m.bitcnt}, "
                    f"last read addr {m.shin & 0x7F if m.bitcnt >= 8 else None})")
            m.step(int(dut.ui_in.value), int(dut.uio_in.value))
            if self.fcov is not None:
                self.fcov.sample(m)
            if self.record_fired and m.fired is not None:
                self.fired.append((self.cycles,) + m.fired)

    # ------------------------------------------------------------ host port
    def _host(self, tck=None, tms=None, tdi=None):
        for bit, v in ((TCK, tck), (TMS, tms), (TDI, tdi)):
            if v is not None:
                self.ui = (self.ui | (1 << bit)) if v else (self.ui & ~(1 << bit))
        self.dut.ui_raw.value = self.ui

    async def _frame(self, bits_out, n_in=0):
        await RisingEdge(self.clk)
        self._host(tck=0, tms=0)
        await ClockCycles(self.clk, TCK_HALF)
        for b in bits_out:
            self._host(tck=0, tdi=b)
            await ClockCycles(self.clk, TCK_HALF)
            self._host(tck=1)
            await ClockCycles(self.clk, TCK_HALF)
        val = 0
        for _ in range(n_in):
            self._host(tck=0, tdi=0)
            await ClockCycles(self.clk, TCK_HALF)
            val = (val << 1) | (int(self.dut.uo_out.value) & 1)
            self._host(tck=1)
            await ClockCycles(self.clk, TCK_HALF)
        self._host(tck=0)
        await ClockCycles(self.clk, 2)
        self._host(tms=1)
        await ClockCycles(self.clk, TCK_HALF)
        return val

    async def csr_write(self, addr, data):
        word = (1 << 39) | ((addr & 0x7F) << 32) | (data & 0xFFFFFFFF)
        await self._frame([(word >> i) & 1 for i in range(39, -1, -1)])

    async def csr_read(self, addr):
        cmd = addr & 0x7F
        return await self._frame([(cmd >> i) & 1 for i in range(7, -1, -1)], 32)

    async def load(self, image, run=True):
        """Load a compiled program image (list of (addr, data) CSR writes)."""
        for addr, data in image.csr_writes(run=run):
            await self.csr_write(addr, data)

    async def run(self):
        """Start a program that was loaded with run=False."""
        await self.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_INIT)

    async def go(self):
        await self.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_GO)

    async def tx_push(self, *data, last=True):
        """Push bytes into the TX FIFO. With last=True (the default) the final
        byte is tagged as the end of a message; last=False leaves the message
        open, as a host that is still producing it would."""
        for k, b in enumerate(data):
            tag = I.FIFO_LAST if (last and k == len(data) - 1) else 0
            await self.csr_write(I.CSR_TX_FIFO, b | tag)

    async def fbuf_write(self, addr, data):
        """Write bytes into the frame buffer from 'addr' (auto-increment, wraps at 1 KB)."""
        await self.csr_write(I.CSR_FBUF_ADDR, addr)
        for v in data:
            await self.csr_write(I.CSR_FBUF_DATA, v)

    async def fbuf_read(self, addr, n):
        await self.csr_write(I.CSR_FBUF_ADDR, addr)
        return [(await self.csr_read(I.CSR_FBUF_DATA)) & 0xFF for _ in range(n)]

    async def stream(self, cmd, slots):
        """One streaming frame: the command byte, then one 10-TCK slot per entry
        of 'slots'. Each entry is None (an idle slot) or (byte, last). 'slots'
        may instead be a function: it is given the TDO words so far and returns
        the next slot, or raises StopIteration to end the frame. Returns,
        per slot, what TDO carried: the 10-bit {valid, last, byte} word in an
        RX or duplex stream, and the tx_full level (sampled at the slot's last
        bit) in a TX stream."""
        await RisingEdge(self.clk)
        self._host(tck=0, tms=0)
        await ClockCycles(self.clk, TCK_HALF)
        for i in range(7, -1, -1):
            self._host(tck=0, tdi=(cmd >> i) & 1)
            await ClockCycles(self.clk, TCK_HALF)
            self._host(tck=1)
            await ClockCycles(self.clk, TCK_HALF)
        out = []
        source = slots if callable(slots) else iter(slots).__next__
        while True:
            try:
                slot = source(out) if callable(slots) else source()
            except StopIteration:
                break
            word = 0 if slot is None else (0x200 | (0x100 if slot[1] else 0) | (slot[0] & 0xFF))
            got = 0
            for i in range(I.STREAM_SLOT - 1, -1, -1):
                self._host(tck=0, tdi=(word >> i) & 1)
                await ClockCycles(self.clk, TCK_HALF)
                got = (got << 1) | (int(self.dut.uo_out.value) & 1)
                self._host(tck=1)
                await ClockCycles(self.clk, TCK_HALF)
            out.append(got & 1 if cmd == I.STREAM_TX else got)
        self._host(tck=0)
        await ClockCycles(self.clk, 2)
        self._host(tms=1)
        await ClockCycles(self.clk, TCK_HALF)
        return out

    async def rx_pop(self):
        v = await self.csr_read(I.CSR_RX_FIFO)
        return (v & 0xFF) if v & 0x100 else None

    async def rx_drain(self):
        out = []
        while True:
            v = await self.rx_pop()
            if v is None:
                return out
            out.append(v)

    async def status(self):
        v = await self.csr_read(I.CSR_STATUS)
        return {"state": v & 0x3F, "phase": (v >> 6) & 3, "run": (v >> 8) & 1,
                "tx_empty": (v >> 9) & 1, "tx_full": (v >> 10) & 1,
                "rx_empty": (v >> 11) & 1, "rx_full": (v >> 12) & 1,
                "evt": (v >> 13) & 1, "err": (v >> 14) & 1,
                "cnt": (v >> 16) & 0xFF, "sr": (v >> 24) & 0xFF}

    async def errors(self):
        return (await self.csr_read(I.CSR_ERROR)) & I.ERR_ALL

    async def clear_flags(self):
        await self.csr_write(I.CSR_ERROR, I.ERR_ALL | I.EVT_CLEAR)

    async def cycles_wait(self, n):
        await ClockCycles(self.clk, n)

    def sigrok(self, decoder, pins, ann, expect, options=None, stack=(),
               parse=lambda t: int(t, 16), since=0, until=None, combine=None):
        """With REFLEX_SIGROK set: decode the pins recorded from cycle `since`
        (to cycle `until`, if given)
        with sigrok's `decoder` (pins: decoder channel -> pin name, e.g.
        {"rx": "out0"}; options and stacked decoders as sigrok-cli takes them;
        ann: the -A filter) and assert that the decoded values, each passed
        through parse (and the list through combine, if given), equal
        expect. Returns them; does nothing otherwise."""
        if self.cap is None:
            return None
        SR.count += 1
        tag = f"{os.environ.get('COCOTB_TEST_MODULES', 'test')}_{SR.count}_{decoder}"
        end = None if until is None else 4 * until
        texts, path, cmd = SR.decode(bytes(self.cap[4 * since:end]), CLOCK_HZ, decoder,
                                     pins, ann, options, stack, tag)
        try:
            got = [parse(t) for t in texts] if parse else texts
            if combine:
                got = combine(got)
        except (ValueError, KeyError):
            got = texts
        assert got == list(expect), (
            f"sigrok {decoder} read {got}, the test expected {list(expect)}; "
            f"capture kept: {cmd}")
        path.unlink()
        self.dut._log.info(f"sigrok {'/'.join([decoder] + [n for n, _ in stack])} "
                           f"({ann}): {len(got)} items agree")
        return got

    async def wait_evt(self, timeout=2_000_000):
        for _ in range(timeout):
            await RisingEdge(self.clk)
            if self.evt:
                return
        raise AssertionError("timed out waiting for EVT")


# ------------------------------------------------------------------ helpers
import re  # noqa: E402

from reflex_c import compile_text  # noqa: E402

PROGRAMS = ROOT / "programs"


def program(name, consts=None, subs=()):
    """Compile programs/<name>, optionally with constants replaced (the same
    program at another speed) or text substituted (e.g. swapped clock edges)."""
    src = (PROGRAMS / name).read_text()
    if CLOCK_MHZ and not any(a.startswith("clock") for a, _ in subs):
        src, n = re.subn(r"(?m)^clock\s+\S+", f"clock {CLOCK_MHZ}MHz", src)
        assert n == 1, f"no clock line in {name}"
    for cname, value in (consts or {}).items():
        src, n = re.subn(rf"(?m)^const\s+{cname}\s*=.*$", f"const {cname} = {value}", src)
        assert n == 1, f"constant {cname} not found in {name}"
    for a, b in subs:
        assert a in src, f"'{a}' not found in {name}"
        src = src.replace(a, b)
    return compile_text(src, name)


def swap_edges():
    """Substitutions that swap 'sclk rise' and 'sclk fall'."""
    return (("sclk rise", "sclk @@"), ("sclk fall", "sclk rise"), ("sclk @@", "sclk fall"))


def bit(sig, n):
    return (int(sig.value) >> n) & 1


async def until(cond, us=2000):
    """Wait, in 1 us steps, until cond() holds; fail after `us` microseconds."""
    for _ in range(us):
        if cond():
            return
        await Timer(1, unit="us")
    raise AssertionError("timed out")
