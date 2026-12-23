# REFLEX architecture

This is the engine's contract. The Python reference model
(`compiler/reflex_c/model.py`) is written from it, and the tests compare the
RTL with the model on every clock edge. The serial lane and the frame buffer
have their own document, `docs/lane.md`.

## 1. Execution model

- The engine is always in one of 64 **states**. A state holds up to 4 **rules**.
- A rule is: **trigger** (an event or level, plus an optional pin/data
  condition, plus an optional timer condition) → **actions** (up to 2 pins,
  one data op, one counter op, one timer op, flags) → **next state**, with an
  optional alternative next state.
- All 4 rules of the current state are evaluated in parallel in every armed
  cycle. If several match, the lowest rule index wins.
- Time is an input like any other: a timer expiring is an event that rules
  trigger on, exactly like a pin edge.

## 2. Pin map

| Pins | Use |
|---|---|
| `ui_in[0]` | TCK: host clock |
| `ui_in[1]` | TMS: host frame select, active low |
| `ui_in[2]` | TDI: host data in |
| `ui_in[7:3]` | `in[0..4]`: 5 protocol inputs |
| `uo_out[0]` | TDO: host data out |
| `uo_out[1]` | EVT: sticky event flag, set by rules |
| `uo_out[2]` | ERROR: OR of the sticky error flags |
| `uo_out[7:3]` | `out[0..4]`: 5 protocol outputs |
| `uio[7:0]` | 8 bidirectional channels, each push-pull or open-drain |

Pin index used inside rule words: 0..7 = `uio[0..7]`, 8..12 = `in[0..4]` when
read, `out[0..4]` when driven.

**Open-drain is enforced in hardware.** For a channel configured open-drain,
`uio_out` is forced to 0, so the pad can only pull low or float, whatever the
rule program says. "Drive 1" on such a channel releases it.

From reset until a program is started, every output is 0 and every channel is
released. A program's idle levels apply when the host starts it.

## 3. Pipeline and the latency guarantee

| Clock edge | What happens |
|---|---|
| 1, 2 | two-flop synchronizer |
| 3 | edge detect, 4 parallel matchers, priority; the winning rule is registered |
| 4 | the rule's actions are registered into the output flops |

**A pin edge that reaches an armed engine changes an output pin exactly 4
clock edges after the edge that first sampled it** (66.7 ns at 60 MHz, plus
clock-to-pad delay). This is proven formally for every possible rule program
and every host behaviour (`formal/reflex_latency.sby`, checked against
deliberate bugs by `make mutate`) and measured in simulation (`test_core`).

All guarantees are in cycles, so a slower clock never breaks a proof.

**Glitch filter (optional, per pin).** A pin declared with `filter` goes
through a filter between the synchronizer and the edge detector: its level
only changes once 4 samples in a row agree. A spike of 1 to 3 samples (up to
50 ns at 60 MHz, the 50 ns the I2C spec requires suppressing) never
reaches the matcher. Every edge and level of a filtered pin arrives exactly 4
cycles later, so its reaction is a fixed 8 cycles instead of 4; the compiler
adds those 4 cycles in its deadline check. Unfiltered pins are unchanged, and
the 4-cycle proof above is stated for them. The filter's own behaviour is
proven against the pins (`reflex_io` lemmas) and measured in
`test_core.glitch_filter_fixed_delay_and_spikes`.

### When the engine is not armed

The matcher is off in two situations, both of fixed length:

| After | Busy cycles | Next rule can match |
|---|---|---|
| a rule that stays in its state (EXEC) | 1 | 2 cycles after the previous match |
| a rule that changes state (EXEC + 5-cycle rule fetch) | 6 | 7 cycles after the previous match |

Events that arrive during a busy window are held in sticky latches and shown
to the matcher in the first armed cycle. Worst-case reaction is therefore
4 + 1 = 5 cycles inside a state and 4 + 6 = 10 cycles straight after a state
change. Measured (`test_core.fetch_window_holds_events`):

| Second edge arrives N cycles after the first | 1 | 2 | 3 | 4 | 5 | 6 | 7+ |
|---|---|---|---|---|---|---|---|
| Reaction, cycles | 10 | 9 | 8 | 7 | 6 | 5 | 4 |

**Events are served, not dropped, when rules compete.** In the first armed
cycle every rule of the current state is checked against the held and the
new events. If several match, the lowest-numbered one fires and the events
of the others stay held: they are served in the following armed cycles,
lowest index first, with no error. An event that no rule of the current
state listens for is dropped: that is how a state ignores what it does not
care about. A held event also survives a state change, so the next state
sees it if it listens for it (a decision recorded in the review; nothing
checks yet that every program wants this).

If the *same* event occurs again while it is still held, the second cannot be
represented; the engine sets the OVERRUN error flag in any phase instead of
losing it silently. While the program is paused (CTRL.run cleared), held
events stay held, and the timers stand still (section 5).

The compiler knows these three numbers (4, 1, 6) and uses them to check every
`deadline` in a program. See `docs/compiler.md`.

### What it implies for speed (60 MHz clock)

| Use | Limit | Why |
|---|---|---|
| SPI target | 5 MHz SCLK | MISO must follow SCLK within half a period: 4 cycles = 66.7 ns < 100 ns |
| SPI controller (two-state program) | 4.29 MHz SCLK | each clock edge is a state change: half period ≥ 7 cycles |
| UART | 6 Mbaud and below | bit time ≥ 10 cycles for mid-bit sampling |
| I2C, 1-Wire | far inside the budget | |

## 4. Rule memory and fetch

- 64 states × 4 rules × 64 bits = 16 Kbit, in **one IHP macro
  `RM_IHPSG13_1P_256x64_c2_bm_bist`** (784.48 × 118.78 µm). One read returns
  one whole rule. Address = `{state[5:0], rule[1:0]}`.
  (The plan's strawman was 32 states in two 512×32 macros. The 256×64 macro
  gives twice the states in one macro and one read per rule.)
- On entering a new state a fetch FSM reads its 4 rules into a rule cache of
  flops. Fetch takes exactly 5 cycles: 4 addresses, and the synchronous read
  data of rule *k* is captured one cycle after its address.
- A rule that returns to its own state does not refetch, so bit loops cost
  nothing: the fetch is only paid once per protocol phase.
- The SRAM output goes only into the rule cache flops. No combinational path
  leads from the SRAM to a pin.

## 5. Timers

- Two down-counters, A and B, 31 bits, counting single cycles. Load
  sources: a constant from the 16 × 16-bit constant table, shifted left by
  the timer's own scale (TIMER_SCALE, 0 to 15: up to 0xFFFF << 15 cycles,
  35.8 s at 60 MHz), or the measured interval (×1, ÷2, ×2) shifted back by
  the measure scale. The scale only widens the load value: expiry, the
  early event and `+=` are the same cycle-exact logic at every scale.
- **`timer A = N`:** the rule triggered by that timer runs N cycles after
  the rule that loaded it (N ≥ 2 inside a state, N ≥ 7 across a state
  change), *if nothing delays it*. A lower-numbered rule of the same state
  that matches in the same cycle goes first and delays it by 2 cycles. For a
  one-shot timeout that does not matter; for a periodic rule the delays
  add up, because each reload starts from when the rule actually ran.
- **`timer A += N`** (deadline-relative, timer ops 14 and 15) reloads from
  the previous deadline instead of from now: if the timer is still running
  it adds N to what is left, if it expired k cycles ago it loads N − k. A
  periodic rule then stays on its schedule however often it is delayed. If
  the deadline is already missed by N or more, it loads 2 (fires as soon as
  possible) and raises OVERRUN.
- **Paused means paused:** while the program is stopped, both timers stand
  still and do not expire, so a program waiting on a timer resumes where it
  stopped. The free-running `now` counter keeps counting, so a capture
  interval that spans a pause includes the paused time (a recorded decision).
- Loading or stopping a timer discards its pending event.
- **Capture:** a free-running 31-bit counter `now` (TIMESTAMP shows its low
  16 bits); the `capture` action does `meas ← (now − stamp) >> measure
  scale`, saturated at 0xFFFF (an interval too long reads 0xFFFF, never a
  wrapped value), and `stamp ← now`. Two captures in two rules give the exact
  number of cycles between the two triggering events, because both events
  pass through the same fixed pipeline. This is what auto-baud and PULSEWIRE
  use: time measured on the wire becomes an operand.

## 6. Data path

- 8-bit shift register; bit order (MSB or LSB first) is a per-program setting.
- 8-bit counter with "zero" usable as a trigger, a condition and a branch.
- Match: `((sr ^ MATCH) & MASK) == 0`, usable as trigger, condition and branch.
- 8-byte TX FIFO (host pushes, rules pop) and RX FIFO (rules push, host pops).
- The bit shifted in comes from any pin, as it was in the cycle the rule
  matched (same snapshot as the trigger), or is a constant 0/1.
- Parity bit (one flop, for UART, Modbus RTU, PS/2, Wiegand): every shift
  toggles it on a 1. Shifting from a pin (receiving) it counts the bit
  shifted in; shifting a constant in (sending, `drive tx data; shift 1`) it
  counts the bit shifted out, the one just driven. A counter load (`cnt =
  8` or `cnt = <const>`, which a byte loop starts with) clears it, before a
  shift in the same rule; init clears it too. Rules read it as a trigger
  level, `on parity odd` / `on parity even` (source 15). A receiver samples
  the parity bit into a branch and checks the level in each of the two
  states (`programs/uart_rx_8e1.rfx`); a transmitter branches on the level
  after the last data bit and drives 0 or 1 (`programs/uart_tx_8e1.rfx`).
  It is a trigger, not a condition, because the condition fields are all
  taken; source 15 was the one free trigger code.

## 7. Host port

Week-1 loader on the TCK/TMS/TDI/TDO pins: SPI mode 0 framing with TMS as
frame select, 40-bit frames, oversampled by `clk` (TCK ≤ clk/8). No second
clock domain exists in the chip.

- write: `{1, addr[6:0], data[31:0]}`, MSB first
- read: `{0, addr[6:0]}`, then 32 more clocks return the data on TDO
- stream: one command byte, then 10-TCK slots `{valid, last, byte[7:0]}`,
  MSB first, for as long as TMS stays low:

| Command | Mode | TDI slots | TDO |
|---|---|---|---|
| `0x8F` | TX stream | a valid slot is pushed into the TX FIFO | `tx_full`, live: throttle on it |
| `0x0F` | RX stream | ignored | the RX FIFO head; popped only once its whole slot has been clocked, so ending the frame never loses a byte |
| `0x90` | duplex | as TX | as RX |

A stream moves a byte every 10 TCK instead of every 40 or so, which is what
lets SPI and UART run at full speed for long messages, not just in 8-byte
bursts. In a duplex stream for an exchange protocol (every TX byte makes one
RX byte), a host that keeps at most 8 bytes outstanding can never overflow
either FIFO (`test_stream.py`).

**The `last` tag.** Every FIFO entry carries a `last` bit next to its byte.
The host sets it on the final byte of a message (TX_FIFO bit 8, or the
slot's `last` bit). `load_tx` and `xchg` remember it, and the `tx_last`
trigger tests it, so a program can tell "the message is over" from "the
host is slow": the SPI controllers keep the chip select low and wait when
the FIFO runs dry mid-message, and end the frame only after the byte tagged
last. `store_rx_last` tags a received byte the same way for the host.

| Addr | Register | Notes |
|---|---|---|
| 0 | CTRL | [0] run, [1] init (restart at state 0, apply idle levels), [2] step (one rule, then stop), [3] go (event for `host_go`), [4] soft reset (FIFOs, flags). Bits 1..4 act when written |
| 1 | STATUS | [5:0] state, [7:6] phase, [8] run, [9] tx empty, [10] tx full, [11] rx empty, [12] rx full, [13] EVT, [14] any error, [23:16] counter, [31:24] shift register |
| 2 | RULE_ADDR | [7:0] address; writing with bit 31 set reads that rule into RULE_DATA |
| 3 | RULE_DATA_LO | |
| 4 | RULE_DATA_HI | writing stores `{HI, LO}` at RULE_ADDR and increments it |
| 5 | CONST_ADDR | |
| 6 | CONST_DATA | write stores and increments; read returns the entry |
| 7 | TX_FIFO | write pushes [7:0] byte, [8] last (end of message) |
| 8 | RX_FIFO | read pops: [9] last, [8] valid, [7:0] byte |
| 9 | TIMESTAMP | [31:16] now, [15:0] measured interval |
| 10 | ERROR | [0] rule-raised, [1] overrun (lost event), [2] TX overflow, [3] TX underflow, [4] RX overflow, [8] EVT. Write 1 to clear |
| 11 | CHAN_CFG | [7:0] open-drain, [15:8] idle output enable, [28:16] idle value, [31] MSB first |
| 12 | MATCH | [7:0] match, [15:8] mask |
| 13 | ID | 0x52464C58 ("RFLX") |
| 14 | FILTER | [12:0] glitch filter on, per input pin (0..7 uio, 8..12 in) |
| 29 | START | [5:0] the state init starts from; read: [13:8] the link register |
| 30 | PASS | two pin-to-pin routes, `docs/compiler.md` |
| 31 | VERSION | read only: [7:0] revision (2), [31:8] features: 8 lane, 9 frame buffer, 10 pass-through, 11 glitch filter, 12 subroutines, 13 timer scale, 14 pin inversion, 15 BMC line code, 16 HDLC flags on lane RX, 17 parity bit (0x0003FF02) |
| 32 | TIMER_SCALE | [3:0] timer A, [7:4] timer B, [11:8] measure: shift 0 to 15 |
| 33 | PIN_INV | [12:0] input inverted before the synchronizer, [28:16] push-pull output inverted at the pad (not open-drain channels). For inverted lines (RS-232 levels through one transistor, active-low sensors, the other Manchester convention) without a program change |

Registers 15 and 16 are the stream commands; 17 to 28 are the lane and the
frame buffer (`docs/lane.md`).

The same map is in `docs/reflex_csr.rdl` (SystemRDL), and every field is
described in [datasheet.md](datasheet.md). The serial framing sits in front
of a plain `csr_we / csr_re / addr / data` interface inside `reflex_host.sv`,
so another host interface would replace only the framing.

## 8. Modules

| Module | Contents |
|---|---|
| `reflex_io` | synchronizers, glitch filters, edge detect, sticky event latches, output flops, open-drain logic |
| `reflex_mem` | SRAM wrapper (behavioural, IHP macro, or "any word" for proofs) |
| `reflex_seq` | state, phase, fetch FSM, run / halt / single-step |
| `reflex_rules` | rule cache, 4 matchers, priority, action register |
| `reflex_timer` | timers A and B, constant table, capture |
| `reflex_data` | shift register, counter, match, FIFOs |
| `reflex_host` | serial loader, registers, sticky flags |
| `reflex_core` | wiring, action decode |
| `tt_um_supreetgulavani_reflex` | Tiny Tapeout pins |

One clock domain. Every flop that matters is reset synchronously by `rst_n`.
