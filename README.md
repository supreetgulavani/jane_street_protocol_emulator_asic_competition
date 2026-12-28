![gds](../../workflows/gds/badge.svg) ![docs](../../workflows/docs/badge.svg) ![test](../../workflows/test/badge.svg) ![fpga](../../workflows/fpga/badge.svg)

# REFLEX: a reactive rule engine for protocols

REFLEX is a chip that becomes whichever serial protocol you load into it. It
has no CPU, and each protocol is a program. It holds a table of rules of the
form *when this pin or timer event happens, do these pin, data and timer
actions, and go to that state*. It checks every rule of the current state in
parallel on every clock cycle. The time from a pin edge to the response on
another pin is therefore always the same: **4 clock cycles** (66.7 ns at
60 MHz). This is proven formally for every possible program. The rules
decide what happens on the wire and when; for the fast protocols, a serial
lane set up by the program does the bit-level work (line codes, bit
stuffing, CRC, HDLC flags, the USB end of packet).

The same silicon runs, among others, UART, SPI, I2C, 1-Wire, JTAG, SWD,
PS/2, CAN, low-speed USB, 10BASE-T Ethernet, HDLC, Modbus RTU and LIN. It
also runs a protocol invented for this project that no part of the design
was written for. New protocols are programs, written and loaded after the
chip is made.

- Process: IHP SG13CMOS5L, Tiny Tapeout, 8×4 tiles, 60 MHz
- Memories: two SRAM macros, one for the rules (64 states × 4 rules) and one
  for a 2 KB frame buffer
- Hardened: 22 084 standard cells, 41.2% of the area. Precheck (full DRC),
  LVS and routing pass; setup and hold timing are met at every corner, with
  0.19 ns of setup slack at the slow corner; the gate-level suite passes on
  the netlist. The flow's slew and capacitance warnings on the SRAM pins,
  and why they are left, are in [docs/hardening.md](docs/hardening.md).

## Why a rule engine

A protocol emulator has to be quick, exact and changeable:

- **Quick:** it must answer a bus in well under a microsecond.
- **Exact:** its timing must be predictable enough to meet a datasheet.
- **Changeable:** it must be reprogrammable after tape-out.

A small CPU is changeable but not exact: its response time depends on the
code path and on interrupts. Fixed protocol blocks are quick and exact but
cannot learn a new protocol.

A rule engine sits between the two. It reacts in a fixed number of cycles,
like hardware, and it is configured entirely by a program, like software.
Because the reaction time is fixed, the **compiler can check a protocol's
timing requirements before the program is loaded**. You write
`deadline 900ns` on a rule, and the compiler proves it against the worst
path into that state, or refuses the program and shows the path.

## A program

A UART transmitter, the whole program:

```text
clock 60MHz
bitorder lsb
const BIT = 115200 baud

pin tx = out[0] idle 1

state IDLE:
  on tx_ready: load_tx; cnt = 8; drive tx 0; timer A = BIT -> DATA
state DATA:
  on timer A: drive tx data; shift 1; cnt--; timer A = BIT -> DATA | cnt==0 -> STOP
state STOP:
  on timer A: drive tx 1; timer A = BIT -> DONE
state DONE:
  on timer A: event -> IDLE
```

`python3 -m reflex_c build programs/uart_tx.rfx` turns it into 64-bit rule
words. The output includes a listing with the computed timing of every rule.
Changing `115200` to `9600` or `1000000` is the only change between those
rates.

## How it works

```text
 pins ──► sync (2) ──► edge detect ──► 4 matchers ──► priority ──► action ──► pins
              ▲            │                ▲                        │
              │      sticky event           │                        ├─► timers A, B (31-bit)
              │        latches       current state's 4 rules         ├─► shift register, counter, parity
                                     (from the rule SRAM)            ├─► TX / RX FIFOs (8 bytes)
                                                                     └─► serial lane, frame buffer
```

| Clock edge | What happens |
|---|---|
| 1, 2 | two-flop synchronizer |
| 3 | edge detect; all 4 rules of the state are matched in parallel; the lowest index wins |
| 4 | the winning rule's actions reach the output flops |

Around that pipeline:

- **Timers:** two 31-bit cycle counters, loaded from 16-bit constants with a
  scale, so they run up to about 35 s and stay exact to the cycle. A timer
  expiring is an event like a pin edge.
- **Data path:** an 8-bit shift register with a bit counter, address match
  and a parity bit; an interval capture unit; 8-byte TX and RX FIFOs to the
  host.
- **Serial lane:** bit-level work for the fast protocols, without a rule per
  bit:
  - line codes: NRZ, NRZI, Manchester, biphase mark;
  - bit stuffing, and HDLC flags and aborts;
  - CRCs up to 32 bits;
  - sync hunt, and the USB end of packet.
- **Frame buffer:** 2 KB in the second SRAM, for frames longer than the
  FIFOs (Ethernet).
- **Pins:** 5 inputs, 5 outputs and 8 bidirectional channels. Open drain is
  enforced in hardware. There is an optional glitch filter per pin, and
  inversion at the pads.
- **Host port:** 3 wires in and 1 out (SPI mode 0). It loads programs,
  moves data and reads status. Register 31 (VERSION) lists the features
  this chip has, so a host program can check before it relies on one.

More detail: [docs/datasheet.md](docs/datasheet.md) (pins, timing, the host
port and every register), [docs/architecture.md](docs/architecture.md) (the engine's
contract), [docs/rules.md](docs/rules.md) (the rule word),
[docs/lane.md](docs/lane.md) (the serial lane and frame buffer),
[docs/compiler.md](docs/compiler.md) (the language and the timing checker).

Where each block sits on the chip (the 26c4e10 layout, drawn by
[scripts/module_map.py](scripts/module_map.py)). The placer puts the blocks
where their wires are shortest. The two SRAMs sit along the bottom edge and
the pins along the top left.

![The REFLEX layout, one panel per block](docs/module_map.png)

## Protocols

Every protocol program in [programs/](programs/) is tested in RTL simulation against
a bus model written separately from the specification. The reference model
runs in lockstep on every clock edge.

| Protocol | Programs | What is shown |
|---|---|---|
| UART | `uart_tx`, `uart_rx`, `uart_tx_8e1`, `uart_rx_8e1`, `uart_autobaud`, `uart_bitflip` | 9600 to 1 Mbaud from one constant, parity, auto-baud, a man-in-the-middle that flips bits on the wire |
| SPI | `spi_ctrl_cpha0/1`, `spi_target_cpha0/1` | controller and target in all four modes; target at 5 MHz |
| I2C | `i2c_ctrl_write`, `i2c_ctrl_read`, `i2c_target` | 100 and 400 kHz; clock stretching, arbitration loss, every UM10204 minimum met |
| 1-Wire | `onewire` | reset and presence, Read ROM |
| JTAG, SWD | `jtag_probe`, `swd_probe` | IDCODE, IR and DR scans; DPIDR read, WAIT and retry |
| PS/2 | `ps2_keyboard` | the keyboard side: scancodes, host commands with ACK, host inhibit |
| CAN 2.0A | `can_node` | arbitration, stuffing, CRC-15, ACK slot, at 500 kbit/s and 1 Mbit/s |
| USB low speed | `usb_device` | enumerates as a HID keyboard against an independent USB host model |
| 10BASE-T | `eth_10baset` | link pulses, frames of 64 to 1518 bytes at ±100 ppm, collisions and jam |
| HDLC | `hdlc_tx`, `hdlc_rx` | flags, stuffing, FCS; back-to-back frames, idle flags, aborts |
| Modbus RTU | `modbus_rtu_rx` | 8E1 frames ended by 3.5 characters of silence |
| LIN | `lin_slave` | break detection, protected-ID match, the response |
| DMX512, WS2812 | `dmx512`, `ws2812` | stage lighting and LED strips |
| IR NEC, Wiegand | `ir_nec_tx`, `ir_nec_rx`, `wiegand_rx` | a remote on a 38 kHz carrier, and its receiver behind an active-low IR module (pin inversion, scaled timer); a 26-bit card reader |
| MIDI | the UART programs at 31 250 baud | |
| BMC | `bmc_node` | a USB Power Delivery-style biphase-mark link |
| PULSEWIRE | `pulsewire` | a protocol invented for this project, run on unchanged RTL ([docs/pulsewire.md](docs/pulsewire.md)) |

[programs/bad/](programs/bad/) holds programs the compiler must refuse. One
is the I2C target clocked at 6 MHz instead of 60: the compiler shows the
path on which it would miss a 900 ns deadline.

## Verification

The full write-up, with the date and commit of every number, is
[docs/verification.md](docs/verification.md). In short, each layer is there
to catch what the others miss:

1. **Formal proofs (SymbiYosys, k-induction).**
   - **The 4-cycle reaction.** The proof replaces the rule memory with "any
     word on every read" and the host with free inputs, so it covers every
     program and every host.
   - **The serial lane:** CRC against a reference LFSR, stuffing, HDLC
     flags, the line codes.
   - **The frame buffer:** no lost or invented bytes; every host request
     served within 6 cycles.
2. **Mutation check.** 43 known bugs are injected one at a time. Each must
   break a proof with a real trace from reset. All 43 are caught. Building
   the proofs this way found five problems in the proofs themselves,
   including a first version that proved nothing.
3. **A cycle-accurate reference model** in Python runs beside the RTL in
   every test and must agree on every clock edge. Random programs are run
   against it in lockstep too, some of them built to keep the lane and the
   frame buffer busy.
4. **Bus models and timing checkers** for each protocol, written from the
   specification rather than from the RTL. They are the independent
   evidence, since the model and the RTL share an author.
5. **The compiler as a static timing checker**, as above.
6. **Gate level.** The cocotb suite runs on the post-route netlist in CI,
   with the IHP SRAM model.
7. **Code coverage.** Run under Verilator, the suite reaches 99.6% of the
   RTL's lines and 98.6% of its branches, after directed tests for what
   the first run missed; functional coverage, sampled
   from the reference model, hits 180 of 181 feature bins (the last cannot
   happen). What each misses is listed.
8. **sigrok's protocol decoders** (sigrok.org) read the same pins in 52
   tests of 16 protocols and must decode what each test sent or expected
   (`make sigrok`). Writing these checks found a bad CAN test frame and
   several limits of the decoders, which are listed.

The bug log keeps a score per layer. Most bugs were in programs, bus models
and the proofs. The frame buffer proof found the only two design errors in
the RTL; the lockstep model could not have found them, because it had the
same behaviour.

**Not covered:** analogue behaviour on real wires, and results on real
devices. The FPGA build runs ([fpga/](fpga/)), but board results are not
recorded yet.

## Limits

- **One protocol at a time.** One program is loaded at a time, and loading
  another replaces it: the load rewrites every register a program depends
  on. A program has 64 states of 4 rules, 16 constants and 2 timers; the
  largest here, the SWD probe, uses 41 of the 64 states. The program sits in
  SRAM, which does not survive deselecting the design on a Tiny Tapeout
  board, so load it after selecting the design.
- **Speed.** A rule that changes state keeps the engine busy for 6 cycles,
  one that stays for 1, so protocols that take a rule per bit top out at
  about 5 MHz SCLK for an SPI target and 6 Mbaud for a UART. Faster bits go
  through the serial lane: 10BASE-T's 10 Mbit/s Manchester runs there at
  3 cycles per half bit.
- **The line codes are a fixed set:** NRZ, NRZI, Manchester and biphase
  mark, with the stuffing and CRC modes in LANE_CFG. 8b/10b, 128b/130b,
  multi-level signalling and anything that needs a SerDes are out of reach.
  PCIe and CXL are the clearest case: 2.5 to 32 Gbit/s per lane, about a
  thousand times past the lane. Their management side is in reach: MCTP
  over SMBus runs on an I2C-class bus.
- **Clock.** A program names its clock; the compiler derives every timer
  from it and checks every deadline, so whether a protocol still fits at a
  lower clock is one compile away. 10BASE-T needs the full 60 MHz. Setup
  slack at the slow corner (1.08 V, 125 °C) is 0.19 ns, an fmax of
  60.7 MHz; 96 MHz at the typical corner.
- **Rules the host must keep,** which the chip does not enforce: the host
  port clock (TCK) at most clk/8; CHAN_CFG, FILTER and LANE_CFG written only
  while the engine is stopped; a slot TX started only with the lane idle
  ([docs/datasheet.md](docs/datasheet.md) section 8).
- **Pins and parts.** 5 inputs, 5 outputs and 8 bidirectional channels at
  the board's 3.3 V; no program here uses more than 7. Some protocols need
  parts on a Pmod: resistors for low-speed USB, magnetics and a comparator
  for 10BASE-T, a transceiver for CAN ([docs/info.md](docs/info.md)).
- **Area.** 41% of the 8×4 tiles holds cells; the rest is routing room. At
  a higher placement density the router failed on Metal3 over the SRAMs
  ([docs/hardening.md](docs/hardening.md)), so this tile size leaves no
  room for large hardware additions.

## Try it

The host port is `ui_in[0..2]` (TCK, TMS, TDI) and `uo_out[0]` (TDO).
[docs/info.md](docs/info.md) has the pinout and the steps:

1. Run the clock at 60 MHz.
2. Read register 13: it returns `0x52464C58` ("RFLX").
3. Compile a program and send the `.bin` file, 5 bytes per frame. The last
   frame starts it.
4. `EVT` (`uo_out[1]`) and `ERROR` (`uo_out[2]`) tell the host when to look.

The design also runs unchanged on a Nexys A7-100T, driven from a PC over
USB-UART ([fpga/README.md](fpga/README.md)).

## Run it

    pip install -r test/requirements.txt      # cocotb, pytest; plus iverilog, verilator, yosys
    make lint
    make compiler        # compiler + reference model tests
    make prog            # compile programs/*.rfx into build/ (hex, bin, listing, json)
    make sim             # full RTL suite
    make smoke           # plain-Verilog smoke test: Icarus only, no Python, seconds
    make synth           # Yosys check and cell counts
    make formal          # SymbiYosys + Yices: the proofs
    make mutate          # deliberate bugs the proofs must catch
    make random          # constrained-random programs in lockstep (SEEDS=40 CYCLES=20000)
    make coverage        # the RTL suite under Verilator with code coverage
    make verify          # all of the above except mutate, in order, with a summary

See a program refused:

    cd compiler && python3 -m reflex_c build ../programs/bad/i2c_target_slow_clock.rfx

## Repository

| Path | What |
|---|---|
| [src/](src/) | RTL (SystemVerilog), top `tt_um_supreetgulavani_reflex` |
| [compiler/](compiler/) | the `.rfx` compiler and the reference model (pure Python) |
| [programs/](programs/) | protocol programs |
| [test/](test/) | cocotb tests, bus models, the smoke test |
| [formal/](formal/) | proofs and the mutation runner |
| [fpga/](fpga/) | Nexys A7 build and the PC link |
| [scripts/](scripts/) | helper scripts, the module map among them |
| [docs/](docs/) | datasheet, architecture, rules, lane, compiler, verification, hardening |

## How it was built

AI tools were used in writing this project. [docs/ai_tools.md](docs/ai_tools.md)
describes how, and what was checked by hand.

## License

Apache-2.0, see [LICENSE](LICENSE).
