# Hardening REFLEX

**Status: hardened with both SRAMs at 60 MHz (latest 24 Dec 2026, commit
199bdec, on Actions; the hardware inputs are those of 26c4e10, 21 Dec).**
Precheck passes every check (full KLayout DRC); LVS and antenna pass;
detailed routing is clean. 22 084 standard cells, 41.2% of the 8x4 tile.
The flow's power estimate is 10.8 mW. The gate-level suite passes on the
netlist (full suite at 26c4e10, the CI subset since; see
`docs/verification.md`).

## Sign-off numbers (199bdec)

| Corner | Setup slack | Hold slack | fmax |
|---|---|---|---|
| slow (1.08 V, 125 °C) | 0.19 ns | 0.52 ns | 60.7 MHz |
| typical (1.20 V, 25 °C) | 6.26 ns | 0.27 ns | 96.1 MHz |
| fast (1.32 V, −40 °C) | 9.76 ns | 0.12 ns | 144.8 MHz |

No setup or hold violations at any corner. The clock is 60 MHz
(16.667 ns).

**Setup margin.** 0.19 ns at the slow corner leaves 0.7 MHz above
60 MHz. The worst path runs from the glitch filter's configuration
(`cfg_filter`) through a pin's trigger match and rule selection into the
action register (`a_alt_cond`). About 300 of the 1 000 worst paths start
at a configuration flop. A program never changes these while it runs (the
host writes CHAN_CFG, FILTER and LANE_CFG only while stopped,
`docs/datasheet.md` section 8). With all 51 configuration flops excluded
the worst slack is 0.35 ns, from a pin synchronizer through the same
trigger and rule logic. That is the margin on paths that switch in use.
The paths were not declared false in the SDC (decided 24 Dec): they meet
timing as they are, and the chip does not block a host write to FILTER
while it runs.

**Running at a lower clock.** If the silicon is slower than the slow
corner, the clock can come down: at 48 MHz (20.83 ns) the slow-corner
setup slack would be about 4.4 ns. Each program states its clock
(`clock 60MHz`) and is recompiled for another. The compiler refuses a
program whose timing no longer fits: a lane half-bit must be a whole
number of cycles (and an NRZ receiver needs at least 3 cycles a bit),
deadlines must still be met, and a timer must not be
shorter than the 7 cycles from one rule to the next state's. The suite runs
at another clock with `REFLEX_CLOCK_MHZ=48` (the bench clock changes and
every program the tests load is recompiled). Measured 27 Dec 2026:

| Program | Compiles down to | At 48 MHz in simulation |
|---|---|---|
| UART (TX, RX, 8E1, auto-baud), MIDI | 2 MHz (RX), 1 MHz (TX) | UART 10 of 10, MIDI 2 of 2 |
| Modbus RTU RX, LIN, PS/2, Wiegand, IR NEC | 1 MHz | all pass (1, 2, 4, 1, 1) |
| DMX512, 1-Wire | 2 MHz | 1 of 1, 2 of 2 |
| I2C controller / target | 4 / 12 MHz | 10 of 10 |
| SPI controller, JTAG and SWD probes | 16 MHz | 5 of 5, 4 of 4, 3 of 3 |
| SPI target at 5 MHz SCLK | 60 MHz only (100 ns deadline) | refused by the compiler |
| CAN | 8 MHz | 10 of 10 |
| PULSEWIRE | 8 MHz | 3 of 3 |
| WS2812 | 20 MHz | 1 of 1 |
| HDLC RX / TX | 4 / 8 MHz | RX 5 of 5; TX 0 of 2, see below |
| BMC (USB PD) at 300 kbit/s | 24 MHz, and 12 | 2 of 2 |
| USB low-speed device | 60, 48, 30, 24 or 12 MHz (whole cycles per bit) | 5 of 5 |
| 10BASE-T | 60 MHz (40 compiles, fails) | refused (2.5 cycles per half-bit) |

- "Compiles down to" is the lowest of 60, 50, 48, 40, 32, 30, 25, 24, 20,
  16, 12, 10, 8, 4, 2 and 1 MHz at which the program compiles, with every
  clock above it compiling too. It is not the lowest clock at which a rate
  stays in spec: timers round to whole cycles. The compiler lists each
  constant's rounding error and warns above 1%, but does not refuse it.
  115200 baud is off by less than 0.5% from 20 MHz up, but by 3.7% at
  1 MHz.
- **HDLC TX** has a cycle count tied to 60 MHz: `FIRST = 53 cycles` is a
  bit (60 cycles) less one rule fetch (7). At 48 MHz it must be 41, and
  the language cannot write it as "1 µs less 7 cycles". `pulsewire` does
  the same in nanoseconds (883.33 ns), but its receiver's tolerance takes
  the difference.
- **10BASE-T at 40 MHz** compiles (2 cycles per half-bit) but fails all
  six tests. A link pulse is the time from one rule to the next state's,
  at least 7 cycles: 117 ns at 60 MHz, but 175 ns at 40 MHz, where the
  test allows 95 to 120 ns. And at 2 cycles per half-bit, a received
  frame with edge jitter is lost. 10BASE-T needs 60 MHz, the clock with
  the least setup margin.
- At 48 MHz everything except 10BASE-T, the SPI target at 5 MHz and HDLC
  TX (one constant) runs as at 60 MHz. Before these runs the tests
  converted cycles to time with 60 MHz written in; they now take the
  bench's clock.

**Why the slack is that small.** The resizer repairs a setup path only
until its slack clears a margin, and `src/config.json` leaves the
margins at LibreLane's defaults: `PL_RESIZER_SETUP_SLACK_MARGIN` 0.05 ns
after placement and `GRT_RESIZER_SETUP_SLACK_MARGIN` 0.025 ns after
global routing. Timing repair after global routing
(`RUN_POST_GRT_RESIZER_TIMING`) is off. So the flow stops improving a
path once it passes by a few tens of picoseconds, and what is left after
detailed routing is 0.19 ns. A harden with a larger margin would show
how much more the same logic can give; it has not been run. Only the
hold margins are set (0.1 and 0.05 ns).

**Run-to-run variation.** The same inputs do not always give the same
layout. 26c4e10, 1f016f5 and 6f90b50 came out identical (0.17 ns,
1 196 503 µm of wire). f431cba and 199bdec, with the same hardware inputs,
came out at 0.19 ns and 1 196 551 µm. They differ from detailed routing
on, which runs multithreaded. Different placements of the same netlist
have moved the slack by 1 to 2 ns (history below).

**Slew, capacitance and fanout flags.** None fails the flow or the
precheck.

| Check | Slow | Typical | Fast | Where |
|---|---|---|---|---|
| Max slew (limit 0.595 ns on SRAM inputs) | 48 | 17 | 8 | slow: frame-buffer SRAM `A_BM` 40, `A_DIN` 6, `A_WEN` 1; rule SRAM `A_DIN` 1 |
| Max capacitance (limit 0.064 pF on SRAM outputs) | 19 | 22 | 24 | SRAM `A_DOUT`: rule SRAM 12, frame buffer 7 (slow) |
| Max fanout (limit 8) | 1 | 1 | 1 | one standard-cell net, fanout 9 |

- **Slew.** The worst is 0.92 ns on the frame buffer's `A_BM[0..7]`, against
  the macro's 0.595 ns limit. Each byte enable drives the 8 mask pins of its
  byte, spread across the macro. Past 0.595 ns the macro's timing tables are
  extrapolated.
- **Capacitance.** The SRAM outputs drive up to 0.083 pF of wire and pins.
- **Why neither is a timing risk.** Every path into and out of both macros
  has 8 to 13 ns of setup slack at the slow corner. The extrapolation would
  have to be wrong by several nanoseconds to matter.
- **Why they were left.** The fix, buffering the mask and output nets, means
  repair after routing. That reshuffled routing on 4 Dec (below).

**Power grid count.** The metrics list 12 448 "power grid violations" (6 381
on VPWR, 6 067 on VGND). They are counted at power-grid generation (step
21, `generatepdn`), before `Project.ExtendPowerStripes` connects the macro
stripes. The IR-drop step after routing (step 58) reports "All shapes on net
VPWR are connected" and the same for VGND, with a worst drop of 0.15 mV on
VPWR. LVS passes.

## History

**First full harden: 6 Dec 2026, commit 25a591c, on Actions.** Hardened with
both SRAMs at 60 MHz, CAN lane additions included. Precheck passes every check (full
KLayout DRC included). LVS and antenna pass; detailed routing is clean.
Timing at 16.667 ns: worst setup slack 3.39 ns (slow corner; 8.23 ns
typical), worst hold slack 0.10 ns (fast), no violations. 20 907 standard
cells, 39.9% of the tile used. The gate-level suite's JTAG tests failed on a
model check that was stricter than JTAG (see below), fixed in the model.
Also verified on an FPGA (`fpga/`, Nexys A7 at 60 MHz, 2.60 ns slack in
Vivado, before the CAN additions).

Gate-level note (6 Dec): the JTAG target model flagged any TMS/TDI change
while TCK was high. The probe changes TDI in the same rule that lowers TCK,
and in the netlist the two outputs need not switch in the same instant; the RTL
switches both at once. JTAG samples on the rising edge, so the model now
checks setup before it and hold (100 ns) after it instead.

Harden of 21 Dec (26c4e10: HDLC flags on lane RX, parity bit; the last
hardware change):
precheck (full KLayout DRC), LVS and routing pass; 22 084 standard cells,
41.2%; worst setup slack 0.17 ns, worst hold slack 0.12 ns, no violations.
The worst path runs from the glitch filter's configuration (`cfg_filter`)
through a pin's trigger match and rule selection into `a_alt_cond`, mostly
weak gates on long nets (a `nor4_1` and a `nand4_1` at 1.3 ns each) and a
chain of 7 `buf_1`. Its full gate-level suite passed (125 of 125). Later
commits change docs, tests and programs only, apart from the chip art below,
which was added and taken out again: the hardware inputs are those of 26c4e10,
and the harden of 1f016f5 (art removed) came out the same in every number.
Where each module was placed: [module_map.png](module_map.png)
(`scripts/module_map.py`).

Chip art, tried and removed (22 Dec): the word REFLEX in stencil letters on
Metal4, as an empty macro in the strip right of the frame buffer SRAM. The
first harden with it (a4b26ae) failed in Magic's GDS write, which copies
macro cells verbatim and needs 1 nm database units (the art had 5 nm); the
second (7396389) passed precheck, LVS and routing with 1.30 ns setup slack,
the 1.1 ns gained being placement, not design. It was taken out to keep the
layout plain.

Setup slack history: 3.08 ns (4 Dec, 3d31a72), 1.13 ns with pass-through
(0245148), where the worst path ran from the lane's CRC width through a
shift and a variable bit select: those are now registers (856c10c), 1.59 ns,
then 3.39 ns (25a591c, the same RTL apart from the CAN lane additions: a
different placement), 1.33 ns (07250d3; worst path not read, a suspect is the
path bug 20 added from the rule's action into the lane's buffer select),
2.16 ns (eaedd90, batch 1), 1.13 ns (2249c41, BMC; the action
register path again), 0.17 ns (26c4e10, HDLC flags and parity; the action
register path, from `cfg_filter`), 1.30 ns (7396389, chip art, since removed; the action register
path, from a pin's synchronizer), 0.17 ns (1f016f5, 6f90b50), 0.19 ns
(f431cba, 199bdec; same inputs, see Run-to-run variation). At 856c10c the worst path ran from the host port's state through rule selection to the
action register: `fire` and `fire_idx` load all 49 action bits, and the
placement repair buffers that fanout as a chain of 13 `buf_1` (about 5 ns).
Slack moves by 1 to 2 ns between placements of the same netlist.

What changed the timing, in `src/config.json`: `PL_TARGET_DENSITY_PCT` 45 (for
routing, see below) stretched one path to an 837 um unbuffered wire from a
weak gate, and setup failed by 1.04 ns; `DESIGN_REPAIR_MAX_WIRE_LENGTH` 400
(every longer wire is buffered in the post-placement repair; the default 0 never
does) and `PL_TIMING_DRIVEN` fixed it, both before global routing.

Slew and capacitance flags in the early hardens (the current counts are
in Sign-off numbers above):

- **Max slew, 42 pins at the slow corner (44 on 5 Dec, 59 on 4 Dec), all SRAM inputs** (no
  standard cell left): 40 on the frame buffer's `A_BM`, 4 on `A_DIN`; on 4 Dec
  the worst was 0.98 ns against the macro's 0.595 ns limit, so the macro's
  timing there is extrapolated.
  Each byte-enable of the frame buffer's bit mask drives 8 mask pins spread
  across the macro.
- Max cap: 11 pins (15 on 5 Dec, 9 on 4 Dec), mostly the rule memory's own `A_DOUT` outputs
  (0.075 pF against 0.064 on 4 Dec).

## What is ready

- `info.yaml`: 8x4 tiles, 60 MHz, all sources listed, pinout filled in.
- `src/reflex_mem.sv` instantiates `RM_IHPSG13_1P_256x64_c2_bm_bist` (instance
  `u_core.u_mem.u_sram`) by default. Only `FORMAL` (any word on every read)
  and `REFLEX_BEHAV_MEM` (flop memory, `make sim MEM=behav`) select anything
  else, so a harden, which defines nothing, always gets the macro. `A_DLY` is
  tied high as the model demands; the BIST port is tied off.
- A second instance of the same macro (`u_core.u_frame.u_sram`, the 2 KB frame
  buffer) sits to the right of the rule memory at `[857.60, 3.78]` `FS`, one
  stripe pitch (44.96 um) multiple from the first, with its own power
  connections. **Keep the gap between macros wide enough for a whole tile
  stripe pair.** At `812.64` the gap (24.8 um) was narrower than a pitch, so
  pdngen's channel repair put a 1.05 um VPWR/VGND pair in it, 1.44 um apart;
  `Project.ExtendPowerStripes` then extended that pair with its 2.1 um rail
  via stacks, which overlap the VGND stripe. VPWR shorted to VGND: LVS failed
  with a 1024x8 frame buffer there, and the IR-drop check failed with a
  256x64. The macro type was never the cause.
- `ROUTING_OBSTRUCTIONS` blocks signal routing on Metal3 and Metal4 over both
  macros, up to 2 um short of their Metal2 pin edge. Signal routing only has
  Metal2 to Metal4, and the macro's LEF covers just 46% of it in Metal4, so the
  detailed router parked wires in those gaps beside the power stripes. It was
  down to 4 violations after 3 iterations, then spent 60 more (1 h 47 min) on
  6 shorts over the rule memory and failed.
- With only the macros blocked, the next harden still had 10 shorts on the
  same two nets (`_07801_`, `_08669_`): their global routes run well above the
  macros, but the detailed router, unable to clear a violation there, detoured
  them down the tile's left edge and along the 3.78 um strip under the macros.
  That strip is blocked on Metal2 to Metal4 as well, and `PL_TARGET_DENSITY_PCT`
  is 50 instead of 60 (global routing had ended with 68 overflowed Metal3
  gcells; the tile is 35% used). Routing then came out clean in 25 minutes.
- **Routing is close to its limit on Metal3.** On 4 Dec a harden with the
  frame-buffer slots (+116 cells) and `RUN_POST_GRT_DESIGN_REPAIR` was still at
  20 Metal3 shorts after 62 detailed-routing iterations. The post-route repair
  added no buffers (9 slew violations found, area +0.0%), but it re-ran global
  routing and placement, and three clock nets lost their non-default rules to
  congestion (one in the green run). It is off again, and
  `PL_TARGET_DENSITY_PCT` is 45: the cells take 27% of the tile. The SRAM-input
  slew warnings stay until there is a fix that does not reshuffle routing.
- **The SRAM LEF is a local copy** (`src/sram/`, written by
  `src/sram/make_lef.py`). Tiny Tapeout moved the `ttihp27a` action to
  LibreLane 3.1.0.dev8 on 3 Dec 2026, three minutes before the first of these
  hardens, and its OpenROAD power-grid check now counts any power shape over a
  macro's LEF obstruction as a short. Each VDD column of the SRAM is VDD! below
  and VDDARRAY! above a gap at y 39.085 to 45.205, and the LEF fills the gap
  with a Metal4 obstruction; the VPWR stripe on the column crosses it, giving
  33 "shorted to instance" errors per SRAM. The macro's GDS has no Metal4 in
  any of those gaps (checked shape by shape for all 66), and both supplies are
  VPWR here, so the copy drops those 64 obstructions and nothing else. The GDS
  and timing views are still the PDK's; signal routing over the macros stays
  blocked by `ROUTING_OBSTRUCTIONS`. An older LVS could not have caught a real
  short there either, as Magic extracts the SRAM from its LEF.
- `src/sram_bb.v` declares the macro as a black box for synthesis and lint.
- `src/config.json` places the macro and powers it, following
  [TinyTapeout/ttihp-cmos5l-sram-example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example):
  macro views for the typical, fast and slow corners, location `[3.36, 3.78]`
  flipped (`FS`) so its pins face the logic, PDN stripes matched to its
  Metal4 power columns (`FP_PDN_VPITCH` 44.96, `VWIDTH` 2.1, `VSPACING` 3.52,
  `VOFFSET` 6.15), and the `Project.ExtendPowerStripes` step.
- `librelane_plugin_sram_pdn.py`, `odb_stripes.py` (repo root) and
  `src/pdn_cfg.tcl` come from that example unchanged (Apache-2.0; the
  stripe step is based on Ken Pettit's
  [ihp-um-janestreet-prism](https://github.com/kdp1965/ihp-um-janestreet-prism)).
- The RTL suite runs against IHP's macro model by default (`test/sram_model`,
  copied from IHP-Open-PDK), and so does the gate-level suite (57 of 57 on
  the 3 Dec netlist with both macros).

## Pre-layout numbers (Yosys, `make synth`)

The first RTL (16 Nov) was about 5 300 generic cells and 1 144 flops plus
the macro; mapped to the sg13cmos5l cells, 0.12 mm² of cells in a roughly
1 mm² tile area, and a longest path of 6.6 ns before wires against a 20 ns
period. With the lane, the frame buffer and batch 1 it is 13 181 generic
cells and 1 990 flops plus two macros (12 Dec); the hardens above give the
placed numbers. Area and timing are not where the risk is.

## First harden: what to check

1. **Macro powered.** The `*-project-extendpowerstripes` step log lists the
   stripes it put on the macro; LVS must match; the IR drop report
   (`runs/*/*-openroad-irdropreport/irdrop.rpt`) must say all shapes on VPWR
   and VGND are connected.
2. **Macro location.** `[3.36, 3.78]` `FS` puts the 784.48 × 118.78 µm macro
   at the bottom left of the 1724.16 × 710.64 µm tile, pins facing up. Leave
   routing room above its pin edge (64 data in, 64 data out, 8 address).
3. **Hold.** Expect hold buffers on the macro inputs: the review measured
   address hold up to 0.85 ns at the slow corner.
4. **Linter.** `RUN_LINTER` is on with PDK models; the macro model has a
   `$stop` guarded by `ifndef SYNTHESIS`.
5. **Timing.** Expect the first real critical paths at the SRAM: address
   setup (from the fetch counter and the host mux) and read data into the
   rule cache. Both are already register-to-macro and macro-to-register.
6. **If Actions exceeds 6 hours**: harden locally and use the custom GDS
   action, as the rules allow in that case.

After the first green GDS: copy the netlist to `test/gate_level_netlist.v`
and run `make gl`. The whole cocotb suite, including the lockstep check and
every timing checker, is written to run unchanged on the gate netlist (the
programs are loaded through the pins, not through a backdoor).

## Fallback if the macro cannot be integrated

Rules in flops with 16 states × 2 rules, as the plan says. `reflex_mem` is
the only file that changes; the fetch FSM stays.
