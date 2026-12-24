# The REFLEX rule word

64 bits, no spare. Bit 0 is the least significant. An all-zero word is a rule
that never fires, so unprogrammed slots are harmless.

| Bits | Field | Meaning |
|---|---|---|
| 4:0 | `src` | trigger source (table below) |
| 6:5 | `evt` | 0 rise, 1 fall, 2 high, 3 low |
| 7 | `qual_en` | 1 = the condition below must also hold |
| 11:8 | `qual_src` | 0..12 pin, 13 counter is zero, 14 match, 15 TX FIFO not empty |
| 12 | `qual_lvl` | level the condition must have |
| 14:13 | `tmr_cond` | 0 none, 1 timer A elapsed, 2 timer B elapsed, 3 timer A still running |
| 18:15 | `p1_ch` | pin action 1: channel 0..12 |
| 21:19 | `p1_op` | pin op (table below) |
| 25:22 | `p2_ch` | pin action 2 |
| 28:26 | `p2_op` | |
| 31:29 | `data_op` | data op (table below) |
| 35:32 | `smp_src` | bit to sample: 0..12 pin, 13 constant 0, 14 constant 1, 15 the outgoing data bit |
| 37:36 | `cnt_op` | 0 none, 1 decrement (stops at 0), 2 load 8, 3 load constant |
| 41:38 | `tmr_op` | timer op (table below) |
| 45:42 | `const_idx` | constant table index used by this rule |
| 51:46 | `next` | next state; when the branch condition holds, `next \| 1` instead |
| 54:52 | `lane_op` | serial lane operation (`docs/lane.md`) |
| 56:55 | `mem_op` | frame buffer: 1 ptr ← constant, 2 load_mem, 3 store_mem (`docs/lane.md`); 1 with a lane TX or RX op: the lane uses the slot the constant names |
| 57 | `link` | 1: **call** `next` (the link register saves this state + 1), or with `next` = 63 **return** to the link state (to link \| 1 when the branch condition holds). One level, no stack |
| 59:58 | `alt_cond` | 0 never, 1 counter is zero after this rule, 2 sampled bit is 1, 3 match after this rule |
| 60 | `f_event` | set EVT |
| 61 | `f_error` | set the rule error flag (ERROR pin) |
| 62 | `f_halt` | clear CTRL.run |
| 63 | `f_alt_only` | flags apply only when the branch is taken |

## Trigger sources

| `src` | Source | rise | fall | high | low |
|---|---|---|---|---|---|
| 0 | never | | | | |
| 1 | always | true | true | true | true |
| 2, 3 | timer A, B | expiry event | | not running | running |
| 4 | counter zero | | | cnt = 0 | cnt ≠ 0 |
| 5 | host go | CTRL.go written | | | |
| 6 | TX FIFO | | | not empty | empty |
| 7 | match | | | match | no match |
| 8 | TX last | | | the byte last loaded from the TX FIFO was tagged last | it was not |
| 9, 10, 11, 12 | lane TX done, RX byte, RX end (or HDLC flag), error (or HDLC abort) | event | | | |
| 13 | lane CRC | | | RX CRC equals the residue (with HDLC flags: after the last byte) | it does not |
| 14 | lane | | | busy | idle |
| 15 | parity bit | | | odd number of 1s shifted | even |
| 16..28 | pin 0..12 | rising edge | falling edge | level 1 | level 0 |
| 29..31 | free | | | | |

Codes 29 to 31 never fire. They were kept free for sources such as "lane
sync found" or "frame buffer full"; no protocol written so far needed one.

Edges and timer/host events are *events*: held across busy cycles, shown in
one armed cycle. Levels are read live.

## Pin ops

| Code | Op | Push-pull channel | Open-drain channel | Dedicated output |
|---|---|---|---|---|
| 0 | none | | | |
| 1 | low | drive 0 | pull low | 0 |
| 2 | high | drive 1 | release | 1 |
| 3 | release | stop driving | release | no effect |
| 4 | toggle | invert, drive | pull low ↔ release | invert |
| 5 | data | drive the outgoing bit of the shift register as it is *before* this rule's data op | | |
| 6 | next | same, *after* this rule's data op (for a byte loaded by this very rule) | | |
| 7 | sample | drive the sampled bit (pin-to-pin copy) | | |

The outgoing bit is `sr[7]` MSB first, `sr[0]` LSB first. If both pin actions
name the same channel, action 2 wins.

## Data ops

| Code | Op |
|---|---|
| 1 | shift: the sampled bit enters at the far end, the outgoing bit leaves |
| 2 | load from TX FIFO (empty: loads 0xFF and sets TX underflow) |
| 3 | store to RX FIFO (full: sets RX overflow) |
| 4 | exchange: store to RX and load from TX in one rule (empty TX loads 0xFF, no error) |
| 5 | load low byte of the constant |
| 6 | load low byte of the measured interval |
| 7 | store to RX FIFO, tagged last (end of a message) |

## Timer ops

| Code | Op | Code | Op |
|---|---|---|---|
| 1 | A ← constant | 2 | B ← constant |
| 3 | A ← meas | 6 | B ← meas |
| 4 | A ← meas / 2 | 7 | B ← meas / 2 |
| 5 | A ← meas × 2 (saturating) | 8 | B ← meas × 2 |
| 9 | capture | 12 | stop A |
| 10 | capture, A ← constant | 13 | stop B |
| 11 | capture, B ← constant | 14 | A += constant, from the last deadline |
| | | 15 | B += constant, from the last deadline |

## A worked example

`on timer A: drive tx data; shift 1; cnt--; timer A = BIT -> DATA | cnt==0 -> STOP`
from `programs/uart_tx.rfx` (state DATA = 2, STOP = 3, `tx` = `out[0]` =
channel 8, BIT = constant 0) encodes as `0x0400805e202c0002`:

| Field | Value | |
|---|---|---|
| src, evt | 2, 0 | timer A expiry |
| p1_ch, p1_op | 8, 5 | drive `out[0]` with the data bit |
| data_op, smp_src | 1, 14 | shift, shifting in a 1 |
| cnt_op | 1 | decrement |
| tmr_op, const_idx | 1, 0 | A ← constant 0 |
| next, alt_cond | 2, 1 | DATA (2), or `2 \| 1` = STOP (3) when the counter hits zero |

**Branch targets come in pairs.** A rule stores only `next`; its branch
target is always `next | 1`. The compiler numbers states so that this holds:
the two targets of every branch sit at an even number and the odd number
after it, and other states are numbered in the order they are written. A
state can therefore be in only one branch pair, always in the same place,
and the first state (where a program starts, state 0) cannot be a branch
target. A program that breaks this is refused with the conflict named; all
programs in `programs/` fit. This freed 6 bits of the rule word.

`make prog` writes a listing like this for every rule of every program.
