#!/usr/bin/env python3
"""Plain-language summary of `make formal`.

sby prints "DONE (FAIL, rc=0)" for the non-vacuity task 'reach' because that
task is SUPPOSED to fail (expect fail in reflex_latency.sby). This script reads
every task log and says what each result means, so nobody has to remember that.

Exit code 0 only when every proof passed AND every non-vacuity check found its
traces. Anything else is a real problem and exits 1.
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


# (design, task, label, the result that means good, lines when good,
#  lines when bad). A line list may be a function of (result, step).
CHECKS = [
    ("reflex_latency", "prove", "latency proof", "PASS",
     ["4-cycle reaction and all lemmas proven for",
      "every rule program and every host"],
     lambda res, step: [f"prove ended with {res or 'no result'}: a property",
                        "can be broken (see formal/reflex_latency_prove/)"]),
    ("reflex_latency", "reach", "non-vacuity check", "FAIL",
     lambda res, step: [f"the trigger really happens{f' at step {step}' if step else ''}, so the proof",
                        "above is not empty (sby shows this as",
                        "'DONE (FAIL, rc=0)': that is the expected result)"],
     lambda res, step: (["the trigger can never happen: the proof above",
                         "is vacuous and proves nothing"] if res == "PASS"
                        else [f"reach ended with {res or 'no result'}"])),
    ("reflex_lane", "prove", "lane proof", "PASS",
     ["CRC against a reference, CRC append, stuffing",
      "(TX and RX), Manchester mid-bit, TX stop and RX",
      "stop, for every op sequence and any configuration"],
     lambda res, step: [f"prove ended with {res or 'no result'}",
                        "(see formal/reflex_lane_prove/)"]),
    ("reflex_lane", "cover", "lane non-vacuity", "PASS",
     ["every cover point reached from reset"],
     lambda res, step: [f"cover ended with {res or 'no result'}: some",
                        "property can never trigger"]),
    ("reflex_frame", "prove", "frame buffer proof", "PASS",
     ["one port user per cycle, rule never waits, RX and",
      "TX bytes neither lost nor invented and in order,",
      "host served within 6 cycles (slow lane)"],
     lambda res, step: [f"prove ended with {res or 'no result'}",
                        "(see formal/reflex_frame_prove/)"]),
    ("reflex_frame", "cover", "frame non-vacuity", "PASS",
     ["every cover point reached, wait bounds are tight"],
     lambda res, step: [f"cover ended with {res or 'no result'}"]),
]

ok = True
print()
print("=" * 72)
print("formal summary")
print("-" * 72)
for design, task, label, want, good, fail in CHECKS:
    res, step = result(task, design)
    passed = res == want
    ok &= passed
    lines = good if passed else fail
    if callable(lines):
        lines = lines(res, step)
    tag = ("PASS" if task == "prove" else "OK") if passed else "BAD"
    print(f"  {label:<19} {tag:<5} {lines[0]}")
    for line in lines[1:]:
        print(f"{'':28}{line}")
print("-" * 72)
print("formal: ALL GOOD" if ok else "formal: PROBLEM, see above")
print("=" * 72)
sys.exit(0 if ok else 1)
