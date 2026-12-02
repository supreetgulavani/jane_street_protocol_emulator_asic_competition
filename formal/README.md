# Formal proofs

    make formal          # SymbiYosys + Yosys + Yices (all in the OSS CAD Suite)
    make mutate          # check the proofs catch 8 known bugs, with a trace from reset

`make formal` ends with a summary (`formal/summary.py`) that says what each
result means and prints `formal: ALL GOOD` or `formal: PROBLEM`. Read that,
not sby's last line: sby reports the non-vacuity task as `DONE (FAIL, rc=0)`,
which is its expected, correct result.

`reflex_latency.sby` has two tasks that `make formal` runs (and a third,
`bmc`, used only by `make mutate`).

**prove** (k-induction, depth 6; passes in about 15 seconds with Yices). Everything is proven for *every* rule
program and *every* host behaviour, because:

- the rule memory is replaced by "any 64-bit word on each read"
  (`FORMAL` branch of `src/reflex_mem.sv`), and
- the host port is cut out: `run`, `init`, `step`, `go`, the configuration,
  FIFO traffic and memory writes are free signals (`FORMAL_NO_HOST` in
  `src/reflex_core.sv`). The only assumption on them is that the open-drain
  configuration is not rewritten while the engine runs.

| Property | Where | Statement |
|---|---|---|
| **Fixed latency (headline)** | `reflex_core` | Armed engine, rule 0 is "on pin P rise/fall: drive channel C 0/1", edge first sampled 2 clock edges ago ⇒ 2 cycles later channel C's output flop has the value, and 1 cycle later it still had its old value. Exactly 4 edges, for any P, C, polarity and any other rule contents |
| Synchronizer depth | `reflex_io` | matcher sees `pins_in` exactly 2 edges late, both as levels (`pin_sync`) and for edges (`s2`, with `prev` the 3rd), on every unfiltered pin |
| Glitch filter | `reflex_io` | a filtered level follows any input that held one value for 4 samples, and changes only to a value the input held for 4 samples in a row: no shorter spike gets through |
| Matched = executed | `reflex_rules` | the action register holds exactly the rule that matched; nothing fires unless armed; lowest index wins |
| Action stage | `reflex_io` | for an arbitrary channel and every pin op, push-pull, open-drain and dedicated output: the flops show the action one cycle later |
| Exact busy windows | `reflex_seq` | EXEC lasts 1 cycle; FETCH lasts exactly 5; no other phase transitions exist |
| No lost events | `reflex_io` | an event visible in a cycle where the engine is active but not armed is still visible in the next cycle (a timer event only disappears when that timer is reloaded or stopped) |
| FIFO safety | `reflex_data` | counts stay in range and match the pointers; a push into a full FIFO or a rule pop from an empty one always raises its error |
| Reset | `reflex_io`, `reflex_seq` | first cycle after reset: all outputs released and low, no pending events, phase IDLE |

Open-drain safety is not a separate property: the top level forces
`uio_out` to 0 on open-drain channels (one AND gate, true by construction),
and the action-stage lemma proves the engine itself only ever pulls such a
channel low or releases it.

**reach** is the non-vacuity check and is *expected to fail*: it asserts that
the headline trigger never happens, and the solver must answer with a trace
from reset in which it does. It exists because the first version of this
proof passed while proving nothing (see the bug log in
`docs/verification.md`).

**make mutate** runs `mutate.py`: it injects 8 known bugs and 2 controls one
at a time. The proof must pass on the control and on the equivalent mutant.
On each real bug it must fail, and BMC from reset (task `bmc`, up to 20
cycles) must then find a real failing trace; a failed induction step alone
does not count. Takes about 30 minutes. Run it after any change to the RTL or the properties.

The assertions live next to the logic they describe, inside `` `ifdef FORMAL ``
blocks in the RTL, which the Tiny Tapeout flow never defines.

Not proven formally (tested in simulation only): host port framing, timer
arithmetic, data-path ops, compiler correctness.
