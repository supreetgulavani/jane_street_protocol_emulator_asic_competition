/**************************************************************
* Filename: reflex_mem.sv
* Description: 256 x 64 rule memory: a simulation model or the
*              IHP SRAM macro
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/05/2026
**************************************************************/

`default_nettype none

module reflex_mem (
    input  wire         clk,
    input  wire         ren,
    input  wire         wen,
    input  wire  [7:0]  addr,
    input  wire  [63:0] din,
    output logic [63:0] dout
);

// Which memory is built:
//   FORMAL            "any 64-bit word on every read", for the proofs
//   REFLEX_BEHAV_MEM  behavioural flop memory (make sim MEM=behav), faster
//                     simulation, same read/write behaviour as the macro
//   neither           the IHP macro RM_IHPSG13_1P_256x64_c2_bm_bist. This is
//                     the default so that the harden, which defines nothing,
//                     always gets the macro and never 16k flip-flops.
//                     src/sram_bb.v declares it for synthesis and lint;
//                     test/sram_model has IHP's model for simulation.

`ifdef FORMAL

  // Proofs must hold for every possible program, so the memory is replaced
  // by "any 64-bit word on every read". Whatever is proven here is proven
  // for all rule memory contents at once.
  (* anyseq *) logic [63:0] f_any_word;
  always_ff @(posedge clk) begin
    if (ren && !wen) dout <= f_any_word;
  end
  logic _unused;
  assign _unused = &{1'b0, addr, din};

`elsif REFLEX_BEHAV_MEM

  logic [63:0] mem[0:255];

  always_ff @(posedge clk) begin
    if (wen) begin
      mem[addr] <= din;
    end else if (ren) begin
      dout <= mem[addr];
    end
  end

`else

RM_IHPSG13_1P_256x64_c2_bm_bist u_sram (
	.A_CLK      (clk),
	.A_MEN      (ren | wen),
	.A_WEN      (wen),
	.A_REN      (ren & ~wen),
	.A_ADDR     (addr),
	.A_DIN      (din),
	.A_DLY      (1'b1),
	.A_DOUT     (dout),
	.A_BM       ({64{1'b1}}),
	.A_BIST_CLK (1'b0),
	.A_BIST_EN  (1'b0),
	.A_BIST_MEN (1'b0),
	.A_BIST_WEN (1'b0),
	.A_BIST_REN (1'b0),
	.A_BIST_ADDR(8'd0),
	.A_BIST_DIN (64'd0),
	.A_BIST_BM  (64'd0)
);

`endif

endmodule
