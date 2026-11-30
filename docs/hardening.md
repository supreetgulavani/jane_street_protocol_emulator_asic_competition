# Hardening REFLEX

**Status: not hardened yet.** Nothing in this file has been run. The
workspace this repo was first built in had no Docker and no PDK install, so
there is no GDS, no precheck result and no gate-level netlist. This is the
first thing to do next, and the place the plan expects trouble.

## What is ready

- `info.yaml`: 8x4 tiles, 50 MHz, all sources listed, pinout filled in.
- `src/reflex_mem.sv` instantiates `RM_IHPSG13_1P_256x64_c2_bm_bist` when
  `REFLEX_USE_IHP_SRAM` is defined. Port list checked against the macro's
  Verilog model in IHP-Open-PDK; `A_DLY` tied high as the model demands;
  BIST port tied off.
- `src/config.json` has a draft macro block (define, `MACROS`,
  `PDN_MACRO_CONNECTIONS`), clearly marked untested.
- The RTL suite can run against the real macro model:
  `make -C test SRAM=ihp PDK_ROOT=...`: 42 of 42 pass with the macro's
  Verilog model (18 Nov). That checks the port hookup and read timing, not
  the physical integration.

## Pre-layout numbers (Yosys, `make synth`)

See `docs/area.md`. In short: about 5 300 generic cells and 1 144 flops
plus the macro; mapped to the sg13cmos5l cells, 0.12 mm² of cells in a
roughly 1 mm² tile area, and a longest path of 6.6 ns before wires against
a 20 ns period. Area and timing are not where the risk is.

## First harden: what to check

1. **Macro files.** Confirm the paths in `config.json` exist in the PDK
   version the `ttihp27a` action installs, for `ihp-sg13cmos5l`
   (`sg13cmos5l_sram` is a link to `sg13g2_sram` in the PDK repo).
2. **Macro location.** `[400, 60]` is a guess. The macro is 784.48 × 118.78 µm;
   the 8x4 area is about 1.7 × 0.65 mm. Keep it off the pin edge and leave
   routing channels on the pin side (64 data + 64 q + 8 address pins).
3. **Power.** The macro's supply pins are `VDD!`, `VDDARRAY!` and `VSS!` on
   Metal4. The template sets `FP_PDN_MULTILAYER: 0`. A project that already
   hardens with an IHP SRAM in a Tiny Tapeout tile solved exactly this; the
   plan names the ONE CPU entry, which ships a power-grid plugin and an SRAM
   timing file. Read it before fighting the PDN, and credit what you reuse.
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
