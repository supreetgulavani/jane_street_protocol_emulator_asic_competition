#!/usr/bin/env python3
"""Mutation check for the formal proofs.

Each mutation is a small deliberate bug. The proof must FAIL on every real
bug and PASS on the control and on equivalent mutants (changes that do not
alter behaviour). A real bug that passes means a property is missing or too
weak: this is how a vacuous or tautological property gets found.

    cd formal && python3 mutate.py [M|L]  (M core, L lane, F frame buffer, default all; proof first, then BMC from reset to confirm each catch; a few minutes with Yices)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
R=Path(__file__).resolve().parent.parent
# sby (and the solvers it calls) come from OSS CAD Suite. Use the usual
# install when sby is not already on PATH, and stop at once if there is
# none: without this every mutant would report TIMEOUT.
_oss = Path.home()/'oss-cad-suite'/'bin'
if not shutil.which('sby') and (_oss/'sby').exists():
    os.environ['PATH'] = f"{_oss}{os.pathsep}{os.environ['PATH']}"
if not shutil.which('sby'):
    sys.exit("sby not found: put OSS CAD Suite on PATH "
             "(export PATH=$HOME/oss-cad-suite/bin:$PATH)")
# Each mutation: (file, original code, mutated code). Matching ignores
# whitespace (indentation, tabs vs spaces, spacing around operators), so
# re-indenting the RTL does not break this script. Each original must match
# exactly once, or the script stops before running any proof.
CORE='reflex_latency.sby'; LANE='reflex_lane.sby'; FRAME='reflex_frame.sby'
# A 4th element names the .sby file that must catch the bug (default CORE).
muts={
 "M0 no change (control: must NOT be caught)": ("reflex_io.sv", "`default_nettype none", "`default_nettype none"),
 "M1 output drives the wrong value": ("reflex_io.sv", "out_val[c] <= b; out_oe[c] <= 1'b1;", "out_val[c] <= ~b; out_oe[c] <= 1'b1;"),
 "M2 synchronizer one flop short": ("reflex_io.sv", "assign lvl = (s2 & ~cfg_filter) | (fv & cfg_filter);", "assign lvl = (s1 & ~cfg_filter) | (fv & cfg_filter);"),
 "M3 action register loads every cycle (equivalent: must NOT be caught)": ("reflex_rules.sv", "end else if (fire) begin act <= win[63:15];", "end else if (1'b1) begin act <= win[63:15];"),
 "M4 priority picks rule 1 over rule 0": ("reflex_rules.sv", "if (hit[0]) fire_idx = 2'd0; else if (hit[1]) fire_idx = 2'd1;", "if (hit[1]) fire_idx = 2'd1; else if (hit[0]) fire_idx = 2'd0;"),
 "M5 events dropped during fetch": ("reflex_io.sv", "pend <= (pend | live) & ~{5'd0, tmr_clr, 26'd0};", "pend <= pend & ~{5'd0, tmr_clr, 26'd0};"),
 "M6 fetch one cycle longer": ("reflex_seq.sv", "if (fcnt == 3'd4) phase <= PH_READY;", "if (fcnt == 3'd5) phase <= PH_READY;"),
 "M7 FIFO overflow not reported": ("reflex_data.sv", "assign err_tx_ovf = tx_push & tx_full;", "assign err_tx_ovf = 1'b0;"),
 "M8 open-drain channel driven high": ("reflex_io.sv", "default: out_oe[c] <= ~b;", "default: out_oe[c] <= 1'b1;"),
 "M9 one synchronizer flop removed (react in 3)": ("reflex_io.sv", "s2 <= s1;", "s2 <= pins_in;"),
 "M10 glitch filter passes a 3-sample spike": ("reflex_io.sv", "fv <= (fv | (s2 & prev & h2 & h3)) & ~(~s2 & ~prev & ~h2 & ~h3);", "fv <= (fv | (s2 & prev & h2)) & ~(~s2 & ~prev & ~h2);"),
 "M11 parity counts the bit shifted in when sending": ("reflex_data.sv", "assign par_bit = (smp_src < 4'd13) ? bit_smp : bit_pre;", "assign par_bit = bit_smp;"),
 "M12 parity not cleared by a counter load": ("reflex_data.sv", "if (cnt_op == C_LOAD8 || cnt_op == C_LOAD_CONST) par_n = 1'b0;", "if (cnt_op == C_LOAD8) par_n = 1'b0;"),
 "M13 parity not cleared by init": ("reflex_data.sv", "last_q <= 1'b0;\n\tpar    <= 1'b0;\nend else begin", "last_q <= 1'b0;\nend else begin"),
 # lane proof (reflex_lane.sby)
 "L0 no change (control: must NOT be caught)": ("reflex_lane.sv", "`default_nettype none", "`default_nettype none", LANE),
 "L1 TX CRC feedback from the wrong bit (reflected)": ("reflex_lane.sv", "crc_step_tx = refl ? (((c >> 1) ^ ((c[0] ^ d) ? p : 32'd0)) & m)", "crc_step_tx = refl ? (((c >> 1) ^ ((c[1] ^ d) ? p : 32'd0)) & m)", LANE),
 "L2 RX CRC not masked to its width": ("reflex_lane.sv", ": (((c << 1) ^ (((|(c & t)) ^ d) ? p : 32'd0)) & m);\nendfunction\n\nlogic op_tx", ": (((c << 1) ^ (((|(c & t)) ^ d) ? p : 32'd0)));\nendfunction\n\nlogic op_tx", LANE),
 "L3 CRC sent without the inversion": ("reflex_lane.sv", "cv = cinv ? ~b_tcrc : b_tcrc;", "cv = b_tcrc;", LANE),
 "L4 CRC one bit short": ("reflex_lane.sv", "if (cleft == 6'd1) n_tph = P_END;", "if (cleft == 6'd2) n_tph = P_END;", LANE),
 "L5 no stuff bit after N ones": ("reflex_lane.sv", "if (!is_stuff && bit_v && n_run == sn) begin n_spend = 1'b1;", "if (!is_stuff && bit_v && n_run == sn + 3'd1) begin n_spend = 1'b1;", LANE),
 "L6 RX keeps the stuff bit as data": ("reflex_lane.sv", "if (raw_v == rrunb) r_err = 1'b1;\n\t\t\t\t\tn_rrun = 3'd1; n_rrunb = raw_v;", "if (raw_v == rrunb) r_err = 1'b1;\n\t\t\t\t\tn_rrun = 3'd1; n_rrunb = raw_v; d_v = raw_v; d_ok = 1'b1;", LANE),
 "L7 RX misses a run of N+1 ones": ("reflex_lane.sv", "if (raw_v && !hflag) r_err = 1'b1;", "", LANE),
 "L8 Manchester halves not complemented": ("reflex_lane.sv", "C_MAN:   begin n_lvl = ~bit_v; n_cur = bit_v; end", "C_MAN:   begin n_lvl = bit_v; n_cur = bit_v; end", LANE),
 "L9 TX underrun stops silently": ("reflex_lane.sv", "n_tx_on = 1'b0; t_err = 1'b1;          // underrun: stop", "n_tx_on = 1'b0;", LANE),
 "L10 RX byte still pushed in the cycle of rx_stop": ("reflex_lane.sv", "n_rx_on = 1'b0; rx_push = 1'b0; r_byte = 1'b0;", "n_rx_on = 1'b0; r_byte = 1'b0;", LANE),
 "L11 BMC 0 changes at mid-bit": ("reflex_lane.sv", "n_lvl  = (code == C_BMC) ? (lvl ^ cur) : cur;", "n_lvl  = (code == C_BMC) ? ~lvl : cur;", LANE),
 "L12 BMC no change at the bit boundary": ("reflex_lane.sv", "C_BMC:   begin n_lvl = ~b_lvl; n_cur = bit_v; end", "C_BMC:   begin n_lvl = b_lvl; n_cur = bit_v; end", LANE),
 "L13 BMC last bit not closed": ("reflex_lane.sv", "n_lvl = (code != C_BMC) ? 1'b1 : (ein ? lvl : ~lvl);", "n_lvl = (code != C_BMC) ? 1'b1 : lvl;", LANE),
 "L14 HDLC flag not reported": ("reflex_lane.sv", "else begin r_flag = 1'b1; r_end = 1'b1; n_rrun = 3'd0; end", "else begin n_rrun = 3'd0; end", LANE),
 "L15 HDLC abort not reported": ("reflex_lane.sv", "if (raw_v) begin r_err = 1'b1; n_rrun = 3'd7; end", "if (raw_v) begin n_rrun = 3'd7; end", LANE),
 "L16 HDLC flag keeps the partial byte": ("reflex_lane.sv", "if (r_algn) begin n_rnb = r_fnb;", "if (r_algn) begin", LANE),
 "L17 HDLC flag does not restart the CRC": ("reflex_lane.sv", "n_rskip = sync[15:13];\n\t\tn_rcrc = crc_init & cmask;\n\tend", "n_rskip = sync[15:13];\n\tend", LANE),
 "L18 HDLC ones after an abort taken as data": ("reflex_lane.sv", "end else if (hflag && rrun == 3'd7 && raw_v) begin", "end else if (1'b0) begin", LANE),
 "L19 HDLC N+1 ones treated as a stuffing error": ("reflex_lane.sv", "n_rrun = (raw_v && hflag) ? sn + 3'd1 : 3'd0;", "n_rrun = 3'd0;", LANE),
 "L20 crc ok with flags reads the live CRC": ("reflex_lane.sv", "assign crc_ok    = hflag ? rcok : crc_live;", "assign crc_ok    = crc_live;", LANE),
 "L21 crc ok with flags taken before the byte's last bit": ("reflex_lane.sv", "if (rpq) rcok <= crc_live;", "if (r_byte) rcok <= crc_live;", LANE),
 # frame buffer proof (reflex_frame.sby)
 "F0 no change (control: must NOT be caught)": ("reflex_frame.sv", "`default_nettype none", "`default_nettype none", FRAME),
 "F1 RX holding register not emptied when written": ("reflex_frame.sv", "if (g_w) wpend <= 1'b0;", "", FRAME),
 "F2 RX byte written one address too far": ("reflex_frame.sv", "waddr  <= rbase + rx_cnt[10:0];", "waddr  <= rbase + rx_cnt[10:0] + 11'd1;", FRAME),
 "F3 TX 'last' on the second-to-last byte": ("reflex_frame.sv", "tlast_q <= (tleft == 12'd1);", "tlast_q <= (tleft == 12'd2);", FRAME),
 "F4 TX prefetch skips a byte": ("reflex_frame.sv", "tptr    <= tptr + 11'd1;", "tptr    <= tptr + 11'd2;", FRAME),
 "F5 rule access waits for an RX write": ("reflex_frame.sv", "assign g_rule   = rule_acc;", "assign g_rule   = rule_acc & ~wpend;", FRAME),
 "F6 stale slot start survives a FIFO TX": ("reflex_frame.sv", "if (is_tx && !slot) begin tsel <= 1'b0; go_pend <= 1'b0; end", "if (is_tx && !slot) begin tsel <= 1'b0; end", FRAME),
 "F7 no new host prefetch after a host write": ("reflex_frame.sv", "if (g_hw) begin hwpend <= 1'b0; hrreq <= 1'b1; end", "if (g_hw) begin hwpend <= 1'b0; end", FRAME),
 "F8 host read and host write granted together": ("reflex_frame.sv", "assign g_hr     = ~g_rule & ~g_w & ~g_t & ~g_hw & hrreq;", "assign g_hr     = ~g_rule & ~g_w & ~g_t & hrreq;", FRAME),
 "F9 old frame's prefetch kept on a slot restart": ("reflex_frame.sv", "if (g_t) rd_who <= W_NONE;       // a prefetch of the old frame: dropped", "", FRAME),
 "F10 plain TX after a slot TX takes its first byte from the buffer": ("reflex_frame.sv", "assign tx_buf = tx_cfg[31] | (tsel & ~(is_tx & ~slot));", "assign tx_buf = tx_cfg[31] | tsel;", FRAME),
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
for name,(f,a,b,*sb) in muts.items():
    try:
        mutate((R/'src'/f).read_text(), a, b)
    except SystemExit as e:
        sys.exit(f"{name}: {f}: {e}")

# optional argument: run only mutations whose name starts with it (M, L or F)
only = sys.argv[1] if len(sys.argv) > 1 else ''
bad = 0
for name,(f,a,b,*sb) in muts.items():
    if not name.startswith(only): continue
    d=Path(tempfile.mkdtemp(prefix='reflex_mut_'))
    shutil.copytree(R/'src',d/'src'); shutil.copytree(R/'formal',d/'formal',ignore=shutil.ignore_patterns('reflex_latency_*','reflex_lane_*','reflex_frame_*'))
    s=(d/'src'/f).read_text(); (d/'src'/f).write_text(mutate(s,a,b))
    # 1. k-induction proof (seconds). If it passes, the mutant is provably
    #    harmless to every property: NOT CAUGHT.
    # 2. If it fails, BMC from reset (task 'bmc', 20 cycles) must find a real
    #    trace that breaks a property: only then is the mutant "caught". A
    #    failed induction step alone can start from a state the design never
    #    reaches, so it is reported as "unconfirmed", which counts as BAD.
    def sby(task):
        r=subprocess.run(['timeout','900','sby','-f',(sb or [CORE])[0],task],cwd=d/'formal',capture_output=True,text=True)
        out=r.stdout
        done=[l for l in out.splitlines() if ' DONE (' in l] != []
        if not done and r.returncode != 124:
            # sby stopped without a result (tool or syntax error), not
            # the 900 s limit: show why instead of calling it a timeout
            tail=(out+r.stderr).strip().splitlines()[-5:]
            print(f"    {task}: sby exit {r.returncode}: " + " | ".join(tail), flush=True)
        return out, done, ('DONE (PASS' in out), r.returncode
    asserts=[]
    out,done,passed,rc=sby('prove')
    if not done:
        res='TIMEOUT' if rc == 124 else 'ERROR'
    elif passed:
        res='NOT CAUGHT'
    else:
        out,done,passed,rc=sby('bmc')
        res=('TIMEOUT' if rc == 124 else 'ERROR') if not done else ('unconfirmed' if passed else 'caught')
        asserts=sorted(set(re.findall(r'failed assertion \S+ at (\S+?\.sv:\d+)',out)))
        step=re.search(r'failed assertion .* step (\d+)',out)
        if step: asserts.append(f"(step {step.group(1)} from reset)")
    shutil.rmtree(d, ignore_errors=True)
    expect = 'NOT CAUGHT' if 'must NOT' in name else 'caught'
    ok = res == expect
    bad += 0 if ok else 1
    print(f"{'ok ' if ok else 'BAD'} {name:62} {res:10} {', '.join(asserts)}", flush=True)
sys.exit(1 if bad else 0)
