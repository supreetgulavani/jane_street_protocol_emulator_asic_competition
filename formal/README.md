# Formal proofs

    make formal          # SymbiYosys + Yosys + Yices (all in the OSS CAD Suite)
    make mutate          # check the proofs catch 43 known bugs, with a trace from reset
    make mutate ONLY=L   # only the 21 lane bugs (a few minutes)
    make mutate ONLY=F   # only the 10 frame buffer bugs (about 2 minutes)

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
| Parity bit | `reflex_data` | after a counter load or init, while sr changes only by shifts from a pin, the parity bit is the parity of the (up to 8) bits shifted in, where they sit in sr; while it changes only by shifts of a constant, it is the parity of the first bits of the loaded byte in send order, and sr holds the rest of that byte |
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

**make mutate** runs `mutate.py`: it injects 12 known bugs and 2 controls one
at a time into the core proof, 21 bugs and 1 control into the lane proof,
and 10 bugs and 1 control into the frame buffer proof. The proof must pass on the control and on the equivalent mutant.
On each real bug it must fail, and BMC from reset (task `bmc`, up to 20
cycles) must then find a real failing trace; a failed induction step alone
does not count. Takes about 30 minutes. Run it after any change to the RTL or the properties.

The assertions live next to the logic they describe, inside `` `ifdef FORMAL ``
blocks in the RTL, which the Tiny Tapeout flow never defines.

## Lane proof

`reflex_lane.sby` checks `src/reflex_lane.sv` on its own (task **prove**,
k-induction depth 4, about 12 seconds). Every input is free in every cycle:
the rule ops, `init`, the TX FIFO's empty flag and head byte, the RX pin.
Only the configuration is fixed for the trace (the host writes it while the
lane is idle) and kept to the compiler's ranges: CRC width 1 to 32, stuffing
run 1 to 7, and 2 to 7 for equal-bit stuffing. The assertions are in the
`` `ifdef FORMAL_LANE `` block at the end of the file, a define of its own,
so these assumptions never reach the core proof.

| Property | Statement |
|---|---|
| CRC against a reference | every data bit the CRC covers updates it exactly as a bit-by-bit textbook LFSR does (written with a variable feedback index, unlike the RTL's mask and one-hot top bit), TX and RX, reflected or not, any width; a bit in a skipped byte leaves it unchanged |
| CRC registers | the registered mask and top bit are exactly what the width asks for; both CRCs stay within the width |
| CRC append | after the data come exactly `width` CRC bits, the CRC of the data, inverted when asked, LSB first when reflected and MSB first otherwise; only for `lane tx_crc` |
| TX stuffing | the bits sent (data, CRC and stuff bits) never hold a run longer than N: of ones for `stuff ones N`, of equal bits for `stuff equal N` |
| RX stuffing | the bit after N is treated as a stuff bit and never delivered as data; a run longer than N always raises the lane error |
| HDLC flags (stuffing mode 3) | each bit is classified from the run of ones before it: data, stuff bit, flag (N+1 ones then 0: `lane end`, RX goes on), abort (the (N+2)th one: the only error), the ones after an abort (not data); a flag or an abort drops the partial byte, restarts the CRC and the skip count; `crc ok` is the check as it stood after the last byte pushed |
| Manchester | the first half of every bit is its complement and the second half the bit, so the line changes at every mid-bit |
| TX stop | the FIFO is never popped while empty; TX never stops without `lane done` or `lane error`, except on `abort` or `init` |
| RX stop | a byte is pushed only during a running receive and never in the cycle of `rx_stop` or `init`; those leave no event behind |

**cover** is the non-vacuity check: 8 cover points (a CRC sent to its last
bit, a stuff bit in each stuffing mode, a Manchester mid-bit, a byte
received after sync, a received stuffing error, TX done, TX underrun), each
reached by a trace from reset. **bmc** (30 cycles) is for `make mutate`.

The lane proof found one problem: the compiler accepted `stuff equal 1`,
which no frame can meet. It now refuses it.

## Frame buffer proof

`reflex_frame.sby` checks `src/reflex_frame.sv` on its own (task **prove**,
k-induction depth 10, about 2 seconds). The memory returns any byte on
every read, so the proof covers the port, addresses, order and counts, not
stored values. Inputs are free within the pacing the rest of the chip
guarantees: a rule executes at most every other cycle (core proof, busy
windows); the lane moves at most one byte every 2 cycles; host strobes are
at least 64 cycles apart (a host frame is at least 320); a slot TX is
started with the lane idle (a program rule). A free constant `f_slow` adds
"the lane moves at most one byte every 8 cycles" for the bounded waits:
without it, rules using the memory every other cycle plus lane traffic both
ways can leave the host no cycle at all.

| Property | Statement |
|---|---|
| One port | at most one user per cycle; never a read and a write at once |
| Rule never waits | a rule's `load_mem` / `store_mem` happens in its own cycle at the rule pointer; a load's byte reaches `sr` the next cycle |
| RX | bytes accepted since the frame began = bytes written + the one waiting: none lost, none invented; they land at base, base+1, ... in order; at most 2048 per frame |
| TX | the lane gets exactly the frame's length in bytes, from base, base+1, ... in order, `last` on the final byte and only there; the pointer and count always agree |
| Slot start | `go` only with the slot's first byte in hand; a plain TX cancels a waiting slot start |
| Plain TX source | a plain `lane tx` takes its bytes, the first included, from the FIFO (or FBUF_TX when the host set it), never from an older slot |
| Host (slow lane) | a host write waits at most 6 cycles, a host read prefetch at most 6, a TX prefetch at most 3 (each bound reached: cover); a host write is never overwritten before it is stored; a read strobe returns the byte at the host pointer |

**cover** (depth 90): 9 cover points, including each wait bound reached
exactly. **bmc** (80 cycles) is for `make mutate`.

The frame buffer proof found two RTL bugs in the slot logic (bug log 19
and 20 in `docs/verification.md`), both fixed.

Not proven formally (tested in simulation only): what the frame buffer
stores, host port framing, timer arithmetic, data-path ops, compiler correctness, the
lane's bit timing and Manchester receive decoding (the lane proof covers
what is sent, and the bit stream after decoding).
