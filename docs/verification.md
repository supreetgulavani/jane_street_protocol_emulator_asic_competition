# Verification

Every number in this document was produced by a run in this repository,
and each one carries the date of that run; where something was not run, it
says so.

## Approach

REFLEX is a programmable engine, so "it works" has two halves: the engine
keeps its promises for **every** program (above all, a pin edge is answered
in exactly 4 clock edges), and each **protocol program** is right on the
wire. No single technique covers both, so the verification is layered, and
each layer is there to catch what the others cannot.

1. **Formal proof of the engine's contract.** The headline claim is proven
   with SymbiYosys (k-induction, Yices), not sampled: the rule memory is
   replaced by "any 64-bit word on every read" and the host port by free
   signals, so the proof covers every rule program and every host
   behaviour. Lemmas next to the RTL pin down the synchronizer depth, the
   glitch filter, priority, the exact busy windows, no lost events, FIFO
   safety and the parity bit. Two checks keep the proof honest: a non-vacuity task must
   *fail* with a trace from reset in which the trigger really fires, and
   `make mutate` injects 12 known bugs, each of which must break the proof
   with a real failing trace from reset (a failed induction step alone
   does not count). That discipline found 5 problems in the proof itself
   (bug log 8 to 12), including a first version that proved nothing.
   A second proof covers the serial lane on its own (any rule op sequence,
   FIFO state and RX waveform, any configuration the compiler allows): the
   CRC against a bit-by-bit reference LFSR, the CRC append, bit stuffing
   on TX and RX, HDLC flags and aborts on RX, the Manchester mid-bit
   transition, the biphase-mark (BMC) changes, and that TX never stops
   silently and RX never pushes after a stop. It has its own cover task and
   21 lane mutants, and it found one
   real problem (bug log 18).
   A third proof covers the frame buffer on its own (any rule, lane and
   host traffic within the pacing the rest of the chip guarantees): one
   port user per cycle, the rule never waits, RX and TX bytes are neither
   lost nor invented and go to and from consecutive addresses, at most
   2048 per frame, `last` on exactly the final byte, and every host request
   served within 6 cycles while the lane moves at most a byte every 8
   cycles. It found the first two design errors in the RTL (bug log 19 and
   20), now fixed in the RTL and the reference model, with a directed test
   and a mutant each.

2. **The compiler as a static timing checker.** Because the reaction time
   is fixed, a datasheet requirement can be written on a rule
   (`deadline 900ns`, `entry_gap 600ns`) and proven at compile time against
   the worst case over every path into the state. A miss is an error with
   the path that causes it; `programs/bad/` holds programs that must be
   refused. It caught a real program bug (bug log 1).

3. **A cycle-accurate reference model in lockstep.** A Python model of the
   whole chip (`compiler/reflex_c/model.py`) runs beside the RTL in every
   test; at every rising clock edge the outputs must agree, and the random
   test also compares internal state read back over the host port. The
   same comparison runs against the hardened gate-level netlist in CI.

4. **Constrained-random programs.** `test_random.py` writes random 64-bit
   rule words, reserved encodings included, constrained only so the engine
   keeps moving (next states inside the program, `halt` rare, triggers
   biased towards sources that happen, `load_mem` excluded because
   unwritten SRAM is X in the RTL), then drives random pin noise and random
   host traffic (FIFO pushes and pops, go, step, halt, init, error clears),
   all in lockstep with the model. Its weakness is measured and stated:
   a seed exercises a median of 9 of its 32 rules, and it does not reach
   the lane's protocol paths. A second, structured generator (28 Dec 2026)
   closes most of that gap. Every state's first rule moves on round a
   cycle of all 8 states once timer B runs out, so no program sticks. The
   lane is a loopback with a random line code, stuffing, end pattern, CRC
   and frame options. The frame buffer is filled with the same random
   bytes in the SRAM model and in the reference model, so rules load from
   it, and the host reads and writes it and starts slot frames while the
   lane and the rules use it. A seed of it exercises a median of 15 to 16
   of its 32 rules and visits 7 or 8 of its 8 states.

5. **Independent bus models written from the specifications.** Lockstep
   agreement is weaker than it looks, since the RTL and the model come from
   one author and one document. So every protocol program is
   tested against a model of the device on the other end of the wire,
   written from the standard and sharing no code with the chip or its
   model: a USB host, a 10BASE-T link partner, a CAN 2.0A node, JTAG TAP and
   SW-DP targets, a PS/2 host, I2C, SPI, UART and 1-Wire devices
   (`test/models`). Where it matters they decode differently on purpose: the
   USB host times line states by edge spacing, while the lane samples at
   mid-bit; the 10BASE-T partner recovers the clock from mid-bit
   transitions, while the lane classifies edge spacings. The partner sends
   with a clock offset (±100 ppm) and edge jitter. Timing checkers
   (`checkers/`: I2C, SPI, UART, 1-Wire) and the newer bus models measure
   the spec's timing on the bus: I2C tHD;STA, tLOW and the rest, UART bit
   error, USB turnaround and EOP width, 10BASE-T TP_IDL, interframe gap and
   collision response.

6. **A second reading of the wire by sigrok.** sigrok is the open-source
   logic-analyser suite; its protocol decoders (libsigrokdecode) are used
   on real captures. With `make sigrok` the bench records the pins on every
   clock edge and 52 tests hand the recording to sigrok's own decoder for
   the protocol: what sigrok reads must be what the test sent or expected,
   byte for byte, down to ACKs, parity and the USB and Modbus CRCs, which
   sigrok computes itself. 16 protocols have a decoder; see
   [sigrok's protocol decoders](#sigroks-protocol-decoders).

7. **Mutation of the tests.** A passing test is only evidence if it would
   fail on a wrong design, so the key checks are shown to bite by breaking
   the program on purpose: a USB turnaround of 1 bit time, a CAN node
   without the TX read-back check (the bus jams), a 10BASE-T interframe gap
   of 6 µs, and a 10BASE-T length cap past the end of its buffer are each
   caught.

8. **Gate level and the real memory.** The RTL suite runs with IHP's own
   Verilog model of the SRAM macro by default. CI hardens the design with
   LibreLane, runs the Tiny Tapeout precheck, and runs the cocotb suite on
   the post-route netlist, lockstep included. Since 22 Dec that run leaves
   out the slowest protocol programs (they took over half of a 4.5 h run);
   the full suite last passed on the netlist at 26c4e10. The modules left
   out, and why, are in the gate-level row of the table below.

9. **Honest bookkeeping.** Every bug found is logged with the layer that
   caught it (below). A score is kept per layer, including the
   uncomfortable result that, so far, these layers have found no design
   error in the RTL, and why that is weaker news than it sounds.

**Not verified:** analogue behaviour on real wires (10BASE-T magnetics
and comparator, USB edge rates); the frame buffer's data values (the
proof models the memory as returning any byte: it covers addresses,
order, counts and the port, not what is stored), the host port
framing, timer arithmetic, data-path ops and the compiler by proof (tested
only); the lane's bit timing and Manchester receive decoding by proof (the
lane proof covers what is sent and the bit stream after decoding). Code
coverage of the RTL suite is measured (see [Code coverage](#code-coverage)):
99.6% of lines, 98.6% of branches; functional coverage, 180 of 181 bins.
The FPGA build and a simulation of the board path exist (`fpga/`); results
on the board are not recorded here.

## Tools

| Purpose | Tool | Version used here | Run with |
|---|---|---|---|
| Lint | Verilator `--lint-only -Wall` | 5.055 (devel) | `make lint` |
| Code coverage | Verilator `--coverage` (OSS CAD Suite) | 5.055 (devel) | `make coverage` |
| RTL and gate-level simulation | Icarus Verilog | RTL: 12.0 (local). Gate level: 13 in CI; 14 (OSS CAD Suite) locally, because with 12 the netlist outputs stay X from the first cycle. `make gl` checks the version and falls back to OSS CAD Suite's | `make sim`, `make gl` |
| Testbench, bus models, lockstep | cocotb, Python | cocotb 2.1.0.dev0, Python 3.11 | `make sim` |
| Smoke test without Python | plain Verilog testbench, Icarus (`test/smoke/tb_smoke.v`) | Icarus 12.0 | `make smoke` |
| Golden reference model | `compiler/reflex_c/model.py` (cycle-accurate Python model of the chip) | this repository | in every cocotb test |
| Constrained-random programs | `test/test_random.py` | this repository | `make random` (`SEEDS`, `CYCLES`, `SEED`) |
| Compiler and model unit tests | pytest | 9.1.1 | `make compiler` |
| Static timing of programs | the REFLEX compiler's deadline check | this repository | `make prog`, and on every build |
| Formal proofs | SymbiYosys, Yosys, Yices (k-induction, BMC) | Yosys 0.71, Yices 2.8.0 (OSS CAD Suite) | `make formal`, `make mutate` |
| Synthesis check | Yosys | as above | `make synth` |
| SRAM behaviour | IHP's Verilog model of `RM_IHPSG13_1P_256x64_c2_bm_bist` | from the PDK | default in `make sim` |
| CRC reference | Python `zlib.crc32`, the standards' test vectors | | in the bus models |
| Protocol decoders from outside the project | sigrok-cli with libsigrokdecode's decoders (sigrok.org) | sigrok-cli 0.7.2, libsigrokdecode 0.5.3, libsigrok 0.5.2 (Ubuntu packages) | `make sigrok` |
| Harden, precheck, gate-level tests | LibreLane via the Tiny Tapeout GDS action, on GitHub Actions | `tt-gds-action@ttihp27a` | every push |
| FPGA build | Vivado | 2024.2 | `fpga/build.tcl` |
| Everything above in order | | | `make verify` (alias `make verification`) |

`make verify` runs lint, the compiler and model tests, every program's
compile, the smoke test, the RTL suite, formal and `make random`, and stops at the first
failure. `make mutate` (about 30 minutes) and `make gl` (needs a netlist)
are run separately.

## What was run

| Layer | Tool | Result |
|---|---|---|
| Lint | Verilator `-Wall` | clean (27 Dec 2026, RTL of 376a2ea) |
| Compiler + reference model | pytest | 77 of 77 pass (28 Dec 2026, with the NRZ receive minimum and the rate-rounding warning; 24 Dec: every program's load checked to replace the previous one; deadlines checked against earlier rules of the same state) |
| Smoke test, plain Verilog | Icarus, IHP SRAM macro model | pass (8 Dec 2026): ID, 20 of 20 edges answered in 4 clock edges, 2 UART bytes correct with a 521-clock bit (520.8 nominal). Fails as it should with one synchronizer flop removed (20 errors) |
| RTL suite, lockstep with the reference model on every clock edge | cocotb 2.1 + Icarus, IHP SRAM macro model | 134 of 134 pass in 30 modules (27 Dec 2026, CI `test` at c576d51, 58 min on the runner; with the directed tests for code-coverage gaps). Before: 126 of 126 in 29 modules (23 Dec, `make verify`) |
| Protocol tests vs independent bus models | own models in `test/models` | part of the suite: UART, SPI, I2C, 1-Wire, JTAG, SWD, PS/2, CAN, USB low-speed, 10BASE-T, BMC, HDLC, Modbus RTU, LIN, DMX512, WS2812, IR NEC, Wiegand, MIDI, PULSEWIRE |
| Timing checkers | `checkers/` and per-test measurements | part of the suite |
| Bus traffic through sigrok's decoders | `make sigrok` (`REFLEX_SIGROK=1`, `test/sigrok.py`) | 28 Dec 2026: 87 decodes in 52 tests of 16 modules, 1 027 decoded items, every one as the test expects; the 16 modules pass, 68 of 68 tests. See [sigrok's protocol decoders](#sigroks-protocol-decoders) |
| Random regression | `test_random.py`, 6 seeds × 12 000 cycles in the suite; `make random` runs 40 seeds × 20 000 cycles | pass on 9 Dec 2026 (`make verify`, after the frame buffer fixes): 79 967 rule firings, no mismatch; rules exercised per seed min 0, median 9, max 25 of 32; seed 1035 fired none (coverage weak, see Approach). Structured generator (28 Dec 2026, `structured_programs_lockstep`, same seeds and length): 6 seeds in the suite, no mismatch, 17 894 rule firings, rules per seed min 10, median 15, max 19, states visited min 5, median 7, max 8; 20 more seeds of 20 000 cycles (bases 2000 to 5000): no mismatch, 87 803 rule firings, rules per seed min 4, median 16, max 22, states visited min 4, median 8. On the netlist the SRAM is not reachable by name, so it runs there without frame-buffer loads |
| Formal | SymbiYosys + Yices 2.8.0 | `prove` and `reach` re-run on 7 Dec 2026 RTL: **proven**, non-vacuity confirmed. Lane proof (21 Dec, with BMC and HDLC flags): **proven**, 15 of 15 cover points reached. The core proof now includes the parity bit. Frame buffer proof (9 Dec): **proven**, 9 of 9 cover points reached. Full `make mutate` on 21 Dec 2026 RTL (26c4e10): 43 of 43 bugs caught with traces from reset (12 core, 21 lane, 10 frame buffer); the controls and the equivalent mutant pass. Re-run 26 Dec 2026 on the same RTL: same result. After the property blocks moved under `REFLEX_PROPS` (376a2ea, 27 Dec): every proof passes again and every mutant's anchor line is still found (the full mutation run was not repeated; synthesis output is unchanged, the netlist identical) |
| Simulation mutants (TIMER_SCALE, PIN_INV: logic outside the proofs) | `test/sim_mutate.py`, `make sim-mutate` | 12 of 12 bugs caught by the RTL suite (24 Dec 2026); the control (no change) passes `test_reconf` and the four protocol tests that use the features. See [Simulation mutants](#simulation-mutants) |
| Harden, precheck | LibreLane via the Tiny Tapeout GDS action | pass in CI (`docs/hardening.md`) |
| Gate-level simulation | cocotb on the post-route netlist, lockstep on (CI `gl_test`) | full suite, 125 of 125 pass at commit 26c4e10 (21 Dec 2026), 4 h 30 min. From then on CI runs a subset (`test/Makefile`): 22 of the 30 modules from 26 Dec (`test_reprogram` added): 118 of 119 at e8b008d (28 Dec 2026, 2 h 18 min with the harden): the new structured random test failed on its second seed, a bench bug (bug 25), fixed and the test passed on the netlist locally after the fix (6 of 6 seeds). 116 of 116 pass at c576d51 (27 Dec 2026, the directed tests included), 1 h 44 min on the runner; 109 of 109 at ebcd922, 2 h 01 min. Before that 21 modules, 108 of 108 at 199bdec, 1 h 36 min. Left out: `test_ir_nec`, `test_ir_nec_rx`, `test_eth`, `test_wiegand`, `test_ps2`, `test_modbus`, `test_lin` and `test_midi`. They are the slowest in RTL (45 to 709 s each, 2 297 s of the 3 459 s run; about 5 times that on the netlist) because they send whole frames at the real bit rate. What they add over the subset is program timing, which does not change between RTL and netlist; every block they use (pin I/O, filter, timers, shift/CRC, lane, frame buffer) runs on the netlist in the subset. `test_ir_nec_rx` was not added: it alone would add about 37 min |
| FPGA | Nexys A7-100T (`fpga/`) | builds; board results not recorded here |
| Code coverage (RTL suite under Verilator) | `make coverage`, `scripts/coverage_summary.py` | 28 Dec 2026: the suite passes under Verilator too, 137 of 137 in 30 modules (with the structured random generator, the frame-buffer contention test and the CAN DLC test). Over `src/`: line 99.6% (531 of 533), branch 98.6% (634 of 643), expression 90.3% (922 of 1 021), toggle 88.8% (11 458 of 12 904). 27 Dec, 134 tests with the 7 directed tests: 99.4% and 98.3%; the first run (127 tests, RTL of 26c4e10) had 97.9% and 96.9%. See [Code coverage](#code-coverage) |
| Protocol suite at 48 MHz | `REFLEX_CLOCK_MHZ=48` (bench clock and every program recompiled) | 27 Dec 2026: 20 protocol modules (`test_ir_nec_rx` left out: it runs its program at 15 MHz on purpose); all pass except 10BASE-T and the SPI target at 5 MHz (both refused by the compiler) and HDLC TX (a constant in cycles); 10BASE-T at 40 MHz compiles and fails. See `hardening.md`, Running at a lower clock |
| Proof assertions in simulation | `make sim-assert` (Verilator `--assert`, `REFLEX_SVA`) | 27 Dec 2026: the property blocks of `reflex_core`, `_data`, `_io`, `_rules` and `_seq` compile into the simulation; `test_core` passes with them, and the M4 priority bug is stopped by the assertion at `reflex_rules.sv:202`. Full suite: 127 of 127 in 30 modules with 62 assertion checks compiled in; none fired, the host-configuration rule included. See [Proof assertions in simulation](#proof-assertions-in-simulation) |
| Functional coverage (bins sampled from the reference model) | `test/fcov.py`, `scripts/fcov_report.py`, `make fcov` (also in `make coverage`) | 27 Dec 2026: 166 of 181 bins (91.7%) over the RTL suite, 17 of 23 groups complete. 28 Dec, with the structured random generator and the frame-buffer contention test: 180 of 181 (99.4%); the last bin cannot happen. See [Functional coverage](#functional-coverage) |

`cocotbext-uart/spi/i2c` were not used; the bus models are small and written
here from the specifications.

## Protocol results (RTL simulation, 60 MHz)

| Program | Shown | Measured |
|---|---|---|
| UART TX | 9600, 115200, 1 Mbaud from one program, one constant changed | worst edge error 0.25% of a bit |
| UART RX | start detect, mid-bit sampling, framing error → ERROR | receives from a sender 3% fast and 3% slow |
| UART 8E1 | `uart_tx_8e1` sends the even parity bit worked out by the parity bit (bytes with 0 to 8 ones); `uart_rx_8e1` stores good bytes and drops a byte with a wrong parity bit (odd and even data) with ERROR | 115200 baud; the model receiver checks every parity bit |
| Modbus RTU RX | the specification's example request with its CRC, then a frame with a parity error → ERROR; parity from the parity bit, 7 states (was 10) | 19200 baud 8E1; EVT after 3.5 characters of silence, not before |
| HDLC RX | frames with stuffed data and FCS, frames sharing one flag, runs of idle flags, an abort mid-frame (its bytes and an abort status, then the next frame), a frame whose FCS ends in a stuffed 0 just before the flag, a bad FCS; no CTRL.go between frames; the lane finds the flags (`stuff ones 5 flags`) | 1 Mbit/s; every frame checked against an independent decoder; `hdlc_tx` looped back |
| UART auto-baud | learns the rate from 0x55 | locked at 57 600, 250 000, 921 600 with no rate in the program |
| SPI controller | modes 0 to 3, multi-byte frames | MOSI setup/hold 500 ns at 1 MHz; 133 ns at 3.57 MHz (the structure allows up to 4.29 MHz) |
| SPI target | modes 0 to 3 | 5 MHz in all modes at 5 clock phases; MISO valid ≥ 33 ns before the controller samples |
| I2C controller | write, read, ACK check, NACK → ERROR + STOP, clock stretching, arbitration loss | 99 kHz and 382 kHz; every UM10204 minimum met (table below) |
| I2C target | START/STOP detect, address match, ACK, write, read, repeated START, other address ignored | bus timing met at 100 and 400 kHz |
| 1-Wire | reset/presence, no-presence → ERROR, write and read slots (Read ROM) | 27 one-slots, 4 zero-slots, 1 reset, all legal; slots 70.1 to 80.3 µs |
| JTAG probe | TAP reset from any state, IDCODE, IR scan (capture value checked), 32-bit DR write and read-back, BYPASS, a host slow between bytes (TCK stops low in Shift-DR) | TCK 1 MHz; TMS/TDI set ≥ 200 ns before every rising edge and held ≥ 400 ns after it (they change with the falling edge); the TAP walks Select, Capture, Shift, Exit1, Update, Idle |
| SWD probe | JTAG-to-SWD switch and line resets, DPIDR read, CTRL/STAT write and read-back, back-to-back transfers, WAIT (no data phase, write bytes dropped, retry) | SWCLK 1 MHz; never drives SWDIO while the target does (checked at every edge); read parity and ACK from the target model |
| PS/2 keyboard | scancodes with odd parity from the parity bit (both parities), host commands (reset, set LEDs) clocked in and ACKed, bad host parity → ERROR, host inhibit before a frame (byte waits) and during one (frame dropped, ERROR, lines let go) | clock 12.5 kHz, every half 40 µs (30 to 50 allowed); DATA changes only while CLK is high, ≥ 20 µs before the falling edge (5 required) |
| CAN node | data frame sent (stuff bits in data and CRC), data, remote (DLC 4, no data) and empty frames received and acknowledged, arbitration lost (receives and ACKs the winner, then retries by itself) and won, no ACK → ERROR, bad CRC → ERROR and no ACK, a frame ending in a stuff bit after the CRC (each way), an extended frame and a stuff error ignored (no EVT, no ACK) and the next frame received; 500 kbit/s and 1 Mbit/s | every bit matches an independent CAN 2.0A node (its own stuffing and CRC15); REFLEX drives the ACK slot for the whole slot; the TX check is shown to matter by a mutation (without it the bus jams) |
| USB low-speed device | enumerates as a HID boot keyboard (reset, device descriptor at address 0, SET_ADDRESS, configuration and report descriptors in 5 and 8 IN packets, SET_CONFIGURATION, SET_IDLE) with the host packets at the 2-bit minimum gap; key reports on endpoint 1 with DATA0/DATA1; SET_REPORT with an OUT data stage; a bad CRC16 gets no handshake and is not reported; a lost ACK (the packet is sent again, same toggle, reported once); NAK while the host program is busy (49 NAKs during enumeration) | every packet matches an independent USB host (its own NRZI, stuffing, CRC5 and CRC16, decoding by edge spacing); turnaround 2.27 to 2.30 bit times (2 to 7.5 allowed), EOP SE0 1333 ns (1250 to 1500); a 1-bit gap mutation is caught (1.27 bit times) |
| 10BASE-T Ethernet | link pulses; link up on the partner's pulses or frames, down 7.3 of our pulse periods after they stop (7 to 8: 112 to 128 ms at the real 16 ms), up again; frames of 60 to 100 bytes sent with link pulses between them; frames of 64 to 1518 bytes received from a partner 100 ppm fast and 100 ppm slow with 5 ns of edge jitter; bad FCS dropped, a short preamble accepted, a frame back to back with one the host still holds dropped, a 1600-byte frame cut off without writing outside RXB; a request during carrier waits for the gap; a collision stops the frame and sends the jam, the retry goes through; a lone link pulse during a frame is not a collision | every frame matches an independent 10BASE-T partner (its own Manchester decoder with clock recovery, CRC-32 from zlib); TP_IDL 300 to 350 ns (250 required); link pulse 116.7 ns, spacing exactly 15 ticks (16.0 ms real); sent 9.67 µs after carrier (9.6 µs gap); collision: REFLEX stops 266 ns after the partner's first edge (9 bit times allowed), jam 32 bits; mutations caught: a 6 µs gap, a length cap past the end of RXB |
| PULSEWIRE (invented) | request/reply at 5, 8.3 and 40 µs bit periods the program was never told | turnaround 2P + 70..110 ns; reply period P to within one clock cycle |
| DMX512 controller (`dmx512`, 7 states) | two packets, start code 0x00 and 6 dimmer levels each: BREAK, MAB, then 8N2 slots at 250 kbit/s, checked by `test/models/dmx.py` | BREAK 100 µs (at least 88 µs required), MAB 12 µs; every slot decoded, no framing error |
| WS2812 LED strip (`ws2812`, 6 states) | three LEDs, 9 bytes: more than the 8-byte FIFO, so the host refills it while the strip is sent; then the 60 µs latch | high pulses 400 ns (0) and 800 ns (1); every pulse inside the datasheet's windows; colours as sent |
| LIN slave (`lin_slave`, 12 states) | break detection, protected-ID match, the response with the enhanced checksum, on a modelled wired-AND bus whose transceiver echoes it; a header for another ID is ignored and leaves the TX FIFO alone | 19 200 baud; the master reads the data and checksum back off the bus |
| IR NEC transmitter (`ir_nec_tx`, 10 states) | address 0x04, command 0x08: 9 ms leader, 4.5 ms space, 32 bits, final mark; both timers (carrier and envelope) and a scaled timer for the leader | carrier 38 056 Hz (38 kHz ± 1% required); every mark and space within ± 10% |
| IR NEC receiver (`ir_nec_rx`, 15 states): the PIN_INV and TIMER_SCALE example | the output of an IR receiver module (active low, `invert` on the pin), from a remote model: a frame, a repeat code, a frame cut off after 12 bits, a frame with marks 100 µs long and spaces 100 µs short. Compiled for 15 MHz and driven 4 times faster to keep the simulation short: the same cycle counts as a 15 MHz chip with real timing | both frames decoded, the last byte tagged; the repeat code ignored; the cut-off frame raises ERROR; PIN_INV reads back `0x100`, timer A scaled |
| Wiegand 26-bit reader (`wiegand_rx`, 3 states) | facility 0x7B, card 0xBEEF, from a reader model sending 50 µs pulses 250 µs apart; the host gets 3 bytes and the last 2 bits and rebuilds the 26 | both parity bits hold; the frame ends after 25 ms without a pulse |
| MIDI (the UART programs, one constant: 31 250 baud) | in: note on, a second note with running status, note off; out: a program change and a control change | every byte received and sent; the messages decode, running status included |
| BMC node (`bmc_node`, 4 states) | a USB Power Delivery-style frame sent (preamble, sync, payload, CRC-32) and received; the same frame with one bit flipped raises ERROR | 300 kbit/s; every change on the line exactly a half or a whole bit apart (0 cycles off) |
| Reprogramming (`test_reprogram`) | one reset, then three programs loaded over the running chip: an Ethernet-style frame through the frame buffer, then `hdlc_tx` from the TX FIFO, then `uart_tx`, which has no lane; each checked against its own model | the load writes FBUF_TX, FBUF_RX and the lane registers, so nothing carries over: with the old load, which skipped them, HDLC never finished (the lane still sent from the buffer) |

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

## sigrok's protocol decoders

`make sigrok` runs the 16 protocol modules below with `REFLEX_SIGROK=1`.
The bench then records, on every clock edge, the uio lines as the bus sees
them (low when the chip or the outside world pulls them), `ui_in` as the
outside world drives it and `uo_out`: 32 channels at the clock rate
(`test/sigrok.py` lists them). Where a test calls `b.sigrok(...)`, the
recording so far (or a window of it) goes to `sigrok-cli` as a raw logic
file, sigrok's decoder for the protocol reads it, and its annotations must
equal what the test sent or expected; the call fails the test if not, and
keeps the capture in `test/sigrok_out/`. Without `REFLEX_SIGROK` the calls do
nothing, so `make sim` and CI are unchanged. sigrok-cli comes from the
`PATH` (Debian and Ubuntu: `apt install sigrok-cli`) or `SIGROK_CLI`.

Run on 28 Dec 2026 (sigrok-cli 0.7.2, libsigrokdecode 0.5.3): every
decode agrees.

| Module | sigrok decoder | Tests | What sigrok must read |
|---|---|---|---|
| `test_uart` | uart | 8 | every byte, both directions, 9600 to 1 Mbaud, from senders 3% fast and slow, the auto-baud runs, and 8E1 with sigrok checking the parity bit |
| `test_i2c` | i2c | 8 | START, R/W, address, data, ACK or NACK, repeated START, STOP, in order: controller writes and reads at 100 and 400 kHz, with clock stretching, a NACKed address, and the target's write, read and write-then-read |
| `test_spi` | spi | 10 | MOSI and MISO bytes in all four modes, controller to 3.57 MHz and target to 5 MHz at every clock phase tried (40 decodes) |
| `test_can` | can | 8 | ID, RTR, DLC, data and the ACK slot of every frame on the bus, sent and received, at 500 kbit/s and 1 Mbit/s; the winner of both arbitrations; a frame nobody acknowledges; stuff bits after the CRC |
| `test_onewire` | onewire_link | 1 | reset, presence, then the Read ROM command and 7 ROM bytes from the slots |
| `test_ir_nec` | ir_nec | 1 | address, inverted address, command, inverted command, sigrok finding the 38 kHz carrier itself and timing each bit within its ±5% |
| `test_lin` | uart + lin | 1 | break, sync, the protected ID with its parity bits, the 4 data bytes and the enhanced checksum, which sigrok checks |
| `test_midi` | uart + midi | 2 | note on, a second note on in running status, note off; a program change and a control change |
| `test_jtag` | jtag | 1 | TAP reset, then the 8-bit IR scan in and out and two 32-bit DR scans in and out, the TAP followed from TMS alone |
| `test_swd` | swd | 2 | line reset, the JTAG-to-SWD switch, each request by register name, its ACK and data; WAIT with no data phase after it |
| `test_ps2` | ps2 | 1 | the first scancode frame: start bit, data, odd parity, stop bit |
| `test_usb` | usb_signalling + usb_packet | 5 | every packet of every test, 505 in all (tokens with address and endpoint, data packets with their bytes, handshakes) equal to the host model's log in bus order, with sigrok recomputing each CRC5 and CRC16; the deliberately bad CRC16 is the one sigrok flags |
| `test_wiegand` | wiegand | 1 | the 26 bits on D0 and D1 |
| `test_dmx512` | dmx512 | 1 | start code and every slot value of both packets |
| `test_modbus` | uart + modbus | 1 | slave 17, function 3, start address 0x6B, 3 registers, and "CRC correct" from sigrok's own CRC |
| `test_ws2812` | rgb_led_ws281x | 1 | the three LED colours (sent G, R, B) |

No sigrok decoder (0.5.3) for HDLC, 10BASE-T, PULSEWIRE (invented here)
or the BMC node (BMC as in USB Power Delivery, but not its 4b5b framing,
which the `usb_power_delivery` decoder needs); those keep only their own
bus models.

What writing these checks turned up:

- **One bad test frame** (bug 24): a remote frame with the reserved CAN ID
  0x7F0.
- **One timing at its minimum.** sigrok's 1-Wire decoder warns "Recovery
  time not long enough" before the first slot after the presence pulse.
  The warning is false: the decoder measures the recovery from where its
  own 480 µs RSTH timer ran out, not from a rising edge (the line had been
  high for 330 µs). The program's RSTH is Maxim AN126's 70 + 410 µs, so
  the first slot starts 0.1 µs after that 480 µs minimum. The test expects
  the warning, and the margin is noted here: a crystal 100 ppm fast would
  make RSTH 479.95 µs.
- **Limits of the decoders in 0.5.3**, worked around or left unchecked,
  each noted at its check in the test:
  - can: the CRC is not checked (`is_valid_crc` returns True), a remote
    frame with a DLC above 0 is read as if it had data, and a DLC above 8
    takes CAN FD's lengths. So the remote frame and the DLC-12 frame have
    no sigrok check; ISO 11898-1 gives them no data and 8 bytes.
  - ps2: a frame is taken as 12 falling clock edges, the 12th being the
    next frame's start bit, so only the first of back-to-back frames
    decodes, and there is no host-to-device side.
  - dmx512: the next BREAK is looked for only after slot 512 or a bad stop
    bit, so short packets are decoded one at a time, each in its own
    window.
  - lin: a frame is closed after two idle frame times, so its test waits
    25 bit times before decoding.
  - libsigrok's raw file input reads 4 MiB at a time and loses its place
    where a sample straddles two reads: with 3-byte samples the IR NEC
    frame went wrong after 1.4 million samples. The capture uses 4-byte
    samples.

## Formal

`formal/reflex_latency.sby`; properties are listed in `formal/README.md`.
Results below were re-run on 1 Dec 2026 with Yices 2.8.0 from the OSS CAD
Suite (2026-11-30 build). Z3 needed hours for the same problems.

| Task | Result | Time |
|---|---|---|
| `prove` (k-induction, depth 6) | **pass**: base case and induction | 14 s |
| `reach` (non-vacuity, must fail) | fails as required: a trace from reset in which the headline trigger fires and its response is checked, at step 10 | 62 s |
| `make mutate` (9 deliberate bugs + 2 controls; re-run 9 Dec 2026 on a8f4598 with the lane and frame buffer cases) | every bug caught with a failing trace from reset; the control and the equivalent mutant pass the proof | about 30 min |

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
| M10 glitch filter lets a 3-sample spike through | glitch filter lemma | step 10 |
| M11 parity bit counts the bit shifted in when sending (a constant) | parity bit (TX) | step 10 |
| M12 parity bit not cleared by `cnt = <const>` | parity bit | step 12 |
| M13 parity bit not cleared by init | parity bit | step 11 |
| M0 no change (control) | not caught, correctly | (proof passes) |

Versions of this document before 1 Dec reported "9 of 9". There were then 8
real bugs and 2 controls, and the old script counted a failed induction step
as a catch. The current 9 of 9 is a different count: M10 (the glitch filter) was
added with the filter, and every catch is a trace from reset.

The first version of this table had M2 passing. That exposed two weak
properties (bug log 10 and 11) and one tautology (12), now fixed.

### Lane proof

`formal/reflex_lane.sby` checks `reflex_lane` alone. Every input is free in
every cycle (rule ops, `init`, FIFO empty and head byte, the RX pin), except
the configuration: it is fixed for the whole trace (the host writes it
while the lane is idle) and inside the compiler's ranges (CRC width 1 to 32,
stuffing run 1 to 7, 2 to 7 for equal-bit stuffing, 1 to 5 with HDLC
flags). The properties are in
the `` `ifdef FORMAL_LANE `` block of `src/reflex_lane.sv`; they are listed
in `formal/README.md`. Run 8 Dec 2026, Yices 2.8.0; again 21 Dec 2026 with the HDLC flags.

| Task | Result | Time |
|---|---|---|
| `prove` (k-induction, depth 4) | **pass** | 14 s |
| `cover` (non-vacuity) | all 15 cover points reached from reset: a CRC-5 sent to its last bit, a stuff bit after N ones and after N equal bits, a Manchester mid-bit, a BMC mid-bit change for a 1, the BMC closing change with no end pattern, a BMC byte received, a received byte after sync, a received stuffing error, TX done, TX underrun, an HDLC flag, an HDLC abort, a byte received after a flag, `crc ok` taken after a byte | 3 s, steps 3 to 9 |
| `make mutate ONLY=L` (21 lane bugs + 1 control) | every bug caught with a failing trace from reset; the control passes | a few minutes |

| Mutation | Caught by | Trace from reset |
|---|---|---|
| L1 TX CRC feedback from the wrong bit (reflected) | CRC against the reference | step 2 |
| L2 RX CRC not masked to its width | CRC masked to its width | step 4 |
| L3 CRC sent without the inversion | CRC append value | step 3 |
| L4 CRC one bit short | CRC append length | step 3 |
| L5 no stuff bit after N ones | TX run limit | step 3 |
| L6 RX keeps the stuff bit as data | RX stuff removal | step 6 |
| L7 RX misses a run of N+1 ones | RX stuffing error | step 5 |
| L8 Manchester halves not complemented | Manchester mid-bit | step 3 |
| L9 TX underrun stops silently | no silent TX stop | step 3 |
| L10 RX byte still pushed in the cycle of `rx_stop` | no RX push after a stop | step 4 |
| L11 BMC 0 changes at mid-bit | BMC mid-bit | step 5 |
| L12 BMC no change at the bit boundary | BMC bit boundary | step 6 |
| L13 BMC last bit not closed | BMC bit boundary (closing change) | step 6 |
| L14 HDLC flag not reported | HDLC bit classes (flag) | step 7 |
| L15 HDLC abort not reported | HDLC bit classes (abort) | step 6 |
| L16 HDLC flag keeps the partial byte | new frame after a flag | step 6 |
| L17 HDLC flag does not restart the CRC | new frame after a flag | step 6 |
| L18 HDLC ones after an abort taken as data | HDLC bit classes (data) | step 7 |
| L19 HDLC N+1 ones treated as a stuffing error | HDLC run counter | step 6 |
| L20 `crc ok` with flags reads the live CRC | `crc ok` after the last byte | step 2 |
| L21 `crc ok` with flags taken before the byte's last bit | `crc ok` after the last byte | step 6 |
| L0 no change (control) | not caught, correctly | (proof passes) |

The reference CRC is written bit by bit from the textbook LFSR, with a
variable index for the feedback bit; the RTL uses a width mask and a
one-hot top bit, registered from LANE_CFG. Both are checked: the registers
must hold exactly the mask and top bit the width asks for.

### Frame buffer proof

`formal/reflex_frame.sby` checks `reflex_frame` alone; the memory returns
any byte on every read, so the proof is about the port, addresses, order
and counts, not stored values. Every input is free in every cycle within
the pacing the rest of the chip guarantees: a rule executes at most every
other cycle (EXEC, then READY or FETCH: the core proof's busy windows), the
lane moves at most one byte every 2 cycles, host strobes are at least 64
cycles apart (each is a whole host frame, at least 320), and a slot TX is
started with the lane idle (a program rule, `docs/lane.md`). The bounded
waits are checked only when the lane moves at most one byte every 8 cycles
(true inside a frame at any bit rate). Without that the port can be
over-subscribed: rules using the memory every other cycle plus a byte each
way every 2 cycles leave no cycle for the host, which then waits as long as
that lasts. Run 9 Dec 2026, Yices 2.8.0.

| Task | Result | Time |
|---|---|---|
| `prove` (k-induction, depth 10) | **pass** | 2 s |
| `cover` (non-vacuity, depth 90) | all 9 reached: a 3-byte frame sent to its last byte, the 3rd RX byte written, an RX write delayed by a rule, a host read at address 5, a slot TX with CRC started, a 4th RX byte accepted, and each wait bound reached exactly (host write 6, host read 6, TX prefetch 3 cycles), so the bounds are the worst case | 5 s, steps 4 to 67 |
| `make mutate ONLY=F` (10 bugs + 1 control) | every bug caught with a failing trace from reset; the control passes | about 2 min |

| Mutation | Caught by | Trace from reset |
|---|---|---|
| F1 RX holding register not emptied when written | no RX byte lost or invented | step 4 |
| F2 RX byte written one address too far | RX order | step 3 |
| F3 TX `last` on the second-to-last byte | `last` on the final byte only | step 4 |
| F4 TX prefetch skips a byte | TX order | step 3 |
| F5 rule access waits for an RX write | the rule never waits | step 3 |
| F6 stale slot start survives a FIFO TX (bug 19) | slot start | step 4 |
| F7 no new host prefetch after a host write | host read returns the byte at the pointer | step 3 |
| F8 host read and host write granted together | one port user | step 67 |
| F9 old frame's prefetch kept on a slot restart | TX order and count | step 3 |
| F10 plain TX after a slot TX takes its first byte from the buffer (bug 20) | plain TX source | step 3 |
| F0 no change (control) | not caught, correctly | (proof passes) |

The 2048-byte RX limit is proven but not covered: reaching it takes 2048
pushes, beyond any bounded search; the cover point is a smaller frame.

## Simulation mutants

The proofs do not cover TIMER_SCALE and PIN_INV: the core proof starts at
`reflex_core`, below the pad inversion in the top level, and it leaves
TIMER_SCALE free but asserts nothing about how long a timer runs. `test/sim_mutate.py` (`make sim-mutate`) checks
instead that the cocotb tests notice when that logic is wrong. Each mutant
is one bug in a copy of `src/`. The directed tests in `test_reconf` run first;
the protocol tests that use the feature (`test_ir_nec`, `test_wiegand`,
`test_modbus` for the timers, `test_ir_nec_rx` for inversion) would run if
those missed it. The control, with no change, must pass all of them.

| Mutation | Caught by (24 Dec 2026) |
|---|---|
| S0 no change (control) | not caught, correctly: `test_reconf` and the four protocol tests pass |
| S1 timers A and B take each other's shift | `timer_scale_multiplies_exactly`, `timer_scale_b_is_independent`, `scaled_periodic_timer_does_not_drift` |
| S2 timer B ignores its shift | `timer_scale_b_is_independent` |
| S3 constant shift loses its top bit (8 to 15 act as 0 to 7) | `timer_scale_multiplies_exactly`, `scaled_periodic_timer_does_not_drift` |
| S4 timer loaded from the measure without the shift | `measure_scale_and_saturation` |
| S5 capture not divided by the measure shift | `measure_scale_and_saturation` |
| S6 TIMER_SCALE drops the measure field | `measure_scale_and_saturation` |
| P1 inputs not inverted | `pin_inversion` |
| P2 only the channels' inputs inverted, not `in[0..4]` | `pin_inversion` |
| P3 `out[0..4]` not inverted | `pin_inversion` |
| P4 push-pull channels not inverted | `pin_inversion` |
| P5 open-drain channels inverted too | `pin_inversion` |
| P6 input inversion takes the output field | `pin_inversion` |

Every mutant was caught by the directed tests, so the protocol tests did
not have to run on any of them. The run takes about 25 minutes, most of it
the control.

## Code coverage

`make coverage` runs the whole RTL suite under Verilator 5.055 with line,
branch, expression and toggle coverage, then
`scripts/coverage_summary.py` sums the points in `src/` (the testbench and
IHP's SRAM model are left out). This was also the suite's first full run on
a second simulator: every test passes under Verilator as under Icarus
(127 of 127 in the first run, 134 of 134 in the second, 137 of 137 in the
third).

| | Points | First run (127 tests) | With the directed tests (134) | With the structured random generator (137) |
|---|---|---|---|---|
| Line | 533 | 522, 97.9% | 530, 99.4% | 531, 99.6% |
| Branch | 643 | 623, 96.9% | 632, 98.3% | 634, 98.6% |
| Expression | 1 021 | 908, 88.9% | 913, 89.4% | 922, 90.3% |
| Toggle | 12 904 | 11 142, 86.3% | 11 156, 86.5% | 11 458, 88.8% |

The third run (28 Dec 2026) adds the structured random generator, the
frame-buffer contention test and the CAN DLC test; the generator's busy lane
and frame buffer account for most of the toggle gain.

The first run found lines no test ran. Seven directed tests were then
written, one for each gap (27 Dec 2026):

| Gap in the first run | Test |
|---|---|
| Manchester bit without its mid-bit edge (`reflex_lane.sv` 433) | `test_lane.lane_manchester_missing_mid_bit_edge` |
| five ones under `stuff ones 4` with no HDLC flags (469) | `test_lane.lane_ones_stuffing_error` |
| a short first byte sent LSB first (255) | `test_lane.lane_short_first_byte_lsb_first` |
| a CAN frame whose CRC ends in a run of equal bits, so a stuff bit follows the CRC (510, 537), sent and received | `test_can.can_stuff_bit_after_crc` |
| a CAN extended frame, which stops RX with the lane error (525) | `test_can.can_extended_frame_ignored` |
| a CAN stuff error (482) | `test_can.can_stuff_error_ignored`; found bugs 21 and 22 |
| `shift` from input channel 7 (`reflex_data.sv`) | `test_core.shift_from_input_channel_7` |

Each now runs. In the third run every line is hit except two, in
`reflex_frame`, and every branch in `reflex_data`, `reflex_io`,
`reflex_rules`, `reflex_seq` and `reflex_timer`. What is left (line numbers
of the current RTL):

- **Two lines never run,** both in the frame buffer: a prefetch of the old
  frame still out when a slot TX restarts (`reflex_frame.sv` 184) or when the
  host writes the TX setting (200); both drop it. Mutant F9 removes the drop
  at line 184 and the frame buffer proof catches it. Line 200 is the same
  drop on a host write and has no mutant of its own.
- **Seven sides of a choice never taken:**
  - the lane's RX pin reads 0 for a pin number past the last one
    (`reflex_lane.sv` 153), and pass-through does the same
    (`reflex_core.sv` 403 and 404). No program sets such a pin; the guards
    are there so that a bad value reads a constant;
  - a lane period of 256 cycles or more, where the half-bit count is clamped
    (`reflex_lane.sv` 398);
  - the sync-byte hunt LSB first (497);
  - one side of the rule-memory address mux (`reflex_host.sv` 254);
  - one side of the pass-through output enable (`reflex_core.sv` 417).

Two branches from the second run's list are now taken: a Manchester
half-bit interval before the receiver has synchronized (`reflex_lane.sv`
436, by the structured generator) and a CAN DLC above 8, which counts as 8
(524, by `test_can.can_dlc_above_8`: DLC 12 received and DLC 15 sent, 8 data
bytes each).

These are checked only by the proofs that cover them (the lane's CRC and
stuffing, the frame buffer's ports) or not at all.

## Proof assertions in simulation

The proofs' assertions are also compiled into the simulation, so every
cycle of every test checks them on real protocol traffic, not only within
the proof's search depth. A macro, `REFLEX_SVA`, switches on the property
blocks of `reflex_core`, `reflex_data`, `reflex_io`, `reflex_rules` and
`reflex_seq` (`FORMAL` still does as well); a harden defines neither, so the
netlist does not change. `make sim-assert` runs the suite under Verilator
with `--assert`; a failed assertion stops the simulation with its file and
line.

What changes in simulation:

- **The solver's free choices are fixed.** The 4-cycle property and the
  pin-action property take "any pin" and "any channel" (`anyconst`) in the
  proof; in simulation they check pin 0 and channel 0.
- **Assumptions about the host become checks.** The proof assumes the host
  never rewrites CHAN_CFG, FILTER or LANE_CFG; a load does write them, while
  the engine is stopped. In simulation this is an assertion while the engine
  runs, which is the host rule of `docs/datasheet.md` section 8.
- **Left proof-only:** the lane and frame-buffer proofs. They are
  single-module harnesses whose assumptions describe an environment (reset
  only at the start, the configuration held for the whole proof, host
  requests spaced out), which a full-chip run that restarts between tests
  does not meet.

Found while doing this: `if (c) assert (p); else assert (q);` reads two
ways. By the standard the `else` is the assertion's fail action, which is
how Verilator reads it; Yosys reads it as the `if`'s else branch, which is
what was meant. Four such places (in `reflex_core`, `reflex_lane` and
`reflex_frame`) now have `begin`/`end`, so every tool reads them as Yosys
did; the proofs were re-run and pass, and every `make mutate` anchor still
matches.

## Functional coverage

Code coverage says which lines ran; functional coverage says which
features the tests used. The reference model decodes every rule the chip
matches and executes, so `test/fcov.py` samples it on every cycle of the
lockstep run (only when `REFLEX_FCOV` names an output file) and counts 181
bins in 23 groups. `scripts/fcov_report.py` merges the files and lists the
bins no test hit. Random programs also use reserved field values (lane
operation 7, for example); those are counted apart and are not bins.

| Group | Bins | Hit, 27 Dec | Hit, 28 Dec |
|---|---|---|---|
| Trigger source and edge | 30 | 26 | 30 |
| Trigger pin | 13 | 13 | 13 |
| Qualifier | 9 | 8 | 9 |
| Timer condition, matching priority (rule 0 to 3 wins, two or more match) | 9 | 9 | 9 |
| Actions: both pin actions, data op, sample source, counter op, timer op | 44 | 44 | 44 |
| Next state (stay, move, call, return), each alternate condition taken and not taken, the four flags | 14 | 14 | 14 |
| Lane and frame-buffer ops | 9 | 9 | 9 |
| Lane TX and RX: line code, stuffing, end pattern | 19 | 18 | 19 |
| Lane CRC: width class, reflected, inverted | 6 | 5 | 6 |
| Frame-buffer contention: two ports asking in the same cycle | 10 | 2 | 9 |
| FIFO full, every error bit | 7 | 7 | 7 |
| Options: glitch filter, pin inversion, the three timer scales, both pass-through routes, open drain, bit order | 11 | 11 | 11 |
| **All** | **181** | **166 (91.7%)** | **180 (99.4%)** |

On 27 Dec the bins not hit were trigger kinds no program uses ("timer A
running" and "timer B running", "TX FIFO not empty" low as a trigger and
as a qualifier, "lane busy" high), lane options no program uses (a CRC of
8 bits or fewer, HDLC-flag stuffing on TX) and 8 of the 10 frame-buffer
contention pairs. Two additions on 28 Dec reach all but one:

- the structured random generator (Approach, item 4) reaches the trigger
  kinds, the lane options, and a rule access meeting an RX write, a TX
  read and a host read;
- `test_frame.fbuf_host_access_during_lane_traffic` makes 24 host writes
  and 24 host reads, each started at a different one of the 24 cycles in
  which the lane sends and receives a byte, during an 800-byte frame sent
  from the buffer and received back into it. Host writes and reads meet
  lane reads and lane writes in the same cycle, and every byte comes out
  right (the frame, what the host read, what it wrote). The test asserts
  that each of the four pairs met.

The 28 Dec column is the 27 Dec suite run merged with runs of the changed
modules (`test_random`, `test_frame`, `test_can`). The one bin left, a
host write and a host read in the same cycle, cannot happen. A granted
host write raises the host read request (the prefetch) for the next
cycle, a waiting host read is served within 14 cycles (a frame-buffer
proof property), and host strobes come at least 64 cycles apart.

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
| 14 | USB device: the wait for a data packet's PID (16 bit times) expired before the PID arrived, so a SETUP got no ACK | USB host model | program |
| 15 | USB device: the receiver was re-armed during SE0; the SE0-to-J edge and the J that followed decoded as SYNC, and the next token was lost | USB host model (status stage missing) | program |
| 16 | JTAG target model checked "TMS/TDI do not change while TCK is high" instead of hold time after the rising edge | review of a failing test | bus model |
| 17 | 10BASE-T test: the host program and the test body drove the CSR port at once, corrupting frames | a transmit test that hung once reports started | bench |
| 19 | A slot TX waits for its first byte before the lane starts. A plain `lane tx` within those 2 to 3 cycles (a rule that stays in its state fires again 2 cycles later) cleared the slot choice but not the waiting start, so the start then restarted the lane with the slot frame on top of the newer one. Fixed: a plain TX op also cancels the waiting start (`reflex_frame.sv`, `model.py`); `test_frame.fbuf_fifo_tx_cancels_waiting_slot_start` | frame buffer proof (base case: a trace from reset) | RTL |
| 20 | A plain FIFO `lane tx` after a slot TX took its first byte from the frame buffer: the slot choice is cleared at the end of the rule's cycle, and the lane reads its first byte in that cycle. The buffer had nothing, so the lane underran and stopped with an error. No program in `programs/` does a FIFO TX after a slot TX. Fixed: the source switches in the same cycle; `test_frame.fbuf_fifo_tx_after_slot_tx` | the directed test written for bug 19, then a frame buffer property and mutant F10 | RTL |
| 18 | The compiler accepted `stuff equal 1`, which no frame can meet: a stuff bit is due after every bit, stuff bits included, and the run on the wire then grows without limit. No program used it; the compiler now refuses it | lane proof (TX run limit, induction step) | compiler |
| 21 | CAN node: a stuff error raises the lane error but does not stop RX (the bad bit counts as the stuff bit). `can_node` went to IDLE without stopping the receiver, so once the sender let go the idle line arrived as data and the bus log got a stray byte after the frame's real ones. Fixed in the program: `lane rx_stop` on a lane error while receiving | `test_can.can_stuff_error_ignored`, written for a code-coverage gap (27 Dec 2026) | program |
| 22 | CAN node model: after a frame cut short on a dominant bit (its own stuff error), the idle loop read the line before the model's release took effect and received a phantom frame from the idle line | the same test (the model's error list) | bus model |
| 23 | The compiler accepted an NRZ or NRZI receiver at 2 cycles a bit, which cannot work. The receiver restarts its bit timer at half a bit on every edge and samples half a bit plus one cycle later. At 2 cycles a bit the next edge comes first, so a line that changes every bit (a preamble) is never sampled and nothing is received, with no error. No program used it. The compiler now asks for at least 3 cycles a bit on NRZ receive (HDLC RX's lowest clock goes from 2 to 4 MHz) | `test_frame.fbuf_host_access_during_lane_traffic`, first written at 2 cycles a bit (28 Dec 2026) | compiler |
| 24 | `test_can.can_receive_and_acknowledge` sent a remote frame with ID 0x7F0. CAN 2.0A does not allow an identifier whose 7 most significant bits are all recessive (0x7F0 to 0x7FF); the program and the CAN model both took it. The test now uses 0x7EF | reading sigrok's can decoder, which warns on such IDs, while writing its check (28 Dec 2026) | test |
| 25 | Structured random generator on the netlist, where the SRAM model cannot be filled: a rule's slot TX (`ptr` with a TX op) still read the frame buffer, which held what earlier tests and seeds had stored (the SRAM keeps its contents over a reset), while the new seed's model starts with zeros; the lane sent a byte the model did not have. Fixed in the generator: without the fill nothing reads the buffer. `REFLEX_NO_FILL=1` replays a netlist seed on the RTL (it reproduced this one at the same cycle) | CI `gl_test`, lockstep on the netlist (seed 1001, 28 Dec 2026) | bench |

Rows 14 to 17 are the ones recorded since 1 Dec; the protocol work of 2 to
7 Dec may have found others that were fixed without an entry.

Design changes that came out of verification:

- A host read of an empty RX FIFO was an error; polling a FIFO until
  "valid = 0" is normal use, so it now just returns valid = 0.
- PULSEWIRE first seemed to need two timers started by one rule. A new timer
  op was added and then removed again: the second timer is started by the
  next rule, which always runs exactly 7 cycles later, and its constant is
  shortened by those 7 cycles. The invented protocol runs on unchanged RTL.

Layer score so far: timing checkers 2, compiler 1, lockstep 1 (a bench bug),
non-vacuity check 1, mutation check 3 (all in the proof itself), lane proof 1
(a compiler range, bug 18), RTL tests and lockstep 1 (bug 13, an RTL bug introduced while moving the code, not a design
error), directed tests for coverage gaps 3 (bugs 21 to 23: a program, a
bus model, a compiler range), sigrok's decoders 1 (bug 24, test data), gate-level lockstep 1 (bug 25, the
random generator),
frame buffer proof 2 (bugs 19 and 20, both design errors in the
RTL, in the slot logic added on 3 Dec). Until the frame buffer proof, no
design error in the RTL had been found. Lockstep could not have found 19 or
20: the reference model had the same behaviour, because the RTL and the
model were written by the same author from the same document on the same
day (`docs/ai_tools.md`). The protocol models and checkers are the
independent evidence; real devices are still to come.

## Defects from the 25 Nov review

An outside review of the 18 Nov tree found twelve defects. Six of them
(1, 3, 4, 7, 10, 11) behave the same in the reference model, so the lockstep
comparison could not see them; each fix below came with a test that does.

| # | Defect | State |
|---|---|---|
| 1 | When two rules matched in one cycle, the loser's event was deleted with no flag | fixed (events kept and served next); `priority_lowest_index_first_none_lost` |
| 2 | The compiler accepts a deadline the chip misses when a sibling rule matches at the same time | fixed 24 Dec 2026: the deadline check counts every earlier rule of the state that can match in the same cycle (2 cycles each if it stays, no bound if it is a level rule that stays, an assumption in the listing if it leaves); 3 new compiler tests fail on the old check, and one test program that hid the case now needs 120 ns, not 80. No program in `programs/` changed encoding |
| 3 | A lost edge could go unreported | fixed: OVERRUN in every phase |
| 4 | A host rule read or write during a fetch hung the running program | fixed: the host access waits for the fetch (at most 4 cycles) |
| 5 | The I2C target ignored START in 7 of 12 states | fixed in `programs/i2c_target.rfx` |
| 6 | PULSEWIRE ignored an abort during its reply | fixed in `programs/pulsewire.rfx` |
| 7 | Inputs had no glitch filter: one 20 ns spike counted as an I2C clock | fixed: `filter` pin option (spikes under 4 cycles never seen, fixed +4 cycles); `glitch_filter_fixed_delay_and_spikes` and proof lemmas |
| 8 | `make mutate` crashed, and the score was overstated ("9 of 9") | fixed: 8 of 8 with traces from reset (9 of 9 since M10, the glitch filter mutant, was added) |
| 9 | The harden config could not work (SRAM paths, power) | fixed in `src/config.json`; first harden with it pending |
| 10 | Pausing a program that waits on a timer hung it on resume | fixed: timers freeze while paused; `pause_freezes_time` |
| 11 | Periodic timers drifted | fixed with `timer +=`; `deadline_relative_timers_do_not_drift` |
| 12 | SPI speeds held only in short bursts (host link and FIFOs) | fixed: streaming host frames (10 TCK per byte) and the `last` tag; `test_stream.py`, including 24 bytes at 3.57 MHz in one frame |

## Decided, not changed (24 Dec 2026)

- **Slot TX while the lane is busy** stays a rule for programs to follow
  (start a slot TX after `lane done`), as the frame buffer proof assumes.
  An abort in the RTL would mean a new proof, new mutants and another
  harden at 0.17 ns of setup slack, for a case no program in `programs/`
  meets. The compiler does not check the rule.
- **Trigger sources 29 to 31** stay free: the blind-protocol sweep did not
  need a new source.
- **No timing exception for the configuration registers.** The worst
  setup paths start at the glitch filter configuration, which a program
  never changes while it runs; declaring them false paths would raise the
  reported slack from 0.19 to 0.35 ns (`hardening.md`). They meet timing
  anyway, and the chip does not block such a write, so they stay timed.

## Next, in order

1. Human review of the spec numbers in `checkers/` and of the bus models.
2. Real devices: the FPGA board, with a bitstream rebuilt from the final
   RTL, against a PC's USB port and Ethernet NIC, an I2C EEPROM and an SPI
   flash, with logic-analyser captures.
3. More programs on the unchanged chip: protocols drawn at random from a
   list committed beforehand, and MCTP over SMBus (chosen, and labelled
   so).
4. Compiler: let a constant be a time less some cycles, so that HDLC TX no
   longer has a 60 MHz cycle count in it. (A warning for a constant more
   than 1% off its time after rounding was added on 28 Dec 2026.)
5. sigrok on the protocols it could not check here: a newer
   libsigrokdecode (the git tree has had fixes since 0.5.3) for PS/2 after
   the first frame and host to device, CAN remote frames with a DLC and
   DLCs above 8, and the CAN CRC.
6. Random generator: the frame buffer on the netlist (fill the SRAM there
   too), and a run of the structured generator under `make coverage` to
   see which code-coverage points it adds.
