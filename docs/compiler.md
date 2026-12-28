# The REFLEX compiler

`compiler/reflex_c`: pure Python, no dependencies.

    cd compiler
    python3 -m reflex_c build ../programs/uart_tx.rfx -o ../build
    python3 -m reflex_c check ../programs/*.rfx

Outputs per program: `.hex` (`$readmemh` image of the rule memory), `.bin`
(byte stream for the serial loader, 5 bytes per register write), `.lst`
(listing with addresses, words and computed timings), `.json`.

## The language

One `.rfx` file per protocol. `#` starts a comment.

    clock 60MHz
    bitorder lsb                         # or msb (default)
    const BIT = 115200 baud              # real units, converted to cycles
    pin tx = out[0] idle 1               # out[n], in[n], or uio[n] push-pull|open-drain
    pin scl = uio[2] open-drain idle z filter   # 'filter': ignore spikes < 4 cycles, +4 cycles
    pin rx = in[1] invert                # 'invert': the line is inverted at the pad (push-pull only)
    match 0xA0 mask 0xFE                 # optional: for 'match' conditions
    timer A scale 256                    # optional: the compiler picks one if needed
    measure scale 16                     # optional: 'load_meas' and 'timer = meas' count 16 cycles

    state IDLE:
      on tx_ready: load_tx; cnt = 8; drive tx 0; timer A = BIT -> DATA
    state DATA:
      on timer A: drive tx data; shift 1; cnt--; timer A = BIT -> DATA | cnt==0 -> STOP

The first state in the file is where the program starts.

**Values:** `ns us ms s`, `Hz kHz MHz` (meaning one period), `baud` (one bit
time), `cycles`, or a plain integer. A value may be followed by `* k` or
`/ k`. Times are rounded to the nearest cycle; the listing shows the result
and the error.

**Long times (timer scale).** A timer constant may be longer than 16 bits
(at 60 MHz, more than 1.09 ms; at most 0xFFFF << 15 cycles, 35.8 s). The
compiler then gives that timer the smallest scale (a power of two) that fits
every constant it is loaded from, and stores cycles / scale in the table;
the chip counts the table value times the scale, in single cycles, so expiry
and `+=` stay exact and only the rounding to the scale shows (in the
listing, as an error). `timer A scale N` / `timer B scale N` fixes the
scale; `measure scale N` divides every capture by N (saturating at 0xFFFF
instead of wrapping) and a timer loaded from `meas` multiplies it back. A
value that is not a timer load must fit 16 bits; a rule that loads a scaled
timer cannot use the same constant in another action.

**Rule:** `on <trigger> [if <cond> [and <cond>]] [gap <t>] [entry_gap <t>] [deadline <t>]: <actions> [-> NEXT [| <branch> -> ALT [!flag]]]`

| Triggers | |
|---|---|
| `<pin> rise` / `fall` / `high` / `low` | |
| `timer A`, `timer B` | expiry event |
| `timer A elapsed` / `running` | level |
| `host_go`, `always`, `tx_ready`, `tx_empty`, `cnt==0`, `cnt!=0`, `match`, `nomatch` | |
| `tx_last` / `tx_more` | level: the byte last loaded by `load_tx`/`xchg` was / was not tagged last by the host |
| `lane done`, `lane byte`, `lane end`, `lane error` | serial lane events (`docs/lane.md`) |
| `lane flag` | the same event as `lane end`, for a lane with HDLC flags (`stuff ones <n> flags`), which the compiler requires |
| `crc ok` / `crc bad`, `lane busy` / `lane idle` | serial lane levels |
| `parity odd` / `parity even` | level: the parity bit, the number of 1s shifted since the last `cnt =` load (`docs/architecture.md` section 6) |

| Conditions (`if`) | |
|---|---|
| `<pin> high` / `low`, `cnt==0`, `cnt!=0`, `match`, `nomatch`, `tx_ready`, `tx_empty` | at most one |
| `A elapsed`, `B elapsed`, `A running` | at most one |

| Actions | |
|---|---|
| `drive <pin> 0\|1\|data\|next\|sample`, `release <pin>`, `toggle <pin>` | at most 2 pins per rule |
| `shift <pin>\|0\|1\|data`, `sample <pin>\|data` | |
| `load_tx`, `store_rx`, `store_rx_last`, `xchg`, `load <const>`, `load_meas` | one per rule |
| `cnt = <n>`, `cnt--` | |
| `timer A\|B = <const>\|meas\|meas/2\|meas*2`, `timer A\|B += <const>` (from the previous deadline: no drift), `stop A\|B`, `capture` | one timer per rule |
| `lane tx`, `lane tx_crc`, `lane abort`, `lane rx`, `lane rx_stop`, `crc reset` | one per rule; needs a `lane` line |
| `ptr = <const>`, `load_mem`, `store_mem` | frame buffer, one per rule; `load_mem` takes no other data op; `ptr = S` on a slot takes its address |
| `lane tx from S`, `lane tx_crc from S`, `lane rx into S` | the lane uses frame-buffer slot `S` (`const S = slot <addr> [len <bytes>]`, length 1 to 31 for TX); counts as both the lane op and the frame buffer op, and sets `ptr = S` |
| `event`, `error`, `halt` | flags |

**Branch:** `| cnt==0 -> S`, `| cnt!=0 -> S`, `| sample==1 -> S`,
`| sample==0 -> S`, `| match -> S`, `| nomatch -> S`. Flags written after the
branch target with `!` (`| sample==1 -> NACK !error`) apply only when the
branch is taken.

Without `->` a rule stays in its state, which costs no rule fetch.

**Subroutines.** `call SUB -> CONT` goes to `SUB` and remembers to come back
to `CONT`; in the subroutine, `-> return` goes back. A subroutine can have a
second exit: `-> return | cnt==0 -> return2`, which needs
`call SUB -> CONT else CONT2` at each call. The engine saves the calling
state + 1, so the compiler numbers `CONT` right after the caller (and
`CONT2` right after `CONT`); it reports when the branch pairs and calls
cannot all be placed. One level only: a subroutine cannot call, and a call
cannot also branch. Calls and returns change state, so they cost a rule
fetch like any other move, and the timing checks count them that way.

    state GET:
      on always: call RXBYTE -> MORE else LAST    # LAST once cnt reaches 0
    state RXBYTE:
      on lane byte: cnt-- -> return | cnt==0 -> return2

**Pass-through.** `pass SRC -> DST` (up to two, in the header) makes the
chip a wire: DST copies SRC through the synchronizer only, 2 clock edges
later, with no rule involved (the rule engine's reaction is 4). DST's own
output flop is XORed in, so with DST idling at 0 the copy is plain, a rule
that drives DST 1 inverts it, and `toggle DST` flips it: the rules, which can
still watch SRC as an input, pick the bit to corrupt.
`programs/uart_bitflip.rfx` passes a UART through and flips data bit 3 of
the 5th byte (`test_pass`). A route is one-way, so it suits UART, SPI and
similar lines, not a shared open-drain bus. The lane, while it transmits,
wins on its channels. The routes are the PASS register (CSR 30), which
every program load writes (0 without a `pass` line).

**Start state.** The program starts at state 0. The host can make init start
anywhere else with the START register (CSR 29, bits 5:0), so two programs
can share the rule memory; START reads back the link register in bits 13:8.

## Checks

Errors (no output is produced):

| Check | Example message |
|---|---|
| names exist | `unknown state 'NOWHERE'` |
| the program fits | `state S has 5 rules; a state holds 4`, `65 states`, `17 distinct constants` |
| values fit | `constant SLOW = 200000 does not fit 16 bits (300 baud at 60 MHz)` |
| a rule fits one word | `a rule can use only one constant`, `a rule can change at most 2 pins` |
| pin directions | `'a' is a dedicated input and cannot be driven` |
| **open drain** | `open-drain pin 'sda' is never driven high; use 'release sda'` |
| **timer vs busy window** | `timer A = T_PULSE is 3 cycles (50 ns), but the rule that follows cannot run sooner than 7 cycles (116.667 ns) after this one: it changes state, and the rule fetch takes 6 cycles` |
| lane rate | `lane: rate 10MHz needs 2.5 cycles per half-bit at 50 MHz; it must be a whole number, at least 2`; `NRZ receive needs at least 3` (cycles a bit) |
| **deadlines** | below |

Warnings: unreachable states, a rule shadowed by an earlier unconditional rule
with the same trigger, overlapping conditional triggers, an `always` rule
that spins in place, `drive ... data` in a rule that loads a new byte, and
a time constant more than 1% off its written time once rounded to whole
cycles or to its timer's scale (`constant BIT = 115200 baud is 9 cycles at
1 MHz, +3.68% off (whole cycles); check the protocol's tolerance`). The
listing's Timing section gives every constant's error, warned or not.

## Deadlines: timing proved at compile time

Because the hardware's reaction is a fixed number of cycles, a timing
requirement from a datasheet can be written on the rule and checked:

    on scl fall if match entry_gap 600ns deadline 900ns: drive sda 0 -> W_ACK

reads: "this edge needs its response within 900 ns (I2C tVD;ACK); the bus
guarantees the edge comes at least 600 ns (tHIGH) after the rule that entered
this state".

For each such rule the compiler takes the fixed reaction (4 cycles) and adds
the longest time the engine can still be busy when the edge arrives, over
every rule that can lead to this state: 6 cycles after a state change, 1
after a rule that stayed. `gap` (same state) and `entry_gap` (state change)
are the programmer's statements about the bus; each removes the busy cycles
it covers. The listing prints the bound and the assumptions for every rule
with a pin edge trigger.

A miss is an error with the path that causes it. `programs/bad/` holds
programs that must be refused; this is the I2C target compiled for a 6 MHz
clock:

    i2c_target_slow_clock.rfx:28: error: deadline 900 ns cannot be met in state A_W
      worst case: 8 cycles = 1333.33 ns at 6 MHz
      = 4 cycles fixed reaction + 4 cycles waiting
      path: after RW rule 0 (line 25): rule fetch keeps the engine busy 6 cycles; the declared gap of 600 ns covers only 3 of them
      to meet it: if the bus guarantees this edge comes at least 1166.67 ns after that rule, say so with 'entry_gap 1166.67ns'; otherwise restructure so the state is not entered just before the edge

The check also counts the other rules of the same state. A lower-numbered
rule that can match in the same cycle fires first:
- if it stays in the state, the answer comes 2 cycles later, and each such
  rule adds its 2 cycles to the bound (the listing names them);
- if its trigger is a level and it stays, it can fire every 2 cycles for as
  long as the level holds, so the bound does not exist and a deadline is
  refused;
- if it leaves the state, this rule never runs for that edge: the edge is
  handed to the next state. The listing prints this as an assumption
  ("assumes: not together with rule 0 ...") and says whether the next state
  answers the edge. In the SPI targets, CS rising together with an SCLK
  edge ends the transfer, which is what SPI asks for.

Two rules cannot match together when they have the same trigger (one event,
one of them fires) or conditions that exclude each other (`if b high` and
`if b low`, `timer A elapsed` and `A running`); those are not counted.

What the check does not do: it trusts `gap` and `entry_gap` (they are
assumptions about the other side, printed in the listing), it counts each
earlier rule once (an earlier edge rule whose pin toggles again within the
window would add another 2 cycles), and it does not bound rules triggered by
levels or timers. Timer rules are not exact when a sibling rule matches at
the same time; use `timer A += N` for periodic rules so that such delays do
not accumulate.

## Writing a new protocol

1. Write the timing diagram's constants at the top, in the datasheet's units.
2. One state per phase of the diagram in which the set of interesting events
   is the same. Keep bit loops inside one state (no `->`).
3. Put a `deadline` on every rule that answers an edge within a specified time.
4. `python3 -m reflex_c build`, read the listing, fix what the compiler refuses.
5. Test against a model written from the specification, not from the program.

`programs/pulsewire.rfx` with `docs/pulsewire.md` is a complete example of a
protocol built this way.

## Reference model

`reflex_c.model.Model` executes the encoded binary cycle by cycle: `step(ui_in,
uio_in)` per rising clock edge, then read `uo_out`, `uio_out`, `uio_oe`. It
includes the host port, so a program is loaded into the model through the
same pin-level frames as into the chip. It is the golden model for the
lockstep checks in `test/`.
