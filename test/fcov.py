"""Functional coverage of the RTL suite, sampled from the reference model.

The lockstep model decodes every rule the chip matches and executes, so it
can say which features a test used: trigger sources and edges, qualifiers,
timer conditions, every action field, alternate next states, the lane's
line codes, stuffing, end patterns and CRC widths, the frame buffer's port
contention, FIFO full, every error bit, and the pin and timer options.

Off unless REFLEX_FCOV names a file. The suite then writes the bins that
were hit to that file (JSON) when the simulator exits;
scripts/fcov_report.py merges such files and prints what was missed.
"""

import atexit
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compiler"))
from reflex_c import isa as I  # noqa: E402

EVT = {I.EVT_RISE: "rise", I.EVT_FALL: "fall", I.EVT_HIGH: "high", I.EVT_LOW: "low"}
LEVELS = {I.SRC_CNTZ: "cnt==0", I.SRC_TXNE: "tx fifo not empty", I.SRC_MATCH: "match",
          I.SRC_TXLAST: "tx last", I.SRC_CRC_OK: "crc ok", I.SRC_LANE_BUSY: "lane busy",
          I.SRC_PARITY: "parity"}
LANE_EV = {I.SRC_LANE_DONE: "lane done", I.SRC_LANE_BYTE: "lane byte",
           I.SRC_LANE_END: "lane end", I.SRC_LANE_ERR: "lane error"}
TMR_EVT = {I.EVT_RISE: "elapsed", I.EVT_HIGH: "stopped", I.EVT_LOW: "running"}
P_OPS = ["low", "high", "release", "toggle", "data", "next", "sample"]
D_OPS = ["shift", "load_tx", "store_rx", "xchg", "load_const", "load_meas", "store_rx_last"]
C_OPS = ["dec", "load8", "load_const"]
T_OPS = ["A=const", "B=const", "A=meas", "A=meas/2", "A=meas*2", "B=meas", "B=meas/2",
         "B=meas*2", "capture", "capture, A=const", "capture, B=const", "stop A",
         "stop B", "A+=const", "B+=const"]
L_OPS = ["tx", "tx_crc", "abort", "rx", "rx_stop", "crc_reset"]
M_OPS = ["ptr", "load_mem", "store_mem"]
CODES = ["nrz", "nrzi", "manchester", "bmc"]
STUFF = ["none", "ones", "equal", "ones+hdlc flags"]
ENDS = ["none", "usb", "hold"]
CRCW = ["none", "1-8", "9-16", "17-32"]
FB_PORTS = ["rule", "rx write", "tx read", "host write", "host read"]
ERRS = {I.ERR_RULE: "rule", I.ERR_OVERRUN: "overrun", I.ERR_TX_OVF: "tx fifo overflow",
        I.ERR_TX_UNF: "tx fifo underflow", I.ERR_RX_OVF: "rx fifo overflow"}


def _op(names, v):
    """Name of a field value counted from 1; random programs also use the
    reserved values, which are counted but are not bins."""
    return names[v - 1] if 1 <= v <= len(names) else f"reserved {v}"


def universe():
    """Every bin, by group. A bin is a string."""
    trig = [f"pin {e}" for e in EVT.values()]
    trig += [f"timer {t} {e}" for t in "AB" for e in TMR_EVT.values()]
    trig += [f"{n} {e}" for n in LEVELS.values() for e in ("high", "low")]
    trig += list(LANE_EV.values()) + ["go", "always"]
    qual = ["none"] + [f"{q} {lv}" for q in ("pin", "cnt==0", "match", "tx fifo not empty")
                       for lv in ("high", "low")]
    return {
        "trigger": trig,
        "trigger pin": [f"pin {i}" for i in range(I.N_PINS)],
        "qualifier": qual,
        "timer condition": ["none", "A elapsed", "B elapsed", "A running"],
        "matching": [f"rule {i} wins" for i in range(4)] + ["two or more rules match"],
        "pin action": [f"p{k} {o}" for k in (1, 2) for o in P_OPS]
                      + ["both on one channel"],
        "data op": D_OPS,
        "sample source": ["pin", "zero", "one", "data bit"],
        "counter op": C_OPS,
        "timer op": T_OPS,
        "next state": ["stay", "move", "call", "return"],
        "alternate next": [f"{c} {t}" for c in ("cnt==0", "sample", "match")
                           for t in ("taken", "not taken")],
        "flags": ["event", "error", "halt", "only on alternate"],
        "lane op": L_OPS,
        "frame buffer op": M_OPS,
        "lane tx": [f"code {c}" for c in CODES] + [f"stuff {s}" for s in STUFF]
                   + [f"end {e}" for e in ENDS],
        "lane rx": [f"code {c}" for c in CODES] + [f"stuff {s}" for s in STUFF],
        "lane crc": [f"width {w}" for w in CRCW] + ["reflected", "inverted"],
        "frame buffer contention": [f"{a} + {b}" for i, a in enumerate(FB_PORTS)
                                    for b in FB_PORTS[i + 1:]],
        "fifo": ["tx full", "rx full"],
        "error": list(ERRS.values()),
        "options": ["glitch filter", "input inversion", "output inversion",
                    "timer A scale", "timer B scale", "measure scale", "pass-through 1",
                    "pass-through 2", "open drain", "msb first", "lsb first"],
    }


class Coverage:
    def __init__(self, path):
        self.path = path
        self.hits = collections.defaultdict(collections.Counter)

    def _hit(self, group, name):
        self.hits[group][name] += 1

    def sample(self, m):
        h = self._hit
        if m.fired_word is not None:
            self._trigger(m.fired_word)
            h("matching", f"rule {m.fired[1]} wins")
            if m.n_hits > 1:
                h("matching", "two or more rules match")
        if m.executed is not None:
            self._actions(m, *m.executed)
        if m.run:
            self._running(m)
        if m.lane.busy():
            self._lane(m)
        req = m.frame.req
        if sum(req) > 1:
            for i in range(5):
                for j in range(i + 1, 5):
                    if req[i] and req[j]:
                        h("frame buffer contention", f"{FB_PORTS[i]} + {FB_PORTS[j]}")
        for bit, name in ERRS.items():
            if m.err & bit:
                h("error", name)

    def _trigger(self, w):
        h = self._hit
        f = I.unpack(w)
        src, evt = f["src"], f["evt"]
        if I.SRC_PIN0 <= src < I.SRC_PIN0 + I.N_PINS:
            h("trigger", f"pin {EVT[evt]}")
            h("trigger pin", f"pin {src - I.SRC_PIN0}")
        elif src in (I.SRC_TMRA, I.SRC_TMRB) and evt in TMR_EVT:
            h("trigger", f"timer {'AB'[src - I.SRC_TMRA]} {TMR_EVT[evt]}")
        elif src in LEVELS and evt in (I.EVT_HIGH, I.EVT_LOW):
            h("trigger", f"{LEVELS[src]} {EVT[evt]}")
        elif src in LANE_EV:
            h("trigger", LANE_EV[src])
        elif src == I.SRC_GO:
            h("trigger", "go")
        elif src == I.SRC_ALWAYS:
            h("trigger", "always")
        if not f["qual_en"]:
            h("qualifier", "none")
        else:
            q = f["qual_src"]
            name = {I.QUAL_CNTZ: "cnt==0", I.QUAL_MATCH: "match",
                    I.QUAL_TXNE: "tx fifo not empty"}.get(q, "pin")
            h("qualifier", f"{name} {'high' if f['qual_lvl'] else 'low'}")
        h("timer condition", ["none", "A elapsed", "B elapsed", "A running"][f["tmr_cond"]])

    def _actions(self, m, w, state, nxt, alt, smp):
        h = self._hit
        f = I.unpack(w)
        for k in (1, 2):
            op = f[f"p{k}_op"]
            if op != I.P_NONE and f[f"p{k}_ch"] < I.N_PINS:
                h("pin action", f"p{k} {_op(P_OPS, op)}")
        if (f["p1_op"] != I.P_NONE and f["p2_op"] != I.P_NONE
                and f["p1_ch"] == f["p2_ch"]):
            h("pin action", "both on one channel")
        if f["data_op"] != I.D_NONE:
            h("data op", _op(D_OPS, f["data_op"]))
        if (f["data_op"] == I.D_SHIFT or f["alt_cond"] == I.A_SAMPLE
                or I.P_SAMPLE in (f["p1_op"], f["p2_op"])):
            ss = f["smp_src"]
            h("sample source", "pin" if ss < I.N_PINS else
              {I.SMP_ZERO: "zero", I.SMP_ONE: "one", I.SMP_DATA: "data bit"}[ss])
        if f["cnt_op"] != I.C_NONE:
            h("counter op", _op(C_OPS, f["cnt_op"]))
        if f["tmr_op"] != I.T_NONE:
            h("timer op", _op(T_OPS, f["tmr_op"]))
        if f["link"]:
            h("next state", "return" if f["next"] == I.RET_STATE else "call")
        else:
            h("next state", "stay" if nxt == state else "move")
        if f["alt_cond"] != I.A_NEVER:
            c = {I.A_CNTZ: "cnt==0", I.A_SAMPLE: "sample", I.A_MATCH: "match"}[f["alt_cond"]]
            h("alternate next", f"{c} {'taken' if alt else 'not taken'}")
        for k, name in (("f_event", "event"), ("f_error", "error"), ("f_halt", "halt"),
                        ("f_alt_only", "only on alternate")):
            if f[k]:
                h("flags", name)
        if f["lane_op"] != I.L_NONE:
            h("lane op", _op(L_OPS, f["lane_op"]))
        if f["mem_op"] != I.M_NONE:
            h("frame buffer op", _op(M_OPS, f["mem_op"]))

    def _running(self, m):
        h = self._hit
        if len(m.tx) >= I.FIFO_DEPTH:
            h("fifo", "tx full")
        if len(m.rx) >= I.FIFO_DEPTH:
            h("fifo", "rx full")
        for cond, name in ((m.filt_en, "glitch filter"), (m.inv_in, "input inversion"),
                           (m.inv_out, "output inversion"), (m.tscale & 0xF, "timer A scale"),
                           (m.tscale & 0xF0, "timer B scale"),
                           (m.tscale & 0xF00, "measure scale"),
                           (m.pass_cfg & 0x100, "pass-through 1"),
                           (m.pass_cfg & 0x1000000, "pass-through 2"), (m.od, "open drain")):
            if cond:
                h("options", name)
        h("options", "msb first" if m.msb_first else "lsb first")

    def _lane(self, m):
        h = self._hit
        c = m.lane_cfg
        code, stuff, end, width = c & 3, (c >> 2) & 3, (c >> 22) & 3, (c >> 24) & 63
        if m.lane.tx_on:
            h("lane tx", f"code {CODES[code]}")
            h("lane tx", f"stuff {STUFF[stuff]}")
            if end < len(ENDS):
                h("lane tx", f"end {ENDS[end]}")
        if m.lane.rx_on:
            h("lane rx", f"code {CODES[code]}")
            h("lane rx", f"stuff {STUFF[stuff]}")
        h("lane crc", "width " + ("none" if width == 0 else "1-8" if width <= 8
                                  else "9-16" if width <= 16 else "17-32"))
        if width and (c >> 30) & 1:
            h("lane crc", "reflected")
        if width and (c >> 31) & 1:
            h("lane crc", "inverted")

    def write(self):
        uni = universe()
        out = {"universe": uni,
               "hits": {g: dict(self.hits.get(g, {})) for g in uni}}
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.path).write_text(json.dumps(out, indent=1))


_cov = None


def get():
    """The suite's collector, or None when REFLEX_FCOV is not set."""
    global _cov
    path = os.environ.get("REFLEX_FCOV")
    if path and _cov is None:
        _cov = Coverage(path)
        atexit.register(_cov.write)
    return _cov
