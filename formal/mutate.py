#!/usr/bin/env python3
"""Mutation check for the formal proofs.

Each mutation is a small deliberate bug. The proof must FAIL on every real
bug and PASS on the control and on equivalent mutants (changes that do not
alter behaviour). A real bug that passes means a property is missing or too
weak: this is how a vacuous or tautological property gets found.

    cd formal && python3 mutate.py        (proof first, then BMC from reset to confirm each catch; a few minutes with Yices)
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
R=Path(__file__).resolve().parent.parent
# Each mutation: (file, original code, mutated code). Matching ignores
# whitespace (indentation, tabs vs spaces, spacing around operators), so
# re-indenting the RTL does not break this script. Each original must match
# exactly once, or the script stops before running any proof.
muts={
 "M0 no change (control: must NOT be caught)": ("reflex_io.sv", "`default_nettype none", "`default_nettype none"),
 "M1 output drives the wrong value": ("reflex_io.sv", "out_val[c] <= b; out_oe[c] <= 1'b1;", "out_val[c] <= ~b; out_oe[c] <= 1'b1;"),
 "M2 synchronizer one flop short": ("reflex_io.sv", "assign lvl = (s2 & ~cfg_filter) | (fv & cfg_filter);", "assign lvl = (s1 & ~cfg_filter) | (fv & cfg_filter);"),
 "M3 action register loads every cycle (equivalent: must NOT be caught)": ("reflex_rules.sv", "end else if (fire) begin act <= cache[fire_idx][63:15];", "end else if (1'b1) begin act <= cache[fire_idx][63:15];"),
 "M4 priority picks rule 1 over rule 0": ("reflex_rules.sv", "if (hit[0]) fire_idx = 2'd0; else if (hit[1]) fire_idx = 2'd1;", "if (hit[1]) fire_idx = 2'd1; else if (hit[0]) fire_idx = 2'd0;"),
 "M5 events dropped during fetch": ("reflex_io.sv", "pend <= (pend | live) & ~{1'b0, tmr_clr, 26'd0};", "pend <= pend & ~{1'b0, tmr_clr, 26'd0};"),
 "M6 fetch one cycle longer": ("reflex_seq.sv", "if (fcnt == 3'd4) phase <= PH_READY;", "if (fcnt == 3'd5) phase <= PH_READY;"),
 "M7 FIFO overflow not reported": ("reflex_data.sv", "assign err_tx_ovf = tx_push & tx_full;", "assign err_tx_ovf = 1'b0;"),
 "M8 open-drain channel driven high": ("reflex_io.sv", "default: out_oe[c] <= ~b;", "default: out_oe[c] <= 1'b1;"),
 "M9 one synchronizer flop removed (react in 3)": ("reflex_io.sv", "s2 <= s1;", "s2 <= pins_in;"),
 "M10 glitch filter passes a 3-sample spike": ("reflex_io.sv", "fv <= (fv | (s2 & prev & h2 & h3)) & ~(~s2 & ~prev & ~h2 & ~h3);", "fv <= (fv | (s2 & prev & h2)) & ~(~s2 & ~prev & ~h2);"),
}

def anchor(code):
    """Regex for `code` that tolerates any whitespace between tokens."""
    toks = re.findall(r"\w+|[^\w\s]", code)
    return re.compile(r"\s*".join(re.escape(t) for t in toks))

def mutate(src, a, b):
    hits = list(anchor(a).finditer(src))
    if len(hits) != 1:
        raise SystemExit(f"anchor matched {len(hits)} times (want 1): {a!r}")
    m = hits[0]
    return src[:m.start()] + b + src[m.end():]

# check every anchor before spending time on any proof
for name,(f,a,b) in muts.items():
    try:
        mutate((R/'src'/f).read_text(), a, b)
    except SystemExit as e:
        sys.exit(f"{name}: {f}: {e}")

bad = 0
for name,(f,a,b) in muts.items():
    d=Path(tempfile.mkdtemp(prefix='reflex_mut_'))
    shutil.copytree(R/'src',d/'src'); shutil.copytree(R/'formal',d/'formal',ignore=shutil.ignore_patterns('reflex_latency_*'))
    s=(d/'src'/f).read_text(); (d/'src'/f).write_text(mutate(s,a,b))
    # 1. k-induction proof (seconds). If it passes, the mutant is provably
    #    harmless to every property: NOT CAUGHT.
    # 2. If it fails, BMC from reset (task 'bmc', 20 cycles) must find a real
    #    trace that breaks a property: only then is the mutant "caught". A
    #    failed induction step alone can start from a state the design never
    #    reaches, so it is reported as "unconfirmed", which counts as BAD.
    def sby(task):
        r=subprocess.run(['timeout','900','sby','-f','reflex_latency.sby',task],cwd=d/'formal',capture_output=True,text=True)
        out=r.stdout
        return out, ([l for l in out.splitlines() if ' DONE (' in l] != []), ('DONE (PASS' in out)
    asserts=[]
    out,done,passed=sby('prove')
    if not done:
        res='TIMEOUT'
    elif passed:
        res='NOT CAUGHT'
    else:
        out,done,passed=sby('bmc')
        res='TIMEOUT' if not done else ('unconfirmed' if passed else 'caught')
        asserts=sorted(set(re.findall(r'failed assertion \S+ at (\S+?\.sv:\d+)',out)))
        step=re.search(r'failed assertion .* step (\d+)',out)
        if step: asserts.append(f"(step {step.group(1)} from reset)")
    shutil.rmtree(d, ignore_errors=True)
    expect = 'NOT CAUGHT' if 'must NOT' in name else 'caught'
    ok = res == expect
    bad += 0 if ok else 1
    print(f"{'ok ' if ok else 'BAD'} {name:62} {res:10} {', '.join(asserts)}", flush=True)
sys.exit(1 if bad else 0)
