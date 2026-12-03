/*
 * Black-box declarations of the IHP SRAM macros RM_IHPSG13_1P_256x64_c2_bm_bist
 * (rule memory) and RM_IHPSG13_1P_1024x8_c2_bm_bist (frame buffer),
 * for synthesis and linting. The layout comes from the PDK (MACROS in
 * src/config.json). Simulation uses IHP's behavioural model in
 * test/sram_model instead, so this file is skipped when SIM is defined.
 *
 * Adapted from TinyTapeout/ttihp-cmos5l-sram-example (Apache-2.0,
 * (c) 2026 Tiny Tapeout B.V.); port list from the IHP-Open-PDK model.
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

`ifndef SIM
/* verilator lint_off UNDRIVEN */
/* verilator lint_off UNUSEDSIGNAL */
(* blackbox *)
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
endmodule

// the frame buffer (src/reflex_frame.sv)
(* blackbox *)
module RM_IHPSG13_1P_1024x8_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [9:0]  A_ADDR,
    input  wire [7:0]  A_DIN,
    input  wire        A_DLY,
    output wire [7:0]  A_DOUT,
    input  wire [7:0]  A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [9:0]  A_BIST_ADDR,
    input  wire [7:0]  A_BIST_DIN,
    input  wire [7:0]  A_BIST_BM
);
endmodule
/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on UNDRIVEN */
`endif
