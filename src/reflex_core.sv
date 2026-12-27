/**************************************************************
* Filename: reflex_core.sv
* Description: wires the engine together and decodes the
*              executing rule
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

module reflex_core(
  	input  wire             clk,
    input  wire             rst_n,

    input  wire             tck,
    input  wire             tms,
    input  wire             tdi,
    output logic            tdo,
    output logic            evt,
    output logic            err_any,

    input  wire     [12:0]  pins_in,      // {in[4:0], uio[7:0]}
    output logic    [12:0]  out_val,      // {out[4:0], uio[7:0]}
    output logic    [7:0]   out_oe,
    output logic    [7:0]   cfg_od,
    output logic    [12:0]  inv_in,       // PIN_INV, applied at the pads (top level)
    output logic    [12:0]  inv_out
);

// host <-> engine
logic        run, init, step, go_evt, srst;
logic [5:0]  start_state, link;
logic [31:0] pass_cfg;
logic [7:0]  cfg_init_oe, cfg_match, cfg_mask;
logic [12:0] cfg_init_val, cfg_filter;
logic [11:0] tmr_scale;    // {measure, B, A} shifts
logic        cfg_msb_first;
logic        h_mem_wen, h_mem_ren;
logic [7:0]  h_mem_addr;
logic [63:0] h_mem_din;
logic        const_we;
logic [3:0]  const_addr;
logic [15:0] const_wdata, const_rdata;
logic        tx_push, rx_pop;
logic [8:0]  tx_wdata;     // {last, byte}
logic [9:0]  rx_rdata;     // {valid, last, byte}

// sequencer
logic [5:0]  state, nxt_state;
logic [1:0]  phase;
logic        active, armed, exec;
logic        fetch_ren;
logic [7:0]  fetch_addr;
logic [3:0]  cache_we;

// memory
logic        mem_ren, mem_wen;
logic [7:0]  mem_addr;
logic [63:0] mem_dout;

// rules
logic        fire;
logic [1:0]  fire_idx;
logic [63:15] act;
logic [12:0] snap;
logic [32:0] keep;

// io
logic [12:0] pin_sync;
logic [32:0] seen;
logic        overrun;

// timers
logic [15:0] now, meas;
logic [7:0]  cval_lo;
logic [15:0] cval16;

// frame buffer
logic        fb_wr_addr, fb_wr_data, fb_rd_data, fb_wr_tx, fb_wr_rx;
logic [31:0] fb_wdata, fb_tx_cfg, fb_rx_cfg;
logic [10:0] fb_hptr;
logic [7:0]  fb_hdata, sr_next, mem_data;
logic [11:0] fb_rx_cnt;
logic        mem_load, b_pop, b_empty, b_push;
logic [8:0]  b_head;
// the lane's view of its byte source and sink: TX FIFO or frame buffer
logic        ln_tx_empty, ln_tx_pop, ln_rx_push;
logic [8:0]  ln_tx_head;
logic        fb_tx_buf, fb_rx_buf, fb_go, fb_go_crc, slot_tx, ln_exec;
logic [2:0]  ln_op;
logic [7:0]  ln_rx_byte;
logic [1:0]  tmr_evt, tmr_clr;
logic        run_a, run_b, tmr_late;

// data
logic        bit_pre, bit_post, bit_smp, alt;
logic        cntz, mtch, txne, tx_last, par;

// serial lane
logic [31:0] lane_cfg, crc_poly, crc_init, crc_residue, crc_value;
logic [15:0] lane_period;
logic [20:0] lane_sync;
logic        lane_pop, lane_push, lane_own_p, lane_own_n, lane_lvl_p, lane_lvl_n;
logic [7:0]  lane_byte;
logic [8:0]  tx_head;
logic        lane_done, lane_rxb, lane_end, lane_err, lane_crc_ok, lane_busy;

// output flops of reflex_io, before the lane's override
logic [12:0] io_val;
logic [7:0]  io_oe;
logic [7:0]  sr, cnt;
logic        tx_empty, tx_full, rx_empty, rx_full;
logic        err_tx_ovf, err_tx_unf, err_rx_ovf;

// ------------------------------------------------- action field decode
logic [3:0] a_p1_ch, a_p2_ch, a_smp_src, a_tmr_op, a_const_idx;
logic [2:0] a_p1_op, a_p2_op, a_data_op;
logic [1:0] a_cnt_op, a_alt_cond;
logic [5:0] a_next;
logic [2:0] a_lane_op;       // act[54:52]: serial lane operation
logic [1:0] a_mem_op;        // act[56:55]: frame buffer: 1 ptr, 2 load_mem, 3 store_mem
logic       a_link;          // act[57]: call next, or return when next = 63
logic       a_f_event, a_f_error, a_f_halt, a_f_alt_only;

assign a_p1_ch      = act[18:15];
assign a_p1_op      = act[21:19];
assign a_p2_ch      = act[25:22];
assign a_p2_op      = act[28:26];
assign a_data_op    = act[31:29];
assign a_smp_src    = act[35:32];
assign a_cnt_op     = act[37:36];
assign a_tmr_op     = act[41:38];
assign a_const_idx  = act[45:42];
assign a_next       = act[51:46];
assign a_lane_op    = act[54:52];
assign a_mem_op     = act[56:55];
assign a_link       = act[57];
assign a_alt_cond   = act[59:58];
assign a_f_event    = act[60];
assign a_f_error    = act[61];
assign a_f_halt     = act[62];
assign a_f_alt_only = act[63];

// A branch's target is always next | 1: the compiler numbers states in pairs.
// Subroutines (one level): a rule with the link bit calls 'next' and saves
// this state + 1 as the return state; with next = 63 it returns there instead
// (and to link | 1 when its branch condition holds).
logic       is_ret;
logic [5:0] nbase;
assign is_ret    = a_link & (a_next == 6'd63);
assign nbase     = is_ret ? link : a_next;
assign nxt_state = alt ? {nbase[5:1], 1'b1} : nbase;

always_ff @(posedge clk) begin
	if (!rst_n || init)              link <= 6'd0;
	else if (exec && a_link && !is_ret) link <= state + 6'd1;
end

logic flags_en, evt_set, err_rule, halt_req;
assign flags_en = exec & (alt | ~a_f_alt_only);
assign evt_set  = flags_en & a_f_event;
assign err_rule = flags_en & a_f_error;
assign halt_req = flags_en & a_f_halt;

// ------------------------------------------------------ rule memory port
// the rule fetch owns the port; a host access that collides with it waits
// in reflex_host (mem_busy) instead of stealing the port mid-fetch
assign mem_wen  = h_mem_wen & ~fetch_ren;
assign mem_ren  = h_mem_ren | fetch_ren;
assign mem_addr = fetch_ren ? fetch_addr : h_mem_addr;

reflex_mem u_mem(
	.clk (clk),
	.ren (mem_ren),
	.wen (mem_wen),
	.addr(mem_addr),
	.din (h_mem_din),
	.dout(mem_dout)
);

`ifdef FORMAL_NO_HOST
// Proof builds cut the host port out: every signal it drives may take any
// value in any cycle. What is proven then holds for every possible host.
(* anyseq *) logic [451:0] f_host;
assign {tdo, evt, err_any, run, init, step, go_evt, srst, cfg_od, cfg_init_oe,
		cfg_init_val, cfg_msb_first, cfg_match, cfg_mask, h_mem_wen, h_mem_ren,
		h_mem_addr, h_mem_din, const_we, const_addr, const_wdata, tx_push, tx_wdata,
		rx_pop, cfg_filter, lane_cfg, lane_period, crc_poly, crc_init, crc_residue,
		lane_sync, fb_wr_addr, fb_wr_data, fb_rd_data, fb_wr_tx, fb_wr_rx,
		fb_wdata, start_state, pass_cfg, tmr_scale, inv_in, inv_out} = f_host[450:0];
logic _unused_host;
assign _unused_host = &{1'b0, tck, tms, tdi, halt_req, evt_set, err_rule, overrun,
						const_rdata, rx_rdata, state, tx_full, rx_empty, rx_full, cnt,
                          sr, now, err_tx_ovf, err_tx_unf, err_rx_ovf, tmr_late, crc_value, fb_hptr, fb_hdata,
                          fb_tx_cfg[30:23], fb_rx_cfg[30:11], fb_rx_cnt, link, f_host[451]};
`else
reflex_host u_host (
	.clk          (clk),
	.rst_n        (rst_n),
	.tck          (tck),
	.tms          (tms),
	.tdi          (tdi),
	.tdo          (tdo),
	.run          (run),
	.init         (init),
	.start_state  (start_state),
	.pass_cfg     (pass_cfg),
	.tmr_scale    (tmr_scale),
	.inv_in       (inv_in),
	.inv_out      (inv_out),
	.step         (step),
	.go_evt       (go_evt),
	.srst         (srst),
	.halt_req     (halt_req),
	.cfg_od       (cfg_od),
	.cfg_init_oe  (cfg_init_oe),
	.cfg_init_val (cfg_init_val),
	.cfg_msb_first(cfg_msb_first),
	.cfg_match    (cfg_match),
	.cfg_mask     (cfg_mask),
	.cfg_filter   (cfg_filter),
	.lane_cfg     (lane_cfg),
	.lane_period  (lane_period),
	.crc_poly     (crc_poly),
	.crc_init     (crc_init),
	.crc_residue  (crc_residue),
	.lane_sync    (lane_sync),
	.crc_value    (crc_value),
	.fb_wr_addr   (fb_wr_addr),
	.fb_wr_data   (fb_wr_data),
	.fb_rd_data   (fb_rd_data),
	.fb_wr_tx     (fb_wr_tx),
	.fb_wr_rx     (fb_wr_rx),
	.fb_wdata     (fb_wdata),
	.fb_hptr      (fb_hptr),
	.fb_hdata     (fb_hdata),
	.fb_tx_cfg    (fb_tx_cfg),
	.fb_rx_cfg    (fb_rx_cfg),
	.fb_rx_cnt    (fb_rx_cnt),
	.mem_wen      (h_mem_wen),
	.mem_ren      (h_mem_ren),
	.mem_addr     (h_mem_addr),
	.mem_din      (h_mem_din),
	.mem_dout     (mem_dout),
      .mem_busy     (fetch_ren),
	.const_we     (const_we),
	.const_addr   (const_addr),
	.const_wdata  (const_wdata),
	.const_rdata  (const_rdata),
	.tx_push      (tx_push),
	.tx_wdata     (tx_wdata),
	.rx_pop       (rx_pop),
	.rx_rdata     (rx_rdata),
	.state        (state),
	.link         (link),
	.phase        (phase),
	.tx_empty     (tx_empty),
	.tx_full      (tx_full),
	.rx_empty     (rx_empty),
	.rx_full      (rx_full),
	.cnt          (cnt),
	.sr           (sr),
	.now          (now),
	.meas         (meas),
      .err_set      ({err_rx_ovf, err_tx_unf, err_tx_ovf, overrun | tmr_late, err_rule}),
	.evt_set      (evt_set),
	.evt          (evt),
	.err_any      (err_any)
);
`endif

reflex_seq u_seq (
	.clk       (clk),
	.rst_n     (rst_n),
	.run       (run),
	.init      (init),
	.start     (start_state),
	.step      (step),
	.fire      (fire),
	.nxt_state (nxt_state),
	.state     (state),
	.phase     (phase),
	.active    (active),
	.armed     (armed),
	.exec      (exec),
	.fetch_ren (fetch_ren),
	.fetch_addr(fetch_addr),
	.cache_we  (cache_we)
);

reflex_rules u_rules (
	.clk     (clk),
	.rst_n   (rst_n),
	.mem_dout(mem_dout),
	.cache_we(cache_we),
	.armed   (armed),
	.seen    (seen),
	.pin_sync   (pin_sync),
	.run_a   (run_a),
	.run_b   (run_b),
	.cntz    (cntz),
	.mtch    (mtch),
	.txne    (txne),
	.tx_last (tx_last),
	.par     (par),
	.lane_crc_ok(lane_crc_ok),
	.lane_busy(lane_busy),
	.fire    (fire),
	.fire_idx(fire_idx),
	.act     (act),
      .snap    (snap),
      .keep    (keep)
`ifdef REFLEX_PROPS
	,
	.f_cache0(f_cache0)
`endif
);

reflex_io u_io (
	.clk         (clk),
	.rst_n       (rst_n),
	.pins_in     (pins_in),
	.active      (active),
	.armed       (armed),
	.init        (init),
	.tmr_evt     (tmr_evt),
	.go_evt      (go_evt),
	.tmr_clr     (tmr_clr),
      .keep        (keep),
	.lane_evt    ({lane_err, lane_end, lane_rxb, lane_done}),
	.pin_sync       (pin_sync),
	.seen        (seen),
	.overrun     (overrun),
	.exec        (exec),
	.p1_ch       (a_p1_ch),
	.p1_op       (a_p1_op),
	.p2_ch       (a_p2_ch),
	.p2_op       (a_p2_op),
	.bit_pre     (bit_pre),
	.bit_post    (bit_post),
	.bit_smp     (bit_smp),
	.cfg_od      (cfg_od),
	.cfg_filter  (cfg_filter),
	.cfg_init_oe (cfg_init_oe),
	.cfg_init_val(cfg_init_val),
	.out_val     (io_val),
	.out_oe      (io_oe)
);

reflex_lane u_lane (
	.clk      (clk),
	.rst_n    (rst_n),
	.init     (init),
	.cfg      (lane_cfg),
	.period   (lane_period),
	.poly     (crc_poly),
	.crc_init (crc_init),
	.residue  (crc_residue),
	.sync     (lane_sync),
	.exec     (ln_exec),
	.op       (ln_op),
	.tx_empty (ln_tx_empty),
	.tx_head  (ln_tx_head),
	.tx_pop   (ln_tx_pop),
	.rx_push  (ln_rx_push),
	.rx_byte  (ln_rx_byte),
	.pin_lvl  (pin_sync),
	.own_p    (lane_own_p),
	.own_n    (lane_own_n),
	.lvl_p    (lane_lvl_p),
	.lvl_n    (lane_lvl_n),
	.ev_done  (lane_done),
	.ev_byte  (lane_rxb),
	.ev_end   (lane_end),
	.ev_err   (lane_err),
	.crc_ok   (lane_crc_ok),
	.busy     (lane_busy),
	.crc_value(crc_value)
);

// PADS: while the lane transmits, it drives its channels (lane_cfg[11:8]
// and [15:12]) instead of the output flops. On an open-drain channel it can
// only pull low or let go, like any rule.
// PASS-THROUGH (PASS register): route r copies the synchronized level of pin
// pass_cfg[16r+3:16r] to channel pass_cfg[16r+7:16r+4] when pass_cfg[16r+8] is
// set, 2 clock edges after the pin changed (the synchronizer). The channel's
// own output flop is XORed in: a rule that drives it 1 inverts the route, and
// 'toggle' flips it, so rules can corrupt one chosen bit of the traffic.
// The lane, while it transmits, still wins on its channels.
logic [3:0] ps0, pd0, ps1, pd1;
logic       pe0, pe1, pl0, pl1;
assign {pe0, pd0, ps0} = pass_cfg[8:0];
assign {pe1, pd1, ps1} = pass_cfg[24:16];
assign pl0 = (ps0 < 4'd13) ? pin_sync[ps0] : 1'b0;
assign pl1 = (ps1 < 4'd13) ? pin_sync[ps1] : 1'b0;
genvar pc;
generate
for (pc = 0; pc < 13; pc++) begin : g_pad
	logic own, lv, r0, r1, pv;
	assign own = (lane_own_p && lane_cfg[11:8] == pc) || (lane_own_n && lane_cfg[15:12] == pc);
	assign lv  = (lane_own_p && lane_cfg[11:8] == pc) ? lane_lvl_p : lane_lvl_n;
	assign r0  = pe0 && (pd0 == pc);
	assign r1  = pe1 && (pd1 == pc);
	assign pv  = (r0 ? pl0 : pl1) ^ io_val[pc];
	assign out_val[pc] = own ? lv : ((r0 | r1) ? pv : io_val[pc]);
	if (pc < 8) begin : g_oe
		assign out_oe[pc] = own ? (cfg_od[pc] ? ~lv : 1'b1)
		                  : (r0 | r1) ? (cfg_od[pc] ? ~pv : 1'b1) : io_oe[pc];
	end
end
endgenerate

reflex_timer u_timer (
	.clk        (clk),
	.rst_n      (rst_n),
	.init       (init),
      .en_a       (active),
      .en_b       (active),
	.exec       (exec),
	.tmr_op     (a_tmr_op),
	.const_idx  (a_const_idx),
	.sh_a       (tmr_scale[3:0]),
	.sh_b       (tmr_scale[7:4]),
	.sh_m       (tmr_scale[11:8]),
	.const_we   (const_we),
	.const_addr (const_addr),
	.const_wdata(const_wdata),
	.const_rdata(const_rdata),
	.cval_lo    (cval_lo),
	.cval16     (cval16),
	.tmr_evt    (tmr_evt),
	.tmr_clr    (tmr_clr),
	.run_a      (run_a),
	.run_b      (run_b),
      .tmr_late   (tmr_late),
	.now        (now),
	.meas       (meas)
);

reflex_data u_data (
	.clk          (clk),
	.rst_n        (rst_n),
	.init         (init),
	.srst         (srst),
	.exec         (exec),
	.data_op      (a_data_op),
	.smp_src      (a_smp_src),
	.cnt_op       (a_cnt_op),
	.alt_cond     (a_alt_cond),
	.snap         (snap),
	.cval         (cval_lo),
	.meas         (meas[7:0]),
	.cfg_msb_first(cfg_msb_first),
	.cfg_match    (cfg_match),
	.cfg_mask     (cfg_mask),
	.tx_push      (tx_push),
	.tx_wdata     (tx_wdata),
	.rx_pop       (rx_pop),
	.lane_pop     (lane_pop),
	.lane_push    (lane_push),
	.lane_byte    (lane_byte),
	.tx_head      (tx_head),
	.mem_load     (mem_load),
	.mem_data     (mem_data),
	.sr_next      (sr_next),
	.rx_rdata     (rx_rdata),
	.bit_pre      (bit_pre),
	.bit_post     (bit_post),
	.bit_smp      (bit_smp),
	.alt          (alt),
	.cntz         (cntz),
	.mtch         (mtch),
	.txne         (txne),
	.tx_last      (tx_last),
	.par          (par),
	.sr           (sr),
	.cnt          (cnt),
	.tx_empty     (tx_empty),
	.tx_full      (tx_full),
	.rx_empty     (rx_empty),
	.rx_full      (rx_full),
	.err_tx_ovf   (err_tx_ovf),
	.err_tx_unf   (err_tx_unf),
	.err_rx_ovf   (err_rx_ovf)
);

// fire_idx is only used inside reflex_rules; exported for debug/formal
logic _unused;
assign _unused = &{1'b0, fire_idx, pass_cfg[31:25], pass_cfg[15:9]};

// The lane transmits from the TX FIFO, or from the frame buffer when
// FBUF_TX[31] is set or a rule chose a slot ('lane tx from'); it receives into
// the RX FIFO, or into the frame buffer when FBUF_RX[31] is set or a rule chose
// a slot ('lane rx into').
// A slot TX ('lane tx' and 'ptr' in one rule) does not start the lane at once:
// the frame buffer first fetches the slot's first byte and then raises fb_go,
// which starts the lane with the rule's TX op (fb_go_crc: with the CRC).
assign slot_tx = exec & (a_mem_op == 2'd1) & ((a_lane_op == 3'd1) | (a_lane_op == 3'd2));
assign ln_exec = (exec & ~slot_tx) | fb_go;
assign ln_op   = fb_go ? (fb_go_crc ? 3'd2 : 3'd1) : a_lane_op;
assign ln_tx_empty = fb_tx_buf ? b_empty : tx_empty;
assign ln_tx_head  = fb_tx_buf ? b_head  : tx_head;
assign b_pop       = fb_tx_buf & ln_tx_pop;
assign lane_pop    = ~fb_tx_buf & ln_tx_pop;
assign b_push      = fb_rx_buf & ln_rx_push;
assign lane_push   = ~fb_rx_buf & ln_rx_push;
assign lane_byte   = ln_rx_byte;

reflex_frame u_frame (
	.clk     (clk),
	.rst_n   (rst_n),
	.wr_addr (fb_wr_addr),
	.wr_data (fb_wr_data),
	.rd_data (fb_rd_data),
	.wr_tx   (fb_wr_tx),
	.wr_rx   (fb_wr_rx),
	.wdata   (fb_wdata),
	.hptr    (fb_hptr),
	.hdata   (fb_hdata),
	.tx_cfg  (fb_tx_cfg),
	.rx_cfg  (fb_rx_cfg),
	.rx_cnt  (fb_rx_cnt),
	.init    (init),
	.exec    (exec),
	.mem_op  (a_mem_op),
	.lane_op (a_lane_op),
	.cval    (cval16),
	.tx_buf  (fb_tx_buf),
	.rx_buf  (fb_rx_buf),
	.go      (fb_go),
	.go_crc  (fb_go_crc),
	.sr_n    (sr_next),
	.sr_load (mem_load),
	.sr_data (mem_data),
	.b_pop   (b_pop),
	.b_empty (b_empty),
	.b_head  (b_head),
	.b_push  (b_push),
	.b_byte  (ln_rx_byte)
);

`ifdef REFLEX_PROPS
logic [63:0] f_cache0;

// every proof starts from reset
`ifdef FORMAL
initial assume (!rst_n);
`endif

// The proofs cut the host port out (formal/*.sby): run, init, step, go,
// FIFO traffic and memory writes are all free to do anything in any cycle.
// The one thing assumed about the host is that it does not rewrite the
// open-drain or glitch filter configuration while the engine is running.
logic [7:0]  f_od_q;
logic [12:0] f_filt_q;
logic [31:0] f_lane_q;
always_ff @(posedge clk) begin
	f_od_q   <= cfg_od;
	f_filt_q <= cfg_filter;
	f_lane_q <= lane_cfg;
`ifdef FORMAL
	if (rst_n && f_age != 4'd0) assume (cfg_od == f_od_q);
	if (rst_n && f_age != 4'd0) assume (cfg_filter == f_filt_q);
	if (rst_n && f_age != 4'd0) assume (lane_cfg == f_lane_q);
`else
	// simulation: the host rule the proofs rely on (docs/datasheet.md
	// section 8), checked whenever the engine runs
	if (rst_n && f_age != 4'd0 && active) begin
		assert (cfg_od == f_od_q);
		assert (cfg_filter == f_filt_q);
		assert (lane_cfg == f_lane_q);
	end
`endif
end

// ===================================================================
// HEADLINE: fixed 4-cycle reaction, end to end, for ANY program.
//
// Rule memory contents are unconstrained, so this holds for every rule
// set. Take any input pin f_p and any output channel f_c. Whenever
//   - the engine is armed in cycle t,
//   - rule 0 of the current state is "on <pin f_p> rise: drive <f_c> 1"
//     (any other fields, any other rules),
//   - the pin was low at the clock edge 3 back and high at the edge 2 back
//     (that is: its rising edge was first sampled 2 edges ago),
// then two cycles later the output flop of channel f_c is high.
// Sampling edge + 3 more edges = 4 clock edges, never 3, never 5.
// The same is proven for "drive 0" and for a falling edge.
// ===================================================================
`ifdef FORMAL
(* anyconst *) logic [3:0] f_p;
(* anyconst *) logic [3:0] f_c;
(* anyconst *) logic       f_fall;     // trigger on fall instead of rise
(* anyconst *) logic       f_low;      // drive 0 instead of 1
`else
// simulation: pin 0 and channel 0, rising edge, drive 1
logic [3:0] f_p = 4'd0;
logic [3:0] f_c = 4'd0;
logic       f_fall = 1'b0;
logic       f_low = 1'b0;
`endif

logic [3:0]  f_age;
logic [12:0] f_pin1, f_pin2, f_pin3;
always_ff @(posedge clk) begin
	if (!rst_n) f_age <= 4'd0;
	else if (f_age != 4'd15) f_age <= f_age + 4'd1;
	f_pin1 <= pins_in;
	f_pin2 <= f_pin1;
	f_pin3 <= f_pin2;
end

logic f_rule_ok, f_edge, f_trig;
assign f_rule_ok = !cfg_filter[f_p]                              // unfiltered pin
				&& !(lane_cfg[16] && lane_cfg[11:8] == f_c)       // channel not routed
				&& !(lane_cfg[17] && lane_cfg[15:12] == f_c)      // to the lane
				&& !(pass_cfg[8] && pass_cfg[7:4] == f_c)         // or to a
				&& !(pass_cfg[24] && pass_cfg[23:20] == f_c)      // pass-through route
				&& (f_cache0[4:0] == 5'd16 + {1'b0, f_p})        // src = pin f_p
				&& (f_cache0[6:5] == {1'b0, f_fall})            // rise / fall
				&& !f_cache0[7] && (f_cache0[14:13] == 2'd0)    // no conditions
				&& (f_cache0[18:15] == f_c)                     // pin action 1
				&& (f_cache0[21:19] == (f_low ? 3'd1 : 3'd2))
				&& ((f_cache0[28:26] == 3'd0) || (f_cache0[25:22] != f_c));
assign f_edge = f_fall ? (!f_pin2[f_p] && f_pin3[f_p]) : (f_pin2[f_p] && !f_pin3[f_p]);
assign f_trig = rst_n && (f_age >= 4'd4) && armed && f_rule_ok && f_edge;

logic f_t1, f_t2, f_i1, f_i2;
logic f_val_t, f_oe_t, f_init_t;
// the host may route f_c through a pass-through at any time; the claim is
// about a channel that the rules drive, so it holds while f_c is not routed
logic f_passed;
assign f_passed = (pass_cfg[8] && pass_cfg[7:4] == f_c) || (pass_cfg[24] && pass_cfg[23:20] == f_c);
always_ff @(posedge clk) begin
	f_val_t <= out_val[f_c];
	f_oe_t  <= out_oe[f_c[2:0]];
	f_init_t <= init;
	f_t1 <= f_trig;
	f_t2 <= f_t1 & rst_n;
	f_i1 <= init;                 // a host restart during the reaction voids it
	f_i2 <= f_i1 | init;
end

always_ff @(posedge clk) begin
	assume (f_p < 4'd13);
	assume (f_c < 4'd13);
	if (rst_n && f_t2 && !f_i2 && !f_i1 && !f_passed) begin
	if (f_c >= 4'd8) begin
		assert (out_val[f_c] == !f_low);
	end else if (cfg_od[f_c[2:0]]) begin
		assert (out_oe[f_c[2:0]] == f_low);          // open drain: low or let go
	end else begin
		assert (out_oe[f_c[2:0]] && out_val[f_c] == !f_low);
	end
	end
	// the trigger above always fires rule 0
	if (f_trig) assert (fire && fire_idx == 2'd0);
	// ... and not one cycle sooner: in the cycle after the trigger the
	// channel still holds the value it had in the trigger cycle. Together
	// with the assertion above this pins the reaction to exactly 4 edges.
	if (rst_n && f_t1 && !f_init_t && !f_passed) begin
	if (f_c >= 4'd8) begin assert (out_val[f_c] == f_val_t); end
	else             begin assert (out_oe[f_c[2:0]] == f_oe_t && out_val[f_c] == f_val_t); end
	end
end

// Non-vacuity. Built only for the 'reach' task, which must FAIL: the solver
// has to produce a trace from reset in which the headline trigger really
// happens and its response is really checked. If this assertion could not
// be violated, the latency proof above would be proving nothing.
`ifdef FORMAL_REACH
always_ff @(posedge clk) begin
	assert (!(rst_n && f_t2 && !f_i2 && !f_i1));
end
`endif
`endif

endmodule
