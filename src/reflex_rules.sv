/**************************************************************
* Filename: reflex_rules.sv
* Description: holds the current state's 4 rules and checks all
*              of them every cycle; the lowest index wins
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/21/2026
**************************************************************/

`default_nettype none

// Property blocks: on for the proofs (FORMAL) and for simulation with
// assertions (REFLEX_SVA, make sim-assert). A harden defines neither.
`ifdef FORMAL
`define REFLEX_PROPS
`elsif REFLEX_SVA
`define REFLEX_PROPS
`endif

module reflex_rules (
    input  wire         clk,
    input  wire         rst_n,

    input  wire  [63:0] mem_dout,
    input  wire  [3:0]  cache_we,

    input  wire         armed,
    input  wire  [32:0] seen,         // [12:0] rise, [25:13] fall, 26/27 timers, 28 go, 32:29 lane
    input  wire  [12:0] pin_sync,
    input  wire         run_a,
    input  wire         run_b,
    input  wire         cntz,
    input  wire         mtch,
    input  wire         txne,
    input  wire         tx_last,
    input  wire         par,          // parity bit (reflex_data)
    input  wire         lane_crc_ok,
    input  wire         lane_busy,

    output logic        fire,
    output logic [1:0]  fire_idx,
    output logic [63:15] act,         // action part of the rule being executed
    output logic [12:0] snap,         // pin levels when it matched
    output logic [32:0] keep          // events of rules that matched but lost priority

	`ifdef REFLEX_PROPS
	,
    output logic [63:0] f_cache0      // rule 0 of the current state, for proofs
	`endif

);

// Packed, not unpacked arrays: all four entries are read every cycle, so
// they are registers, not a memory (Yosys warned it had to convert them).
logic [3:0][63:0] cache;
logic [3:0]       hit;
logic [3:0][32:0] ev;

// Truth of every trigger source; one vector per event type
/* 0 = never
   1 = always
   2 = timer A
   3 = timer B 
   4 = cnt zero
   5 = host go
   6 = tx not empty
   7 = match
   8 = tx_last (the byte last loaded from the TX FIFO was tagged last)
   9..12 = lane events: TX done, RX byte, RX end, error
   13 = lane CRC correct, 14 = lane busy
   15 = parity bit (high: odd, low: even)
   16 to 28 = pins
*/
logic [31:0] v_rise, v_fall, v_high, v_low;
assign v_rise = {3'b000, seen[12:0], 3'b000, seen[32:29], 1'b0,
				1'b0, 1'b0, seen[28], 1'b0, seen[27], seen[26], 1'b1, 1'b0};
assign v_fall = {3'b000, seen[25:13], 8'h00, 6'b000000, 1'b1, 1'b0};
assign v_high = {3'b000, pin_sync, par, lane_busy, lane_crc_ok, 4'h0, tx_last, mtch, txne, 1'b0, cntz, ~run_b, ~run_a, 1'b1, 1'b0};
assign v_low  = {3'b000, ~pin_sync, ~par, ~lane_busy, ~lane_crc_ok, 4'h0, ~tx_last, ~mtch, ~txne, 1'b0, ~cntz, run_b, run_a, 1'b1, 1'b0};

// the latched event a rule's trigger consumes (bit layout of seen/pend)
function automatic logic [32:0] ev_rise(input logic [4:0] s);
	ev_rise = 33'd0;
	if (s == 5'd2) ev_rise[26] = 1'b1;
	if (s == 5'd3) ev_rise[27] = 1'b1;
	if (s == 5'd5) ev_rise[28] = 1'b1;
	if (s >= 5'd9 && s <= 5'd12) ev_rise[32:29] = 4'd1 << (s - 5'd9);
	if (s >= 5'd16 && s <= 5'd28) ev_rise[12:0] = 13'd1 << (s - 5'd16);
endfunction
function automatic logic [32:0] ev_fall(input logic [4:0] s);
	ev_fall = 33'd0;
	if (s >= 5'd16 && s <= 5'd28) ev_fall[25:13] = 13'd1 << (s - 5'd16);
endfunction

// qualifier levels: 0..12 = pins, 13 = cnt zero, 14 = match, 15 = tx not empty
logic [15:0] qv;
assign qv = {txne, mtch, cntz, pin_sync};

genvar r;
generate
for (r = 0; r < 4; r = r + 1) begin : g_rule
	logic [4:0] src;
	logic [1:0] evt;
	logic       qual_en;
	logic [3:0] qual_src;
	logic       qual_lvl;
	logic [1:0] tmr_cond;
	logic       t_src, t_qual, t_tmr;

	assign src      = cache[r][4:0];
	assign evt      = cache[r][6:5];
	assign qual_en  = cache[r][7];
	assign qual_src = cache[r][11:8];
	assign qual_lvl = cache[r][12];
	assign tmr_cond = cache[r][14:13];

	always_comb begin
	t_src = 1'b0;
	case (evt)
		2'd0: t_src = v_rise[src];
		2'd1: t_src = v_fall[src];
		2'd2: t_src = v_high[src];
		default: t_src = v_low[src];
	endcase
	end

	assign t_qual = ~qual_en | (qv[qual_src] == qual_lvl);

	always_comb begin
	t_tmr = 1'b1;
	case (tmr_cond)
		2'd1: t_tmr = ~run_a;
		2'd2: t_tmr = ~run_b;
		2'd3: t_tmr = run_a;
		default: t_tmr = 1'b1;
	endcase
	end

	assign hit[r] = armed & t_src & t_qual & t_tmr;
      // which latched event (if any) this rule's trigger consumes
      assign ev[r] = (evt == 2'd0) ? ev_rise(src) : (evt == 2'd1) ? ev_fall(src) : 33'd0;

	always_ff @(posedge clk) begin
	if (!rst_n) begin
		cache[r] <= 64'd0;
	end else if (cache_we[r]) begin
		cache[r] <= mem_dout;
	end
	end
end
endgenerate

assign fire = |hit;

// events of rules that matched this cycle but lost priority, minus the
// winner's own event: they stay pending (reflex_io) and are served next
assign keep = ((hit[0] && fire_idx != 2'd0 ? ev[0] : 33'd0)
             | (hit[1] && fire_idx != 2'd1 ? ev[1] : 33'd0)
             | (hit[2] && fire_idx != 2'd2 ? ev[2] : 33'd0)
             | (hit[3] && fire_idx != 2'd3 ? ev[3] : 33'd0)) & ~ev[fire_idx];

always_comb begin
fire_idx = 2'd3;
if (hit[0]) fire_idx = 2'd0;
else if (hit[1]) fire_idx = 2'd1;
else if (hit[2]) fire_idx = 2'd2;
end

// the winning rule's word (a whole element first: Icarus cannot part-select
// a packed array element picked by a variable index)
logic [63:0] win;
assign win = cache[fire_idx];
logic _unused_win;
assign _unused_win = &{1'b0, win[14:0]};   // the trigger fields, not executed

always_ff @(posedge clk) begin
if (!rst_n) begin
	act  <= 49'd0;
	snap <= 13'd0;
end else if (fire) begin
	act  <= win[63:15];
	snap <= pin_sync;
end
end

`ifdef REFLEX_PROPS
assign f_cache0 = cache[0];
// the matched rule, and only it, is what gets executed
logic        f_fire_q;
logic [63:0] f_word_q;
logic [12:0] f_pin_q;
always_ff @(posedge clk) begin
f_fire_q <= rst_n & fire;
f_word_q <= cache[fire_idx];
f_pin_q  <= pin_sync;
if (rst_n && f_fire_q) begin
	assert (act == f_word_q[63:15]);
	assert (snap == f_pin_q);
end
if (rst_n) begin
	assert (!fire || armed);            // nothing fires unless armed
	// priority: the lowest matching index wins
	if (hit[0]) assert (fire_idx == 2'd0);
	if (!hit[0] && hit[1]) assert (fire_idx == 2'd1);
	if (hit[3:0] == 4'b0100 || hit[3:0] == 4'b1100) assert (fire_idx == 2'd2);
	if (hit == 4'b1000) assert (fire_idx == 2'd3);
end
end
`endif

endmodule
