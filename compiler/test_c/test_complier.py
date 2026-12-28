"""############################################################
# Filename: test_compiler.py
# Description:  every example compiles, every check refuses a program
#               that is wrong in exactly that way, and 
#               encoding round-trips
#
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

import re
from pathlib import Path

import pytest

from reflex_c import CompileError, compile_file, compile_text, isa as I

PROGRAMS = Path(__file__).resolve().parents[2] / "programs"
GOOD = sorted(PROGRAMS.glob("*.rfx"))
HDR = "clock 50MHz\npin a = in[0]\npin y = out[0] idle 0\npin od = uio[1] open-drain idle z\n"


def bad(body, pattern, header=HDR):
    with pytest.raises(CompileError) as e:
        compile_text(header + body, "t.rfx")
    assert re.search(pattern, str(e.value)), str(e.value)
    return str(e.value)


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_examples_compile_without_warnings(path):
    img = compile_file(path)
    assert img.warnings == []
    # one word block per state number; branch pairs may leave a number unused
    nums = sorted(img.state_num.values())
    assert len(set(nums)) == len(img.states) and nums[0] == 0
    assert len(img.words) == 4 * (nums[-1] + 1) <= I.N_RULES
    assert len(img.consts) <= I.N_CONST
    assert all(0 <= w < 1 << 64 for w in img.words)
    # every output form is produced
    assert img.hex().count("\n") == I.N_RULES
    assert len(img.loader_bytes()) == 5 * len(img.csr_writes())
    # a load replaces the previous program: every lane register and both
    # frame buffer windows are written, whether or not this program uses them
    addrs = [a for a, _ in img.csr_writes()]
    for reg in (I.CSR_LANE_CFG, I.CSR_LANE_BIT, I.CSR_CRC_POLY, I.CSR_CRC_INIT,
                I.CSR_CRC_RESIDUE, I.CSR_LANE_SYNC, I.CSR_FBUF_TX, I.CSR_FBUF_RX):
        assert addrs.count(reg) == 1, f"register {reg} written {addrs.count(reg)} times"
    assert (I.CSR_FBUF_TX, 0) in img.csr_writes() and (I.CSR_FBUF_RX, 0) in img.csr_writes()
    assert I.CSR_START not in addrs, "START belongs to the host"
    assert img.listing().startswith("REFLEX listing")


def test_pack_unpack_roundtrip():
    f = dict(src=17, evt=1, qual_en=1, qual_src=13, qual_lvl=1, tmr_cond=3, p1_ch=12,
             p1_op=6, p2_ch=3, p2_op=4, data_op=5, smp_src=15, cnt_op=3, tmr_op=11,
             const_idx=9, next=63, lane_op=6, mem_op=2, link=1, alt_cond=2, f_event=1, f_error=0,
             f_halt=1, f_alt_only=1)
    assert I.unpack(I.pack(**f)) == f
    with pytest.raises(ValueError):
        I.pack(next=64)


def test_real_units_become_cycles():
    img = compile_text(HDR + "const B = 115200 baud\nconst H = 1MHz / 2\nconst U = 4.7us\n"
                       "state S:\n  on a rise: timer A = B -> T\n"
                       "state T:\n  on timer A: timer A = H -> U\n"
                       "state U:\n  on timer A: timer A = U -> S\n")
    assert img.consts == [434, 25, 235]


def test_same_program_other_clock():
    src = (PROGRAMS / "uart_tx.rfx").read_text()
    assert compile_text(src.replace("60MHz", "25MHz")).consts == [217]


# one test per check

def test_refuses_value_that_does_not_fit_16_bits():
    # only a timer can scale a value: a 300-baud bit (166 667 cycles at 50 MHz)
    # is fine for a timer, not for a byte or a count
    bad("const SLOW = 300 baud\nstate S:\n  on a rise: cnt = SLOW\n", "does not fit 16 bits")
    bad("state S:\n  on a rise: cnt = 70000\n", "does not fit 16 bits")
    bad("const VERY = 60s\nstate S:\n  on a rise: timer A = VERY\n", "does not fit a timer")


TIMED = "state S:\n  on a rise: timer A = {a} -> T\nstate T:\n  on timer A: timer B = {b} -> S\n"


def test_timer_scale_is_picked_per_timer():
    """A timer loaded from a constant too long for 16 bits gets the smallest
    shift that fits all its loads; the table stores cycles >> shift."""
    img = compile_text(HDR + "const LEAD = 9ms\nconst BIT = 562.5us\n"
                       + TIMED.format(a="LEAD", b="BIT"), "t.rfx")
    # 9 ms = 450 000 cycles at 50 MHz: shift 3 (8 x 56 250); BIT = 28 125 fits
    assert img.tscale == 3 and img.consts == [56250, 28125]
    assert (I.CSR_TIMER_SCALE, 3) in img.csr_writes()
    assert any("timer A scale 8" in t for t in img.timing)
    # a declared scale wins, and B and the measure have their own fields
    img = compile_text(HDR + "timer B scale 16\nmeasure scale 4\n"
                       + TIMED.format(a="100us", b="100us"), "t.rfx")
    assert img.tscale == (4 << 4) | (2 << 8) and img.consts == [5000, 313]
    # a short program needs no scale, and still writes 0 (no leftover scale)
    img = compile_text(HDR + TIMED.format(a="10us", b="10us"), "t.rfx")
    assert img.tscale == 0 and (I.CSR_TIMER_SCALE, 0) in img.csr_writes()


def test_refuses_bad_timer_scale():
    bad("timer A scale 3\n" + TIMED.format(a="10us", b="10us"), "power of two")
    bad("timer A scale 65536\n" + TIMED.format(a="10us", b="10us"), "power of two")
    bad("timer A scale 2\ntimer A scale 4\n" + TIMED.format(a="10us", b="10us"),
        "declared twice")
    bad("timer A scale 1024\n" + TIMED.format(a="100ns", b="10us"), "rounds to 0")
    bad("timer A scale 1\n" + TIMED.format(a="2ms", b="10us"), "more than 0xFFFF")
    bad("const L = 9ms\nstate S:\n  on a rise: timer A = L; cnt = L -> S\n",
        "cnt: constant L = 450000 does not fit 16 bits")
    # C fits 16 bits, but timer A is scaled for LEAD: the count would see C / 8
    bad("const LEAD = 9ms\nconst C = 200cycles\nstate S:\n"
        "  on a rise: timer A = LEAD -> T\nstate T:\n  on timer A: timer A = C; cnt = C -> S\n",
        "also uses it in another action, which would see it divided by 8")


def test_invert_pin_option():
    img = compile_text("clock 50MHz\npin a = in[0] invert\npin y = out[1] idle 0 invert\n"
                       "pin b = uio[2] push-pull idle 0 invert\n"
                       "state S:\n  on a rise: drive y 1; drive b 1\n", "t.rfx")
    assert img.pin_inv == (1 << 8) | (1 << 2) | (((1 << 9) | (1 << 2)) << 16)
    assert (I.CSR_PIN_INV, img.pin_inv) in img.csr_writes()
    assert "invert" in img.listing()
    bad("pin z = uio[3] open-drain invert\nstate S:\n  on a rise: drive y 1\n",
        "cannot be inverted")


def test_refuses_unknown_state_pin_const():
    bad("state S:\n  on a rise: -> NOWHERE\n", "unknown state 'NOWHERE'")
    bad("state S:\n  on b rise: drive y 1\n", "unknown pin 'b'")
    bad("state S:\n  on a rise: timer A = NOPE\n", "cannot understand value")


def test_refuses_fifth_rule_and_65th_state():
    bad("state S:\n" + "  on a rise: drive y 1\n" * 5, "has 5 rules")
    body = "".join(f"state S{i}:\n  on a rise: -> S{(i + 1) % 65}\n" for i in range(65))
    bad(body, "65 states")


def test_refuses_17_constants():
    body = "".join(f"state S{i}:\n  on a rise: timer A = {100 + i}us -> S{(i + 1) % 17}\n"
                   for i in range(17))
    bad(body, "17 distinct constants")


def test_refuses_open_drain_driven_high():
    bad("state S:\n  on a rise: drive od 1\n", "open-drain pin 'od' is never driven high")
    bad("state S:\n  on a rise: nop\n", "cannot idle driven high",
        header="clock 50MHz\npin a = in[0]\npin od = uio[1] open-drain idle 1\n")


def test_refuses_wrong_pin_directions():
    bad("state S:\n  on a rise: drive a 1\n", "dedicated input and cannot be driven")
    bad("state S:\n  on y rise: nop\n", "dedicated output and cannot be a trigger")
    bad("state S:\n  on a rise: release y\n", "cannot be released")


def test_refuses_rule_that_does_not_fit_one_word():
    bad("state S:\n  on a rise: drive y 1; drive od 0; toggle y\n", "at most 2 pins|same pin")
    bad("state S:\n  on a rise: shift a; load_tx\n", "only one data operation")
    bad("state S:\n  on a rise: timer A = 5us; cnt = 12\n", "only one constant")
    bad("state S:\n  on a rise: timer A = 5us; timer B = 9us\n", "only one timer")
    bad("state S:\n  on a rise: capture; timer A = meas\n", "capture combines only")
    bad("state S:\n  on a rise if a high and od low: nop\n", "only one pin/data condition")


def test_refuses_timer_shorter_than_busy_window():
    msg = bad("const T = 60ns\nstate S:\n  on a rise: timer A = T -> U\n"
              "state U:\n  on timer A: -> S\n", "cannot run sooner than 7 cycles")
    assert "rule fetch takes 6 cycles" in msg
    bad("const T = 20ns\nstate S:\n  on a rise: timer A = T\n", "sooner than 2 cycles")
    compile_text(HDR + "const T = 140ns\nstate S:\n  on a rise: timer A = T -> U\n"
                       "state U:\n  on timer A: -> S\n")


def test_deadline_met_when_engine_is_armed():
    img = compile_text(HDR + "state S:\n  on a rise entry_gap 140ns deadline 80ns: drive y 1 -> T\n"
                             "state T:\n  on a fall entry_gap 140ns deadline 80ns: drive y 0 -> S\n")
    assert [r.worst_cycles for st in img.states for r in st.rules] == [4, 4]


def test_deadline_refused_with_the_path_that_breaks_it():
    msg = bad("state S:\n  on a rise: drive y 1 -> T\n"
              "state T:\n  on a fall deadline 100ns: drive y 0 -> S\n",
              "deadline 100 ns cannot be met in state T")
    assert "10 cycles = 200 ns" in msg
    assert "after S rule 0" in msg and "rule fetch keeps the engine busy 6 cycles" in msg
    assert "entry_gap 140ns" in msg


def test_deadline_shorter_than_fixed_latency_is_always_refused():
    msg = bad("state S:\n  on a rise gap 40ns deadline 60ns: toggle y\n", "cannot be met")
    assert "fixed reaction alone is too slow" in msg


def test_warnings():
    img = compile_text(HDR + "state S:\n  on a rise: drive y 1\n  on a rise: drive y 0\n"
                             "state DEAD:\n  on a fall: -> S\n")
    text = "\n".join(img.warnings)
    assert "can never fire" in text and "state DEAD is unreachable" in text
    img = compile_text(HDR + "state S:\n  on a rise if od low: drive y 1\n"
                             "  on a rise if a high: drive y 0\n")
    assert "overlaps" in img.warnings[0]
    # conditional rule followed by a catch-all is the normal idiom: no warning
    assert compile_text(HDR + "state S:\n  on a rise if od low: drive y 1\n"
                              "  on a rise: drive y 0\n").warnings == []


# the deliberately bad example programs

@pytest.mark.parametrize("name,pattern", [
    ("i2c_target_slow_clock.rfx", r"deadline 900 ns cannot be met"),
    ("i2c_od_driven_high.rfx", r"open-drain pin 'sda' is never driven high"),
    ("spi_target_no_gap.rfx", r"deadline 100 ns cannot be met in state XFER"),
    ("timer_in_fetch.rfx", r"cannot run sooner than 7 cycles"),
])
def test_bad_programs_are_refused(name, pattern):
    with pytest.raises(CompileError) as e:
        compile_file(PROGRAMS / "bad" / name)
    assert re.search(pattern, str(e.value)), str(e.value)


SIB = HDR + "pin b = in[1]\npin c = in[2]\n"


def test_deadline_counts_an_earlier_rule_that_matches_first():
    # review defect 2: a and c rise together, rule 0 fires, rule 1 answers 2 cycles later
    msg = bad("state S:\n  on a rise: toggle y\n  on c rise gap 40ns deadline 80ns: toggle y\n",
              r"deadline 80 ns cannot be met", header=SIB)
    assert "rule 0 (line" in msg and "put this rule first" in msg
    img = compile_text(SIB + "state S:\n  on a rise gap 40ns: toggle y\n"
                             "  on c rise gap 40ns deadline 120ns: toggle y\n")
    assert [r.worst_cycles for r in img.states[0].rules] == [4, 4 + I.BUSY_STAY + 1]
    # the same rules the other way round: the edge with the deadline goes first
    img = compile_text(SIB + "state S:\n  on c rise gap 40ns deadline 80ns: toggle y\n"
                             "  on a rise: toggle y\n")
    assert img.states[0].rules[0].worst_cycles == 4


def test_deadline_ignores_rules_that_cannot_match_with_it():
    # the same trigger: one event, one of the two rules fires
    img = compile_text(SIB + "state S:\n  on c rise if cnt==0 gap 40ns deadline 80ns: toggle y\n"
                             "  on c rise gap 40ns deadline 80ns: toggle y\n")
    assert [r.worst_cycles for r in img.states[0].rules] == [4, 4]
    # conditions that exclude each other
    img = compile_text(SIB + "state S:\n  on a rise if b high: toggle y\n"
                             "  on c rise if b low gap 40ns deadline 80ns: toggle y\n")
    assert img.states[0].rules[1].worst_cycles == 4


def test_deadline_refused_behind_a_level_rule_that_stays():
    bad("state S:\n  on tx_ready: load_tx\n  on c rise deadline 200ns: toggle y\n",
        r"level trigger and stays in the state.*no bound", header=SIB)


def test_listing_names_an_earlier_rule_that_leaves_the_state():
    img = compile_text(SIB + "state S:\n  on b rise: -> T\n"
                             "  on c rise gap 40ns entry_gap 140ns deadline 80ns: toggle y\n"
                             "state T:\n  on b fall: -> S\n")
    assert img.states[0].rules[1].worst_cycles == 4
    lst = img.listing()
    assert "assumes: not together with rule 0" in lst
    assert "goes to T" in lst and "nothing answers it" in lst


def test_deadline_relative_timer_encodes():
    src = ("clock 50MHz\npin y = out[0] idle 0\n"
           "state S:\n  on timer A: toggle y; timer A += 100cycles\n"
           "  on timer B: toggle y; timer B += 7cycles\n")
    img = compile_text(src)
    assert I.unpack(img.words[0])["tmr_op"] == I.T_A_ADD
    assert I.unpack(img.words[1])["tmr_op"] == I.T_B_ADD
    assert img.consts == [100, 7]


def test_glitch_filter_option():
    src = ("clock 50MHz\npin a = in[0] filter\npin s = uio[2] open-drain idle z filter\n"
           "pin c = in[1]\npin y = out[0] idle 0\n"
           "state S:\n  on a rise gap 40ns deadline 160ns: toggle y\n"
           "  on c rise gap 40ns deadline 120ns: toggle y\n")
    img = compile_text(src)
    assert img.filter == (1 << 8) | (1 << 2)            # in[0] is index 8, uio[2] is 2
    assert (I.CSR_FILTER, img.filter) in img.csr_writes()
    # a filtered pin costs FILTER_DELAY more: 160 ns is 8 cycles, 140 ns is not enough
    msg = bad(src.replace("deadline 160ns", "deadline 140ns").split("clock 50MHz\n", 1)[1],
              r"glitch filter", header="clock 50MHz\n")
    assert f"{I.LATENCY + I.FILTER_DELAY} cycles" in msg
    bad("pin z = out[1] idle 0 filter\nstate S:\n  on a rise: toggle y\n",
        r"only inputs can be filtered")


def test_last_tag_trigger_and_action():
    img = compile_text("clock 50MHz\npin y = out[0] idle 0\n"
                       "state S:\n  on tx_ready: load_tx -> T\n"
                       "state T:\n  on tx_last if timer A elapsed: store_rx_last -> S\n"
                       "  on tx_more: store_rx -> S\n")
    w = [I.unpack(x) for x in img.words[4:6]]
    assert (w[0]["src"], w[0]["evt"], w[0]["tmr_cond"], w[0]["data_op"]) == \
        (I.SRC_TXLAST, I.EVT_HIGH, I.TC_A_ELAPSED, I.D_STORE_RX_LAST)
    assert (w[1]["src"], w[1]["evt"]) == (I.SRC_TXLAST, I.EVT_LOW)


def test_branch_targets_are_numbered_in_pairs():
    img = compile_text(HDR + "state S:\n  on a rise: cnt = 8 -> T\n"
                             "state T:\n  on a rise: cnt-- -> U | cnt==0 -> V\n"
                             "state V:\n  on a fall: -> S\nstate U:\n  on a fall: -> T\n")
    n = img.state_num
    assert n["S"] == 0 and n["U"] % 2 == 0 and n["V"] == n["U"] | 1
    w = I.unpack(img.words[4 * n["T"]])
    assert w["next"] == n["U"] and w["link"] == 0


def test_branch_pair_conflicts_are_refused():
    bad("state S:\n  on a rise: -> T | cnt==0 -> U\n  on a fall: -> U | cnt==0 -> T\n"
        "state T:\n  on a rise: -> S\nstate U:\n  on a rise: -> S\n",
        r"cannot be numbered")
    bad("state S:\n  on a rise: -> T\nstate T:\n  on a rise: -> T | cnt==0 -> S\n",
        r"where the program starts")


def test_lane_line_and_ops():
    src = ("clock 60MHz\npin dp = uio[0] idle 0\npin dm = uio[1] idle 1\n"
           "lane code nrzi rate 1.5MHz stuff ones 6 order lsb tx dm dp rx dp crc 16 "
           "poly 0xA001 init 0xFFFF residue 0xB001 reflect invert sync 0x80 skip 2 1 end usb\n"
           "state S:\n  on host_go: lane tx_crc -> T\nstate T:\n  on lane done: event -> S\n"
           "  on crc ok: lane rx_stop -> S\n")
    img = compile_text(src)
    w = dict(img.lane_writes)
    assert w[I.CSR_LANE_BIT] == 40                                   # 60 MHz / 1.5 MHz
    assert w[I.CSR_LANE_CFG] == I.lane_cfg_word(
        code=I.LC_NRZI, stuff=I.LS_ONES, stuff_n=6, lsb=1, ch_p=1, ch_n=0, p_en=1, n_en=1,
        rx_pin=0, end=I.LE_USB, crc_width=16, crc_refl=1, crc_inv=1)
    assert w[I.CSR_LANE_SYNC] == 0x180 | (2 << 9) | (1 << 13)
    assert I.unpack(img.words[0])["lane_op"] == I.L_TX_CRC
    assert I.unpack(img.words[4])["src"] == I.SRC_LANE_DONE
    # 10 Mbit/s Manchester needs a whole number of cycles per half-bit
    bad("lane code manchester rate 10MHz tx y\nstate S:\n  on a rise: lane tx\n",
        r"whole number")                                              # 50 MHz: 2.5 cycles
    bad("state S:\n  on a rise: lane tx\n", r"no 'lane' line")
    # NRZ receive needs 3 cycles a bit (found by test_frame's contention
    # test); sending at 2 is fine
    bad("lane code nrz rate 25MHz rx a\nstate S:\n  on a rise: lane rx\n",
        r"NRZ receive needs at least 3")                              # 50 MHz: 2 cycles
    bad("lane code nrzi rate 25MHz tx od rx od\nstate S:\n  on a rise: lane rx\n",
        r"NRZ receive needs at least 3")
    compile_text(HDR + "lane code nrz rate 25MHz tx y\nstate S:\n  on a rise: lane tx\n")
    compile_text(HDR + "lane code nrz rate 16.6667MHz rx a\nstate S:\n  on a rise: lane rx\n")
    # equal-bit stuffing after every bit can never be met (found by the lane proof)
    bad("lane code nrz rate 1MHz stuff equal 1 tx y\nstate S:\n  on a rise: lane tx\n",
        r"stuff equal needs a run length of 2 to 7")



def test_rate_rounding_warning():
    """A time constant more than 1% off once rounded to whole cycles, or to
    the timer scale, gets a warning (it still compiles); none of the
    programs in programs/ gets one at its own clock."""
    uart = "pin tx = out[0] idle 1\nconst BIT = 115200 baud\nstate S:\n  on host_go: timer A = BIT -> S\n"
    off = [w for w in compile_text("clock 1MHz\n" + uart).warnings if "% off" in w]
    assert len(off) == 1 and "+3.68% off" in off[0], off
    assert not [w for w in compile_text("clock 60MHz\n" + uart).warnings if "% off" in w]
    # 1 ms is 60000 cycles; at scale 32768 the timer waits 2 x 32768 = 65536
    scaled = ("clock 60MHz\ntimer A scale 32768\npin y = out[0] idle 0\nconst T = 1ms\n"
              "state S:\n  on host_go: timer A = T -> S\n  on timer A: drive y 1 -> S\n")
    off = [w for w in compile_text(scaled).warnings if "% off" in w]
    assert len(off) == 1 and "timer A scale 32768, +9.23% off" in off[0], off
    for f in sorted(PROGRAMS.glob("*.rfx")):
        img = compile_text(f.read_text(), f.name)
        assert not [w for w in img.warnings if "% off" in w], (f.name, img.warnings)


def test_lane_hdlc_flags():
    """'stuff ones 5 flags': stuffing mode 3 (HDLC flags on RX); 'lane flag'
    is the lane end event and needs that mode; at most 5 ones."""
    hdr = "clock 60MHz\npin rx = in[0]\n"
    img = compile_text(hdr + "lane code nrz rate 1MHz stuff ones 5 flags rx rx crc 16 poly 0x8408\n"
                       "state S:\n  on host_go: lane rx -> T\nstate T:\n  on lane flag: event -> T\n"
                       "  on lane error: error -> T\n")
    cfg = dict(img.lane_writes)[I.CSR_LANE_CFG]
    assert (cfg >> 2) & 3 == I.LS_FLAGS and (cfg >> 4) & 7 == 5
    f = I.unpack(img.words[4])
    assert (f["src"], f["evt"]) == (I.SRC_LANE_END, I.EVT_RISE)
    assert img.warnings == []
    body = "state S:\n  on host_go: lane rx\n"
    bad("lane code nrz rate 1MHz stuff ones 6 flags rx rx\n" + body,
        r"flags needs a run length of 1 to 5", header=hdr)
    bad("lane code nrz rate 1MHz stuff equal 5 flags rx rx\n" + body,
        r"flags go with 'stuff ones", header=hdr)
    bad("lane code nrz rate 1MHz stuff ones 5 rx rx\nstate S:\n  on lane flag: -> S\n",
        r"'lane flag' needs HDLC flags", header=hdr)
    bad("state S:\n  on lane flag: -> S\n", r"no 'lane' line", header=hdr)


def test_parity_trigger():
    """'on parity odd' / 'on parity even': source 15 as a level, high and
    low; no lane needed."""
    img = compile_text(HDR + "state S:\n  on a fall: cnt = 8 -> T\n"
                       "state T:\n  on parity odd: error -> S\n  on parity even: event -> S\n")
    f0, f1 = I.unpack(img.words[4]), I.unpack(img.words[5])
    assert (f0["src"], f0["evt"]) == (I.SRC_PARITY, I.EVT_HIGH)
    assert (f1["src"], f1["evt"]) == (I.SRC_PARITY, I.EVT_LOW)
    assert img.warnings == []


def test_lane_bmc():
    """Biphase mark: a half-bit slot like Manchester; one wire, so no SE0
    end; a TX pin idling at 1 would hide the first change."""
    hdr = "clock 60MHz\npin cc = uio[2] idle 0\npin hi = uio[3] idle 1\n"
    img = compile_text(hdr + "lane code bmc rate 300kHz tx cc rx cc end hold\n"
                       "state S:\n  on host_go: lane tx\n")
    w = dict(img.lane_writes)
    assert w[I.CSR_LANE_BIT] == 100                                  # half of 200 cycles
    assert w[I.CSR_LANE_CFG] & 3 == I.LC_BMC
    assert img.warnings == []
    assert any("per half-bit" in t for t in img.timing)
    bad("lane code bmc rate 1MHz tx cc end usb\nstate S:\n  on a rise: lane tx\n",
        r"BMC is one wire", header=hdr + "pin a = in[0]\n")
    img = compile_text(hdr + "lane code bmc rate 1MHz tx hi\nstate S:\n  on host_go: lane tx\n")
    assert any("BMC starts with a change from 0" in t for t in img.warnings)
    bad("lane code fm0 rate 1MHz tx cc\nstate S:\n  on host_go: lane tx\n",
        r"nrz, nrzi, manchester or bmc", header=hdr)


def test_lane_slots():
    """'lane tx from S' / 'lane rx into S': the lane op and 'ptr = S' in one
    rule; a slot constant is {len[4:0], addr[10:0]}."""
    hdr = ("clock 60MHz\npin td = uio[2] idle 0\n"
           "lane code manchester rate 10MHz tx td rx td\n"
           "const ACK = slot 0x700 len 2\nconst RXS = slot 0x400\n")
    img = compile_text(hdr + "state S:\n  on host_go: lane tx_crc from ACK -> T\n"
                       "state T:\n  on lane done: lane rx into RXS -> S\n")
    f0, f4 = I.unpack(img.words[0]), I.unpack(img.words[4])
    assert (f0["lane_op"], f0["mem_op"]) == (I.L_TX_CRC, I.M_PTR)
    assert img.consts[f0["const_idx"]] == (2 << 11) | 0x700
    assert (f4["lane_op"], f4["mem_op"]) == (I.L_RX, I.M_PTR)
    assert img.consts[f4["const_idx"]] == 0x400
    bad("state S:\n  on host_go: lane tx from RXS\n", r"length 0", header=hdr)
    bad("state S:\n  on host_go: lane tx from ACK; ptr = RXS\n",
        r"only one frame buffer operation", header=hdr)
    bad("state S:\n  on host_go: lane tx from ACK; load_mem\n",
        r"only one frame buffer operation", header=hdr)
    bad("const X = slot 0x800 len 1\nstate S:\n  on host_go: nop\n",
        r"slot address", header=hdr)
    bad("const X = slot 0x10 len 32\nstate S:\n  on host_go: nop\n",
        r"slot length", header=hdr)
    # 'ptr = S' on a slot with a length: the hardware takes the address bits
    img = compile_text(hdr + "state S:\n  on host_go: ptr = ACK -> T\n"
                       "state T:\n  on always: load_mem -> S\n")
    assert img.consts[I.unpack(img.words[0])["const_idx"]] == (2 << 11) | 0x700
    bad("const BIG = 3000\nstate S:\n  on host_go: ptr = BIG\n", r"2048 bytes", header=hdr)


def test_call_and_return():
    """A call stores next = SUB with the link bit, and its continuation is
    numbered right after the caller; a return stores next = 63."""
    src = (HDR + "state S:\n  on a rise: call SUB1 -> C\n"
           "state C:\n  on a fall: call SUB -> D else E\n"
           "state D:\n  on a rise: -> S\nstate E:\n  on a rise: -> S\n"
           "state SUB:\n  on a rise: cnt-- -> return | cnt==0 -> return2\n"
           "state SUB1:\n  on a rise: -> return\n")
    img = compile_text(src)
    n = img.state_num
    assert n["S"] == 0 and n["C"] == 1 and n["D"] == 2 and n["E"] == 3
    call, ret = I.unpack(img.words[4 * n["C"]]), I.unpack(img.words[4 * n["SUB"]])
    assert (call["next"], call["link"]) == (n["SUB"], 1)
    assert (ret["next"], ret["link"], ret["alt_cond"]) == (I.RET_STATE, 1, I.A_CNTZ)
    sub = "state SUB:\n  on a rise: -> return\n"
    bad("state S:\n  on a rise: call SUB -> S\n" + sub, r"another state than this one")
    bad("state S:\n  on a rise: call SUB -> T | cnt==0 -> T\nstate T:\n  on a rise: nop\n"
        + sub, r"cannot also branch")
    bad("state S:\n  on a rise: call SUB -> T\nstate T:\n  on a rise: nop\n"
        "state SUB:\n  on a rise: -> SUB\n", r"never returns")
    bad("state S:\n  on a rise: call SUB -> T\nstate T:\n  on a rise: nop\n"
        "state SUB:\n  on a rise: call SUB2 -> R\nstate R:\n  on a rise: -> return\n"
        "state SUB2:\n  on a rise: -> return\n", r"cannot nest")
    bad("state S:\n  on a rise: call SUB -> T\nstate T:\n  on a rise: nop\n"
        "state SUB:\n  on a rise: cnt-- -> return | cnt==0 -> return2\n", r"second exit")
    bad("state S:\n  on a rise: -> return | cnt==0 -> S\n", r"a return is")
    bad("state S:\n  on a rise: -> T else U\nstate T:\n  on a rise: nop\n"
        "state U:\n  on a rise: nop\n", r"only for a call")
    # the continuation must follow the caller: two calls cannot share one
    bad("state S:\n  on a rise: call SUB -> T\nstate X:\n  on a rise: call SUB -> T\n"
        "state T:\n  on a rise: -> X\n" + sub, r"cannot be numbered")


def test_pass_routes():
    """'pass SRC -> DST' fills the PASS register: {enable, dst, src} per route."""
    hdr = ("clock 60MHz\npin a = in[0]\npin b = in[1]\npin y = out[0] idle 0\n"
           "pin u = uio[3] push-pull idle 0\npin z = out[1] idle 1\n")
    img = compile_text(hdr + "pass a -> y\npass b -> u\nstate S:\n  on a rise: nop\n")
    assert img.pass_cfg == (1 << 8 | 8 << 4 | 8) | (1 << 8 | 3 << 4 | 9) << 16
    assert (I.CSR_PASS, img.pass_cfg) in img.csr_writes()
    assert compile_text(hdr + "state S:\n  on a rise: nop\n").pass_cfg == 0
    body = "state S:\n  on a rise: nop\n"
    bad("pass y -> u\n" + body, r"dedicated output", header=hdr)
    bad("pass a -> b\n" + body, r"dedicated input", header=hdr)
    bad("pass u -> u\n" + body, r"to itself", header=hdr)
    bad("pass a -> y\npass b -> y\n" + body, r"already has a route", header=hdr)
    bad("pass a -> y\npass b -> u\npass a -> z\n" + body, r"at most two", header=hdr)
    img = compile_text(hdr + "pass a -> z\n" + body)
    assert any("starts inverted" in w for w in img.warnings)


def test_frame_buffer_ops():
    img = compile_text(HDR + "const BASE = 512\n"
                       "state S:\n  on a rise: ptr = BASE -> T\n"
                       "state T:\n  on a rise: load_mem -> U\n"
                       "state U:\n  on a rise: load 0x5A; store_mem -> S\n")
    ops = [I.unpack(img.words[4 * k])["mem_op"] for k in range(3)]
    assert ops == [I.M_PTR, I.M_LOAD, I.M_STORE]
    assert img.consts[I.unpack(img.words[0])["const_idx"]] == 512
    bad("state S:\n  on a rise: load_mem; shift a -> S\n", r"next cycle")
    bad("state S:\n  on a rise: ptr = 3000 -> S\n", r"2048 bytes")


def test_smoke_images_up_to_date():
    """test/smoke/*.csr are committed so make smoke needs no Python; they must
    match what the compiler makes now (else run python3 test/smoke/gen.py)."""
    import importlib.util
    gen_py = PROGRAMS.parent / "test" / "smoke" / "gen.py"
    spec = importlib.util.spec_from_file_location("smoke_gen", gen_py)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    for name, src in gen.IMAGES.items():
        assert (gen_py.parent / name).read_text() == gen.image_text(src), \
            f"test/smoke/{name} is stale: run python3 test/smoke/gen.py"
