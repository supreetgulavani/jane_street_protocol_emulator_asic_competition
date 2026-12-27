/**************************************************************
* Filename: reflex_data.sv
* Description: the data path: 8-bit shift register, counter,
*              address match, parity bit, 8-byte TX and RX FIFOs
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

module reflex_data (
	input  wire         clk,
    input  wire         rst_n,

    input  wire         init,
    input  wire         srst,
    input  wire         exec,
    input  wire  [2:0]  data_op,
    input  wire  [3:0]  smp_src,
    input  wire  [1:0]  cnt_op,
    input  wire  [1:0]  alt_cond,
    input  wire  [12:0] snap,
    input  wire  [7:0]  cval,         // low byte of const[const_idx]
    input  wire  [7:0]  meas,         // low byte of the measured interval

    input  wire         cfg_msb_first,
    input  wire  [7:0]  cfg_match,
    input  wire  [7:0]  cfg_mask,

    // host side of the FIFOs
    input  wire         tx_push,
    input  wire  [8:0]  tx_wdata,     // {last, byte}
    input  wire         rx_pop,
    // the serial lane's side of the FIFOs. While the lane transmits from the
    // TX FIFO (or receives into the RX FIFO), rules must not load_tx / xchg
    // (store_rx): the lane has priority and the rule's access is dropped.
    input  wire         lane_pop,
    input  wire         lane_push,
    input  wire  [7:0]  lane_byte,
    output logic [8:0]  tx_head,      // the TX FIFO's oldest entry {last, byte}
    // frame buffer: a load_mem returns its byte into sr one cycle later
    // (never an EXEC cycle), and store_mem writes sr_n
    input  wire         mem_load,
    input  wire  [7:0]  mem_data,
    output logic [7:0]  sr_next,
    output logic [9:0]  rx_rdata,     // {valid, last, byte}

    output logic        bit_pre,
    output logic        bit_post,
    output logic        bit_smp,
    output logic        alt,          // take the branch: next | 1

    output logic        cntz,
    output logic        mtch,
    output logic        txne,
    output logic        tx_last,      // the byte last loaded from the TX FIFO was tagged last
    output logic        par,          // parity of the bits shifted since the last counter load
    output logic [7:0]  sr,
    output logic [7:0]  cnt,
    output logic        tx_empty,
    output logic        tx_full,
    output logic        rx_empty,
    output logic        rx_full,

    output logic        err_tx_ovf,
    output logic        err_tx_unf,
    output logic        err_rx_ovf
);

localparam logic [2:0] D_SHIFT = 3'd1, D_LOAD_TX = 3'd2, D_STORE_RX = 3'd3, D_XCHG = 3'd4,
						D_STORE_RX_LAST = 3'd7,
						D_LOAD_CONST = 3'd5, D_LOAD_MEAS = 3'd6;
localparam logic [1:0] C_DEC = 2'd1, C_LOAD8 = 2'd2, C_LOAD_CONST = 2'd3;
localparam logic [1:0] A_CNTZ = 2'd1, A_SAMPLE = 2'd2, A_MATCH = 2'd3;

// FIFOs
// FIFO entries are {last, byte}: 'last' marks the end of a message, so a
// program can tell "the host is slow" (FIFO empty) from "the message is over"
logic [8:0] tx_mem[0:7];
logic [8:0] rx_mem[0:7];
logic [2:0] tx_wp, tx_rp, rx_wp, rx_rp;
logic [3:0] tx_cnt, rx_cnt;
logic       last_q, last_n, rx_last;

assign tx_empty = (tx_cnt == 4'd0);
assign tx_full  = (tx_cnt == 4'd8);
assign rx_empty = (rx_cnt == 4'd0);
assign rx_full  = (rx_cnt == 4'd8);
assign tx_head  = tx_mem[tx_rp];
assign rx_rdata = rx_empty ? 10'd0 : {1'b1, rx_mem[rx_rp]};
assign tx_last  = last_q;
assign txne     = ~tx_empty;

// sample bit
assign bit_pre = cfg_msb_first ? sr[7] : sr[0];

always_comb begin
bit_smp = 1'b0;
case (smp_src)
	4'd0:  bit_smp = snap[0];
	4'd1:  bit_smp = snap[1];
	4'd2:  bit_smp = snap[2];
	4'd3:  bit_smp = snap[3];
	4'd4:  bit_smp = snap[4];
	4'd5:  bit_smp = snap[5];
	4'd6:  bit_smp = snap[6];
	4'd7:  bit_smp = snap[7];
	4'd8:  bit_smp = snap[8];
	4'd9:  bit_smp = snap[9];
	4'd10: bit_smp = snap[10];
	4'd11: bit_smp = snap[11];
	4'd12: bit_smp = snap[12];
	4'd14: bit_smp = 1'b1;
	4'd15: bit_smp = bit_pre;
	default: bit_smp = 1'b0;
endcase
end

// data op
logic [7:0] sr_n, cnt_n;
logic       do_tx_pop, do_rx_push;

always_comb begin
sr_n       = sr;
do_tx_pop  = 1'b0;
do_rx_push = 1'b0;
err_tx_unf = 1'b0;
last_n     = last_q;
rx_last    = 1'b0;
if (exec) begin
	case (data_op)
	D_SHIFT:      
		sr_n = cfg_msb_first ? {sr[6:0], bit_smp} : {bit_smp, sr[7:1]};
	D_LOAD_TX: begin
		sr_n       = tx_empty ? 8'hFF : tx_head[7:0];
		do_tx_pop  = ~tx_empty;
		err_tx_unf = tx_empty;
		last_n     = ~tx_empty & tx_head[8];
	end
	D_STORE_RX:   
		do_rx_push = 1'b1;
	D_STORE_RX_LAST: begin
		do_rx_push = 1'b1;
		rx_last    = 1'b1;
	end
	D_XCHG: begin
		do_rx_push = 1'b1;
		sr_n       = tx_empty ? 8'hFF : tx_head[7:0];
		do_tx_pop  = ~tx_empty;
		last_n     = ~tx_empty & tx_head[8];
	end
	D_LOAD_CONST: 
		sr_n = cval;
	D_LOAD_MEAS:  
		sr_n = meas;
	default: ;
	endcase
end
end

assign bit_post = cfg_msb_first ? sr_n[7] : sr_n[0];
assign sr_next  = sr_n;

always_comb begin
cnt_n = cnt;
if (exec) begin
	case (cnt_op)
	C_DEC:        cnt_n = (cnt == 8'd0) ? 8'd0 : cnt - 8'd1;
	C_LOAD8:      cnt_n = 8'd8;
	C_LOAD_CONST: cnt_n = cval;
	default: ;
	endcase
end
end

always_comb begin
alt = 1'b0;
case (alt_cond)
	A_CNTZ:   alt = (cnt_n == 8'd0);
	A_SAMPLE: alt = bit_smp;
	A_MATCH:  alt = (((sr_n ^ cfg_match) & cfg_mask) == 8'd0);
	default:  alt = 1'b0;
endcase
end

assign cntz = (cnt == 8'd0);
assign mtch = (((sr ^ cfg_match) & cfg_mask) == 8'd0);

// Parity: one flop that toggles on every 1 a shift moves between sr and a
// pin. Shifting from a pin (receiving) that is the bit shifted in; shifting
// a constant in (sending, 'drive tx data; shift 1') it is the bit shifted
// out, the one just driven. A counter load ('cnt = 8', which every byte loop
// starts with) clears it first, so the shift in the same rule counts. The
// rules read it as a trigger level: 'on parity odd' / 'on parity even'.
logic par_n, par_bit;
assign par_bit = (smp_src < 4'd13) ? bit_smp : bit_pre;
always_comb begin
par_n = par;
if (exec) begin
	if (cnt_op == C_LOAD8 || cnt_op == C_LOAD_CONST) par_n = 1'b0;
	if (data_op == D_SHIFT) par_n = par_n ^ par_bit;
end
end

always_ff @(posedge clk) begin
if (!rst_n) begin
	sr     <= 8'd0;
	cnt    <= 8'd0;
	last_q <= 1'b0;
	par    <= 1'b0;
end else if (init) begin
	sr     <= 8'd0;
	cnt    <= 8'd0;
	last_q <= 1'b0;
	par    <= 1'b0;
end else begin
	sr     <= mem_load ? mem_data : sr_n;
	cnt    <= cnt_n;
	last_q <= last_n;
	par    <= par_n;
end
end

// FIFO state
logic tx_push_ok, rx_push_ok, rx_pop_ok, tx_pop_any, rx_push_any;
logic [8:0] rx_in;
assign tx_pop_any  = lane_pop | (do_tx_pop & ~lane_pop);
assign rx_push_any = lane_push | do_rx_push;
assign rx_in       = lane_push ? {1'b0, lane_byte} : {rx_last, sr};

assign tx_push_ok = tx_push & ~tx_full;
assign rx_push_ok = rx_push_any & ~rx_full;
assign rx_pop_ok  = rx_pop & ~rx_empty;

assign err_tx_ovf = tx_push & tx_full;
assign err_rx_ovf = rx_push_any & rx_full;

integer i;
always_ff @(posedge clk) begin
if (!rst_n) begin
	tx_wp  <= 3'd0;
	tx_rp  <= 3'd0;
	tx_cnt <= 4'd0;
	rx_wp  <= 3'd0;
	rx_rp  <= 3'd0;
	rx_cnt <= 4'd0;
	for (i = 0; i < 8; i = i + 1) begin
	tx_mem[i] <= 9'd0;
	rx_mem[i] <= 9'd0;
	end
end else begin
	if (tx_push_ok) begin
	tx_mem[tx_wp] <= tx_wdata;
	tx_wp         <= tx_wp + 3'd1;
	end
	if (tx_pop_any) tx_rp <= tx_rp + 3'd1;
	tx_cnt <= tx_cnt + {3'd0, tx_push_ok} - {3'd0, tx_pop_any};

	if (rx_push_ok) begin
	rx_mem[rx_wp] <= rx_in;
	rx_wp         <= rx_wp + 3'd1;
	end
	if (rx_pop_ok) rx_rp <= rx_rp + 3'd1;
	rx_cnt <= rx_cnt + {3'd0, rx_push_ok} - {3'd0, rx_pop_ok};

	if (srst) begin
	tx_wp  <= 3'd0;
	tx_rp  <= 3'd0;
	tx_cnt <= 4'd0;
	rx_wp  <= 3'd0;
	rx_rp  <= 3'd0;
	rx_cnt <= 4'd0;
	end
end
end

`ifdef REFLEX_PROPS
  // FIFO SAFETY: counts stay in range and agree with the pointers; a push
  // into a full FIFO or a rule pop from an empty one always raises its error.
  always_ff @(posedge clk) begin
    if (rst_n) begin
      assert (tx_cnt <= 4'd8);
      assert (rx_cnt <= 4'd8);
      assert (tx_cnt[2:0] == (tx_wp - tx_rp));
      assert (rx_cnt[2:0] == (rx_wp - rx_rp));
      assert (!(tx_push && tx_full) || err_tx_ovf);
      assert (!(rx_push_any && rx_full) || err_rx_ovf);
      assert (!(exec && data_op == D_LOAD_TX && tx_empty) || err_tx_unf);
      assert (!tx_pop_any || !tx_empty);
    end
  end

  // PARITY, against what the shift register holds. From a counter load
  // (with no shift in that rule) or init, while every rule that touches sr
  // shifts from a pin (receiving), the k bits shifted in sit at the end of
  // sr they entered, and par is their parity. While every such rule shifts a
  // constant in (sending), the k bits shifted out are the first k of f_x,
  // the byte sr held right after the load, in send order, and par is their
  // parity. Up to 8 bits; any other change to sr, or to the bit order, ends
  // the claim until the next load.
  logic [3:0] f_pk;                // shifts since the load (saturating)
  logic       f_prx, f_ptx, f_pmsb;
  logic [7:0] f_x;
  logic       f_pload, f_pshift, f_ppin, f_pother;
  assign f_pload  = exec && (cnt_op == C_LOAD8 || cnt_op == C_LOAD_CONST);
  assign f_pshift = exec && data_op == D_SHIFT;
  assign f_ppin   = smp_src < 4'd13;
  assign f_pother = exec && (data_op == D_LOAD_TX || data_op == D_XCHG
                             || data_op == D_LOAD_CONST || data_op == D_LOAD_MEAS);
  always_ff @(posedge clk) begin
    if (!rst_n || init) begin
      f_pk <= 4'd0; f_prx <= 1'b1; f_ptx <= 1'b1; f_x <= 8'd0; f_pmsb <= cfg_msb_first;
    end else if (f_pload && !f_pshift) begin
      f_pk <= 4'd0; f_prx <= 1'b1; f_ptx <= 1'b1; f_x <= sr_n; f_pmsb <= cfg_msb_first;
      if (mem_load) begin f_prx <= 1'b0; f_ptx <= 1'b0; end
    end else begin
      if (f_pshift && f_pk != 4'd15) f_pk <= f_pk + 4'd1;
      if (f_pload || mem_load || f_pother || (f_pshift && smp_src == 4'd15)
          || cfg_msb_first != f_pmsb) begin
        f_prx <= 1'b0; f_ptx <= 1'b0;
      end
      if (f_pshift && f_ppin)   f_ptx <= 1'b0;
      if (f_pshift && !f_ppin)  f_prx <= 1'b0;
    end
  end
  logic [7:0] f_win_rx, f_win_tx;  // where the k bits are: in sr (RX), in f_x (TX)
  always_comb begin
    f_win_rx = f_pmsb ? 8'((9'd1 << f_pk) - 9'd1) : ~8'(9'h0FF >> f_pk);
    f_win_tx = f_pmsb ? ~8'(9'h0FF >> f_pk) : 8'((9'd1 << f_pk) - 9'd1);
  end
  always_ff @(posedge clk) begin
    if (rst_n && f_pk <= 4'd8 && f_pmsb == cfg_msb_first) begin
      if (f_prx) assert (par == ^(sr & f_win_rx));
      if (f_ptx) begin
        assert (par == ^(f_x & f_win_tx));
        // what is left of f_x, moved along by the k shifts
        assert ((sr & ~f_win_rx) == (f_pmsb ? 8'(f_x << f_pk) : 8'(f_x >> f_pk)));
      end
    end
  end
`endif

endmodule
