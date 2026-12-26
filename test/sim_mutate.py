"""Simulation mutants: logic the formal proofs do not cover (TIMER_SCALE
and PIN_INV). Each mutant is one deliberate bug, applied to a copy of src/;
the cocotb tests must fail on it. src/ itself is never changed.

  python3 sim_mutate.py            every mutant
  python3 sim_mutate.py P          only those whose name starts with P

A mutant is caught when one of its tests fails. The fast directed tests in
test_reconf run first; the protocol programs that use the feature run only
if those miss it. S0 is the control: nothing changed, every test must pass.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

T = Path(__file__).resolve().parent
R = T.parent

DIRECTED = "test_reconf"
SCALE_PROGRAMS = "test_ir_nec,test_wiegand,test_modbus"
INV_PROGRAMS = "test_ir_nec_rx"

# name: (file, text, replacement, programs tried if the directed tests miss it)
MUTS = {
    "S0 no change (control: must NOT be caught)":
        ("reflex_timer.sv", "", "", SCALE_PROGRAMS + "," + INV_PROGRAMS),
    "S1 timers A and B take each other's shift":
        ("reflex_timer.sv", "<< (on_b ? sh_b : sh_a);", "<< (on_b ? sh_a : sh_b);", SCALE_PROGRAMS),
    "S2 timer B ignores its shift":
        ("reflex_timer.sv", "<< (on_b ? sh_b : sh_a);", "<< (on_b ? 4'd0 : sh_a);", SCALE_PROGRAMS),
    "S3 constant shift loses its top bit (8 to 15 act as 0 to 7)":
        ("reflex_timer.sv", "<< (on_b ? sh_b : sh_a);", "<< ((on_b ? sh_b : sh_a) & 4'd7);", SCALE_PROGRAMS),
    "S4 timer loaded from the measure without the shift":
        ("reflex_timer.sv", "assign m_cyc = {15'd0, m_src} << sh_m;", "assign m_cyc = {15'd0, m_src};", SCALE_PROGRAMS),
    "S5 capture not divided by the measure shift":
        ("reflex_timer.sv", "assign gap_sh = gap >> sh_m;", "assign gap_sh = gap;", SCALE_PROGRAMS),
    "S6 TIMER_SCALE drops the measure field":
        ("reflex_host.sv", "tmr_scale   <= wdata[11:0];", "tmr_scale   <= {4'd0, wdata[7:0]};", SCALE_PROGRAMS),
    "P1 inputs not inverted":
        ("tt_um_supreetgulavani_reflex.sv", ".pins_in({ui_in[7:3], uio_in} ^ inv_in),",
         ".pins_in({ui_in[7:3], uio_in}),", INV_PROGRAMS),
    "P2 only the channels' inputs inverted, not in[0..4]":
        ("tt_um_supreetgulavani_reflex.sv", ".pins_in({ui_in[7:3], uio_in} ^ inv_in),",
         ".pins_in({ui_in[7:3], uio_in ^ inv_in[7:0]}),", INV_PROGRAMS),
    "P3 out[0..4] not inverted":
        ("tt_um_supreetgulavani_reflex.sv", "{out_val[12:8] ^ inv_out[12:8], err_any",
         "{out_val[12:8], err_any", INV_PROGRAMS),
    "P4 push-pull channels not inverted":
        ("tt_um_supreetgulavani_reflex.sv", "(out_val[7:0] ^ inv_out[7:0]) & ~cfg_od",
         "out_val[7:0] & ~cfg_od", INV_PROGRAMS),
    "P5 open-drain channels inverted too":
        ("tt_um_supreetgulavani_reflex.sv", "assign uio_oe  = out_oe;",
         "assign uio_oe  = out_oe ^ (inv_out[7:0] & cfg_od);", INV_PROGRAMS),
    "P6 input inversion takes the output field":
        ("reflex_host.sv", "inv_in  <= wdata[12:0];", "inv_in  <= wdata[28:16];", INV_PROGRAMS),
}


def run(src, build, modules):
    """Run cocotb on the sources in `src`; return the names of failed tests."""
    res = build / f"results_{modules.replace(',', '_')}.xml"
    env = dict(os.environ, COCOTB_RESULTS_FILE=str(res))
    subprocess.run(["make", "-s", f"SRC_DIR={src}", f"SIM_BUILD={build}/sim",
                    f"COCOTB_TEST_MODULES={modules}"],
                   cwd=T, env=env, capture_output=True, text=True)
    if not res.exists():
        return ["(no results: the build failed)"]
    xml = res.read_text()
    failed = []
    for m in re.finditer(r'<testcase\b[^>]*?\sname="([^"]+)"[^>]*?(/>|>(.*?)</testcase>)', xml, re.S):
        if m.group(3) and ("<failure" in m.group(3) or "<error" in m.group(3)):
            failed.append(m.group(1))
    if not re.search(r"<testcase", xml):
        failed.append("(no tests ran)")
    return failed


only = sys.argv[1] if len(sys.argv) > 1 else ""
bad = 0
for name, (f, a, b, programs) in MUTS.items():
    if not name.startswith(only):
        continue
    control = name.startswith("S0")
    d = Path(tempfile.mkdtemp(prefix="reflex_simmut_"))
    shutil.copytree(R / "src", d / "src")
    if a:
        s = (d / "src" / f).read_text()
        assert s.count(a) == 1, f"{name}: the text to mutate must occur once in {f}"
        (d / "src" / f).write_text(s.replace(a, b))
    failed = run(d / "src", d, DIRECTED)
    by = DIRECTED
    if not failed or control:
        more = run(d / "src", d, programs)
        if control:
            failed += more
            by = f"{DIRECTED},{programs}"
        elif more:
            failed, by = more, programs
    caught = bool(failed)
    ok = caught != control
    bad += not ok
    what = ("NOT CAUGHT" if not caught else "caught by " + by + ": " + ", ".join(failed[:3]))
    print(f"{'ok ' if ok else 'BAD'} {name:<62} {what}", flush=True)
    shutil.rmtree(d, ignore_errors=True)
sys.exit(1 if bad else 0)
