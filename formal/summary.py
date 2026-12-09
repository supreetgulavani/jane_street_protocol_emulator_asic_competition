#!/usr/bin/env python3
"""Plain-language summary of `make formal`.

sby prints "DONE (FAIL, rc=0)" for the non-vacuity task 'reach' because that
task is SUPPOSED to fail (expect fail in reflex_latency.sby). This script reads
both task logs and says what each result means, so nobody has to remember that.

Exit code 0 only when the proof passed AND the non-vacuity check found its
trace. Anything else is a real problem and exits 1.
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def result(task, design="reflex_latency"):
    log = HERE / f"{design}_{task}" / "logfile.txt"
    if not log.exists():
        return None, ""
    text = log.read_text()
    m = re.search(r"DONE \((\w+)", text)
    step = re.search(r"failed assertion .* step (\d+)", text)
    return (m.group(1) if m else None), (step.group(1) if step else "")


prove, _ = result("prove")
reach, step = result("reach")

ok = True
print()
print("=" * 72)
print("formal summary")
print("-" * 72)

if prove == "PASS":
    print("  latency proof       PASS  4-cycle reaction and all lemmas proven for")
    print("                            every rule program and every host")
else:
    ok = False
    print(f"  latency proof       BAD   prove ended with {prove or 'no result'}: a property")
    print("                            can be broken (see formal/reflex_latency_prove/)")

if reach == "FAIL":
    where = f" at step {step}" if step else ""
    print(f"  non-vacuity check   OK    the trigger really happens{where}, so the proof")
    print("                            above is not empty (sby shows this as")
    print("                            'DONE (FAIL, rc=0)': that is the expected result)")
elif reach == "PASS":
    ok = False
    print("  non-vacuity check   BAD   the trigger can never happen: the proof above")
    print("                            is vacuous and proves nothing")
else:
    ok = False
    print(f"  non-vacuity check   BAD   reach ended with {reach or 'no result'}")

lane, _ = result("prove", "reflex_lane")
cover, _ = result("cover", "reflex_lane")
if lane == "PASS":
    print("  lane proof          PASS  CRC against a reference, CRC append, stuffing")
    print("                            (TX and RX), Manchester mid-bit, TX stop and RX")
    print("                            stop, for every op sequence and any configuration")
else:
    ok = False
    print(f"  lane proof          BAD   prove ended with {lane or 'no result'}")
    print("                            (see formal/reflex_lane_prove/)")
if cover == "PASS":
    print("  lane non-vacuity    OK    every cover point reached from reset")
else:
    ok = False
    print(f"  lane non-vacuity    BAD   cover ended with {cover or 'no result'}: some")
    print("                            property can never trigger")

frame, _ = result("prove", "reflex_frame")
fcover, _ = result("cover", "reflex_frame")
if frame == "PASS":
    print("  frame buffer proof  PASS  one port user per cycle, rule never waits, RX and")
    print("                            TX bytes neither lost nor invented and in order,")
    print("                            host served within 6 cycles (slow lane)")
else:
    ok = False
    print(f"  frame buffer proof  BAD   prove ended with {frame or 'no result'}")
    print("                            (see formal/reflex_frame_prove/)")
if fcover == "PASS":
    print("  frame non-vacuity   OK    every cover point reached, wait bounds are tight")
else:
    ok = False
    print(f"  frame non-vacuity   BAD   cover ended with {fcover or 'no result'}")

print("-" * 72)
print("formal: ALL GOOD" if ok else "formal: PROBLEM, see above")
print("=" * 72)
sys.exit(0 if ok else 1)
