"""Compiles a .rfx rule program into a checked, encoded image.

Stages: parse, check (timing and resource limits), encode, emit.

Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
Last change: 12/21/2026
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import isa as I



# the serial lane's registers, in the order a lane program writes them
LANE_CSRS = (I.CSR_LANE_CFG, I.CSR_LANE_BIT, I.CSR_CRC_POLY, I.CSR_CRC_INIT,
             I.CSR_CRC_RESIDUE, I.CSR_LANE_SYNC)

class CompileError(Exception):
    """A program the compiler refuses. str() is the full diagnostic."""


@dataclass
class Pin:
    name: str
    kind: str            # "uio" | "in" | "out"
    idx: int
    od: bool = False
    idle: str = "z"      # "0" | "1" | "z"
    filter: bool = False # glitch filter: a level must hold 4 samples
    invert: bool = False # PIN_INV: the line is inverted at the pad, both ways
    line: int = 0

    @property
    def in_idx(self):    # index as trigger / qualifier / sample source
        return self.idx if self.kind == "uio" else 8 + self.idx

    @property
    def out_idx(self):   # index as output channel
        return self.idx if self.kind == "uio" else 8 + self.idx


@dataclass
class Rule:
    line: int
    text: str
    f: dict = field(default_factory=dict)       # encoded fields except next
    next_name: str = None
    alt_name: str = None
    const_val: int = None                       # value wanted (cycles for a timer)
    table_val: int = None                       # value in the constant table (scaled)
    const_uses: int = 0                         # actions in the rule that use it
    const_name: str = None
    timer_load: str = None                      # "A"/"B" when loaded from a constant
    gap: float = None                           # seconds, after a rule in the same state
    entry_gap: float = None                     # seconds, after the rule that entered the state
    deadline: float = None                      # seconds
    trigger_is_pin_event: bool = False
    trigger_pin: object = None                  # Pin, for pin triggers
    worst_cycles: int = None
    worst_path: str = ""
    assumes: list = field(default_factory=list)  # timing assumptions, for the listing
    call_name: str = None                       # 'call SUB': the subroutine
    cont: str = None                            # ... and where it returns to
    cont2: str = None                           # ... its second exit ('return2')
    is_ret: bool = False                        # '-> return' (| cond -> return2)

    def targets(self):
        """States this rule goes to directly (a return goes back to a caller)."""
        if self.is_ret:
            return []
        if self.call_name is not None:
            return [self.call_name]
        return [n for n in (self.next_name, self.alt_name) if n is not None]


@dataclass
class State:
    name: str
    line: int
    rules: list = field(default_factory=list)


class Image:
    """A compiled program."""

    def __init__(self):
        self.source = ""
        self.clock_hz = 0
        self.msb_first = True
        self.words = []          # 4 words per state, state 0 first
        self.consts = []         # values, table order
        self.const_names = []
        self.cfg = 0
        self.filter = 0          # FILTER register: glitch filter per input pin
        self.lane_writes = []    # (csr, data) for the serial lane, if the program has one
        self.pass_cfg = 0        # PASS register: pin-to-pin routes
        self.tscale = 0          # TIMER_SCALE: {measure, B, A} shifts
        self.pin_inv = 0         # PIN_INV: [12:0] inputs, [28:16] outputs inverted
        self.match = 0
        self.mask = 0
        self.states = []         # State objects (for listing / tests)
        self.pins = {}
        self.warnings = []
        self.timing = []         # human-readable timing facts

    # outputs
    def csr_writes(self, run=True):
        """The program as (csr address, data) writes, in load order.

        A load replaces whatever program ran before it, without a reset: it
        writes every register a program depends on, the lane's as zeros when
        this program has no lane, and takes the lane off the frame buffer
        (FBUF_TX, FBUF_RX), which the host sets again after the load if this
        program uses it. START is left alone: the host sets it to pick one of
        two programs in the rule memory (docs/datasheet.md, section 7)."""
        lane = self.lane_writes or [(a, 0) for a in LANE_CSRS]
        w = [(I.CSR_CTRL, I.CTRL_SRST),
             (I.CSR_CHAN_CFG, self.cfg),
             (I.CSR_FILTER, self.filter),
             (I.CSR_PASS, self.pass_cfg),
             (I.CSR_TIMER_SCALE, self.tscale),
             (I.CSR_PIN_INV, self.pin_inv),
             *lane,
             (I.CSR_FBUF_TX, 0),
             (I.CSR_FBUF_RX, 0),
             (I.CSR_MATCH, self.match | (self.mask << 8))]
        if self.consts:
            w.append((I.CSR_CONST_ADDR, 0))
            w += [(I.CSR_CONST_DATA, c) for c in self.consts]
        w.append((I.CSR_RULE_ADDR, 0))
        for word in self.words:
            w.append((I.CSR_RULE_LO, word & 0xFFFFFFFF))
            w.append((I.CSR_RULE_HI, word >> 32))
        if run:
            w.append((I.CSR_CTRL, I.CTRL_RUN | I.CTRL_INIT))
        return w

    def hex(self):
        """Rule memory image for $readmemh, one 64-bit word per line."""
        words = self.words + [0] * (I.N_RULES - len(self.words))
        return "".join(f"{w:016x}\n" for w in words)

    def loader_bytes(self, run=True):
        """Byte stream for the serial loader: 5 bytes per write frame."""
        out = bytearray()
        for addr, data in self.csr_writes(run):
            out += bytes([0x80 | addr]) + data.to_bytes(4, "big")
        return bytes(out)

    def to_json(self):
        return json.dumps({
            "source": self.source, "clock_hz": self.clock_hz,
            "msb_first": self.msb_first,
            "states": {s.name: self.state_num[s.name] for s in self.states},
            "consts": dict(zip(self.const_names, self.consts)),
            "cfg": self.cfg, "filter": self.filter, "match": self.match, "mask": self.mask,
            "timer_scale": self.tscale, "pin_inv": self.pin_inv,
            "words": [f"{w:016x}" for w in self.words],
            "csr_writes": [[a, d] for a, d in self.csr_writes()],
            "warnings": self.warnings,
        }, indent=2) + "\n"

    def listing(self):
        """The human-readable .lst: every rule with its address, word and timing."""
        T = 1e9 / self.clock_hz
        L = [f"REFLEX listing for {self.source}",
             f"clock {self.clock_hz / 1e6:g} MHz ({T:g} ns per cycle), "
             f"bit order {'MSB' if self.msb_first else 'LSB'} first",
             f"{len(self.states)} of {I.N_STATES} states, "
             f"{len(self.consts)} of {I.N_CONST} constants", "",
             "Pins"]
        for p in self.pins.values():
            mode = "" if p.kind != "uio" else (" open-drain" if p.od else " push-pull")
            idle = "" if p.kind == "in" else f" idle {p.idle}"
            filt = " filter" if p.filter else ""
            inv = " invert" if p.invert else ""
            L.append(f"  {p.name:<10} {p.kind}[{p.idx}]{mode}{idle}{filt}{inv}")
        L += ["", "Constants"]
        for i, (n, v) in enumerate(zip(self.const_names, self.consts)):
            L.append(f"  [{i:2d}] {n:<28} = {v:6d}")
        L += ["", "Timing"] + [f"  {t}" for t in self.timing]
        L += ["", "Rules  (addr  word  source)"]
        for st in sorted(self.states, key=lambda st: self.state_num[st.name]):
            si = self.state_num[st.name]
            L.append(f"state {si} {st.name}")
            for ri in range(I.RULES_PER_STATE):
                word = self.words[si * 4 + ri]
                if ri < len(st.rules):
                    r = st.rules[ri]
                    L.append(f"  {si * 4 + ri:3d}  {word:016x}  {r.text}")
                    if r.worst_cycles is not None:
                        d = (f", deadline {r.deadline * 1e9:g} ns: OK"
                             if r.deadline is not None else "")
                        L.append(f"       reaction <= {r.worst_cycles} cycles "
                                 f"({r.worst_cycles * T:g} ns){d}  [{r.worst_path}]")
                    elif r.worst_path:
                        L.append(f"       reaction {r.worst_path}")
                    for a in r.assumes:
                        L.append(f"       assumes: {a}")
                else:
                    L.append(f"  {si * 4 + ri:3d}  {word:016x}  (unused)")
        if self.warnings:
            L += ["", "Warnings"] + [f"  {w}" for w in self.warnings]
        return "\n".join(L) + "\n"

    def write_all(self, outdir, stem=None):
        """Write .hex, .bin, .lst and .json for this image into outdir."""
        outdir = Path(outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        stem = stem or Path(self.source).stem
        (outdir / f"{stem}.hex").write_text(self.hex())
        (outdir / f"{stem}.bin").write_bytes(self.loader_bytes())
        (outdir / f"{stem}.lst").write_text(self.listing())
        (outdir / f"{stem}.json").write_text(self.to_json())


# ============================================================== front end ===

_UNITS = {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0}
_FREQ = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "baud": 1.0}
_NUM = r"(\d+(?:\.\d+)?)"
# a time constant further than this from its written time, after rounding to
# whole cycles (and to the timer scale), gets a warning: UART allows about
# 2% per side, so 1% is a margin that still leaves room for the other end
RATE_WARN_PCT = 1.0


def _parse_time(text):
    """'<num><unit>' -> seconds, or None if it is not a physical quantity."""
    m = re.fullmatch(_NUM + r"\s*([a-zA-Z]+)", text.strip())
    if not m:
        return None
    val, unit = float(m.group(1)), m.group(2).lower()
    if unit in _UNITS:
        return val * _UNITS[unit]
    if unit in _FREQ:
        if val == 0:
            return None
        return 1.0 / (val * _FREQ[unit])
    return None


def _is_event(f):
    """The trigger is a latched event (fires once per occurrence), not a level."""
    if f["src"] >= I.SRC_PIN0:
        return f["evt"] in (I.EVT_RISE, I.EVT_FALL)
    return f["evt"] == I.EVT_RISE and f["src"] in (
        I.SRC_TMRA, I.SRC_TMRB, I.SRC_GO, I.SRC_LANE_DONE, I.SRC_LANE_BYTE,
        I.SRC_LANE_END, I.SRC_LANE_ERR)


def _may_coincide(a, b):
    """Rules a and b of one state can both match in the same armed cycle.
    Not when they share the trigger (one event, one of them fires) or their
    conditions exclude each other."""
    if a["src"] == I.SRC_NEVER or (a["src"], a["evt"]) == (b["src"], b["evt"]):
        return False
    if (a["qual_en"] and b["qual_en"] and a["qual_src"] == b["qual_src"]
            and a["qual_lvl"] != b["qual_lvl"]):
        return False
    return {a["tmr_cond"], b["tmr_cond"]} != {I.TC_A_ELAPSED, I.TC_A_RUNNING}


def _parse_int(text):
    try:
        return int(text.strip(), 0)
    except ValueError:
        return None


class _Compiler:
    def __init__(self, text, source):
        self.text = text
        self.source = source
        self.clock_hz = None
        self.msb_first = True
        self.consts = {}         # name -> (value, line, is_time)
        self.slot_consts = set() # constants declared as 'slot <addr> [len <n>]'
        self.const_secs = {}     # name -> the time written, for time constants
        self.pins = {}
        self.match = 0
        self.mask = 0
        self.states = []
        self.warnings = []
        self.timing = []
        self.lane = None         # the 'lane' line, parsed
        self.passes = []         # 'pass SRC -> DST' lines: (src pin, dst pin, line)
        self.scale = {"A": None, "B": None, "measure": 0}   # declared shifts
        self.line = 0

    # ------------------------------------------------------------ helpers
    def err(self, msg, line=None):
        raise CompileError(f"{self.source}:{line or self.line}: error: {msg}")

    def warn(self, msg, line=None):
        self.warnings.append(f"{self.source}:{line or self.line}: warning: {msg}")

    def cycles(self, seconds, what):
        if self.clock_hz is None:
            self.err("'clock' must be declared before any time value")
        c = round(seconds * self.clock_hz)
        return c

    def const_value(self, expr, what):
        """Evaluate '<quantity> [*|/ k]' to an integer (cycles or raw)."""
        m = re.fullmatch(r"(.+?)\s*([*/])\s*" + _NUM, expr.strip())
        scale = 1.0
        base = expr.strip()
        if m:
            base = m.group(1)
            k = float(m.group(3))
            if k == 0:
                self.err(f"division by zero in {what}")
            scale = k if m.group(2) == "*" else 1.0 / k
        ms = re.fullmatch(r"slot\s+(\S+)(?:\s+len\s+(\S+))?", base)
        if ms and not m:
            # a frame-buffer slot for 'lane tx from' / 'lane rx into': {len[4:0], addr[10:0]}
            a = _parse_int(ms.group(1))
            ln = _parse_int(ms.group(2)) if ms.group(2) else 0
            if a is None or not 0 <= a < I.FBUF_SIZE:
                self.err(f"{what}: slot address must be 0 to {I.FBUF_SIZE - 1}")
            if ln is None or not 0 <= ln <= 31:
                self.err(f"{what}: slot length must be 0 to 31 bytes")
            return (ln << 11) | a, False, None
        t = _parse_time(base)
        if t is not None:
            return self.cycles(t * scale, what), True, t * scale
        m2 = re.fullmatch(_NUM + r"\s*cycles?", base)
        if m2:
            return round(float(m2.group(1)) * scale), True, None
        v = _parse_int(base)
        if v is not None:
            return round(v * scale), False, None
        if base in self.consts:
            v, _, is_time = self.consts[base]
            return round(v * scale), is_time, None
        self.err(f"cannot understand value '{expr}' for {what}")

    def pin(self, name):
        if name not in self.pins:
            self.err(f"unknown pin '{name}'")
        return self.pins[name]

    # parse
    def parse(self):
        cur = None
        buf = ""
        for n, raw in enumerate(self.text.splitlines(), 1):
            self.line = n
            line = raw.split("#", 1)[0].rstrip()
            if buf:
                line = buf + " " + line.strip()
                buf = ""
            if line.endswith("\\"):
                buf = line[:-1]
                continue
            if not line.strip():
                continue
            s = line.strip()
            if m := re.fullmatch(r"clock\s+(.+)", s):
                t = _parse_time(m.group(1))
                if t is None:
                    self.err("clock needs a frequency, e.g. 'clock 50MHz'")
                self.clock_hz = round(1.0 / t)
            elif m := re.fullmatch(r"(timer\s+[AB]|measure)\s+scale\s+(\S+)", s):
                self.parse_scale(m.group(1).split()[-1], m.group(2))
            elif m := re.fullmatch(r"bitorder\s+(msb|lsb)", s):
                self.msb_first = m.group(1) == "msb"
            elif m := re.fullmatch(r"const\s+(\w+)\s*=\s*(.+)", s):
                if m.group(1) in self.consts:
                    self.err(f"constant '{m.group(1)}' defined twice")
                v, is_time, secs = self.const_value(m.group(2), f"constant {m.group(1)}")
                # a time may be longer than 16 bits: a timer scale fits it later
                if not 0 <= v <= (I.MAX_TIMER if is_time else 0xFFFF):
                    self.err(f"constant {m.group(1)} = {v} does not fit "
                             + (f"a timer ({m.group(2).strip()} at {self.clock_hz / 1e6:g} "
                                f"MHz; at most {I.MAX_TIMER} cycles)" if is_time
                                else "16 bits"))
                self.consts[m.group(1)] = (v, n, is_time)
                if re.match(r"slot\b", m.group(2).strip()):
                    self.slot_consts.add(m.group(1))
                if is_time and secs:
                    actual = v / self.clock_hz
                    e = (actual - secs) / secs * 100
                    self.timing.append(
                        f"{m.group(1)} = {m.group(2).strip()} -> {v} cycles "
                        f"= {actual * 1e9:g} ns (error {e:+.2f}%)")
                    self.const_secs[m.group(1)] = secs
                    if abs(e) > RATE_WARN_PCT:
                        self.warn(f"constant {m.group(1)} = {m.group(2).strip()} is {v} "
                                  f"cycles at {self.clock_hz / 1e6:g} MHz, {e:+.2f}% off "
                                  "(whole cycles); check the protocol's tolerance")
            elif m := re.fullmatch(
                    r"pin\s+(\w+)\s*=\s*(uio|in|out)\[(\d)\]\s*(.*)", s):
                self.parse_pin(*m.groups())
            elif m := re.fullmatch(r"match\s+(\S+)(?:\s+mask\s+(\S+))?", s):
                a = _parse_int(m.group(1))
                k = _parse_int(m.group(2)) if m.group(2) else 0xFF
                if a is None or k is None or not (0 <= a <= 255 and 0 <= k <= 255):
                    self.err("match and mask must be byte values")
                self.match, self.mask = a, k
            elif s.startswith("lane ") or s == "lane":
                self.parse_lane(s[4:].split())
            elif m := re.fullmatch(r"pass\s+(\w+)\s*->\s*(\w+)", s):
                self.parse_pass(self.pin(m.group(1)), self.pin(m.group(2)))
            elif m := re.fullmatch(r"state\s+(\w+)\s*:", s):
                if any(st.name == m.group(1) for st in self.states):
                    self.err(f"state '{m.group(1)}' defined twice")
                cur = State(m.group(1), n)
                self.states.append(cur)
            elif s.startswith("on "):
                if cur is None:
                    self.err("rule outside a state")
                cur.rules.append(self.parse_rule(s, cur))
            else:
                self.err(f"cannot understand '{s}'")
        if self.clock_hz is None:
            self.line = 1
            self.err("missing 'clock' declaration")
        if not self.states:
            self.err("program has no states")

    def parse_pass(self, src, dst):
        """pass SRC -> DST: the chip copies pin SRC to DST, 2 clock edges
        later, without the rules. DST's own output (drive / toggle) is XORed
        in, so a rule can invert the route or flip one bit."""
        if len(self.passes) == 2:
            self.err("at most two 'pass' routes")
        if src.kind == "out":
            self.err(f"pass: '{src.name}' is a dedicated output and cannot be the source")
        if dst.kind == "in":
            self.err(f"pass: '{dst.name}' is a dedicated input and cannot be the destination")
        if dst.name == src.name:
            self.err("pass: a pin cannot be routed to itself")
        if any(d.name == dst.name for _, d, _ in self.passes):
            self.err(f"pass: '{dst.name}' already has a route")
        if dst.idle == "1":
            self.warn(f"pass: '{dst.name}' idles at 1, so the route starts inverted; "
                      "idle it at 0 (or z) for a plain copy")
        self.passes.append((src, dst, self.line))

    def parse_lane(self, toks):
        """lane code nrz|nrzi|manchester|bmc rate <f> [stuff ones|equal <n> [flags]]
        [order lsb|msb] [tx <pin> [<pin>]] [rx <pin>] [crc <w> poly <x>
        [init <x>] [residue <x>] [reflect] [invert]] [sync <x>]
        [end none|usb|hold] [first <n>] [check] [frame can]   (docs/lane.md)"""
        if self.lane is not None:
            self.err("only one 'lane' line per program")
        L = dict(code=None, rate=None, stuff=0, stuff_n=0, lsb=1, tx=[], rx=None,
                 crc_w=0, poly=0, init=0, residue=0, refl=0, inv=0, sync=None, end=0,
                 skip_tx=0, skip_rx=0, first=0, check=0, can=0)
        i = 0

        def take(what):
            nonlocal i
            i += 1
            if i >= len(toks):
                self.err(f"lane: '{what}' needs a value")
            return toks[i]

        def num(tok, what):
            v = _parse_int(tok)
            if v is None or not 0 <= v <= 0xFFFFFFFF:
                self.err(f"lane: {what} must be a number, got '{tok}'")
            return v
        while i < len(toks):
            t = toks[i]
            if t == "code":
                c = take("code")
                codes = {"nrz": I.LC_NRZ, "nrzi": I.LC_NRZI, "manchester": I.LC_MAN,
                         "bmc": I.LC_BMC}
                if c not in codes:
                    self.err("lane: code must be nrz, nrzi, manchester or bmc")
                L["code"] = codes[c]
            elif t == "rate":
                L["rate"] = take("rate")
            elif t == "stuff":
                kind = take("stuff")
                if kind == "none":
                    L["stuff"] = I.LS_NONE
                else:
                    if kind not in ("ones", "equal"):
                        self.err("lane: stuff must be none, 'ones <n>' or 'equal <n>'")
                    L["stuff"] = I.LS_ONES if kind == "ones" else I.LS_EQUAL
                    L["stuff_n"] = num(take("stuff"), "stuff run length")
                    if not 1 <= L["stuff_n"] <= 7:
                        self.err("lane: stuff run length must be 1 to 7")
                    if kind == "equal" and L["stuff_n"] < 2:
                        # a stuff bit would be due after every bit, stuff
                        # bits included: no frame can meet that
                        self.err("lane: stuff equal needs a run length of 2 to 7")
                    if i + 1 < len(toks) and toks[i + 1] == "flags":
                        # HDLC: N+1 ones then a 0 is a flag, N+2 an abort.
                        # The receiver counts up to N+2 in 3 bits.
                        i += 1
                        if kind != "ones":
                            self.err("lane: flags go with 'stuff ones <n>' (HDLC)")
                        if L["stuff_n"] > 5:
                            self.err("lane: stuff ones with flags needs a run length of 1 to 5")
                        L["stuff"] = I.LS_FLAGS
            elif t == "order":
                o = take("order")
                if o not in ("lsb", "msb"):
                    self.err("lane: order must be lsb or msb")
                L["lsb"] = 1 if o == "lsb" else 0
            elif t == "tx":
                while i + 1 < len(toks) and toks[i + 1] in self.pins and len(L["tx"]) < 2:
                    i += 1
                    L["tx"].append(self.pin(toks[i]))
                if not L["tx"]:
                    self.err("lane: tx needs one or two pins")
            elif t == "rx":
                L["rx"] = self.pin(take("rx"))
            elif t == "crc":
                L["crc_w"] = num(take("crc"), "CRC width")
                if not 1 <= L["crc_w"] <= 32:
                    self.err("lane: CRC width must be 1 to 32")
            elif t in ("poly", "init", "residue"):
                L[t] = num(take(t), f"CRC {t}")
            elif t == "skip":
                L["skip_tx"] = num(take("skip"), "TX CRC skip")
                L["skip_rx"] = num(take("skip"), "RX CRC skip")
                if L["skip_tx"] > 15 or L["skip_rx"] > 7:
                    self.err("lane: skip is at most 15 bytes (TX) and 7 bytes (RX)")
            elif t == "reflect":
                L["refl"] = 1
            elif t == "invert":
                L["inv"] = 1
            elif t == "sync":
                L["sync"] = num(take("sync"), "sync byte") & 0xFF
            elif t == "first":
                L["first"] = num(take("first"), "first-byte bits")
                if not 1 <= L["first"] <= 8:
                    self.err("lane: first is 1 to 8 bits")
                L["first"] &= 7                          # 8 is a whole byte: 0
            elif t == "check":
                L["check"] = 1
            elif t == "frame":
                if take("frame") != "can":
                    self.err("lane: frame can is the only frame kind")
                L["can"] = 1
            elif t == "end":
                e = take("end")
                ends = {"none": I.LE_NONE, "usb": I.LE_USB, "hold": I.LE_HOLD}
                if e not in ends:
                    self.err("lane: end must be none, usb or hold")
                L["end"] = ends[e]
            else:
                self.err(f"lane: unknown option '{t}'")
            i += 1
        if L["code"] is None or L["rate"] is None:
            self.err("lane: needs 'code' and 'rate'")
        if L["code"] == I.LC_BMC and L["end"] == I.LE_USB:
            self.err("lane: end usb drives SE0 on a pair; BMC is one wire (end none or hold)")
        t = _parse_time(L["rate"])
        if t is None:
            self.err(f"lane: cannot understand rate '{L['rate']}'")
        slot = t / 2 if L["code"] in (I.LC_MAN, I.LC_BMC) else t
        cyc = slot * self.clock_hz
        period = round(cyc)
        if period < 2 or abs(cyc - period) > 0.01 * cyc:
            self.err(f"lane: rate {L['rate']} needs {cyc:g} cycles per "
                     f"{'half-bit' if L['code'] in (I.LC_MAN, I.LC_BMC) else 'bit'} at "
                     f"{self.clock_hz / 1e6:g} MHz; it must be a whole number, at least 2")
        if period > 0xFFFF:
            self.err(f"lane: rate {L['rate']} is too slow ({period} cycles per bit)")
        L["period"] = period
        for p in L["tx"]:
            if p.kind == "in":
                self.err(f"lane: '{p.name}' is an input and cannot transmit")
            if L["code"] == I.LC_BMC and p.idle == "1":
                self.warn(f"lane: BMC starts with a change from 0, and '{p.name}' idles "
                          "at 1, so the first change is lost; idle it at 0")
        if L["rx"] is not None and L["rx"].kind == "out":
            self.err(f"lane: '{L['rx'].name}' is a dedicated output and cannot receive")
        # NRZ RX restarts its bit timer at period/2 on every edge and samples
        # period/2 + 1 cycles later; at 2 cycles a bit the next edge comes
        # first, so a line that changes every bit is never sampled
        if L["rx"] is not None and L["code"] in (I.LC_NRZ, I.LC_NRZI) and period < 3:
            self.err(f"lane: rate {L['rate']} is {period} cycles per bit at "
                     f"{self.clock_hz / 1e6:g} MHz; NRZ receive needs at least 3 (an "
                     "edge in every bit would restart the bit timer before it samples)")
        self.lane = L
        self.timing.append(f"lane rate {L['rate']} -> {period} cycles per "
                           f"{'half-bit' if L['code'] in (I.LC_MAN, I.LC_BMC) else 'bit'}")

    def parse_pin(self, name, kind, idx, opts):
        """pin <name> = in|out|uio[<n>] [push-pull|open-drain] [idle 0|1|z]
        [filter] [invert]"""
        if name in self.pins:
            self.err(f"pin '{name}' defined twice")
        idx = int(idx)
        if (kind == "uio" and idx > 7) or (kind != "uio" and idx > 4):
            self.err(f"{kind}[{idx}] does not exist")
        for p in self.pins.values():
            if p.kind == kind and p.idx == idx:
                self.err(f"{kind}[{idx}] already named '{p.name}'")
        p = Pin(name, kind, idx, line=self.line)
        p.idle = "0" if kind == "out" else "z"
        toks = opts.split()
        i = 0
        while i < len(toks):
            t = toks[i]
            if t in ("push-pull", "open-drain"):
                if kind != "uio":
                    self.err(f"only uio pins choose a drive mode ({name} is {kind})")
                p.od = t == "open-drain"
            elif t == "filter":
                if kind == "out":
                    self.err(f"'{name}' is a dedicated output; only inputs can be filtered")
                p.filter = True
            elif t == "invert":
                p.invert = True
            elif t == "idle" and i + 1 < len(toks):
                i += 1
                if toks[i] not in ("0", "1", "z"):
                    self.err("idle must be 0, 1 or z")
                p.idle = toks[i]
            else:
                self.err(f"unknown pin option '{t}'")
            i += 1
        if kind == "in" and "idle" in toks:
            self.err("an input pin has no idle value")
        if kind == "out" and p.idle == "z":
            self.err("a dedicated output cannot idle at z")
        if p.od and p.idle == "1":
            self.err(f"open-drain pin '{name}' cannot idle driven high; use 'idle z'")
        if p.od and p.invert:
            self.err(f"open-drain pin '{name}' cannot be inverted (an open-drain "
                     "output only pulls low or lets go)")
        self.pins[name] = p

    # rules
    def parse_rule(self, s, state):
        """on <trigger> [if <cond>]: <action>; ... [-> <next> [| <alt>]]"""
        r = Rule(self.line, s)
        if ":" not in s:
            self.err("rule needs ':' after the trigger")
        head, body = s[3:].split(":", 1)
        f = dict(src=0, evt=0, qual_en=0, qual_src=0, qual_lvl=0, tmr_cond=0,
                 p1_ch=0, p1_op=0, p2_ch=0, p2_op=0, data_op=0, smp_src=0,
                 cnt_op=0, tmr_op=0, const_idx=0, alt_cond=0, lane_op=0, mem_op=0,
                 link=0, f_event=0, f_error=0, f_halt=0, f_alt_only=0)
        r.f = f

        # head: trigger [if c [and c]] [gap t] [deadline t]
        m = re.search(r"\bdeadline\s+(\S+)", head)
        if m:
            r.deadline = _parse_time(m.group(1))
            if r.deadline is None:
                self.err(f"bad deadline '{m.group(1)}'")
            head = head[:m.start()] + head[m.end():]
        for key in ("entry_gap", "gap"):
            m = re.search(r"\b" + key + r"\s+(\S+)", head)
            if m:
                v = _parse_time(m.group(1))
                if v is None:
                    self.err(f"bad {key} '{m.group(1)}'")
                setattr(r, key, v)
                head = head[:m.start()] + head[m.end():]
        conds = []
        if re.search(r"\bif\b", head):
            head, c = re.split(r"\bif\b", head, maxsplit=1)
            conds = [x.strip() for x in re.split(r"\band\b", c)]
        self.parse_trigger(head.strip(), r)
        for c in conds:
            self.parse_cond(c, r)

        # body: actions [-> NEXT [| cond -> ALT [!flag...]]]
        r.next_name = state.name
        if "->" in body:
            acts, trans = body.split("->", 1)
            self.parse_transition(trans, r, state)
        else:
            acts = body
        pins_used = []
        smp = []
        consts = []
        tmr = {}
        for a in [x.strip() for x in acts.split(";") if x.strip()]:
            self.parse_action(a, r, pins_used, smp, consts, tmr)
        f["tmr_op"] = self.timer_op(tmr)
        self.resolve_link(r, state)
        if len(pins_used) > 2:
            self.err("a rule can change at most 2 pins")
        chans = [p[0] for p in pins_used]
        if len(set(chans)) != len(chans):
            self.err("a rule names the same pin in two actions")
        for k, (ch, op) in enumerate(pins_used, 1):
            f[f"p{k}_ch"], f[f"p{k}_op"] = ch, op
        if len(set(smp)) > 1:
            self.err("a rule can sample only one source "
                     "(shift/sample/drive-sample must agree)")
        if smp:
            f["smp_src"] = smp[0]
        elif f["alt_cond"] == I.A_SAMPLE:
            self.err("branch on 'sample' needs a 'sample <pin>' or 'shift <pin>' action")
        vals = {v for v, _ in consts}
        if len(vals) > 1:
            self.err("a rule can use only one constant ("
                     + ", ".join(n for _, n in consts) + " differ)")
        if consts:
            r.const_val, r.const_name = consts[0]
            r.const_uses = len(consts)
        if (f["data_op"] in (I.D_LOAD_TX, I.D_XCHG, I.D_LOAD_CONST, I.D_LOAD_MEAS)
                and any(op == I.P_DATA for _, op in pins_used)):
            self.warn("'drive ... data' uses the byte from before this rule's load; "
                      "use 'drive ... next' for the newly loaded byte")
        return r

    def resolve_link(self, r, state):
        """'call SUB -> CONT [else CONT2]' and '-> return [| cond -> return2]':
        both set the link bit. A call stores next = SUB and the engine saves
        this state + 1 as the return state, so CONT must be numbered right
        after the calling state (allocate_states sees to it); a return stores
        next = 63 and goes back there, or to CONT2 = CONT | 1 on its branch."""
        rets = {"return", "return2"}
        names = {r.next_name, r.alt_name} - {None}
        if r.cont2 is not None and r.call_name is None:
            self.err("'-> A else B' is only for a call: 'call SUB -> A else B'")
        if r.call_name is not None:
            if r.alt_name is not None:
                self.err("a call cannot also branch; branch in the subroutine, "
                         "or after it returns")
            if r.next_name in rets or r.next_name == state.name:
                self.err("a call needs '-> STATE' for where it returns to, "
                         "another state than this one")
            r.cont, r.next_name = r.next_name, r.call_name
            r.f["link"] = 1
            return
        if names & rets:
            if r.next_name != "return" or r.alt_name not in (None, "return2"):
                self.err("a return is '-> return', or '-> return | <cond> -> return2'")
            r.is_ret = True
            r.f["link"] = 1

    def timer_op(self, tmr):
        """Fold the timer actions of one rule into the single tmr_op field."""
        cap = tmr.pop("capture", False)
        a, b = tmr.get("A"), tmr.get("B")
        mk = {"meas": 0, "meas/2": 1, "meas*2": 2}
        if not a and not b:
            return I.T_CAPTURE if cap else I.T_NONE
        if cap:
            if a and not b and a[0] == "const":
                return I.T_CAPTURE_A_CONST
            if b and not a and b[0] == "const":
                return I.T_CAPTURE_B_CONST
            self.err("capture combines only with one timer loaded from a constant "
                     "(the new measurement is not ready until the next rule)")
        if a and b:
            self.err("a rule can act on only one timer; put the second timer "
                     "action in the next rule (it runs a fixed number of cycles later)")
        t, (kind, src) = ("A", a) if a else ("B", b)
        if kind == "stop":
            return I.T_STOP_A if t == "A" else I.T_STOP_B
        if kind == "add":
            return I.T_A_ADD if t == "A" else I.T_B_ADD
        if kind == "const":
            return I.T_A_CONST if t == "A" else I.T_B_CONST
        return (I.T_A_MEAS if t == "A" else I.T_B_MEAS) + mk[src]

    def parse_trigger(self, t, r):
        """The event after 'on': a pin edge or level, a timer, a FIFO or lane
        event, host_go, always."""
        f = r.f
        lv = {"rise": I.EVT_RISE, "fall": I.EVT_FALL, "high": I.EVT_HIGH, "low": I.EVT_LOW}
        simple = {
            "always": (I.SRC_ALWAYS, I.EVT_HIGH), "host_go": (I.SRC_GO, I.EVT_RISE),
            "cnt==0": (I.SRC_CNTZ, I.EVT_HIGH), "cnt!=0": (I.SRC_CNTZ, I.EVT_LOW),
            "tx_ready": (I.SRC_TXNE, I.EVT_HIGH), "tx_empty": (I.SRC_TXNE, I.EVT_LOW),
            "match": (I.SRC_MATCH, I.EVT_HIGH), "nomatch": (I.SRC_MATCH, I.EVT_LOW),
            "tx_last": (I.SRC_TXLAST, I.EVT_HIGH), "tx_more": (I.SRC_TXLAST, I.EVT_LOW),
            "lanedone": (I.SRC_LANE_DONE, I.EVT_RISE), "lanebyte": (I.SRC_LANE_BYTE, I.EVT_RISE),
            "laneend": (I.SRC_LANE_END, I.EVT_RISE), "laneerror": (I.SRC_LANE_ERR, I.EVT_RISE),
            "crcok": (I.SRC_CRC_OK, I.EVT_HIGH), "crcbad": (I.SRC_CRC_OK, I.EVT_LOW),
            "lanebusy": (I.SRC_LANE_BUSY, I.EVT_HIGH), "laneidle": (I.SRC_LANE_BUSY, I.EVT_LOW),
            "laneflag": (I.SRC_LANE_END, I.EVT_RISE),       # lane end, with HDLC flags
            "parityodd": (I.SRC_PARITY, I.EVT_HIGH), "parityeven": (I.SRC_PARITY, I.EVT_LOW),
        }
        key = t.replace(" ", "")
        if key in simple:
            f["src"], f["evt"] = simple[key]
            r.lane_flag = key == "laneflag"
            return
        if m := re.fullmatch(r"timer\s+([AB])(?:\s+(elapsed|running))?", t):
            f["src"] = I.SRC_TMRA if m.group(1) == "A" else I.SRC_TMRB
            f["evt"] = {None: I.EVT_RISE, "elapsed": I.EVT_HIGH,
                        "running": I.EVT_LOW}[m.group(2)]
            return
        if m := re.fullmatch(r"(\w+)\s+(rise|fall|high|low)", t):
            p = self.pin(m.group(1))
            if p.kind == "out":
                self.err(f"'{p.name}' is a dedicated output and cannot be a trigger")
            f["src"] = I.SRC_PIN0 + p.in_idx
            f["evt"] = lv[m.group(2)]
            r.trigger_is_pin_event = m.group(2) in ("rise", "fall")
            r.trigger_pin = p
            return
        self.err(f"cannot understand trigger '{t}'")

    def parse_cond(self, c, r):
        """The condition after 'if': a pin level, cnt==0, match, tx_ready, or a
        timer state (A elapsed, B elapsed, A running)."""
        f = r.f
        key = c.replace(" ", "")
        tc = {"Aelapsed": I.TC_A_ELAPSED, "timerAelapsed": I.TC_A_ELAPSED,
              "Belapsed": I.TC_B_ELAPSED, "timerBelapsed": I.TC_B_ELAPSED,
              "Arunning": I.TC_A_RUNNING, "timerArunning": I.TC_A_RUNNING,
              "beforeA": I.TC_A_RUNNING}
        if key in tc:
            if f["tmr_cond"]:
                self.err("a rule can have only one timer condition")
            f["tmr_cond"] = tc[key]
            return
        q = {"cnt==0": (I.QUAL_CNTZ, 1), "cnt!=0": (I.QUAL_CNTZ, 0),
             "match": (I.QUAL_MATCH, 1), "nomatch": (I.QUAL_MATCH, 0),
             "tx_ready": (I.QUAL_TXNE, 1), "tx_empty": (I.QUAL_TXNE, 0)}
        if key in q:
            src, lvl = q[key]
        elif m := re.fullmatch(r"(\w+)\s+(high|low)", c):
            p = self.pin(m.group(1))
            if p.kind == "out":
                self.err(f"'{p.name}' is a dedicated output and cannot be read")
            src, lvl = p.in_idx, 1 if m.group(2) == "high" else 0
        else:
            self.err(f"cannot understand condition '{c}'")
        if f["qual_en"]:
            self.err("a rule can have only one pin/data condition "
                     "(plus one timer condition)")
        f["qual_en"], f["qual_src"], f["qual_lvl"] = 1, src, lvl

    def parse_transition(self, trans, r, state):
        """After '->': the next state and an optional '| <alt>' branch target;
        for a call, 'CONT else CONT2' names where 'return' and 'return2' go."""
        f = r.f
        parts = trans.split("|", 1)
        r.next_name = parts[0].strip()
        if m := re.fullmatch(r"(\w+)\s+else\s+(\w+)", r.next_name):
            r.next_name, r.cont2 = m.group(1), m.group(2)
        if not re.fullmatch(r"\w+", r.next_name):
            self.err(f"bad next state '{r.next_name}'")
        if len(parts) == 1:
            return
        m = re.fullmatch(r"\s*(\S+)\s*->\s*(\w+)((?:\s*!\w+)*)\s*", parts[1])
        if not m:
            self.err("alternative branch must look like '| cnt==0 -> STATE'")
        cond, alt, flags = m.group(1), m.group(2), m.group(3).split()
        table = {"cnt==0": (I.A_CNTZ, False), "cnt!=0": (I.A_CNTZ, True),
                 "sample==1": (I.A_SAMPLE, False), "sample==0": (I.A_SAMPLE, True),
                 "match": (I.A_MATCH, False), "nomatch": (I.A_MATCH, True)}
        if cond not in table:
            self.err(f"unknown branch condition '{cond}' "
                     f"(use {', '.join(table)})")
        f["alt_cond"], swap = table[cond]
        if swap:
            if flags:
                self.err(f"flags on a '{cond}' branch are not encodable; "
                         "write the opposite condition, or use two rules with 'if'")
            r.alt_name, r.next_name = r.next_name, alt
        else:
            r.alt_name = alt
        for fl in flags:
            name = fl[1:]
            if name not in ("event", "error", "halt"):
                self.err(f"unknown flag '{fl}'")
            f[f"f_{name}"] = 1
            f["f_alt_only"] = 1

    def parse_action(self, a, r, pins_used, smp, consts, tmr):
        """One action of a rule; checks that it fits beside the rule's other
        actions (2 pins, one data op, one counter op, one timer op)."""
        f = r.f

        def out_pin(name):
            p = self.pin(name)
            if p.kind == "in":
                self.err(f"'{name}' is a dedicated input and cannot be driven")
            return p

        def smp_of(tok):
            if tok == "0":
                return I.SMP_ZERO
            if tok == "1":
                return I.SMP_ONE
            if tok == "data":
                return I.SMP_DATA
            p = self.pin(tok)
            if p.kind == "out":
                self.err(f"'{tok}' is a dedicated output and cannot be sampled")
            return p.in_idx

        def set_once(key, val, what):
            if f[key]:
                self.err(f"a rule can have only one {what}")
            f[key] = val

        def use_const(tok, what, timer=False):
            top = I.MAX_TIMER if timer else 0xFFFF
            if tok in self.consts:
                v, _, is_time = self.consts[tok]
                if timer and not is_time:
                    self.warn(f"timer loaded from '{tok}', which has no time unit "
                              "(raw clock cycles)")
                if v > top:
                    self.err(f"{what}: constant {tok} = {v} does not fit 16 bits "
                             "(only a timer can scale a value)")
                consts.append((v, tok))
                return v
            v, is_time, _ = self.const_value(tok, what)
            if not 0 <= v <= top:
                self.err(f"{what} value {tok} does not fit "
                         + (f"a timer (at most {I.MAX_TIMER} cycles)" if timer else "16 bits"))
            consts.append((v, tok))
            return v

        if a == "nop":
            return
        if m := re.fullmatch(r"call\s+(\w+)", a):
            if r.call_name is not None:
                self.err("a rule can make only one call")
            r.call_name = m.group(1)
            return
        if m := re.fullmatch(r"drive\s+(\w+)\s+(0|1|data|next|sample)", a):
            p = out_pin(m.group(1))
            op = {"0": I.P_LOW, "1": I.P_HIGH, "data": I.P_DATA, "next": I.P_NEXT,
                  "sample": I.P_SAMPLE}[m.group(2)]
            if p.od and op == I.P_HIGH:
                self.err(f"open-drain pin '{p.name}' is never driven high; "
                         f"use 'release {p.name}'")
            pins_used.append((p.out_idx, op))
            return
        if m := re.fullmatch(r"(release|toggle)\s+(\w+)", a):
            p = out_pin(m.group(2))
            if m.group(1) == "release" and p.kind == "out":
                self.err(f"dedicated output '{p.name}' cannot be released")
            pins_used.append((p.out_idx,
                              I.P_RELEASE if m.group(1) == "release" else I.P_TOGGLE))
            return
        if m := re.fullmatch(r"shift\s+(\w+)", a):
            set_once("data_op", I.D_SHIFT, "data operation")
            smp.append(smp_of(m.group(1)))
            return
        if m := re.fullmatch(r"sample\s+(\w+)", a):
            smp.append(smp_of(m.group(1)))
            return
        if m := re.fullmatch(r"ptr\s*=\s*(\S+)", a):
            set_once("mem_op", I.M_PTR, "frame buffer operation")
            v = use_const(m.group(1), "ptr")
            if m.group(1) in self.slot_consts:
                v &= I.FBUF_SIZE - 1             # a slot: its address (the length is ignored)
            if v >= I.FBUF_SIZE:
                self.err(f"ptr = {m.group(1)}: the frame buffer has {I.FBUF_SIZE} bytes")
            return
        if a in ("load_mem", "store_mem"):
            set_once("mem_op", I.M_LOAD if a == "load_mem" else I.M_STORE,
                     "frame buffer operation")
            return
        if m := re.fullmatch(r"lane\s+(tx|tx_crc)\s+from\s+(\S+)|lane\s+rx\s+into\s+(\S+)", a):
            # the lane uses a frame-buffer slot chosen by this rule (docs/lane.md)
            tx = m.group(1) is not None
            set_once("lane_op", (I.L_TX if m.group(1) == "tx" else I.L_TX_CRC) if tx else I.L_RX,
                     "lane operation")
            set_once("mem_op", I.M_PTR, "frame buffer operation")
            tok = m.group(2) if tx else m.group(3)
            v = use_const(tok, "slot")
            if tx and (v >> 11) == 0:
                self.err(f"lane tx from {tok}: the slot has length 0; declare it as "
                         f"'slot <addr> len <bytes>'")
            return
        lane_ops = {"lane tx": I.L_TX, "lane tx_crc": I.L_TX_CRC, "lane abort": I.L_ABORT,
                    "lane rx": I.L_RX, "lane rx_stop": I.L_RX_STOP, "crc reset": I.L_CRC_RESET}
        if " ".join(a.split()) in lane_ops:
            set_once("lane_op", lane_ops[" ".join(a.split())], "lane operation")
            return
        simple = {"load_tx": I.D_LOAD_TX, "store_rx": I.D_STORE_RX, "xchg": I.D_XCHG,
                  "load_meas": I.D_LOAD_MEAS, "store_rx_last": I.D_STORE_RX_LAST}
        if a in simple:
            set_once("data_op", simple[a], "data operation")
            return
        if m := re.fullmatch(r"load\s+(\S+)", a):
            set_once("data_op", I.D_LOAD_CONST, "data operation")
            v = use_const(m.group(1), "load")
            if v > 0xFF:
                self.err(f"load value {m.group(1)} does not fit a byte")
            return
        if re.fullmatch(r"cnt\s*--", a):
            set_once("cnt_op", I.C_DEC, "counter operation")
            return
        if m := re.fullmatch(r"cnt\s*=\s*(\S+)", a):
            tok = m.group(1)
            if tok == "8":
                set_once("cnt_op", I.C_LOAD8, "counter operation")
            else:
                set_once("cnt_op", I.C_LOAD_CONST, "counter operation")
                v = use_const(tok, "cnt")
                if not 1 <= v <= 0xFF:
                    self.err(f"cnt value {tok} must be 1..255")
            return
        if m := re.fullmatch(r"timer\s+([AB])\s*\+=\s*(.+)", a):
            t, src = m.group(1), m.group(2).replace(" ", "")
            if t in tmr:
                self.err(f"timer {t} is set twice in one rule")
            use_const(m.group(2).strip(), f"timer {t}", timer=True)
            tmr[t] = ("add", src)
            r.timer_load = t
            return
        if m := re.fullmatch(r"timer\s+([AB])\s*=\s*(.+)", a):
            t, src = m.group(1), m.group(2).replace(" ", "")
            if t in tmr:
                self.err(f"timer {t} is set twice in one rule")
            if src in ("meas", "meas/2", "meas*2"):
                tmr[t] = ("meas", src)
            else:
                use_const(m.group(2).strip(), f"timer {t}", timer=True)
                tmr[t] = ("const", src)
                r.timer_load = t
            return
        if m := re.fullmatch(r"stop\s+([AB])", a):
            if tmr.get(m.group(1)):
                self.err(f"timer {m.group(1)} is both set and stopped")
            tmr[m.group(1)] = ("stop", "")
            return
        if a == "capture":
            tmr["capture"] = True
            return
        if a in ("event", "error", "halt"):
            if f["f_alt_only"]:
                self.err("a rule cannot mix unconditional flags with branch-only flags")
            f[f"f_{a}"] = 1
            return
        self.err(f"cannot understand action '{a}'")

    def subroutine_body(self, sub):
        """The states a subroutine runs through before it returns: everything
        reachable from its entry by plain transitions."""
        by = {st.name: st for st in self.states}
        body, todo = {sub}, [sub]
        while todo:
            for r in by[todo.pop()].rules:
                for nm in r.targets():
                    if nm not in body:
                        body.add(nm)
                        todo.append(nm)
        return body

    def check_calls(self, names):
        by = {st.name: st for st in self.states}
        for st in self.states:
            for r in st.rules:
                if r.call_name is None:
                    continue
                body = self.subroutine_body(r.call_name)
                rules = [(b, x) for b in body for x in by[b].rules]
                if not any(x.is_ret for _, x in rules):
                    self.err(f"subroutine {r.call_name} never returns ('-> return')", r.line)
                for b, x in rules:
                    if x.call_name is not None:
                        self.err(f"subroutine {r.call_name} makes a call itself (state {b}, "
                                 f"line {x.line}); there is one return state, so calls "
                                 "cannot nest", r.line)
                if any(x.alt_name == "return2" for _, x in rules) and r.cont2 is None:
                    self.err(f"subroutine {r.call_name} can return to a second exit "
                             f"('return2'); give it here: 'call {r.call_name} -> "
                             f"{r.cont} else <STATE>'", r.line)

    # state numbers
    def allocate_states(self):
        """Give every state its number. A rule with a branch stores only
        'next'; the branch target is always next | 1. So every branch pair
        (next, alt) must sit at (2k, 2k + 1), and a branch whose two targets
        are the same state needs that state at an odd number. A call returns
        to the calling state + 1, so its continuation sits right after the
        caller (and a second exit right after that, as a pair). States are
        otherwise numbered in declaration order, and the first state (where a
        program starts) is always 0.

        The constraints form groups of states at fixed distances from each
        other (and some at a fixed parity); each group is placed as a block
        at the lowest free position, in declaration order."""
        parity, why, edges = {}, {}, {}

        def need_parity(name, par, line, text):
            if name in parity and parity[name] != par:
                self.err(f"state {name} cannot be numbered: {text}, but {why[name]}. "
                         "A branch's two targets are stored as a pair (next, next | 1), "
                         "so a state can be in only one such pair, always in the same "
                         "place. Add a state in between, or swap the branch condition "
                         "(cnt==0 / cnt!=0) to swap the pair", line)
            parity[name] = par
            why.setdefault(name, f"{text} (line {line})")

        def need_after(a, b, line, text):        # num[b] = num[a] + 1
            edges.setdefault(a, []).append((b, 1, line, text))
            edges.setdefault(b, []).append((a, -1, line, text))

        for st in self.states:
            for rl in st.rules:
                if rl.call_name is not None:
                    need_after(st.name, rl.cont, rl.line,
                               f"{rl.cont} is where the call in {st.name} returns to")
                    if rl.cont2 is not None:
                        need_parity(rl.cont, 0, rl.line, f"{rl.cont} is the first exit of a call")
                        need_after(rl.cont, rl.cont2, rl.line,
                                   f"{rl.cont2} is the second exit of the call in {st.name}")
                    continue
                if rl.alt_name is None or rl.is_ret:
                    continue
                a, b = rl.next_name, rl.alt_name
                if a == b:
                    need_parity(a, 1, rl.line, f"'-> {a} | ... -> {b}' needs it odd")
                else:
                    need_parity(a, 0, rl.line, f"it is the first target of '-> {a} | ... -> {b}'")
                    need_parity(b, 1, rl.line, f"it is the branch target of '-> {a} | ... -> {b}'")
                    need_after(a, b, rl.line, f"'-> {a} | ... -> {b}' pairs them")

        # groups with fixed offsets
        group = {}
        for st in self.states:
            if st.name in group:
                continue
            off, todo = {st.name: 0}, [st.name]
            while todo:
                x = todo.pop()
                for (y, d, line, text) in edges.get(x, []):
                    if y in off:
                        if off[y] != off[x] + d:
                            self.err(f"state {y} cannot be numbered: {text}, but it is "
                                     "already tied to another place by a branch pair "
                                     "or a call. Add a state in between", line)
                        continue
                    off[y] = off[x] + d
                    todo.append(y)
            at = {}
            for x, o in off.items():
                if o in at:
                    self.err(f"state {x} cannot be numbered: it would need the same "
                             f"number as state {at[o]}, because of the calls and branch "
                             "pairs that tie them (two calls cannot return to one "
                             "state, for one). Add a state in between", st.line)
                at[o] = x
            for x in off:
                group[x] = off
        first = self.states[0].name
        g0 = group[first]
        at0 = {x: o - g0[first] for x, o in g0.items()}     # numbers with first at 0
        if (min(at0.values()) < 0
                or any(x in parity and at0[x] % 2 != parity[x] for x in at0)):
            self.err(f"state {first} is where the program starts (state 0), so it cannot be "
                     "a branch target or a call's continuation"
                     + (f": {why[first]}" if first in why else "")
                     + ". Swap the branch condition, or add a state in between",
                     self.states[0].line)

        num, used = {}, set()
        for st in self.states:
            if st.name in num:
                continue
            off = group[st.name]
            lo = -min(off.values())
            for k in range(lo, 2 * I.N_STATES + lo):
                if all(k + o not in used and
                       (x not in parity or (k + o) % 2 == parity[x])
                       for x, o in off.items()):
                    break
            for x, o in off.items():
                num[x] = k + o
                used.add(k + o)
        top = max(num.values())
        if top >= I.N_STATES:
            self.err(f"the branch pairs and calls need state numbers up to {top}; the engine "
                     f"has {I.N_STATES} states. Fewer branches or fewer states",
                     self.states[0].line)
        return num

    # check
    def parse_scale(self, which, tok):
        """'timer A scale 256', 'measure scale 16': a power of two, 1 to 32768."""
        n = _parse_int(tok)
        if n is None or n < 1 or n & (n - 1) or n > 1 << I.MAX_SHIFT:
            self.err(f"{which} scale must be a power of two from 1 to {1 << I.MAX_SHIFT}")
        if which in "AB" and self.scale[which] is not None:
            self.err(f"timer {which} scale declared twice")
        self.scale[which] = n.bit_length() - 1

    def apply_timer_scale(self):
        """Pick each timer's shift (declared, or the smallest that fits every
        constant it is loaded from) and set the table value of every rule:
        a timer load stores round(cycles >> shift), anything else the value."""
        T_ns = 1e9 / self.clock_hz
        shifts = {}
        for t in "AB":
            loads = [r for st in self.states for r in st.rules if r.timer_load == t]
            top = max((r.const_val for r in loads), default=0)
            sh = self.scale[t]
            if sh is None:
                sh = 0
                while (top + (1 << sh >> 1)) >> sh > 0xFFFF:
                    sh += 1
            for r in loads:
                if sh and r.const_uses > 1:
                    self.err(f"this rule loads timer {t} (scale {1 << sh}) from "
                             f"{r.const_name} and also uses it in another action, which "
                             f"would see it divided by {1 << sh}; use two rules", r.line)
                q = (r.const_val + (1 << sh >> 1)) >> sh
                if q > 0xFFFF:
                    self.err(f"timer {t} = {r.const_name} is {r.const_val} cycles, more than "
                             f"0xFFFF x {1 << sh} (timer {t} scale {1 << sh})", r.line)
                if q == 0:
                    self.err(f"timer {t} = {r.const_name} is {r.const_val} cycles, which "
                             f"rounds to 0 at timer {t} scale {1 << sh}", r.line)
                r.table_val = q
                if sh:
                    have = q << sh
                    e = (have - r.const_val) / r.const_val * 100 if r.const_val else 0.0
                    line = (f"timer {t} = {r.const_name} -> {q} x {1 << sh} = {have} cycles "
                            f"= {have * T_ns:g} ns (error {e:+.3f}%)")
                    if line not in self.timing:
                        self.timing.append(line)
                        secs = self.const_secs.get(r.const_name)
                        if secs:
                            et = (have / self.clock_hz - secs) / secs * 100
                            ec = (r.const_val / self.clock_hz - secs) / secs * 100
                            if abs(et) > RATE_WARN_PCT and abs(ec) <= RATE_WARN_PCT:
                                self.warn(f"timer {t} = {r.const_name} waits {have} cycles "
                                          f"at timer {t} scale {1 << sh}, {et:+.2f}% off "
                                          "its time; check the protocol's tolerance", r.line)
                    r.const_val = have          # what the timer really waits
            shifts[t] = sh
            if sh:
                self.timing.append(f"timer {t} scale {1 << sh}: one count is "
                                   f"{(1 << sh) * T_ns:g} ns")
        if self.scale["measure"]:
            self.timing.append(f"measure scale {1 << self.scale['measure']}: one count is "
                               f"{(1 << self.scale['measure']) * T_ns:g} ns")
        for st in self.states:
            for r in st.rules:
                if r.const_val is not None and r.table_val is None:
                    r.table_val = r.const_val
        self.tscale = shifts["A"] | (shifts["B"] << 4) | (self.scale["measure"] << 8)

    def check(self):
        """Whole-program checks after parsing: resources, reachability, timer
        scales and every declared deadline and gap."""
        self.apply_timer_scale()
        T_ns = 1e9 / self.clock_hz
        names = {st.name: i for i, st in enumerate(self.states)}
        if len(self.states) > I.N_STATES:
            self.err(f"{len(self.states)} states; the engine has {I.N_STATES}",
                     self.states[I.N_STATES].line)
        for st in self.states:
            if len(st.rules) > I.RULES_PER_STATE:
                self.err(f"state {st.name} has {len(st.rules)} rules; "
                         f"a state holds {I.RULES_PER_STATE}",
                         st.rules[I.RULES_PER_STATE].line)
            if not st.rules:
                self.warn(f"state {st.name} has no rules; the engine stops there", st.line)
            if st.name in ("return", "return2", "call"):
                self.err(f"'{st.name}' is a keyword, not a state name", st.line)
            for r in st.rules:
                for nm in r.targets() + [r.cont, r.cont2]:
                    if nm is not None and nm not in names:
                        self.err(f"unknown state '{nm}'", r.line)
        self.check_calls(names)

        self.state_num = self.allocate_states()
        for st in self.states:
            for r in st.rules:
                if r.f.get("mem_op") == I.M_LOAD and r.f["data_op"]:
                    self.err("load_mem puts its byte into the shift register in the next "
                             "cycle, so a data operation in the same rule would be "
                             "overwritten; put it in the next rule", r.line)
        if self.lane is None:
            for st in self.states:
                for r in st.rules:
                    if r.f.get("lane_op") or I.SRC_LANE_DONE <= r.f["src"] <= I.SRC_LANE_BUSY:
                        self.err("this rule uses the serial lane, but the program has no "
                                 "'lane' line to configure it", r.line)
        for st in self.states:
            for r in st.rules:
                if getattr(r, "lane_flag", False) and (
                        self.lane is None or self.lane["stuff"] != I.LS_FLAGS):
                    self.err("'lane flag' needs HDLC flags on the lane: "
                             "'stuff ones <n> flags'", r.line)

        # reachability from state 0
        seen, todo = {0}, [0]
        while todo:
            for r in self.states[todo.pop()].rules:
                for nm in r.targets() + [r.cont, r.cont2]:
                    if nm is not None and names[nm] not in seen:
                        seen.add(names[nm])
                        todo.append(names[nm])
        for i, st in enumerate(self.states):
            if i not in seen:
                self.warn(f"state {st.name} is unreachable", st.line)

        # overlapping triggers inside a state
        for st in self.states:
            for j, rj in enumerate(st.rules):
                for ri in st.rules[:j]:
                    a, b = ri.f, rj.f
                    if (a["src"], a["evt"]) != (b["src"], b["evt"]):
                        continue
                    excl = (a["qual_en"] and b["qual_en"]
                            and a["qual_src"] == b["qual_src"]
                            and a["qual_lvl"] != b["qual_lvl"])
                    excl |= {a["tmr_cond"], b["tmr_cond"]} == {I.TC_A_ELAPSED,
                                                               I.TC_A_RUNNING}
                    if excl:
                        continue
                    if not a["qual_en"] and not a["tmr_cond"]:
                        self.warn(f"rule can never fire: an earlier rule in state "
                                  f"{st.name} (line {ri.line}) has the same trigger "
                                  "and no condition", rj.line)
                    elif not b["qual_en"] and not b["tmr_cond"]:
                        pass      # conditional rule, then the catch-all: the idiom
                    else:
                        self.warn(f"trigger overlaps the rule at line {ri.line}; "
                                  "the earlier rule wins when both conditions hold",
                                  rj.line)
                if (rj.f["src"] == I.SRC_ALWAYS and not rj.f["qual_en"]
                        and not rj.f["tmr_cond"] and rj.next_name == st.name
                        and rj.alt_name in (None, st.name)):
                    self.warn("'always' rule that stays in its state fires every "
                              "2 cycles forever", rj.line)

        # timer periods against the busy window of the rule that loads them
        for st in self.states:
            for r in st.rules:
                if r.timer_load is None:
                    continue
                moves = (r.is_ret or r.next_name != st.name
                         or r.alt_name not in (None, st.name))
                need = I.MIN_TIMER_MOVE if moves else I.MIN_TIMER_STAY
                if r.const_val < need:
                    why = ("it changes state, and the rule fetch takes "
                           f"{I.BUSY_MOVE} cycles" if moves else
                           "the engine is busy for 1 cycle after any rule")
                    self.err(
                        f"timer {r.timer_load} = {r.const_name} is {r.const_val} "
                        f"cycles ({r.const_val * T_ns:g} ns), but the rule that "
                        f"follows cannot run sooner than {need} cycles "
                        f"({need * T_ns:g} ns) after this one: {why}", r.line)

        # deadlines
        preds = {st.name: [] for st in self.states}
        for st in self.states:
            for k, r in enumerate(st.rules):
                for nm in set(r.targets()):
                    busy = I.BUSY_STAY if nm == st.name else I.BUSY_MOVE
                    preds[nm].append((st.name, k, r.line, busy))
        # a return enters the continuation of every call (a state change)
        conts = {c for st in self.states for r in st.rules for c in (r.cont, r.cont2) if c}
        for st in self.states:
            for k, r in enumerate(st.rules):
                if r.is_ret:
                    for c in conts:
                        preds[c].append((st.name, k, r.line, I.BUSY_MOVE))
        for st in self.states:
            for r in st.rules:
                if not r.trigger_is_pin_event:
                    if r.deadline is not None:
                        self.err("a deadline needs a pin edge trigger (rise or fall)",
                                 r.line)
                    continue
                worst, path, worst_busy = 0, "engine armed", 0
                by_name = {x.name: x for x in self.states}
                for (pn, pk, pl, busy) in preds[st.name]:
                    g = r.gap if busy == I.BUSY_STAY else r.entry_gap
                    gc = int(g * self.clock_hz + 1e-9) if g is not None else 1
                    wait = max(0, busy + 1 - gc)
                    if wait > worst:
                        worst, worst_busy = wait, busy
                        kind = ("rule fetch" if busy == I.BUSY_MOVE else "previous rule")
                        path = (f"after {pn} rule {pk} (line {pl}): {kind} keeps the "
                                f"engine busy {busy} cycles"
                                + (f"; the declared gap of {g * 1e9:g} ns covers "
                                   f"only {gc} of them" if g is not None else ""))
                filt = I.FILTER_DELAY if (r.trigger_pin and r.trigger_pin.filter) else 0
                # lower-numbered rules of the same state that can match in the
                # same armed cycle win first (review defect 2)
                k = st.rules.index(r)
                ahead, unbounded = 0, None
                for j, rj in enumerate(st.rules[:k]):
                    if not _may_coincide(rj.f, r.f):
                        continue
                    tg = rj.targets()
                    stays = st.name in tg
                    leaves = rj.is_ret or any(t != st.name for t in tg)
                    if stays and not _is_event(rj.f):
                        unbounded = unbounded or (j, rj)
                    elif stays:
                        ahead += I.BUSY_STAY + 1
                        path += (f"; + {I.BUSY_STAY + 1} if rule {j} (line {rj.line}) "
                                 "matches in the same cycle and fires first")
                    if leaves:
                        where = ("returns from the subroutine" if rj.is_ret else
                                 "goes to " + "/".join(t for t in tg if t != st.name))
                        dest = [] if rj.is_ret else [t for t in tg if t != st.name]
                        handled = [t for t in dest
                                   if any((x.f["src"], x.f["evt"]) == (r.f["src"], r.f["evt"])
                                          for x in by_name[t].rules)]
                        then = (f"{' and '.join(handled)} "
                                f"{'handle' if len(handled) > 1 else 'handles'} it"
                                if handled else "where nothing answers it")
                        r.assumes.append(
                            f"not together with rule {j} (line {rj.line}): that rule "
                            f"wins, {where}, and this edge is left to the next state, "
                            f"{then}")
                if unbounded:
                    j, rj = unbounded
                    msg = (f"rule {j} (line {rj.line}) in state {st.name} has a level "
                           "trigger and stays in the state: while its level holds it "
                           "fires every 2 cycles before this rule, so the reaction "
                           "has no bound")
                    if r.deadline is not None:
                        self.err(f"deadline {r.deadline * 1e9:g} ns cannot be met: "
                                 + msg, r.line)
                    r.worst_cycles, r.worst_path = None, "unbounded: " + msg
                    continue
                busy_wait = worst
                worst += ahead
                r.worst_cycles = I.LATENCY + filt + worst
                r.worst_path = path
                if r.deadline is not None:
                    have = r.worst_cycles * T_ns
                    if have > r.deadline * 1e9 + 1e-6:
                        fix = ""
                        if ahead:
                            fix += (("\n  or" if busy_wait else "\n  to meet it:")
                                    + " keep the earlier rule from matching together with "
                                    "this edge (a condition that excludes it), or put "
                                    "this rule first")
                        if busy_wait:
                            kw = "gap" if worst_busy == I.BUSY_STAY else "entry_gap"
                            need_gap = (worst_busy + 1) * T_ns
                            fix = (f"\n  to meet it: if the bus guarantees this edge comes "
                                   f"at least {need_gap:g} ns after that rule, say so with "
                                   f"'{kw} {need_gap:g}ns'; otherwise restructure so the "
                                   "state is not entered just before the edge") + fix
                        self.err(
                            f"deadline {r.deadline * 1e9:g} ns cannot be met in state "
                            f"{st.name}\n"
                            f"  worst case: {r.worst_cycles} cycles = {have:g} ns "
                            f"at {self.clock_hz / 1e6:g} MHz\n"
                            f"  = {I.LATENCY} cycles fixed reaction"
                            + (f" + {filt} cycles glitch filter" if filt else "")
                            + (f" + {worst} cycles waiting\n  path: {path}" if worst
                               else "\n  the fixed reaction alone is too slow; "
                                    "only a faster clock helps") + fix, r.line)

    # encode
    def encode(self):
        """Pack the checked program into rule words, constants and register
        writes: the Image."""
        img = Image()
        img.source = self.source
        img.clock_hz = self.clock_hz
        img.msb_first = self.msb_first
        img.states = self.states
        img.pins = self.pins
        img.match, img.mask = self.match, self.mask
        names = self.state_num
        img.state_num = dict(names)

        table = []
        tnames = []
        for st in self.states:
            for r in st.rules:
                v = r.table_val
                if v is None:
                    continue
                if v not in table:
                    table.append(v)
                    tnames.append(r.const_name)
                elif r.const_name not in tnames[table.index(v)].split("/"):
                    tnames[table.index(v)] += "/" + r.const_name
                r.f["const_idx"] = table.index(v)
        if len(table) > I.N_CONST:
            self.err(f"program needs {len(table)} distinct constants; "
                     f"the table holds {I.N_CONST}", self.states[0].line)
        img.consts, img.const_names = table, tnames

        by_num = {n: st for st in self.states for nm, n in names.items() if nm == st.name}
        for num in range(max(names.values()) + 1):
            st = by_num.get(num)
            for k in range(I.RULES_PER_STATE):
                if st is not None and k < len(st.rules):
                    r = st.rules[k]
                    if r.is_ret:
                        nxt = I.RET_STATE
                    else:
                        nxt = names[r.next_name]
                        if r.alt_name is not None:
                            assert names[r.alt_name] == nxt | 1, "state allocation"
                    if r.cont is not None:
                        assert names[r.cont] == num + 1, "call continuation"
                    img.words.append(I.pack(next=nxt, **r.f))
                else:
                    img.words.append(0)        # an unused number: never entered

        od = oe = val = 0
        for p in self.pins.values():
            if p.kind == "in":
                continue
            bit = 1 << p.out_idx
            if p.kind == "uio" and p.od:
                od |= bit
                if p.idle == "0":
                    oe |= bit
            elif p.idle != "z":
                if p.kind == "uio":
                    oe |= bit
                if p.idle == "1":
                    val |= bit
        img.cfg = I.cfg_word(od, oe, val, self.msb_first)
        img.filter = sum(1 << p.in_idx for p in self.pins.values() if p.filter)
        img.tscale = self.tscale
        img.pin_inv = 0
        for p in self.pins.values():
            if p.invert:
                if p.kind != "out":
                    img.pin_inv |= 1 << p.in_idx
                if p.kind != "in":
                    img.pin_inv |= 1 << (16 + p.out_idx)
        img.pass_cfg = sum((1 << 8 | dst.out_idx << 4 | src.in_idx) << (16 * k)
                           for k, (src, dst, _) in enumerate(self.passes))
        if self.lane is not None:
            L = self.lane
            tx = L["tx"]
            cfg = I.lane_cfg_word(
                code=L["code"], stuff=L["stuff"], stuff_n=L["stuff_n"], lsb=L["lsb"],
                ch_p=tx[0].out_idx if tx else 0, ch_n=tx[1].out_idx if len(tx) > 1 else 0,
                p_en=1 if tx else 0, n_en=1 if len(tx) > 1 else 0,
                rx_pin=L["rx"].in_idx if L["rx"] is not None else 0, end=L["end"],
                crc_width=L["crc_w"], crc_refl=L["refl"], crc_inv=L["inv"])
            img.lane_writes = [
                (I.CSR_LANE_CFG, cfg), (I.CSR_LANE_BIT, L["period"]),
                (I.CSR_CRC_POLY, L["poly"]), (I.CSR_CRC_INIT, L["init"]),
                (I.CSR_CRC_RESIDUE, L["residue"]),
                (I.CSR_LANE_SYNC, ((0x100 | L["sync"]) if L["sync"] is not None else 0)
                 | (L["skip_tx"] << 9) | (L["skip_rx"] << 13)
                 | (L["first"] << 16) | (L["check"] << 19) | (L["can"] << 20))]
        img.warnings = self.warnings
        img.timing = self.timing
        return img


def compile_text(text, source="<text>"):
    c = _Compiler(text, source)
    c.parse()
    c.check()
    return c.encode()


def compile_file(path):
    path = Path(path)
    return compile_text(path.read_text(), str(path.name))
