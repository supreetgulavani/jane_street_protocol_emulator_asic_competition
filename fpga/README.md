# REFLEX on the Nexys A7-100T

The Tiny Tapeout design runs unchanged on a Digilent Nexys A7-100T at 60 MHz.
Only three things are FPGA-specific:

| File | What it is |
|---|---|
| `nexys_a7_top.sv` | board top: MMCM 100 → 60 MHz, reset, the 24 TT pins on Pmods JA/JB/JC, LEDs |
| `sram_fpga.v` | stand-in for the IHP SRAM macro (both instances): same ports and behaviour as IHP's model, 64 one-bit LUT RAMs so the bit mask works |
| `uart_host_bridge.sv` | drives the 3-pin host port (TCK/TMS/TDI, TDO back) from the PC over the board's USB-UART, 3 Mbaud |

`reflex_link.py` is the PC side: it sends the same host-port frames that
`test/bench.py` drives in simulation.

## Pins

| Pmod | Pins 1–4, 7–10 (`JA[0]`…`JA[7]`) |
|---|---|
| JA | `in[4:0]` on JA[4:0] (inputs) |
| JB | `out[4:0]` on JB[4:0]; JB[5] EVT, JB[6] ERROR, JB[7] TDO |
| JC | `uio[7:0]` (bidirectional; weak pull-ups on) |

LEDs 4..0 show `out`, LED5 EVT, LED6 ERROR, LED7 the MMCM lock, LEDs 15..8
the `uio` pads (lit when idle: the pull-ups). All Pmod pins are 3.3 V.

**No wires:** with SW15 up, `in[4:0]` come from slide switches SW4..SW0
instead of JA. `programs/board_switches.rfx` is the demo for it.

## Check it in simulation first

    make -C fpga/sim

Runs the whole board path under Icarus (the MMCM skipped): the PC's frames
from `reflex_link.py` over the UART, the bridge, REFLEX, the FPGA SRAM. It
reads the ID, writes and reads a register, loads a program and reads a rule
word back from the SRAM, checks pass-through from JA[0] to JB[0] and EVT.

## Build the bitstream (Vivado 2024.2, Windows)

Vivado runs on the Windows side. From PowerShell, in a copy of the repository
on a Windows drive (Vivado is unreliable on `\\wsl.localhost` paths):

    C:\Xilinx\Vivado\2024.2\bin\vivado.bat -mode batch -source fpga\build.tcl

The bitstream and the timing and utilisation reports land in `fpga\out\`; the
last line printed is the worst setup slack at 60 MHz.

## Program the board and talk to it

Program `fpga\out\reflex_nexys_a7.bit` with the Vivado Hardware Manager (or
`openFPGALoader -b nexys_a7_100 fpga/out/reflex_nexys_a7.bit`). Then, with
`pip install pyserial`, on Windows (the board's second COM port):

    python fpga\reflex_link.py --port COM5 id
    python fpga\reflex_link.py --port COM5 load programs\uart_bitflip.rfx
    python fpga\reflex_link.py --port COM5 go
    python fpga\reflex_link.py --port COM5 status

`id` must print `0x52464c58 (REFLEX)`. LED7 on means the clock is running.

## Demos

**Switches, no wires.** SW15 up, then:

    python fpga\reflex_link.py --port COM5 load programs\board_switches.rfx

| Do | See |
|---|---|
| SW0 up/down | LD0 follows it: pass-through, the pin copied by the synchronizer |
| SW1 up/down | LD1 follows it, through the rules (a rise rule, a fall rule) |
| SW2 up | LD2 blinks at 2 Hz: a 1 ms timer counted 250 times per half |
| SW3 up | LD5 (EVT) lights; `status` shows `evt 1` |

**UART bit flip.** A 3.3 V USB-UART adapter: its TX to JA pin 1, its RX to
JB pin 1, GND to a Pmod GND (SW15 down). Load `programs\uart_bitflip.rfx`,
`go`, and type `ARFLX!` in a terminal at 115200 baud: it comes back `ARFLP!`
(data bit 3 of the 5th byte flipped). `go` again to repeat.
