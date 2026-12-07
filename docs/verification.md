# Verification

State on 1 Dec 2026 (first RTL 16 Nov; formal and SRAM-model runs added 18 Nov; review defects fixed and everything re-run 1 Dec). Every number below was produced by a run in
this repository; where something was not run, it says so.

## What was run

| Layer | Tool | Result |
|---|---|---|
| Lint | Verilator `-Wall` | clean |
| Compiler + reference model | pytest | 34 of 34 pass |
| RTL suite, lockstep with the reference model on every clock edge | cocotb 2.1 + Icarus | 45 of 45 pass (1 Dec 2026, with the IHP SRAM macro model) |
| Protocol tests vs independent bus models | own models in `test/models` | part of the 42 |
| Timing checkers | `checkers/` | part of the 42 |
| Random regression | `test_random.py`, 6 seeds × 12 000 cycles in the suite; plus 40 seeds × 20 000 cycles | pass; 89 194 rule firings, no mismatch (coverage weak, see below) |
| Synthesis | Yosys 0.33 | no latches, 5 318 cells + SRAM macro (`docs/area.md`) |
| Formal | SymbiYosys + Yices 2.8.0 | **proven** (k-induction, depth 6), non-vacuity confirmed; 8 of 8 deliberate bugs caught, each with a failing trace from reset, and both controls pass |
| Gate-level simulation | | **not run**: no hardened netlist yet |
| RTL with the real IHP SRAM model | `RM_IHPSG13_1P_256x64_c2_bm_bist` Verilog model, the default for `make sim` (`MEM=behav` for the flop memory) | 45 of 45 pass with either memory |
| Tiny Tapeout GDS / precheck | | **not run** (`docs/hardening.md`) |
| FPGA / real devices | | not done |
| Coverage numbers | | not measured |

`cocotbext-uart/spi/i2c` were not used; the bus models are small and written
here from the specifications.

## Protocol results (RTL simulation, 60 MHz)

| Program | Shown | Measured |
|---|---|---|
| UART TX | 9600, 115200, 1 Mbaud from one program, one constant changed | worst edge error 0.25% of a bit |
| UART RX | start detect, mid-bit sampling, framing error → ERROR | receives from a sender 3% fast and 3% slow |
| UART auto-baud | learns the rate from 0x55 | locked at 57 600, 250 000, 921 600 with no rate in the program |
| SPI controller | modes 0 to 3, multi-byte frames | MOSI setup/hold 500 ns at 1 MHz; 133 ns at 3.57 MHz (the structure allows up to 4.29 MHz) |
| SPI target | modes 0 to 3 | 5 MHz in all modes at 5 clock phases; MISO valid ≥ 33 ns before the controller samples |
| I2C controller | write, read, ACK check, NACK → ERROR + STOP, clock stretching, arbitration loss | 99 kHz and 382 kHz; every UM10204 minimum met (table below) |
| I2C target | START/STOP detect, address match, ACK, write, read, repeated START, other address ignored | bus timing met at 100 and 400 kHz |
| 1-Wire | reset/presence, no-presence → ERROR, write and read slots (Read ROM) | 27 one-slots, 4 zero-slots, 1 reset, all legal; slots 70.1 to 80.3 µs |
| JTAG probe | TAP reset from any state, IDCODE, IR scan (capture value checked), 32-bit DR write and read-back, BYPASS, a host slow between bytes (TCK stops low in Shift-DR) | TCK 1 MHz; TMS/TDI set ≥ 200 ns before every rising edge and held ≥ 400 ns after it (they change with the falling edge); the TAP walks Select, Capture, Shift, Exit1, Update, Idle |
| SWD probe | JTAG-to-SWD switch and line resets, DPIDR read, CTRL/STAT write and read-back, back-to-back transfers, WAIT (no data phase, write bytes dropped, retry) | SWCLK 1 MHz; never drives SWDIO while the target does (checked at every edge); read parity and ACK from the target model |
| PS/2 keyboard | scancodes with odd parity worked out by the program (both parities), host commands (reset, set LEDs) clocked in and ACKed, bad host parity → ERROR, host inhibit before a frame (byte waits) and during one (frame dropped, ERROR, lines let go) | clock 12.5 kHz, every half 40 µs (30 to 50 allowed); DATA changes only while CLK is high, ≥ 20 µs before the falling edge (5 required) |
| CAN node | data frame sent (stuff bits in data and CRC), data, remote (DLC 4, no data) and empty frames received and acknowledged, arbitration lost (receives and ACKs the winner, then retries by itself) and won, no ACK → ERROR, bad CRC → ERROR and no ACK; 500 kbit/s and 1 Mbit/s | every bit matches an independent CAN 2.0A node (its own stuffing and CRC15); REFLEX drives the ACK slot for the whole slot; the TX check is shown to matter by a mutation (without it the bus jams) |
| USB low-speed device | enumerates as a HID boot keyboard (reset, device descriptor at address 0, SET_ADDRESS, configuration and report descriptors in 5 and 8 IN packets, SET_CONFIGURATION, SET_IDLE) with the host packets at the 2-bit minimum gap; key reports on endpoint 1 with DATA0/DATA1; SET_REPORT with an OUT data stage; a bad CRC16 gets no handshake and is not reported; a lost ACK (the packet is sent again, same toggle, reported once); NAK while the host program is busy (49 NAKs during enumeration) | every packet matches an independent USB host (its own NRZI, stuffing, CRC5 and CRC16, decoding by edge spacing); turnaround 2.27 to 2.30 bit times (2 to 7.5 allowed), EOP SE0 1333 ns (1250 to 1500); a 1-bit gap mutation is caught (1.27 bit times) |
| PULSEWIRE (invented) | request/reply at 5, 8.3 and 40 µs bit periods the program was never told | turnaround 2P + 70..110 ns; reply period P to within one clock cycle |

I2C controller minimums seen on the bus, ns (limit in brackets):

| | tHD;STA | tLOW | tHIGH | tSU;DAT | tSU;STO | period |
|---|---|---|---|---|---|---|
| Standard | 4200 (4000) | 5900 (4700) | 4165 (4000) | 3500 (250) | 4416 (4000) | 10 065 (10 000) |
| Fast | 700 (600) | 1800 (1300) | 817 (600) | 1200 (100) | 817 (600) | 2617 (2500) |

Engine claims, measured (`test_core`):

- pin edge → pin response: 4 clock edges in 60 of 60 randomly spaced trials;
- an edge arriving 1..6 cycles after a state change is served in 10..5
  cycles, 7 or more cycles after: 4 (the table in `docs/architecture.md`);
- two edges inside one fetch window raise OVERRUN;
- rules that match in the same cycle are all served, lowest index first,
  with no error (`priority_lowest_index_first_none_lost`);
- a program paused while waiting on a timer, or stepped through timed rules,
  carries on when resumed (`pause_freezes_time`);
- two periodic rules in one state drift with `timer =` and stay within 2
  cycles over 20 000 cycles with `timer +=`
  (`deadline_relative_timers_do_not_drift`); a missed `+=` deadline raises
  OVERRUN (`missed_deadline_is_reported`);
- raw rule words that try to drive an open-drain channel high never do.

## Formal

`formal/reflex_latency.sby`; properties are listed in `formal/README.md`.
Results below were re-run on 1 Dec 2026 with Yices 2.8.0 from the OSS CAD
Suite (2026-11-30 build). Z3 needed hours for the same problems.

| Task | Result | Time |
|---|---|---|
| `prove` (k-induction, depth 6) | **pass**: base case and induction | 14 s |
| `reach` (non-vacuity, must fail) | fails as required: a trace from reset in which the headline trigger fires and its response is checked, at step 10 | 62 s |
| `make mutate` (8 deliberate bugs + 2 controls) | every bug caught with a failing trace from reset; the control and the equivalent mutant pass the proof | about 30 min |

The headline property holds for **every** rule program (memory returns any
word) and **every** host behaviour (host outputs free): an edge first sampled
at clock edge 1 changes the output at edge 4, and the output has not changed
at edge 3. So exactly 4, not "at most 4".

### Mutation check

A proof that passes might be proving nothing. `formal/mutate.py` breaks the
design in known ways and requires the proof to fail. Each mutant first runs
the k-induction proof. If the proof passes, the mutant is not caught. If it
fails, the mutant counts as caught only when BMC from reset (task `bmc`, up
to 20 cycles) finds a real trace that breaks a property; a failed induction
step alone can start from a state the design never reaches.

| Mutation | Caught by | Trace from reset |
|---|---|---|
| M1 push-pull output drives the inverted value | action stage | step 10 |
| M2 matcher's level path skips one synchronizer flop | synchronizer lemma | step 5 |
| M3 action register loads every cycle | not caught, correctly: behaviour is identical (equivalent mutant) | (proof passes) |
| M4 priority prefers rule 1 over rule 0 | priority | step 8 |
| M5 events arriving during a fetch are not held | no lost events | step 4 |
| M6 rule fetch one cycle longer | exact busy windows | step 8 |
| M7 TX FIFO overflow not reported | FIFO safety | step 10 |
| M8 open-drain channel driven high | headline | step 10 |
| M9 one synchronizer flop removed (reacts in 3) | synchronizer lemma | step 5 |
| M0 no change (control) | not caught, correctly | (proof passes) |

Earlier versions of this document reported "9 of 9". There are 8 real bugs
and 2 controls, and the old script counted a failed induction step as a catch.

The first version of this table had M2 passing. That exposed two weak
properties (bug log 10 and 11) and one tautology (12), now fixed.

## Bug log

| # | Bug | Caught by | Kind |
|---|---|---|---|
| 1 | SPI target program had no `entry_gap` on two rules with deadlines | compiler deadline check | program |
| 2 | I2C controller ran at 108 kHz in Standard-mode (period 9.24 µs) | I2C timing checker | program |
| 3 | With a stretching target the I2C period dropped to 9.98 µs: the engine reacts 3 cycles sooner when it is already armed, and the margin had depended on that | I2C timing checker | program |
| 4 | Bench released reset one clock edge before starting the model; the free-running counter was off by one | random lockstep, seen on TDO while reading TIMESTAMP | bench |
| 5 | UART checker rejected a legal 1.14-bit stop bit | review of a failing test | checker |
| 6 | PULSEWIRE requester model read back its own release as the reply's first edge | protocol test | bus model |
| 7 | 1-Wire device model measured every short low pulse as 30 µs | 1-Wire checker | bus model |
| 8 | Proof passed vacuously (host signals tied to 0 by a width mismatch) | non-vacuity check | proof harness |
| 9 | Proof started from an arbitrary state instead of reset | formal base case | proof harness |
| 10 | Synchronizer lemma checked the internal flop, not the signal the matcher reads as a level | mutation M2 | property |
| 11 | Headline property checked "output right by edge 4", not "not before edge 4" | mutation M2 analysis | property |
| 12 | Core-level open-drain property was a tautology (`x & ~od & od == 0`); open drain is enforced by construction at the top level, and by the action-stage lemma inside | review during mutation work | property |
| 13 | Pending events were cleared whenever the engine was active, so an edge arriving during a rule fetch was lost with no error (`reflex_io.sv`: `active` instead of `!active` in the clear condition). Introduced while moving the RTL into this repository | `test_core.fetch_window_holds_events`, `test_core.lost_event_is_reported`, the I2C controller tests, random lockstep; the no-lost-events lemma | RTL |

Design changes that came out of verification:

- A host read of an empty RX FIFO was an error; polling a FIFO until
  "valid = 0" is normal use, so it now just returns valid = 0.
- PULSEWIRE first seemed to need two timers started by one rule. A new timer
  op was added and then removed again: the second timer is started by the
  next rule, which always runs exactly 7 cycles later, and its constant is
  shortened by those 7 cycles. The invented protocol runs on unchanged RTL.

Layer score so far: timing checkers 2, compiler 1, lockstep 1 (a bench bug),
non-vacuity check 1, mutation check 3 (all in the proof itself), RTL tests and
lockstep 1 (bug 13, an RTL bug introduced while moving the code, not a design
error). **No design error in the RTL has been found by these layers.** That is
weaker news than it sounds: the RTL and the reference model were written by the same
author from the same document on the same day (`docs/ai_tools.md`), so
lockstep agreement was likely. The protocol models and checkers are the
independent evidence; gate-level simulation and real devices are still to come.

## Defects from the 25 Nov review

An outside review of the 18 Nov tree found twelve defects. Six of them
(1, 3, 4, 7, 10, 11) behave the same in the reference model, so the lockstep
comparison could not see them; each fix below came with a test that does.

| # | Defect | State |
|---|---|---|
| 1 | When two rules matched in one cycle, the loser's event was deleted with no flag | fixed (events kept and served next); `priority_lowest_index_first_none_lost` |
| 2 | The compiler accepts a deadline the chip misses when a sibling rule matches at the same time | **open**: half fixed by 1; the deadline check must count sibling rules |
| 3 | A lost edge could go unreported | fixed: OVERRUN in every phase |
| 4 | A host rule read or write during a fetch hung the running program | fixed: the host access waits for the fetch (at most 4 cycles) |
| 5 | The I2C target ignored START in 7 of 12 states | fixed in `programs/i2c_target.rfx` |
| 6 | PULSEWIRE ignored an abort during its reply | fixed in `programs/pulsewire.rfx` |
| 7 | Inputs had no glitch filter: one 20 ns spike counted as an I2C clock | fixed: `filter` pin option (spikes under 4 cycles never seen, fixed +4 cycles); `glitch_filter_fixed_delay_and_spikes` and proof lemmas |
| 8 | `make mutate` crashed, and the score was overstated ("9 of 9") | fixed: 8 of 8 with traces from reset |
| 9 | The harden config could not work (SRAM paths, power) | fixed in `src/config.json`; first harden with it pending |
| 10 | Pausing a program that waits on a timer hung it on resume | fixed: timers freeze while paused; `pause_freezes_time` |
| 11 | Periodic timers drifted | fixed with `timer +=`; `deadline_relative_timers_do_not_drift` |
| 12 | SPI speeds held only in short bursts (host link and FIFOs) | fixed: streaming host frames (10 TCK per byte) and the `last` tag; `test_stream.py`, including 24 bytes at 3.57 MHz in one frame |

## Next, in order

1. First harden with the SRAM macro; then `make gl`.
2. Human review of the spec numbers in `checkers/` and of the bus models.
3. Better random generator: in the 40-seed run a seed exercised a median of
   9 of its 32 rules, and one exercised none (the program gets stuck in a
   state whose triggers never come). Bias next states towards unvisited
   states and measure field coverage.
4. IJTAG front door when `gen_tool --tap` is ready (`docs/reflex_csr.rdl`).
