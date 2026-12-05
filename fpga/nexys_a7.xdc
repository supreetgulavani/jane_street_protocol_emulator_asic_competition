## REFLEX on the Digilent Nexys A7-100T (xc7a100tcsg324-1).
## Pin numbers from Digilent's Nexys-A7-100T-Master.xdc; check against your
## board revision before wiring anything to the Pmods.

## 100 MHz oscillator (the MMCM derives 60 MHz from it)
set_property -dict { PACKAGE_PIN E3  IOSTANDARD LVCMOS33 } [get_ports CLK100MHZ]
create_clock -name sys_clk -period 10.000 [get_ports CLK100MHZ]

## reset button (active low)
set_property -dict { PACKAGE_PIN C12 IOSTANDARD LVCMOS33 } [get_ports CPU_RESETN]

## USB-UART (names from the board's point of view, as in Digilent's file)
set_property -dict { PACKAGE_PIN C4  IOSTANDARD LVCMOS33 } [get_ports UART_TXD_IN]
set_property -dict { PACKAGE_PIN D4  IOSTANDARD LVCMOS33 } [get_ports UART_RXD_OUT]

## Pmod JA: in[4:0] on JA[4:0]
set_property -dict { PACKAGE_PIN C17 IOSTANDARD LVCMOS33 } [get_ports {JA[0]}]
set_property -dict { PACKAGE_PIN D18 IOSTANDARD LVCMOS33 } [get_ports {JA[1]}]
set_property -dict { PACKAGE_PIN E18 IOSTANDARD LVCMOS33 } [get_ports {JA[2]}]
set_property -dict { PACKAGE_PIN G17 IOSTANDARD LVCMOS33 } [get_ports {JA[3]}]
set_property -dict { PACKAGE_PIN D17 IOSTANDARD LVCMOS33 } [get_ports {JA[4]}]
set_property -dict { PACKAGE_PIN E17 IOSTANDARD LVCMOS33 } [get_ports {JA[5]}]
set_property -dict { PACKAGE_PIN F18 IOSTANDARD LVCMOS33 } [get_ports {JA[6]}]
set_property -dict { PACKAGE_PIN G18 IOSTANDARD LVCMOS33 } [get_ports {JA[7]}]

## slide switches: SW15 up feeds in[4:0] from SW4..SW0 instead of JA
set_property -dict { PACKAGE_PIN J15 IOSTANDARD LVCMOS33 } [get_ports {SW[0]}]
set_property -dict { PACKAGE_PIN L16 IOSTANDARD LVCMOS33 } [get_ports {SW[1]}]
set_property -dict { PACKAGE_PIN M13 IOSTANDARD LVCMOS33 } [get_ports {SW[2]}]
set_property -dict { PACKAGE_PIN R15 IOSTANDARD LVCMOS33 } [get_ports {SW[3]}]
set_property -dict { PACKAGE_PIN R17 IOSTANDARD LVCMOS33 } [get_ports {SW[4]}]
set_property -dict { PACKAGE_PIN V10 IOSTANDARD LVCMOS33 } [get_ports SW15]

## Pmod JB: out[4:0], EVT, ERROR, TDO
set_property -dict { PACKAGE_PIN D14 IOSTANDARD LVCMOS33 } [get_ports {JB[0]}]
set_property -dict { PACKAGE_PIN F16 IOSTANDARD LVCMOS33 } [get_ports {JB[1]}]
set_property -dict { PACKAGE_PIN G16 IOSTANDARD LVCMOS33 } [get_ports {JB[2]}]
set_property -dict { PACKAGE_PIN H14 IOSTANDARD LVCMOS33 } [get_ports {JB[3]}]
set_property -dict { PACKAGE_PIN E16 IOSTANDARD LVCMOS33 } [get_ports {JB[4]}]
set_property -dict { PACKAGE_PIN F13 IOSTANDARD LVCMOS33 } [get_ports {JB[5]}]
set_property -dict { PACKAGE_PIN G13 IOSTANDARD LVCMOS33 } [get_ports {JB[6]}]
set_property -dict { PACKAGE_PIN H16 IOSTANDARD LVCMOS33 } [get_ports {JB[7]}]

## Pmod JC: uio[7:0]. A weak pull-up keeps an open-drain bus (I2C, 1-Wire)
## idle high on the bench; real buses should have their own pull-ups.
set_property -dict { PACKAGE_PIN K1  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[0]}]
set_property -dict { PACKAGE_PIN F6  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[1]}]
set_property -dict { PACKAGE_PIN J2  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[2]}]
set_property -dict { PACKAGE_PIN G6  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[3]}]
set_property -dict { PACKAGE_PIN E7  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[4]}]
set_property -dict { PACKAGE_PIN J3  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[5]}]
set_property -dict { PACKAGE_PIN J4  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[6]}]
set_property -dict { PACKAGE_PIN E6  IOSTANDARD LVCMOS33 PULLUP TRUE } [get_ports {JC[7]}]

## LEDs
set_property -dict { PACKAGE_PIN H17 IOSTANDARD LVCMOS33 } [get_ports {LED[0]}]
set_property -dict { PACKAGE_PIN K15 IOSTANDARD LVCMOS33 } [get_ports {LED[1]}]
set_property -dict { PACKAGE_PIN J13 IOSTANDARD LVCMOS33 } [get_ports {LED[2]}]
set_property -dict { PACKAGE_PIN N14 IOSTANDARD LVCMOS33 } [get_ports {LED[3]}]
set_property -dict { PACKAGE_PIN R18 IOSTANDARD LVCMOS33 } [get_ports {LED[4]}]
set_property -dict { PACKAGE_PIN V17 IOSTANDARD LVCMOS33 } [get_ports {LED[5]}]
set_property -dict { PACKAGE_PIN U17 IOSTANDARD LVCMOS33 } [get_ports {LED[6]}]
set_property -dict { PACKAGE_PIN U16 IOSTANDARD LVCMOS33 } [get_ports {LED[7]}]
set_property -dict { PACKAGE_PIN V16 IOSTANDARD LVCMOS33 } [get_ports {LED[8]}]
set_property -dict { PACKAGE_PIN T15 IOSTANDARD LVCMOS33 } [get_ports {LED[9]}]
set_property -dict { PACKAGE_PIN U14 IOSTANDARD LVCMOS33 } [get_ports {LED[10]}]
set_property -dict { PACKAGE_PIN T16 IOSTANDARD LVCMOS33 } [get_ports {LED[11]}]
set_property -dict { PACKAGE_PIN V15 IOSTANDARD LVCMOS33 } [get_ports {LED[12]}]
set_property -dict { PACKAGE_PIN V14 IOSTANDARD LVCMOS33 } [get_ports {LED[13]}]
set_property -dict { PACKAGE_PIN V12 IOSTANDARD LVCMOS33 } [get_ports {LED[14]}]
set_property -dict { PACKAGE_PIN V11 IOSTANDARD LVCMOS33 } [get_ports {LED[15]}]

## The Pmod pins, the UART and the button are asynchronous to the 60 MHz
## clock: REFLEX and the bridge synchronize every input, and the outputs
## have no timing relation to any external clock.
set_false_path -from [get_ports {JA[*] JC[*] SW[*] SW15 UART_TXD_IN CPU_RESETN}]
set_false_path -to   [get_ports {JB[*] JC[*] LED[*] UART_RXD_OUT}]

set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property CFGBVS VCCO [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
