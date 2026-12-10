# Agenda

Working list, newest decisions first. RTL freeze 22 Dec 2026; deadline
18 Jan 2027 (AoE). Tick items off here when they land in a commit.

## Before the RTL freeze (22 Dec): post-silicon reconfigurability

Goal: a protocol nobody thought of before tape-out should still be a
program. Each item comes with model mirroring, directed tests, a lane or
core proof extension with mutants where it touches proven logic, and a
harden check (setup and hold).

- [x] VERSION register (CSR 31): revision 2 and one bit per feature.
- [x] TIMER_SCALE (CSR 32): shift 0 to 15 per timer and for the measure.
  Timers are 31-bit cycle counters, so up to 35.8 s, still cycle-exact;
  the measure saturates instead of wrapping. The compiler picks the scale
  (or `timer A scale N`, `measure scale N`). Unlocks IR NEC (9 ms leader),
  Wiegand (2 ms gaps), servo PWM (20 ms), Modbus 3.5-character gaps, DCF77.
- [x] PIN_INV (CSR 33): 13 inputs and 13 push-pull outputs, at the pads
  (outside the proven core); pin option `invert`. Covers inverted UARTs,
  the other Manchester convention, lane and pass-through polarity.
- [ ] Batch 1 sign-off: `make verify`, `make mutate`, harden timing (31-bit
  timer adders), sim mutants for the scale and inversion logic.
- [ ] Lane line code 3: biphase mark (FM0/BMC), for USB-PD, S/PDIF, DALI-like
  and RFID-style links. Extends the lane proof (a transition at every bit
  boundary, a mid-bit transition for a 1).
- [ ] Spare trigger sources 29 to 31: candidates are "lane sync found" and
  "frame buffer full".
- [ ] Slot TX while the lane is busy: decide abort in RTL or keep the
  program rule (docs/verification.md, Next item 1).
- [x] Mask FBUF_TX[30:23] and FBUF_RX[30:11] (28 flops kept only for
  readback).
- [ ] Refresh the stale "Revision Date" headers in `src/` (done for the
  files batch 1 touched).
- [ ] Candidates if time is left: FBUF host streaming command; a second
  rule engine (concurrency; competitors have 3 to 4).

## Rules compliance

- [ ] `docs/ai_tools.md` (verification.md already links to it). Content plan
  in memory.
- [ ] `docs/info.md` external hardware: today "None required" is wrong. USB
  needs a 1.5 kΩ pull-up on D- and series resistors; 10BASE-T needs
  magnetics and an RX comparator; CAN needs a transceiver.
- [ ] Clock accuracy: 10BASE-T allows ±100 ppm and the board measured
  +92 ppm. Recommend an external oscillator in `docs/info.md`.
- [ ] Document that the program must be reloaded after the design is
  deselected.
- [x] Refresh `docs/hardening.md` after the a8f4598 harden (07250d3: 1.33 ns setup, 0.10 ns hold) (bug 20 added a
  combinational path into the lane; hold slack was 0.10 ns).

## Verification

- [ ] Code coverage: Verilator `--coverage` (line, branch, toggle) over the
  cocotb suite; report numbers in `docs/verification.md`.
- [ ] Functional coverage bins: every trigger source, condition, action
  field value, lane code, stuffing mode, end mode, CRC width class, FIFO
  full/empty, frame-buffer port contention.
- [ ] Random tests with lane, frame-buffer and slot ops.
- [ ] `lane crc reset` executed at least once.
- [ ] Lane error paths end to end; the lane pushing into a full RX FIFO.
- [ ] Boundaries: timer 65535, cnt 255, state 63 as an ordinary state,
  channel 12, all 16 constants, both FIFOs full with push and pop in the
  same cycle.
- [ ] Host frame cut short by TMS.
- [ ] Init or program reload while the lane is busy.
- [ ] Gate level with X, 0, 1 and random initial flops.
- [ ] ±200 ppm combined clock offset on the UART, CAN and Ethernet models.
- [ ] Cover `f_alt_only` in the core proof.
- [ ] More simulation mutants (competitors report 180 to 419).

## After the freeze (software only)

- [ ] Demo programs for batch 1: IR NEC transmitter (38 kHz carrier on
  timer B, scaled timer A for the 9 ms leader), Wiegand reader.
- [ ] Protocols written blind, as programs only: WS2812, DMX512, MIDI, LIN,
  IR NEC, Wiegand, HDLC, SMBus, Modbus RTU. Consider a pre-registered blind
  trial (protocols drawn from a public random beacon), as two competitors do.
- [ ] sigrok decoders as third-party checks of our waveforms.
- [ ] Compiler defect 2: the deadline check must count sibling rules.
- [ ] FPGA board run against real devices (PC USB port, Ethernet NIC, CAN).
- [ ] One readable top-level write-up.
- [ ] Chip art (Metal4 only, just before the freeze).
