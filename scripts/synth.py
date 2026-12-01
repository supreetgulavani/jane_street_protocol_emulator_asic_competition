"""############################################################
# Filename: synth.py
# Description: 	Yosys synthesis check and cell counts
# - Synthesizes the core w/ SRAM macro as a black box
# - Prints generic gate cell and flop counts per module
# - Early warning check, not signoff
# - Real numbers from TinyTapeout harden
#  REFLEX_LIB=/path/to/cells.lib python3 scripts/synth.py
#
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "tt_um_supreetgulavani_reflex"
SRC = sorted(str(p) for p in (ROOT / "src").glob("*.sv"))

BLACKBOX = """
(* blackbox *)
module RM_IHPSG13_1P_256x64_c2_bm_bist (
    input A_CLK, input A_MEN, input A_WEN, input A_REN, input [7:0] A_ADDR,
    input [63:0] A_DIN, input A_DLY, output [63:0] A_DOUT, input [63:0] A_BM,
    input A_BIST_CLK, input A_BIST_EN, input A_BIST_MEN, input A_BIST_WEN,
    input A_BIST_REN, input [7:0] A_BIST_ADDR, input [63:0] A_BIST_DIN,
    input [63:0] A_BIST_BM);
endmodule
"""


def yosys(script):
    r = subprocess.run(["yosys", "-p", script], capture_output=True, text=True)
    if r.returncode != 0:
        sys.stdout.write(r.stdout[-3000:] + r.stderr[-3000:])
        sys.exit("yosys failed")
    return r.stdout


def main():
    lib = os.environ.get("REFLEX_LIB")
    with tempfile.TemporaryDirectory() as td:
        bb = Path(td) / "bb.v"
        bb.write_text(BLACKBOX)
        read = (f"read_verilog -sv -DREFLEX_USE_IHP_SRAM {bb} {' '.join(SRC)}; "
                f"hierarchy -check -top {TOP}; ")
        out = yosys(read + "synth -top " + TOP + "; stat")
        if re.search(r"\$_DLATCH|\$dlatch", out):
            sys.exit("ERROR: latches inferred")
        print("module                              cells   flops")
        total_c = total_f = 0
        out = out[out.rindex("Printing statistics"):]
        for m in re.finditer(r"=== (\S+) ===(.*?)(?==== |\Z)", out, re.S):
            name, body = m.group(1), m.group(2)
            if name == "design" or "hierarchy" in name:
                continue
            # Generic gate counts, one per line. Older Yosys prints
            # "  $_AND_   4", Yosys 0.5x+ prints "  4   $_AND_". Counting only
            # $_..._ gates leaves out submodule instances and the SRAM macro
            # in both formats.
            gates = [(t, int(n)) for t, n in re.findall(r"^\s+(\$_\S+_)\s+(\d+)\s*$", body, re.M)]
            gates += [(t, int(n)) for n, t in re.findall(r"^\s+(\d+)\s+(\$_\S+_)\s*$", body, re.M)]
            c = sum(n for _, n in gates)
            flops = sum(n for t, n in gates if "DFF" in t)
            total_c += c
            total_f += flops
            print(f"{name:<34} {c:6d}  {flops:6d}")
        print(f"{'total (plus one 256x64 SRAM macro)':<34} {total_c:6d}  {total_f:6d}")
        if lib:
            out = yosys(read + f"synth -top {TOP} -flatten; dfflibmap -liberty {lib}; "
                        f"abc -liberty {lib} -script +strash;map;topo;stime,-p; "
                        f"opt_clean; stat -liberty {lib}")
            area = re.search(r"Chip area for (?:top )?module.*?:\s+([\d.]+)", out)
            cells = re.findall(r"Number of cells:\s+(\d+)", out)
            delay = re.findall(r"Delay\s*=\s*([\d.]+)\s*ps", out)
            print(f"\nmapped to {Path(lib).name}:")
            if cells:
                print(f"  cells              {cells[-1]}")
            if area:
                print(f"  cell area          {float(area.group(1)):.0f} um^2 "
                      "(8x4 tiles is about 1 000 000 um^2; the SRAM macro adds 93 180)")
            if delay:
                worst = max(float(d) for d in delay)
                print(f"  longest path       {worst / 1000:.2f} ns by ABC, no wires "
                      "(clock period 20 ns)")


if __name__ == "__main__":
    main()
