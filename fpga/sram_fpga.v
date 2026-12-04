/**************************************************************
* Filename: sram_fpga.v
* Description: FPGA stand-in for the IHP SRAM macro
*              RM_IHPSG13_1P_256x64_c2_bm_bist (both instances: the rule
*              memory and the frame buffer). Same ports, and the same
*              behaviour as IHP's model (test/sram_model): a write on
*              MEN & WEN under the bit mask BM, a read on MEN & REN into an
*              output register that otherwise holds, write-through when REN
*              is set during a write. 64 one-bit distributed RAMs, so every
*              bit has its own write enable. The BIST port and A_DLY are
*              ignored, as REFLEX ties them off. Contents start at 0 (the
*              ASIC macro starts undefined; programs never rely on either).
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/04/2026
**************************************************************/

`default_nettype none

module RM_IHPSG13_1P_256x64_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [7:0]  A_ADDR,
    input  wire [63:0] A_DIN,
    input  wire        A_DLY,
    output wire [63:0] A_DOUT,
    input  wire [63:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [7:0]  A_BIST_ADDR,
    input  wire [63:0] A_BIST_DIN,
    input  wire [63:0] A_BIST_BM
);

genvar i;
generate
for (i = 0; i < 64; i = i + 1) begin : g_bit
	(* ram_style = "distributed" *) reg mem [0:255];
	reg q;
	integer k;
	initial begin
		for (k = 0; k < 256; k = k + 1) mem[k] = 1'b0;
		q = 1'b0;
	end
	wire we = A_MEN & A_WEN & A_BM[i];
	always @(posedge A_CLK) begin
		if (we) mem[A_ADDR] <= A_DIN[i];
		if (A_MEN & A_WEN) begin
			if (A_REN) q <= A_BM[i] ? A_DIN[i] : mem[A_ADDR];
		end else if (A_MEN & A_REN) begin
			q <= mem[A_ADDR];
		end
	end
	assign A_DOUT[i] = q;
end
endgenerate

wire _unused = &{1'b0, A_DLY, A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN,
                 A_BIST_REN, A_BIST_ADDR, A_BIST_DIN, A_BIST_BM};

endmodule

`default_nettype wire
