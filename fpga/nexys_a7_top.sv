/**************************************************************
* Filename: nexys_a7_top.sv
* Description: REFLEX on a Digilent Nexys A7-100T. The Tiny Tapeout
*              design (tt_um_supreetgulavani_reflex) runs unchanged at
*              60 MHz from an MMCM; the two SRAM macros are replaced by
*              fpga/sram_fpga.v; the host port is driven by the PC over
*              the board's USB-UART (fpga/uart_host_bridge.sv).
*
*   Pmod JA[4:0]  in[4:0]   (ui_in[7:3])      protocol inputs; with SW15
*                 up, in[4:0] come from slide switches SW4..SW0 instead
*   Pmod JB[4:0]  out[4:0]  (uo_out[7:3])     protocol outputs
*   Pmod JB[5]    EVT, JB[6] ERROR, JB[7] TDO (uo_out[1], [2], [0])
*   Pmod JC[7:0]  uio[7:0]                    bidirectional channels
*   LED[4:0] out[4:0], LED[5] EVT, LED[6] ERROR, LED[7] MMCM locked,
*   LED[15:8] uio[7:0] as seen at the pads
*   CPU_RESETN    reset (also held until the MMCM locks)
*
*   Pmod pin n of the XDC names (JA[0] = pin 1 ... JA[3] = pin 4,
*   JA[4] = pin 7 ... JA[7] = pin 10). 3.3 V logic: put a level shifter
*   or series resistors in front of anything that is not 3.3 V.
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/04/2026
**************************************************************/

`default_nettype none

module nexys_a7_top (
    input  wire        CLK100MHZ,
    input  wire        CPU_RESETN,
    input  wire        UART_TXD_IN,     // from the PC (FTDI TX)
    output wire        UART_RXD_OUT,    // to the PC (FTDI RX)
    input  wire [7:0]  JA,
    input  wire [4:0]  SW,              // slide switches SW4..SW0
    input  wire        SW15,            // up: in[4:0] from SW4..SW0, not JA
    output wire [7:0]  JB,
    inout  wire [7:0]  JC,
    output wire [15:0] LED
);

// ------------------------------------------------------------ clock
wire clk, locked;
`ifdef SIM
assign clk    = CLK100MHZ;              // the testbench supplies 60 MHz
assign locked = 1'b1;
`else
wire clkfb, clk_mmcm;
// 100 MHz x 9 = 900 MHz VCO, / 15 = 60 MHz
MMCME2_BASE #(
	.CLKIN1_PERIOD   (10.0),
	.CLKFBOUT_MULT_F (9.0),
	.CLKOUT0_DIVIDE_F(15.0),
	.DIVCLK_DIVIDE   (1)
) u_mmcm (
	.CLKIN1  (CLK100MHZ),
	.CLKFBIN (clkfb),
	.CLKFBOUT(clkfb),
	.CLKOUT0 (clk_mmcm),
	.LOCKED  (locked),
	.PWRDWN  (1'b0),
	.RST     (1'b0),
	.CLKFBOUTB(), .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(), .CLKOUT2(), .CLKOUT2B(),
	.CLKOUT3(), .CLKOUT3B(), .CLKOUT4(), .CLKOUT5(), .CLKOUT6()
);
BUFG u_bufg (.I(clk_mmcm), .O(clk));
`endif

// reset: held while the button is pressed or the MMCM is not locked,
// released synchronously
logic [3:0] rst_sh = 4'd0;
always_ff @(posedge clk or negedge locked) begin
	if (!locked)          rst_sh <= 4'd0;
	else if (!CPU_RESETN) rst_sh <= 4'd0;
	else                  rst_sh <= {rst_sh[2:0], 1'b1};
end
wire rst_n = rst_sh[3];

// ------------------------------------------------------------ host link
wire tck, tms, tdi;
wire [7:0] uo_out, uio_out, uio_oe, uio_in;
uart_host_bridge u_link (
	.clk  (clk),
	.rst_n(rst_n),
	.rxd  (UART_TXD_IN),
	.txd  (UART_RXD_OUT),
	.tck  (tck),
	.tms  (tms),
	.tdi  (tdi),
	.tdo  (uo_out[0])
);

// ------------------------------------------------------------ REFLEX
tt_um_supreetgulavani_reflex u_reflex (
	.ui_in  ({SW15 ? SW : JA[4:0], tdi, tms, tck}),
	.uo_out (uo_out),
	.uio_in (uio_in),
	.uio_out(uio_out),
	.uio_oe (uio_oe),
	.ena    (1'b1),
	.clk    (clk),
	.rst_n  (rst_n)
);

genvar i;
generate
for (i = 0; i < 8; i = i + 1) begin : g_uio
	assign JC[i]     = uio_oe[i] ? uio_out[i] : 1'bz;
	assign uio_in[i] = JC[i];
`ifdef SIM
	pullup u_pu (JC[i]);           // the XDC's PULLUP on the board
`endif
end
endgenerate

assign JB  = {uo_out[0], uo_out[2], uo_out[1], uo_out[7:3]};
assign LED = {uio_in, locked, uo_out[2], uo_out[1], uo_out[7:3]};

wire _unused = &{1'b0, JA[7:5]};

endmodule

`default_nettype wire
