# Sample testbench for a Tiny Tapeout project

This is a sample testbench for a Tiny Tapeout project. It uses [cocotb](https://docs.cocotb.org/en/stable/) to drive the DUT and check the outputs.
See below to get started or for more information, check the [website](https://tinytapeout.com/hdl/testing/).

## Setting up

1. Edit [Makefile](Makefile) and modify `PROJECT_SOURCES` to point to your Verilog files.
2. Edit [tb.v](tb.v) and replace `tt_um_example` with your module name.

## How to run

To run the RTL simulation:

```sh
make -B
```

To run gatelevel simulation, first harden your project and copy `../runs/wokwi/results/final/verilog/gl/{your_module_name}.v` to `gate_level_netlist.v`.

Then run:

```sh
make -B GATES=yes
```

If you wish to save the waveform in VCD format instead of FST format, edit tb.v to use `$dumpfile("tb.vcd");` and then run:

```sh
make -B FST=
```

This will generate `tb.vcd` instead of `tb.fst`.

## How to view the waveform file

Using GTKWave

```sh
gtkwave tb.fst tb.gtkw
```

Using Surfer

```sh
surfer tb.fst
```
# REFLEX tests

    make                                   # whole RTL suite (about 3 minutes)
    make COCOTB_TEST_MODULES=test_i2c      # one module
    make COCOTB_TEST_MODULES=test_random REFLEX_SEEDS=40 REFLEX_RANDOM_CYCLES=20000
    make GATES=yes                         # gate level: needs gate_level_netlist.v and PDK_ROOT
    make MEM=behav                         # RTL with the flop memory instead of the IHP SRAM macro model (faster)
    REFLEX_LOCKSTEP=0 make                 # without the reference-model comparison

| File | What it tests |
|---|---|
| `test_core.py` | the engine's own claims: 4-cycle latency, fetch window, lost-event reporting, priority, open-drain enforcement, FIFO errors, halt/step, host registers |
| `test_uart.py` | UART TX at 3 rates, RX, 3% tolerance, framing error, auto-baud |
| `test_spi.py` | SPI controller and target, modes 0 to 3, maximum SCLK |
| `test_lane.py` | serial lane: USB-style (NRZI, stuffing, CRC16, EOP), Ethernet-style (Manchester at 3 cycles per half-bit, SFD hunt, CRC32 FCS) and CAN-style (open drain, equal-bit stuffing, CRC15) frames, each looped back and decoded independently |
| `test_usb.py` | USB low-speed device: enumeration as a HID keyboard against an independent USB host, key reports, SET_REPORT, bad CRC, lost ACK, minimum inter-packet gap |
| `test_eth.py` | 10BASE-T: link pulses and link integrity (up, down after the loss time, up again), frames sent (preamble, FCS, TP_IDL) and received (±100 ppm, 5 ns jitter, bad FCS, short preamble, back to back, 1518 bytes, too long) against an independent link partner, deferral to carrier, collision and jam |
| `test_frame.py` | frame buffer: host access with wrap-around, rule ops, a minimum-size Ethernet frame sent from and received into the buffer, rule-chosen slots, a plain TX right after a slot TX and after its frame (bugs 19 and 20 in `docs/verification.md`) |
| `test_stream.py` | streaming host frames (TX, RX, duplex), `tx_full` on TDO, the `last` tag; SPI controller waiting for `last` with a stalled host; 24 bytes at 3.57 MHz in one frame |
| `test_i2c.py` | I2C controller (write, read, 100/400 kHz, stretching, NACK, arbitration) and target |
| `test_onewire.py` | 1-Wire reset/presence, write and read slots |
| `test_pulsewire.py` | the invented protocol at three bit periods |
| `test_random.py` | random rule words + random pins + random host traffic, in lockstep |
| `smoke/tb_smoke.v` | plain Verilog, no cocotb (`make smoke` from the repository root): ID register, 20 edges each answered in exactly 4 clock edges, two UART bytes at 115200 baud decoded off the pin. Programs come as committed CSR images from `smoke/gen.py`; `make compiler` checks they are up to date |

`bench.py` is shared: clock, reset, the host-port driver, program loading
through the pins, and the lockstep monitor that compares every output pin
with the reference model on every clock edge of every test.

`models/` holds the other end of each bus, written from the protocol
specifications. `../checkers/` holds the timing checkers.

`tb.v` models the 8 `uio` lines as wired-AND with pull-ups and passes inputs
through one falling-edge register so simulation has no races at the clock
edge. That register makes simulated input-to-output delays up to half a
clock period (10 ns) longer than the chip's.
