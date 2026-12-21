<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->
## How it works

REFLEX is a reactive rule engine for serial protocols. Instead of a CPU that
runs instructions or a fixed set of protocol blocks, it holds a small table
of rules. Each rule says: *when this pin or timer event happens (and this
condition holds), do these pin, data and timer actions, and go to that
state.* All rules of the current state are checked in parallel on every
clock cycle, so the time from a pin edge to the response on another pin is
always the same: 4 clock cycles (66.7 ns at 60 MHz).

A protocol is a rule program, written in a small language with real units
(`115200 baud`, `4.7us`) and compiled to 64-bit rule words. Because the
hardware's reaction time is fixed, the compiler can check the protocol's
timing requirements before anything is loaded. UART (with auto-baud), SPI
controller and target in all four modes, I2C controller and target, 1-Wire,
JTAG and SWD debug probes, a PS/2 keyboard, a CAN node, a low-speed USB
device (a HID keyboard), 10BASE-T Ethernet and a made-up
pulse-width protocol are all just
programs for the same chip.

Up to 64 states × 4 rules live in an SRAM macro. Two timers (31-bit cycle
counters loaded from 16-bit constants with a per-timer scale, so up to
about 35 s and still exact to the cycle), an interval capture unit, an
8-bit shift register with counter and address match, and two 8-byte FIFOs
do the rest. Beside the rules, a serial lane does bit-level work for the
fast protocols (NRZ, NRZI, Manchester and biphase-mark line codes, bit
stuffing, HDLC flag and abort recognition, CRCs up to 32 bits, sync hunt)
and a 2 KB frame buffer, in a second SRAM macro, holds frames longer than
the FIFOs. A parity bit follows the bits the rules shift in or out, so
programs check or send even or odd parity (UART 8E1, Modbus RTU). Pins can be
inverted at the pads (PIN_INV), and register 31 (VERSION) tells a host
which features the chip has.

## How to test

The host port is on `ui_in[0..2]` (TCK, TMS, TDI) and `uo_out[0]` (TDO). It
speaks SPI mode 0 with TMS as active-low chip select, 40 bits per frame,
MSB first, TCK at most 1/8 of the system clock:

- write: `1`, 7-bit register address, 32-bit data
- read: `0`, 7-bit register address, then 32 clocks to read the data on TDO

1. Run the system clock at 60 MHz. The example programs are compiled for 60 MHz; for another clock, change their `clock` line and recompile, since timing is counted in cycles.
2. Read register 13: it returns `0x52464C58` ("RFLX").
3. Compile a program, for example `python3 -m reflex_c build programs/uart_tx.rfx`,
   and send the resulting `.bin` file five bytes per frame. The last frame
   starts the program.
4. For `uart_tx`: write a byte to register 7 (TX FIFO). It appears on
   `uo_out[3]` as 115200 baud 8N1, and `uo_out[1]` (EVT) goes high when done.

`uo_out[2]` (ERROR) goes high on a framing error, NACK, FIFO overflow or
underflow, or a lost event; read register 10 for the cause, write it to clear.

The program lives in on-chip memory that does not survive deselecting the
design: load it again after the design is selected.

## External hardware

The simple protocols need nothing beyond what they always need: pull-ups
on open-drain lines (I2C, 1-Wire), and a USB-UART adapter, an I2C EEPROM,
an SPI flash or a 1-Wire sensor to talk to. The demo board's RP2350 can be
the host. The board's I/O is 3.3 V; anything else goes on a Pmod:

- low-speed USB: a 1.5 kΩ pull-up on D- (the device side) and series
  resistors on D+ and D-;
- 10BASE-T: magnetics, and a comparator for the receive pair;
- CAN: a transceiver.

10BASE-T allows ±100 ppm of clock error; the demo board's clock measured
+92 ppm, so use a crystal oscillator for Ethernet.
