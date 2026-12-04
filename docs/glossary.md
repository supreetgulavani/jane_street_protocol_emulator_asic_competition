# RTL glossary

Every name declared in `src/`: what it means, and where it is used.
Generated from the sources of 18 Nov 2026; if you rename something, update
this file in the same commit.

**Conventions**

| Pattern | Meaning |
|---|---|
| `_q` | a registered (one-cycle-delayed) copy |
| `_n` | the "next" value, computed combinationally, loaded at the clock edge |
| `_s` | synchronized version of an outside signal |
| `_we` / `_wen`, `_re` / `_ren` | write enable, read enable (one-cycle pulses) |
| `cfg_` | configuration set by the host, constant while a program runs |
| `a_` | a field of the rule being executed (decoded from `act`) |
| `err_` | a one-cycle pulse that sets a sticky error flag in `reflex_host` |
| `f_` | formal-only: inside `` `ifdef FORMAL ``, never synthesized |
| `_unused` | a dummy wire that keeps lint quiet about deliberately unused inputs |
| `u_` | module instance; `g_` generate block |

Pin index, used everywhere a 13-bit pin vector or a 4-bit channel number
appears: 0..7 = `uio[0..7]`, 8..12 = `in[0..4]` (`ui_in[3..7]`) when read,
`out[0..4]` (`uo_out[3..7]`) when driven.

Event vector, used for `live`, `pend` and `seen` (29 bits):

| Bits | Event |
|---|---|
| 12:0 | pin 0..12 rising edge |
| 25:13 | pin 0..12 falling edge |
| 26 | timer A expired |
| 27 | timer B expired |
| 28 | host `go` |

---

## tt_um_supreetgulavani_reflex.sv (top level)

| Name | Width | Kind | Meaning | Used |
|---|---|---|---|---|
| `ui_in` | 8 | in | dedicated inputs: [0] TCK, [1] TMS, [2] TDI, [7:3] `in[0..4]` | split into `u_core.tck/tms/tdi` and `pins_in[12:8]` |
| `uo_out` | 8 | out | dedicated outputs: [0] TDO, [1] EVT, [2] ERROR, [7:3] `out[0..4]` | built from `tdo`, `evt`, `err_any`, `out_val[12:8]` |
| `uio_in` | 8 | in | bidirectional pins, input side | `pins_in[7:0]` |
| `uio_out` | 8 | out | bidirectional pins, output value | `out_val[7:0] & ~cfg_od`: open-drain channels are forced to 0 here |
| `uio_oe` | 8 | out | bidirectional pins, 1 = drive | `out_oe` |
| `ena` | 1 | in | Tiny Tapeout "design selected"; always 1 while powered | unused (`_unused`) |
| `clk` | 1 | in | system clock (60 MHz) | every module |
| `rst_n` | 1 | in | synchronous reset, active low | every module |
| `tdo`, `evt`, `err_any` | 1 | wire | from `u_core`, see `reflex_host` | `uo_out[2:0]` |
| `out_val` | 13 | wire | output flop values for all 13 channels | `uio_out`, `uo_out[7:3]` |
| `out_oe` | 8 | wire | output enables of the 8 bidirectional channels | `uio_oe` |
| `cfg_od` | 8 | wire | which bidirectional channels are open-drain | masks `uio_out` |
| `_unused` | 1 | wire | swallows `ena` | lint only |
| `u_core` | | instance | `reflex_core` | |

---

## reflex_core.sv (wiring and action decode)

### Ports

| Name | Width | Dir | Meaning | Used |
|---|---|---|---|---|
| `clk`, `rst_n` | 1 | in | clock, reset | all sub-modules |
| `tck`, `tms`, `tdi` | 1 | in | host port pins | `u_host` |
| `tdo` | 1 | out | host data out | from `u_host` |
| `evt` | 1 | out | sticky event flag (EVT pin) | from `u_host` |
| `err_any` | 1 | out | OR of the sticky error flags (ERROR pin) | from `u_host` |
| `pins_in` | 13 | in | all 13 protocol input levels, `{in[4:0], uio[7:0]}` | `u_io` |
| `out_val` | 13 | out | output flop values | from `u_io` |
| `out_oe` | 8 | out | output enables | from `u_io` |
| `cfg_od` | 8 | out | open-drain configuration | from `u_host`, to `u_io` and the top level |

### Host ↔ engine

| Name | Width | Meaning | Driven by | Used by |
|---|---|---|---|---|
| `run` | 1 | CTRL.run: engine may execute rules | host | seq |
| `init` | 1 | pulse: restart at state 0, apply idle levels, clear timers, counter, shift register and pending events | host | seq, io, timer, data |
| `step` | 1 | pulse: allow exactly one rule to fire while not running | host | seq |
| `go_evt` | 1 | pulse: the `host_go` event | host | io |
| `srst` | 1 | pulse: soft reset of FIFOs and sticky flags | host | data (host clears its own flags) |
| `cfg_init_oe` | 8 | output enables applied by `init` | host | io |
| `cfg_init_val` | 13 | output values applied by `init` | host | io |
| `cfg_msb_first` | 1 | shift register bit order | host | data |
| `cfg_match`, `cfg_mask` | 8 | match compare value and mask | host | data |
| `h_mem_wen` | 1 | host writes a rule word | host | memory port mux |
| `h_mem_ren` | 1 | host reads a rule word back | host | memory port mux |
| `h_mem_addr` | 8 | host's rule memory address | host | memory port mux |
| `h_mem_din` | 64 | rule word to write, `{RULE_DATA_HI, RULE_DATA_LO}` | host | mem |
| `const_we` | 1 | host writes a constant table entry | host | timer |
| `const_addr` | 4 | constant table address (host side) | host | timer |
| `const_wdata` | 16 | constant to write | host | timer |
| `const_rdata` | 16 | constant table entry at `const_addr` | timer | host |
| `tx_push` | 1 | host pushes a byte into the TX FIFO | host | data |
| `tx_wdata` | 8 | the byte | host | data |
| `rx_pop` | 1 | host pops the RX FIFO (on a read of RX_FIFO) | host | data |
| `rx_rdata` | 9 | `{valid, byte}` at the head of the RX FIFO | data | host |

### Sequencer

| Name | Width | Meaning | Driven by | Used by |
|---|---|---|---|---|
| `state` | 6 | current state number | seq | memory address, host STATUS |
| `nxt_state` | 6 | state to go to after this rule: `alt ? {a_next[5:1], 1} : a_next` | core | seq |
| `phase` | 2 | IDLE / FETCH / READY / EXEC (see `reflex_seq`) | seq | host STATUS |
| `active` | 1 | engine running and a program loaded | seq | io |
| `armed` | 1 | matcher enabled this cycle (`active` and READY) | seq | rules, io |
| `exec` | 1 | this is the action cycle of a matched rule | seq | io, timer, data, flags |
| `fetch_ren` | 1 | fetch FSM reads the rule memory | seq | memory port mux |
| `fetch_addr` | 8 | `{state, rule index}` being fetched | seq | memory port mux |
| `cache_we` | 4 | one-hot: load this rule cache entry from `mem_dout` | seq | rules |

### Memory port

| Name | Width | Meaning | Used |
|---|---|---|---|
| `mem_ren` | 1 | `h_mem_ren \| fetch_ren` | mem |
| `mem_wen` | 1 | `h_mem_wen` (only the host writes) | mem |
| `mem_addr` | 8 | host address when the host is accessing, else `fetch_addr` | mem |
| `mem_dout` | 64 | registered read data | rules (cache fill), host (readback) |

### Rules and io

| Name | Width | Meaning | Driven by | Used by |
|---|---|---|---|---|
| `fire` | 1 | some rule of the current state matched this cycle | rules | seq |
| `fire_idx` | 2 | which one (lowest index wins) | rules | debug and formal only |
| `act` | 49 | bits 63:15 of the winning rule, registered: everything except the trigger | rules | action decode below |
| `snap` | 13 | pin levels in the cycle the rule matched | rules | data (sampling) |
| `pin_s` | 13 | synchronized pin levels | io | rules |
| `seen` | 29 | events visible to the matcher (event vector above) | io | rules |
| `overrun` | 1 | pulse: an event arrived twice while held, one is lost | io | host (error flag) |

### Timers and data

| Name | Width | Meaning | Driven by | Used by |
|---|---|---|---|---|
| `now` | 16 | free-running cycle counter | timer | host TIMESTAMP |
| `meas` | 16 | last measured interval | timer | host TIMESTAMP, data (low byte) |
| `cval_lo` | 8 | low byte of the constant this rule uses | timer | data |
| `tmr_evt` | 2 | `{B, A}`: timer expiry event this cycle | timer | io |
| `tmr_clr` | 2 | `{B, A}`: timer reloaded or stopped this cycle; drops its held event | timer | io |
| `run_a`, `run_b` | 1 | timer A / B is counting | timer | rules (conditions and levels) |
| `bit_pre` | 1 | outgoing data bit before this rule's data op | data | io (`drive ... data`) |
| `bit_post` | 1 | outgoing data bit after this rule's data op | data | io (`drive ... next`) |
| `bit_smp` | 1 | the sampled bit for this rule | data | io (`drive ... sample`) |
| `alt` | 1 | take the branch, to `next \| 1` | data | `nxt_state`, `flags_en` |
| `cntz` | 1 | counter is zero | data | rules |
| `mtch` | 1 | `((sr ^ cfg_match) & cfg_mask) == 0` | data | rules |
| `txne` | 1 | TX FIFO not empty | data | rules |
| `sr` | 8 | shift register | data | host STATUS |
| `cnt` | 8 | counter | data | host STATUS |
| `tx_empty`, `tx_full`, `rx_empty`, `rx_full` | 1 | FIFO status | data | host STATUS |
| `err_tx_ovf` | 1 | pulse: host pushed into a full TX FIFO | data | host |
| `err_tx_unf` | 1 | pulse: a rule did `load_tx` on an empty TX FIFO | data | host |
| `err_rx_ovf` | 1 | pulse: a rule stored into a full RX FIFO | data | host |

### Action decode (fields of `act`, see `docs/rules.md`)

| Name | Bits of the rule word | Meaning | Used by |
|---|---|---|---|
| `a_p1_ch`, `a_p1_op` | 18:15, 21:19 | pin action 1: channel, op | io |
| `a_p2_ch`, `a_p2_op` | 25:22, 28:26 | pin action 2 | io |
| `a_data_op` | 31:29 | data op | data |
| `a_smp_src` | 35:32 | what to sample | data |
| `a_cnt_op` | 37:36 | counter op | data |
| `a_tmr_op` | 41:38 | timer op | timer |
| `a_const_idx` | 45:42 | constant table index | timer |
| `a_next` | 51:46 | next state | `nxt_state` |
| `a_link` | 57 | call `next` (link ← state + 1), or return when `next` = 63 | `nxt_state`, `link` |
| `a_alt_cond` | 59:58 | what `alt` tests | data |
| `a_f_event` | 60 | set EVT | `evt_set` |
| `a_f_error` | 61 | set the rule error flag | `err_rule` |
| `a_f_halt` | 62 | clear CTRL.run | `halt_req` |
| `a_f_alt_only` | 63 | flags apply only when `alt` is true | `flags_en` |
| `flags_en` | | `exec & (alt \| ~a_f_alt_only)` | the three below |
| `evt_set` | | pulse: set EVT | host |
| `err_rule` | | pulse: set ERROR bit 0 | host |
| `halt_req` | | pulse: clear CTRL.run | host |

### Instances

`u_mem`, `u_host`, `u_seq`, `u_rules`, `u_io`, `u_timer`, `u_data`.

---

## reflex_io.sv (pins in and out)

### Ports

| Name | Width | Dir | Meaning |
|---|---|---|---|
| `pins_in` | 13 | in | raw pin levels |
| `active`, `armed`, `init`, `exec` | 1 | in | from seq / host, see core |
| `tmr_evt`, `tmr_clr` | 2 | in | from timer |
| `go_evt` | 1 | in | from host |
| `pin_s` | 13 | out | synchronized levels (`s2`) |
| `seen` | 29 | out | events for the matcher |
| `overrun` | 1 | out | lost-event pulse |
| `p1_ch`, `p1_op`, `p2_ch`, `p2_op` | 4, 3 | in | the two pin actions of the executing rule |
| `bit_pre`, `bit_post`, `bit_smp` | 1 | in | data bits a pin op can drive |
| `cfg_od`, `cfg_init_oe`, `cfg_init_val` | 8, 8, 13 | in | open-drain set, idle enables, idle values |
| `out_val` | 13 | out | output flops |
| `out_oe` | 8 | out | output enable flops (bidirectional channels only) |

### Internal

| Name | Width | Meaning | Used |
|---|---|---|---|
| `s1` | 13 | synchronizer stage 1 (`pins_in` one cycle later) | feeds `s2` |
| `s2` | 13 | synchronizer stage 2: the safe level | `pin_s`, edge detect |
| `prev` | 13 | `s2` one cycle ago | edge detect |
| `live` | 29 | events this cycle: `{go_evt, tmr_evt, fall, rise}` with rise = `s2 & ~prev`, fall = `~s2 & prev` | `seen`, `pend`, `overrun` |
| `pend` | 29 | events held while the engine is active but not armed; cleared in the first armed cycle, on `init`, or when not active | `seen`, `overrun` |
| `p1_bit`, `p2_bit` | 1 | the bit each pin action would drive (0, 1, `bit_pre`, `bit_post` or `bit_smp`) | per-channel logic |
| `p1_en`, `p2_en` | 1 | pin action 1 / 2 applies this cycle; `p1_en` is suppressed when both name the same channel (action 2 wins) | per-channel logic |
| `c` | | genvar: channel number 0..12 | `g_ch` |
| `g_ch` | | generate block, one per channel | |
| `g_ch[c].hit1`, `hit2` | 1 | action 1 / 2 targets this channel | `hit`, `op`, `b` |
| `g_ch[c].hit` | 1 | some action targets this channel | output flops |
| `g_ch[c].op` | 3 | the op that applies (action 2 if it hits) | output flops |
| `g_ch[c].b` | 1 | the bit that applies | output flops |
| `g_ch[c].g_bidir` | | channels 0..7: value and enable flops, open-drain logic | |
| `g_ch[c].g_out` | | channels 8..12: value flop only | |

Pin ops `P_*`: see Constants.

---

## reflex_mem.sv (rule memory)

| Name | Width | Kind | Meaning | Used |
|---|---|---|---|---|
| `clk` | 1 | in | clock | |
| `ren` | 1 | in | read enable | |
| `wen` | 1 | in | write enable (wins over read) | |
| `addr` | 8 | in | `{state, rule}` | |
| `din` | 64 | in | word to write | |
| `dout` | 64 | out | read data, registered (valid the cycle after `ren`) | rules cache, host readback |
| `mem` | 256 × 64 | logic | behavioural memory (default build) | |
| `u_sram` | | instance | IHP `RM_IHPSG13_1P_256x64_c2_bm_bist`, the default memory (not with `FORMAL` or `REFLEX_BEHAV_MEM`) | |
| `f_any_word` | 64 | formal | "any value" returned on each read in proofs | `FORMAL` build only |
| `_unused` | 1 | | swallows `addr`, `din` in the formal build | lint |

---

## reflex_seq.sv (sequencer)

| Name | Width | Kind | Meaning | Used |
|---|---|---|---|---|
| `run`, `init`, `step` | 1 | in | from host | |
| `fire` | 1 | in | from rules | READY → EXEC |
| `nxt_state` | 6 | in | from core | loaded into `state` in EXEC |
| `state` | 6 | out | current state | |
| `phase` | 2 | out | `PH_IDLE`, `PH_FETCH`, `PH_READY`, `PH_EXEC` | |
| `active` | 1 | out | `(run \| stepping) & phase != IDLE` | |
| `armed` | 1 | out | `active & phase == READY` | |
| `exec` | 1 | out | `phase == EXEC` | |
| `fetch_ren` | 1 | out | read in FETCH while `fcnt <= 3` | |
| `fetch_addr` | 8 | out | `{state, fcnt[1:0]}` | |
| `cache_we` | 4 | out | one-hot, `fcnt` 1..4 → cache entry 0..3 | |
| `fcnt` | 3 | logic | fetch cycle counter, 0..4; FETCH lasts exactly 5 cycles | |
| `stepping` | 1 | logic | single-step mode: lets one rule fire while `run` is 0, then clears | `active` |

---

## reflex_rules.sv (rule cache and matchers)

### Ports

| Name | Width | Dir | Meaning |
|---|---|---|---|
| `mem_dout` | 64 | in | rule word from memory |
| `cache_we` | 4 | in | which cache entry to fill |
| `armed` | 1 | in | matcher enable |
| `seen` | 29 | in | events |
| `pin_s` | 13 | in | pin levels |
| `run_a`, `run_b`, `cntz`, `mtch`, `txne` | 1 | in | level sources |
| `fire`, `fire_idx` | 1, 2 | out | a rule matched, and which |
| `act` | 49 | out | action bits of the winning rule, registered |
| `snap` | 13 | out | `pin_s` registered with `act` |
| `f_cache0` | 64 | out | rule 0 of the cache, exported for proofs (`FORMAL` only) |

### Internal

| Name | Width | Meaning | Used |
|---|---|---|---|
| `cache` | 4 × 64 | the 4 rules of the current state | matchers, `act` |
| `hit` | 4 | rule r matches this cycle | `fire`, `fire_idx` |
| `v_rise` | 32 | indexed by `src`: true if that source has a rise event (pins, timers, go; `always` = 1) | matchers |
| `v_fall` | 32 | same for fall (pins; `always` = 1) | matchers |
| `v_high` | 32 | same for "high" level (pins, timers not running, cnt zero, tx not empty, match) | matchers |
| `v_low` | 32 | same for "low" level | matchers |
| `qv` | 16 | condition levels: `{txne, mtch, cntz, pin_s[12:0]}` | `t_qual` |
| `r` | | genvar: rule index 0..3 | `g_rule` |
| `g_rule` | | generate block, one matcher per rule | |
| `g_rule[r].src` | 5 | trigger source (rule bits 4:0) | `t_src` |
| `g_rule[r].evt` | 2 | rise / fall / high / low (6:5) | `t_src` |
| `g_rule[r].qual_en` | 1 | condition enabled (7) | `t_qual` |
| `g_rule[r].qual_src` | 4 | condition source (11:8) | `t_qual` |
| `g_rule[r].qual_lvl` | 1 | required level (12) | `t_qual` |
| `g_rule[r].tmr_cond` | 2 | timer condition (14:13) | `t_tmr` |
| `g_rule[r].t_src` | 1 | trigger true | `hit` |
| `g_rule[r].t_qual` | 1 | condition true, or none | `hit` |
| `g_rule[r].t_tmr` | 1 | timer condition true, or none | `hit` |

---

## reflex_timer.sv (timers, constants, capture)

### Ports

| Name | Width | Dir | Meaning |
|---|---|---|---|
| `init`, `exec` | 1 | in | `init` stops both timers; ops act in `exec` |
| `tmr_op` | 4 | in | timer op of the executing rule (`T_*`) |
| `const_idx` | 4 | in | constant index of the executing rule |
| `const_we`, `const_addr`, `const_wdata` | 1, 4, 16 | in | host write port of the constant table |
| `const_rdata` | 16 | out | host read port |
| `cval_lo` | 8 | out | low byte of `cval`, for the data path |
| `tmr_evt` | 2 | out | `{run_b & low_b, run_a & low_a}` |
| `tmr_clr` | 2 | out | `{ld_b \| stop_b, ld_a \| stop_a}` |
| `run_a`, `run_b` | 1 | out | timer counting |
| `now` | 16 | out | free-running counter |
| `meas` | 16 | out | interval between the last two captures |

### Internal

| Name | Width | Meaning | Used |
|---|---|---|---|
| `const_tab` | 16 × 16 | constant table (bit periods, timeouts) | `cval`, `const_rdata` |
| `i` | integer | reset loop index | reset only |
| `cval` | 16 | `const_tab[const_idx]` | timer loads, `cval_lo` |
| `t_a`, `t_b` | 16 | timer A / B count | `low_a/b` |
| `stamp` | 16 | `now` at the last capture | `meas` |
| `ld_a`, `ld_b` | 1 | load timer A / B this cycle | timers, `tmr_clr` |
| `stop_a`, `stop_b` | 1 | stop timer A / B this cycle | timers, `tmr_clr` |
| `capture` | 1 | `meas <= now - stamp; stamp <= now` this cycle | |
| `ld_val_a`, `ld_val_b` | 16 | value to load: `cval`, `meas`, `meas/2` or `meas_dbl` | timers |
| `meas_dbl` | 16 | `meas × 2`, saturating at 0xFFFF | loads |
| `low_a`, `low_b` | 1 | count ≤ 2: expiry; this offset is what makes "load N → next rule exactly N cycles later" hold | `tmr_evt`, stop counting |

---

## reflex_data.sv (shift register, counter, FIFOs)

### Ports

| Name | Width | Dir | Meaning |
|---|---|---|---|
| `init` | 1 | in | clears `sr`, `cnt` |
| `srst` | 1 | in | empties both FIFOs |
| `exec` | 1 | in | ops act in this cycle |
| `data_op`, `smp_src`, `cnt_op`, `alt_cond` | 3, 4, 2, 2 | in | fields of the executing rule |
| `snap` | 13 | in | pin levels at match time |
| `cval` | 8 | in | low byte of the rule's constant |
| `meas` | 8 | in | low byte of the measured interval |
| `cfg_msb_first`, `cfg_match`, `cfg_mask` | 1, 8, 8 | in | configuration |
| `tx_push`, `tx_wdata` | 1, 8 | in | host pushes to TX |
| `rx_pop` | 1 | in | host pops RX |
| `rx_rdata` | 9 | out | `{valid, head of RX}`; 0 when empty |
| `bit_pre`, `bit_post`, `bit_smp`, `alt` | 1 | out | see core |
| `cntz`, `mtch`, `txne` | 1 | out | level sources for the matcher |
| `sr`, `cnt` | 8 | out | registers |
| `tx_empty`, `tx_full`, `rx_empty`, `rx_full` | 1 | out | FIFO status |
| `err_tx_ovf`, `err_tx_unf`, `err_rx_ovf` | 1 | out | error pulses |

### Internal

| Name | Width | Meaning | Used |
|---|---|---|---|
| `tx_mem`, `rx_mem` | 8 × 8 | FIFO storage | |
| `tx_wp`, `tx_rp` | 3 | TX write / read pointer | |
| `rx_wp`, `rx_rp` | 3 | RX write / read pointer | |
| `tx_cnt`, `rx_cnt` | 4 | bytes in each FIFO, 0..8 | empty / full |
| `tx_head` | 8 | byte at the TX read pointer | `load_tx`, `xchg` |
| `sr_n` | 8 | shift register after this rule's data op | `sr`, `bit_post`, match branch |
| `cnt_n` | 8 | counter after this rule's counter op | `cnt`, zero branch |
| `do_tx_pop` | 1 | this rule takes a byte from TX | TX pointers |
| `do_rx_push` | 1 | this rule stores `sr` into RX | RX pointers, overflow |
| `tx_push_ok` | 1 | host push accepted (not full) | TX |
| `rx_push_ok` | 1 | rule push accepted (not full) | RX |
| `rx_pop_ok` | 1 | host pop accepted (not empty) | RX |
| `i` | integer | reset loop index | reset only |

Constants `D_*`, `C_*`, `A_*`: see Constants.

---

## reflex_host.sv (serial loader, registers, flags)

### Ports

Outputs are the host-side signals listed under `reflex_core`, plus:

| Name | Width | Dir | Meaning |
|---|---|---|---|
| `tck`, `tms`, `tdi` | 1 | in | host pins (TMS low = frame active) |
| `tdo` | 1 | out | `tdo_sr[31]` |
| `halt_req` | 1 | in | a rule asked to halt |
| `mem_wen`, `mem_ren`, `mem_addr`, `mem_din` | | out | host side of the rule memory (`h_mem_*` in core) |
| `mem_dout` | 64 | in | for readback |
| `state`, `phase`, `cnt`, `sr`, FIFO flags | | in | for STATUS |
| `now`, `meas` | 16 | in | for TIMESTAMP |
| `err_set` | 5 | in | `{rx_ovf, tx_unf, tx_ovf, overrun, rule}` error pulses |
| `evt_set` | 1 | in | a rule set EVT |
| `evt` | 1 | out | sticky EVT flag |
| `err_any` | 1 | out | `\|err` |

### Serial front end

| Name | Width | Meaning | Used |
|---|---|---|---|
| `h_s1`, `h_s2` | 3 | two-flop synchronizer for `{tdi, tms, tck}`; reset to TMS = 1 (idle) | |
| `tck_s`, `tdi_s` | 1 | synchronized TCK, TDI | |
| `sel` | 1 | frame active (`~TMS` synchronized) | |
| `tck_p` | 1 | `tck_s` one cycle ago | edge detect |
| `tck_rise`, `tck_fall` | 1 | TCK edges | shift in on rise, TDO on fall |
| `bitcnt` | 6 | bits received in this frame, saturates at 63, cleared when `sel` drops | decode |
| `shin` | 40 | incoming bits, MSB first | decode |
| `sh_q` | 1 | a bit was shifted in last cycle; decode looks only then, so each frame decodes once | `csr_re`, `csr_we` |
| `csr_re` | 1 | 8 bits in and the first was 0: register read | load `tdo_sr`, RX pop |
| `csr_we` | 1 | 40 bits in and the first was 1: register write | all writes |
| `raddr` | 7 | read address (`shin[6:0]`) | read mux |
| `waddr` | 7 | write address (`shin[38:32]`) | write decode |
| `wdata` | 32 | write data (`shin[31:0]`) | write decode |
| `rdata` | 32 | read mux output | `tdo_sr` |
| `tdo_sr` | 32 | read data shifting out, from bit 9 of the frame on | `tdo` |

### Registers and flags

| Name | Width | Meaning | Register |
|---|---|---|---|
| `run` | 1 | CTRL.run; also cleared by `halt_req` | CTRL |
| `wr_ctrl` | 1 | this write is to CTRL | `init`, `step`, `srst`, `go_q` |
| `go_q` | 1 | registered CTRL.go → `go_evt` | CTRL |
| `rule_addr` | 8 | RULE_ADDR, increments after a RULE_DATA_HI write | RULE_ADDR |
| `rule_lo`, `rule_hi` | 32 | rule word halves; written by host or by readback | RULE_DATA_LO/HI |
| `rb_q` | 1 | readback requested last cycle: capture `mem_dout` now | |
| `const_addr` | 4 | CONST_ADDR, increments after a CONST_DATA write | CONST_ADDR |
| `cfg_*` | | configuration | CHAN_CFG, MATCH |
| `err` | 5 | sticky error flags (same order as `err_set`) | ERROR |
| `evt` | 1 | sticky EVT | ERROR bit 8 |

---

## Constants (localparams)

| Name | Value | File | Meaning |
|---|---|---|---|
| `PH_IDLE`, `PH_FETCH`, `PH_READY`, `PH_EXEC` | 0..3 | seq | phases |
| `P_NONE`, `P_LOW`, `P_HIGH`, `P_RELEASE`, `P_TOGGLE`, `P_DATA`, `P_NEXT`, `P_SAMPLE` | 0..7 | io | pin ops (`docs/rules.md`) |
| `D_SHIFT`, `D_LOAD_TX`, `D_STORE_RX`, `D_XCHG`, `D_LOAD_CONST`, `D_LOAD_MEAS` | 1..6 | data | data ops |
| `C_DEC`, `C_LOAD8`, `C_LOAD_CONST` | 1..3 | data | counter ops |
| `A_CNTZ`, `A_SAMPLE`, `A_MATCH` | 1..3 | data | branch conditions |
| `T_A_CONST`, `T_B_CONST` | 1, 2 | timer | load A / B from the constant |
| `T_A_MEAS`, `T_A_MEAS_HALF`, `T_A_MEAS_DBL` | 3, 4, 5 | timer | load A from `meas`, `meas/2`, `meas×2` |
| `T_B_MEAS`, `T_B_MEAS_HALF`, `T_B_MEAS_DBL` | 6, 7, 8 | timer | same for B |
| `T_CAPTURE` | 9 | timer | capture only |
| `T_CAPTURE_A_CONST`, `T_CAPTURE_B_CONST` | 10, 11 | timer | capture and load A / B from the constant |
| `T_STOP_A`, `T_STOP_B` | 12, 13 | timer | stop A / B |
| `CSR_CTRL`, `CSR_STATUS`, `CSR_RULE_ADDR`, `CSR_RULE_LO`, `CSR_RULE_HI` | 0..4 | host | register addresses (`docs/architecture.md` §7) |
| `CSR_CONST_ADDR`, `CSR_CONST_DATA`, `CSR_TX_FIFO`, `CSR_RX_FIFO` | 5..8 | host | |
| `CSR_TIMESTAMP`, `CSR_ERROR`, `CSR_CHAN_CFG`, `CSR_MATCH`, `CSR_ID` | 9..13 | host | |
| `ID_VALUE` | 0x52464C58 | host | "RFLX" |

---

## Formal-only names (`` `ifdef FORMAL ``)

None of these reach the chip. See `formal/README.md` for the properties.

| Name | File | Meaning |
|---|---|---|
| `f_host` | core | free value for every host output (`FORMAL_NO_HOST` build) |
| `_unused_host` | core | swallows host inputs in that build |
| `f_cache0` | core, rules | rule 0 of the cache |
| `f_od_q` | core | `cfg_od` last cycle, for the "no reconfiguration while running" assumption |
| `f_p`, `f_c` | core | arbitrary input pin / output channel picked by the solver |
| `f_fall`, `f_low` | core | arbitrary trigger polarity / drive value |
| `f_age` | core | cycles since reset, saturating at 15 |
| `f_pin1`, `f_pin2`, `f_pin3` | core | `pins_in` delayed 1, 2, 3 cycles |
| `f_rule_ok` | core | rule 0 is "on pin `f_p` edge: drive `f_c`" |
| `f_edge` | core | that edge was first sampled two clock edges ago |
| `f_trig` | core | armed + `f_rule_ok` + `f_edge`: the headline trigger |
| `f_t1`, `f_t2` | core | `f_trig` delayed 1 and 2 cycles |
| `f_i1`, `f_i2` | core | an `init` happened during the reaction (voids it) |
| `f_val_t`, `f_oe_t` | core | channel `f_c`'s value / enable last cycle, for "not one cycle early" |
| `f_init_t` | core | `init` last cycle |
| `f_cnt` | io | cycles since reset, saturating |
| `f_in1`, `f_in2`, `f_in3` | io | `pins_in` delayed 1, 2, 3 cycles |
| `f_seen_q`, `f_hold_q`, `f_clr_q` | io | last cycle's `seen`, "held" condition, `tmr_clr` (no-lost-events) |
| `f_ch` | io | arbitrary channel |
| `f_h1`, `f_h2`, `f_hit`, `f_op`, `f_b` | io | action targeting `f_ch` |
| `f_act_q`, `f_op_q`, `f_bit_q`, `f_od_q`, `f_oe_q`, `f_val_q` | io | the same, last cycle |
| `f_fire_q`, `f_word_q`, `f_pin_q` | rules | last cycle's `fire`, winning word, pins |
| `f_valid`, `f_phase_q`, `f_fcnt_q`, `f_init_q`, `f_fire_q`, `f_same_q` | seq | last cycle's values, for the phase-transition properties |
| `f_any_word` | mem | any 64-bit word per read |
