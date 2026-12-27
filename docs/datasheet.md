# REFLEX datasheet

REFLEX (`tt_um_supreetgulavani_reflex`) is a reactive rule engine for serial
protocols. A program of up to 64 states × 4 rules sits in on-chip SRAM. All
rules of the current state are checked in parallel on every clock cycle. A
rule fires on a pin, timer or data event and then drives pins, moves data,
loads timers and picks the next state. A protocol is a program loaded over
the host port. Nothing about the protocol is fixed in the silicon.

This page is the reference for using the chip: pins, timing, the host port
and every register. For how the engine works see
[architecture.md](architecture.md); for the rule word see [rules.md](rules.md);
for the serial lane and frame buffer see [lane.md](lane.md); for the
language see [compiler.md](compiler.md).

## 1. Summary

| Item | Value |
|---|---|
| Process | IHP SG13CMOS5L, Tiny Tapeout, 8 × 4 tiles (1724 × 711 µm) |
| Clock | 60 MHz (16.67 ns); signoff at every corner, worst setup slack 0.19 ns (slow, 1.08 V, 125 °C; 199bdec), fmax 60.7 MHz |
| Reaction time | 4 clock cycles from a pin edge to the response on a pin (66.7 ns at 60 MHz), proven for every program |
| Rule memory | 64 states × 4 rules × 64 bits, in a 256 × 64 SRAM macro |
| Frame buffer | 2 KB, in a second 256 × 64 SRAM macro |
| Constants | 16 × 16 bits |
| Timers | 2 (A and B), loaded from a constant shifted left by 0 to 15, or from a measured interval |
| Data path | 8-bit shift register, 8-bit counter, parity bit, byte match; TX and RX FIFOs of 8 bytes, each byte with an end-of-message tag |
| Serial lane | NRZ, NRZI, Manchester, biphase mark; bit stuffing; CRC up to 32 bits; HDLC flags; sync hunt |
| Pins | 5 inputs, 5 outputs, 8 bidirectional channels (push-pull or open drain); optional glitch filter per input; inversion at the pads |
| Host port | 4 wires, SPI mode 0, TCK up to clk / 8 |
| Size | 22 084 standard cells, 41.2% of the core area |
| Identification | register 13 reads `0x52464C58` ("RFLX"); register 31 lists the features |

## 2. Pins

| Pin | Name | Direction | Function |
|---|---|---|---|
| `ui_in[0]` | TCK | in | host port clock |
| `ui_in[1]` | TMS | in | host port frame select, active low |
| `ui_in[2]` | TDI | in | host port data in |
| `ui_in[7:3]` | `in[0..4]` | in | protocol inputs (pin index 8 to 12) |
| `uo_out[0]` | TDO | out | host port data out |
| `uo_out[1]` | EVT | out | sticky event flag, set by a rule; cleared through ERROR[8] |
| `uo_out[2]` | ERROR | out | OR of the sticky error flags in ERROR[4:0] |
| `uo_out[7:3]` | `out[0..4]` | out | protocol outputs (pin index 8 to 12) |
| `uio[7:0]` | `ch[0..7]` | in/out | bidirectional channels (pin index 0 to 7), push-pull or open drain |

A program refers to pins by **pin index**: 0 to 7 are the bidirectional
channels, 8 to 12 are `in[0..4]` when read and `out[0..4]` when driven. The
same index numbering is used by FILTER, CHAN_CFG, PASS and PIN_INV.

`rst_n` resets every register to the value in the map below. The program
memory is SRAM and is not cleared by reset; it does not survive the design
being deselected on a Tiny Tapeout board, so load the program after
selecting the design.

## 3. Timing

| Quantity | Cycles | At 60 MHz |
|---|---|---|
| Pin edge to pin response (engine armed) | 4 | 66.7 ns |
| Extra delay on an input with the glitch filter on | 4 | 66.7 ns |
| Engine busy after a rule that stays in its state | 1 | 16.7 ns |
| Engine busy after a rule that changes state (rule fetch) | 6 | 100 ns |
| Shortest exact timer period, same state / across a state change | 2 / 7 | 33.3 / 116.7 ns |
| Longest timer load | 0xFFFF << 15 | 35.8 s |

An event that arrives while the engine is busy is held and handled once the
engine is armed again, so the reaction grows to at most 10 cycles; an event
that is overwritten before then sets ERROR[1] (overrun). The compiler checks
every deadline in a program against these numbers before the program is
loaded (`compiler.md`). Practical limits that follow: SPI target up to
5 MHz SCLK, SPI controller up to 4.29 MHz, UART up to 6 Mbaud, 10BASE-T
Manchester at 3 cycles per half bit.

The clock can be lower: a program is recompiled from its `clock` line.
At 48 MHz every program in `programs/` runs as at 60 MHz except 10BASE-T,
the SPI target at 5 MHz SCLK and HDLC TX (one constant to change);
`hardening.md` has the table.

## 4. Host port

The host port is SPI mode 0 with TMS as an active-low frame select. TDI is
sampled on the rising edge of TCK, MSB first. The port is oversampled by the
system clock, so TCK must stay at or below clk / 8 (7.5 MHz at 60 MHz); there
is no second clock domain in the chip.

| Frame | TDI | TDO |
|---|---|---|
| Write | `1`, address[6:0], data[31:0]: 40 bits | not used |
| Read | `0`, address[6:0]: 8 bits, then 32 more clocks | data[31:0], MSB first, during the last 32 clocks |
| Stream | a command byte, then 10-bit slots `{valid, last, byte[7:0]}` for as long as TMS stays low | see below |

| Command byte | Stream | TDI slots | TDO slots |
|---|---|---|---|
| `0x8F` | TX | a slot with `valid` set is pushed into the TX FIFO | `tx_full`, live: the host throttles on it |
| `0x0F` | RX | ignored | the head of the RX FIFO, popped once its whole slot has been clocked out |
| `0x90` | duplex | as TX | as RX |

The stream commands occupy what would be addresses 15 and 16; there are no
registers there. A stream moves a byte every 10 TCK instead of every 40.

A compiled program's `.bin` file is the list of write frames, 5 bytes each:
`0x80 | address`, then the data, most significant byte first.

## 5. Register map

Access: **RW** read and write; **RO** read only; **WO** write only (reads 0);
**W1C** write 1 to clear; **P** the bit acts when written and is not stored.
Addresses 34 to 127 read 0 and ignore writes. Every register resets to 0
except ID and VERSION.

| Addr | Name | Access | Summary |
|---|---|---|---|
| 0 | CTRL | RW, P | run, init, step, go, soft reset |
| 1 | STATUS | RO | state, phase, FIFO levels, flags, counter, shift register |
| 2 | RULE_ADDR | RW | rule memory address; read-back request |
| 3 | RULE_DATA_LO | RW | rule word [31:0] |
| 4 | RULE_DATA_HI | RW | rule word [63:32]; writing stores the rule |
| 5 | CONST_ADDR | RW | constant table address |
| 6 | CONST_DATA | RW | constant table data |
| 7 | TX_FIFO | WO | push a byte to transmit |
| 8 | RX_FIFO | RO | pop a received byte |
| 9 | TIMESTAMP | RO | cycle counter and last measured interval |
| 10 | ERROR | RO, W1C | sticky error flags and EVT |
| 11 | CHAN_CFG | RW | open drain, idle levels, bit order |
| 12 | MATCH | RW | byte match value and mask |
| 13 | ID | RO | `0x52464C58` |
| 14 | FILTER | RW | glitch filter per input |
| 15, 16 | | | stream commands, not registers (section 4) |
| 17 | LANE_CFG | RW | serial lane: line code, stuffing, channels, CRC |
| 18 | LANE_BIT | RW | cycles per bit |
| 19 | CRC_POLY | RW | CRC polynomial |
| 20 | CRC_INIT | RW | CRC initial value |
| 21 | CRC_RESIDUE | RW | CRC value of a good frame on receive |
| 22 | LANE_SYNC | RW | sync byte, CRC coverage, first-byte length |
| 23 | CRC_VALUE | RO | the receive CRC |
| 24 | FBUF_ADDR | RW | host pointer into the frame buffer |
| 25 | FBUF_DATA | RW | frame buffer data at the host pointer |
| 26 | FBUF_TX | RW | frame buffer transmit window |
| 27 | FBUF_RX | RW | frame buffer receive window |
| 28 | FBUF_RXCNT | RO | bytes received into the frame buffer |
| 29 | START | RW | entry state; the link register |
| 30 | PASS | RW | two pin-to-pin routes |
| 31 | VERSION | RO | revision and feature bits, `0x0003FF02` |
| 32 | TIMER_SCALE | RW | timer and measure shifts |
| 33 | PIN_INV | RW | pin inversion |

## 6. Registers

### CTRL (0)

| Bits | Field | Access | Description |
|---|---|---|---|
| 0 | run | RW | 1: the engine runs. Every write to CTRL sets it to this bit. A rule with the halt flag clears it |
| 1 | init | P | restart at the START state and drive the idle levels from CHAN_CFG |
| 2 | step | P | execute one rule, then stop |
| 3 | go | P | raise the `go` event for rules that wait on the host |
| 4 | srst | P | soft reset: empty both FIFOs, clear ERROR and EVT |
| 31:5 | | | 0 |

Reads return `run` in bit 0. Common values: `0x03` load done, start
(run + init); `0x09` go; `0x10` stop and soft reset.

### STATUS (1, read only)

| Bits | Field | Description |
|---|---|---|
| 5:0 | state | current state |
| 7:6 | phase | 0 idle, 1 fetching the state's rules, 2 ready, 3 executing a rule |
| 8 | run | engine running |
| 9 | tx_empty | TX FIFO empty |
| 10 | tx_full | TX FIFO full |
| 11 | rx_empty | RX FIFO empty |
| 12 | rx_full | RX FIFO full |
| 13 | evt | the EVT flag (`uo_out[1]`) |
| 14 | err | any ERROR[4:0] flag (`uo_out[2]`) |
| 15 | | 0 |
| 23:16 | cnt | the counter |
| 31:24 | sr | the shift register |

### RULE_ADDR, RULE_DATA_LO, RULE_DATA_HI (2, 3, 4)

| Register | Bits | Description |
|---|---|---|
| RULE_ADDR | 7:0 | rule address: state × 4 + rule |
| RULE_ADDR | 31 | P: written as 1, reads the rule at [7:0] into RULE_DATA_LO and RULE_DATA_HI |
| RULE_DATA_LO | 31:0 | rule word [31:0] |
| RULE_DATA_HI | 31:0 | rule word [63:32]. Writing stores `{HI, LO}` at RULE_ADDR and increments RULE_ADDR |

To load rules: write RULE_ADDR = 0, then LO and HI for each rule in order.
The rule word's fields are in [rules.md](rules.md).

### CONST_ADDR, CONST_DATA (5, 6)

| Register | Bits | Description |
|---|---|---|
| CONST_ADDR | 3:0 | constant index |
| CONST_DATA | 15:0 | write: stores the constant at CONST_ADDR and increments CONST_ADDR. Read: the constant at CONST_ADDR |

### TX_FIFO (7, write only)

| Bits | Field | Description |
|---|---|---|
| 7:0 | data | byte pushed into the TX FIFO |
| 8 | last | tags the byte as the end of a message (the `tx_last` trigger) |

Pushing into a full FIFO sets ERROR[2]; the byte is dropped.

### RX_FIFO (8, read only)

| Bits | Field | Description |
|---|---|---|
| 7:0 | data | the head byte |
| 8 | valid | 1: a byte was there; 0: the FIFO was empty |
| 9 | last | the byte was stored with `store_rx_last` |

A read pops the byte, if there is one.

### TIMESTAMP (9, read only)

| Bits | Field | Description |
|---|---|---|
| 15:0 | meas | the last measured interval, in cycles >> TIMER_SCALE[11:8], saturated at 0xFFFF |
| 31:16 | now | the free-running cycle counter, low 16 bits |

### ERROR (10)

| Bits | Field | Access | Description |
|---|---|---|---|
| 0 | rule | W1C | raised by a rule (framing error, NACK, bad CRC, as the program decides) |
| 1 | overrun | W1C | an event was lost while the engine was busy |
| 2 | tx_ovf | W1C | TX FIFO pushed while full |
| 3 | tx_unf | W1C | a rule loaded from an empty TX FIFO |
| 4 | rx_ovf | W1C | a byte stored while the RX FIFO was full (the byte is dropped) |
| 7:5 | | | 0 |
| 8 | evt | W1C | the EVT flag |

Any of bits 4:0 drives `uo_out[2]`; bit 8 is `uo_out[1]`. Writing 0x11F
clears everything.

### CHAN_CFG (11)

| Bits | Field | Description |
|---|---|---|
| 7:0 | od | per channel 0 to 7: 1 open drain (drives low or releases), 0 push-pull |
| 15:8 | init_oe | per channel 0 to 7: driven after init |
| 28:16 | init_val | per pin index 0 to 12: the level after init |
| 31 | msb_first | the shift register shifts MSB first |

### MATCH (12)

| Bits | Field | Description |
|---|---|---|
| 7:0 | match | the byte to compare the shift register with |
| 15:8 | mask | the bits that take part; the `match` trigger is true when `((sr ^ match) & mask) == 0` |

### ID (13, read only)

`0x52464C58`, "RFLX" in ASCII. Read it first to check the host port.

### FILTER (14)

| Bits | Field | Description |
|---|---|---|
| 12:0 | filter | per pin index: 1 the input passes a glitch filter. A level counts once 4 samples in a row agree, so spikes of up to 3 cycles (50 ns at 60 MHz) are ignored; every edge arrives exactly 4 cycles later |

### Serial lane: LANE_CFG to CRC_VALUE (17 to 23)

| Register | Bits | Description |
|---|---|---|
| LANE_CFG | 1:0 | line code: 0 NRZ, 1 NRZI, 2 Manchester, 3 biphase mark |
| | 3:2 | stuffing: 0 none, 1 a 0 after N ones, 2 the complement after N equal bits, 3 as 1 plus HDLC flag detection on receive |
| | 6:4 | N (at most 5) |
| | 7 | LSB first |
| | 11:8 | transmit channel p |
| | 15:12 | transmit channel n (driven inverted, for differential lines) |
| | 16, 17 | p and n enabled |
| | 21:18 | receive pin |
| | 23:22 | end pattern: 0 none, 1 USB SE0 SE0 J, 2 six bit times at 1 |
| | 29:24 | CRC width |
| | 30 | CRC reflected |
| | 31 | CRC sent inverted |
| LANE_BIT | 15:0 | cycles per bit (per half bit for Manchester and biphase mark) |
| CRC_POLY | 31:0 | polynomial |
| CRC_INIT | 31:0 | initial value |
| CRC_RESIDUE | 31:0 | the receive CRC of a good frame (the `crc ok` trigger) |
| LANE_SYNC | 7:0 | sync byte |
| | 8 | receive hunts for the sync byte |
| | 12:9 | bytes at the start of a transmitted frame not covered by the CRC |
| | 15:13 | the same on receive |
| | 18:16 | bits in a frame's first byte (0 means 8) |
| | 19 | transmit check (CAN: bit read back) |
| | 20 | receive ends after a CAN frame |
| CRC_VALUE | 31:0 | RO: the receive CRC |

The lane drives its channels only while it transmits. Details and the
settings for USB, 10BASE-T, CAN, HDLC and USB-PD are in [lane.md](lane.md).

### Frame buffer: FBUF_ADDR to FBUF_RXCNT (24 to 28)

| Register | Bits | Description |
|---|---|---|
| FBUF_ADDR | 10:0 | the host pointer |
| FBUF_DATA | 7:0 | write: stores at the pointer and increments it. Read: the byte at the pointer, then increments it |
| FBUF_TX | 10:0 | base of the frame to transmit |
| | 22:11 | length in bytes |
| | 31 | 1: the lane transmits from the frame buffer instead of the TX FIFO. Writing the register rearms the frame |
| FBUF_RX | 10:0 | base for received bytes |
| | 31 | 1: the lane receives into the frame buffer instead of the RX FIFO. Writing the register clears FBUF_RXCNT |
| FBUF_RXCNT | 11:0 | RO: bytes received since FBUF_RX was written |

### START (29)

| Bits | Field | Access | Description |
|---|---|---|---|
| 5:0 | start | RW | the state that init starts from, so two programs can share the rule memory |
| 13:8 | link | RO | the link register: the return state of the last subroutine call |

### PASS (30)

Two pin-to-pin routes that copy an input straight to an output channel,
outside the rules.

| Bits | Field | Description |
|---|---|---|
| 3:0 | src0 | route 0: source pin index |
| 7:4 | dst0 | route 0: destination channel |
| 8 | en0 | route 0 on |
| 19:16 | src1 | route 1: source pin index |
| 23:20 | dst1 | route 1: destination channel |
| 24 | en1 | route 1 on |

Other bits are not stored.

### VERSION (31, read only)

| Bits | Description |
|---|---|
| 7:0 | revision: 2 |
| 8 | serial lane |
| 9 | frame buffer |
| 10 | pass-through |
| 11 | glitch filter |
| 12 | subroutines |
| 13 | timer scale |
| 14 | pin inversion |
| 15 | biphase mark line code |
| 16 | HDLC flags on lane receive |
| 17 | parity bit |
| 31:18 | 0 |

Value `0x0003FF02`. A host program checks a bit before it relies on the
feature.

### TIMER_SCALE (32)

| Bits | Field | Description |
|---|---|---|
| 3:0 | shift_a | timer A loaded from a constant counts `const << shift_a` cycles |
| 7:4 | shift_b | the same for timer B |
| 11:8 | shift_meas | the measured interval reads `cycles >> shift_meas` |

The compiler sets these from the program's units, so a program with long
timeouts still fits 16-bit constants. Programs that use it: `ir_nec_tx` and
`ir_nec_rx` (the 9 ms leader), `wiegand_rx` (25 ms end of frame), all on
timer A, and `modbus_rtu_rx` on timer B; the listing shows each scale.

### PIN_INV (33)

| Bits | Field | Description |
|---|---|---|
| 12:0 | inv_in | per pin index: the input is inverted before the synchronizer |
| 28:16 | inv_out | per pin index: the push-pull output is inverted at the pad (not open-drain channels) |

For inverted lines (RS-232 levels through one transistor, active-low
sensors, the other Manchester convention) without changing the program.
In a program it is `invert` on a pin; `programs/ir_nec_rx.rfx` uses it for
the active-low output of an IR receiver module.

## 7. Loading a program

The compiler (`python3 -m reflex_c build program.rfx`) writes the load as
`.bin` (frames for the host port) and `.json`. The sequence is:

1. CTRL = `0x10`: stop the engine, empty the FIFOs, clear the flags.
2. CHAN_CFG, FILTER, PASS, TIMER_SCALE, PIN_INV.
3. LANE_CFG, LANE_BIT, CRC_POLY, CRC_INIT, CRC_RESIDUE, LANE_SYNC (zeros if
   the program has no lane), then FBUF_TX = 0 and FBUF_RX = 0.
4. MATCH.
5. CONST_ADDR = 0, then CONST_DATA once per constant.
6. RULE_ADDR = 0, then RULE_DATA_LO and RULE_DATA_HI once per rule.
7. CTRL = `0x03`: run from the START state.

A new program can be loaded at any time the same way, without a reset.
Steps 2 to 6 write every register a program depends on: the lane
registers as zeros when the new program has no lane, and FBUF_TX and FBUF_RX
as 0, so the lane uses the FIFOs until the host points it at the frame
buffer again. Nothing from the previous program carries over. The one
exception is START, which belongs to the host: it picks one of two programs
that share the rule memory, and stays as the host left it.

## 8. Limits

- 64 states, 4 rules per state, 16 constants, 2 timers.
- One serial lane; its line codes, stuffing modes and CRCs are the ones in
  LANE_CFG. A line code outside them (8b/10b, for example) is not possible.
- The reaction time is 4 cycles and the engine is busy for 6 cycles after a
  state change, which sets the fastest edges a program can follow (section 3).
- The host port runs at up to clk / 8.
- Write CHAN_CFG (open drain), FILTER and LANE_CFG only while the engine
  is stopped. The chip does not block a write while it runs, but the
  4-cycle proof assumes these do not change under a running program. A
  load writes them after CTRL = SRST (section 7).
- Start a slot TX only with the lane idle (`docs/lane.md`): a frame still
  going out would take the slot's first bytes. The compiler does not check
  this.
