/**************************************************************
* Filename: reflex_frame.sv
* Description: frame buffer: 2 KB of SRAM beside the serial lane,
*              for frames longer than the 8-byte FIFOs (Ethernet).
*              One memory port, shared in a fixed priority:
*                1. the executing rule (ptr / load_mem / store_mem),
*                   so a program's timing never depends on the rest
*                2. lane RX writes (through a one-byte holding register)
*                3. lane TX reads (prefetched one byte ahead)
*                4. host writes, then host reads (prefetched)
*              See docs/lane.md. The reference model mirrors this
*              cycle for cycle.
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/10/2026
**************************************************************/

`default_nettype none

module reflex_frame (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         init,

    // host: register writes and the FBUF_DATA read strobe
    input  wire         wr_addr,      // FBUF_ADDR  <- wdata[10:0]
    input  wire         wr_data,      // FBUF_DATA  <- wdata[7:0]: mem[hptr++]
    input  wire         rd_data,      // FBUF_DATA read: returns hdata, then hptr++
    input  wire         wr_tx,        // FBUF_TX    <- {lane[31], len[22:11], base[10:0]}
    input  wire         wr_rx,        // FBUF_RX    <- {lane[31], base[10:0]}
    input  wire  [31:0] wdata,
    output logic [10:0] hptr,
    output logic [7:0]  hdata,
    output logic [31:0] tx_cfg,
    output logic [31:0] rx_cfg,
    output logic [11:0] rx_cnt,

    // the executing rule
    input  wire         exec,
    input  wire  [1:0]  mem_op,       // 1 ptr <- const, 2 sr <- mem[ptr++], 3 mem[ptr++] <- sr
    input  wire  [2:0]  lane_op,      // with mem_op 1: the lane uses the slot cval = {len, addr}
    input  wire  [15:0] cval,
    input  wire  [7:0]  sr_n,         // the shift register after this rule's data op
    output logic        sr_load,      // the cycle after a load_mem: sr <- sr_data
    output logic [7:0]  sr_data,

    // the lane: TX reads, RX writes
    input  wire         b_pop,
    output logic        b_empty,
    output logic [8:0]  b_head,       // {last, byte}
    input  wire         b_push,
    input  wire  [7:0]  b_byte,

    // which source the lane uses, and the held-back start of a slot TX
    output logic        tx_buf,       // the lane transmits from the buffer
    output logic        rx_buf,       // the lane receives into the buffer
    output logic        go,           // start the lane now (slot's first byte is here)
    output logic        go_crc        // ... with the CRC appended
);

localparam logic [1:0] M_PTR = 2'd1, M_LOAD = 2'd2, M_STORE = 2'd3;
localparam logic [1:0] W_NONE = 2'd0, W_RULE = 2'd1, W_TX = 2'd2, W_HOST = 2'd3;
localparam logic [2:0] L_TX = 3'd1, L_TX_CRC = 3'd2, L_ABORT = 3'd3, L_RX = 3'd4;

// ------------------------------------------------------------- state
logic [10:0] rptr, tptr, waddr, hwaddr;
logic [11:0] tleft;
logic        bvalid, blast, tlast_q, treq, wpend, hwpend, hrreq;
logic [7:0]  bhead, wbyte, hwbyte;
logic [1:0]  rd_who;           // whose read returns this cycle

// slots: a rule's 'lane tx from S' / 'lane rx into S' ('ptr = S' and the lane
// op in one rule). tsel / rsel: the current frame uses a slot; rbase: where RX
// writes (FBUF_RX[10:0] or the slot); go_pend: a slot TX waits for its first byte.
logic        tsel, rsel, go_pend;
logic [10:0] rbase;
logic        slot, is_tx, is_rx;
assign slot   = exec & (mem_op == M_PTR);
assign is_tx  = exec & ((lane_op == L_TX) | (lane_op == L_TX_CRC));
assign is_rx  = exec & (lane_op == L_RX);
// a plain TX op (no slot) clears tsel, and its own first byte must already
// come from the FIFO: tsel is cleared only at the end of that cycle
assign tx_buf = tx_cfg[31] | (tsel & ~(is_tx & ~slot));
assign rx_buf = rx_cfg[31] | rsel;
assign go     = go_pend & bvalid & ~(exec & (lane_op != 3'd0));

// ------------------------------------------------------- the one port
logic        m_ren, m_wen;
logic [10:0] m_addr;              // byte address
logic [7:0]  m_din, m_dout;        // the byte written / read
logic [2:0]  rd_sel;               // which byte of the word the last read wanted

logic g_rule, g_w, g_t, g_hw, g_hr, rule_acc;
assign rule_acc = exec & ((mem_op == M_LOAD) | (mem_op == M_STORE));
assign g_rule   = rule_acc;
assign g_w      = ~g_rule & wpend;
assign g_t      = ~g_rule & ~g_w & treq;
assign g_hw     = ~g_rule & ~g_w & ~g_t & hwpend;
assign g_hr     = ~g_rule & ~g_w & ~g_t & ~g_hw & hrreq;

always_comb begin
	m_ren  = 1'b0; m_wen = 1'b0; m_addr = 11'd0; m_din = 8'd0;
	if (g_rule) begin
		m_addr = rptr;
		if (mem_op == M_LOAD) m_ren = 1'b1;
		else begin m_wen = 1'b1; m_din = sr_n; end
	end else if (g_w) begin
		m_wen = 1'b1; m_addr = waddr; m_din = wbyte;
	end else if (g_t) begin
		m_ren = 1'b1; m_addr = tptr;
	end else if (g_hw) begin
		m_wen = 1'b1; m_addr = hwaddr; m_din = hwbyte;
	end else if (g_hr) begin
		m_ren = 1'b1; m_addr = hptr;
	end
end

// ----------------------------------------------------- the registers
always_ff @(posedge clk) begin
	if (!rst_n) begin
		rptr <= 11'd0; tptr <= 11'd0; waddr <= 11'd0; hwaddr <= 11'd0; hptr <= 11'd0;
		tleft <= 12'd0; bvalid <= 1'b0; blast <= 1'b0; tlast_q <= 1'b0; treq <= 1'b0;
		wpend <= 1'b0; hwpend <= 1'b0; hrreq <= 1'b0; bhead <= 8'd0; wbyte <= 8'd0;
		hwbyte <= 8'd0; hdata <= 8'd0; rd_who <= W_NONE; tx_cfg <= 32'd0;
		rx_cfg <= 32'd0; rx_cnt <= 12'd0;
		tsel <= 1'b0; rsel <= 1'b0; go_pend <= 1'b0; go_crc <= 1'b0; rbase <= 11'd0;
	end else begin
		// a read granted last cycle returns now
		rd_who <= W_NONE;
		if (rd_who == W_TX)   begin bhead <= m_dout; blast <= tlast_q; bvalid <= 1'b1; end
		if (rd_who == W_HOST) hdata <= m_dout;

		// rule
		if (exec && mem_op == M_PTR) rptr <= cval[10:0];
		if (g_rule) begin
			rptr <= rptr + 11'd1;
			if (mem_op == M_LOAD) rd_who <= W_RULE;
		end

		// lane RX -> buffer, through the holding register
		if (g_w) wpend <= 1'b0;
		if (b_push && rx_buf && rx_cnt != 12'd2048) begin
			wpend  <= 1'b1;
			wbyte  <= b_byte;
			waddr  <= rbase + rx_cnt[10:0];
			rx_cnt <= rx_cnt + 12'd1;
		end

		// buffer -> lane TX, prefetched
		if (g_t) begin
			treq    <= 1'b0;
			rd_who  <= W_TX;
			tptr    <= tptr + 11'd1;
			tleft   <= tleft - 12'd1;
			tlast_q <= (tleft == 12'd1);
		end
		if (b_pop && bvalid) begin
			bvalid <= 1'b0;
			if (tleft != 12'd0) treq <= 1'b1;
		end

		// host
		if (g_hw) begin hwpend <= 1'b0; hrreq <= 1'b1; end
		if (g_hr) begin hrreq <= 1'b0; rd_who <= W_HOST; end
		if (wr_addr) begin hptr <= wdata[10:0]; hrreq <= 1'b1; end
		if (wr_data) begin
			hwpend <= 1'b1; hwbyte <= wdata[7:0]; hwaddr <= hptr; hptr <= hptr + 11'd1;
		end
		if (rd_data) begin hptr <= hptr + 11'd1; hrreq <= 1'b1; end
		// lane ops of the executing rule: with 'ptr' in the same rule, a slot
		if (go || (exec && lane_op == L_ABORT)) go_pend <= 1'b0;
		// a newer TX op from the FIFO also cancels a slot start still waiting
		// for its first byte (found by the frame buffer proof)
		if (is_tx && !slot) begin tsel <= 1'b0; go_pend <= 1'b0; end
		if (is_rx && !slot) rsel <= 1'b0;
		if (is_tx && slot) begin
			tptr    <= cval[10:0];
			tleft   <= {7'd0, cval[15:11]};
			bvalid  <= 1'b0;
			treq    <= (cval[15:11] != 5'd0);
			tsel    <= 1'b1;
			go_pend <= (cval[15:11] != 5'd0);
			go_crc  <= (lane_op == L_TX_CRC);
			if (g_t) rd_who <= W_NONE;       // a prefetch of the old frame: dropped
		end
		if (is_rx && slot) begin
			rbase  <= cval[10:0];
			rx_cnt <= 12'd0;
			wpend  <= 1'b0;
			rsel   <= 1'b1;
		end
		if (wr_tx) begin
			tx_cfg  <= wdata & 32'h807F_FFFF;  // [31] lane, [22:11] len, [10:0] base
			tptr    <= wdata[10:0];
			tleft   <= wdata[22:11];
			bvalid  <= 1'b0;
			treq    <= (wdata[22:11] != 12'd0);
			tsel    <= 1'b0;
			go_pend <= 1'b0;
			if (g_t) rd_who <= W_NONE;
		end
		if (wr_rx) begin
			rx_cfg <= wdata & 32'h8000_07FF;   // [31] lane, [10:0] base
			rx_cnt <= 12'd0;
			wpend  <= 1'b0;
			rsel   <= 1'b0;
			rbase  <= wdata[10:0];
		end
		if (init) go_pend <= 1'b0;
	end
end

assign b_empty = ~bvalid;
assign b_head  = {blast, bhead};
assign sr_load = (rd_who == W_RULE);
assign sr_data = m_dout;

// ------------------------------------------------------------ memory
// 2048 bytes as 256 words of 64 bits. A byte write enables one byte lane
// through the macro's bit mask; a read returns the whole word, and the byte
// the read asked for (rd_sel, registered with the read) is picked from it.
// FORMAL: any byte on every read. REFLEX_BEHAV_MEM: flop memory (MEM=behav).
// Otherwise the IHP macro RM_IHPSG13_1P_256x64_c2_bm_bist (u_sram), the same
// macro type as the rule memory.
always_ff @(posedge clk) begin
	if (!rst_n)     rd_sel <= 3'd0;
	else if (m_ren) rd_sel <= m_addr[2:0];
end

`ifdef FORMAL
	(* anyseq *) logic [7:0] f_any_byte;
	always_ff @(posedge clk) if (m_ren && !m_wen) m_dout <= f_any_byte;
	logic _unused_f;
	assign _unused_f = &{1'b0, m_addr, m_din, rd_sel};
`elsif REFLEX_BEHAV_MEM
	logic [7:0] mem[0:2047];
	always_ff @(posedge clk) begin
		if (m_wen)      mem[m_addr] <= m_din;
		else if (m_ren) m_dout <= mem[m_addr];
	end
	logic _unused_b;
	assign _unused_b = &{1'b0, rd_sel};
`else
logic [63:0] w_dout, w_mask;
assign w_mask = 64'hFF << {m_addr[2:0], 3'b000};
assign m_dout = w_dout[{rd_sel, 3'b000} +: 8];

RM_IHPSG13_1P_256x64_c2_bm_bist u_sram (
	.A_CLK      (clk),
	.A_MEN      (m_ren | m_wen),
	.A_WEN      (m_wen),
	.A_REN      (m_ren & ~m_wen),
	.A_ADDR     (m_addr[10:3]),
	.A_DIN      ({8{m_din}}),
	.A_DLY      (1'b1),
	.A_DOUT     (w_dout),
	.A_BM       (w_mask),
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

`ifdef FORMAL_FRAME
// ================================================== frame buffer proof
// formal/reflex_frame.sby checks this module on its own; the memory returns
// any byte on every read (the FORMAL branch above), so the proof is about
// who gets the port, which address each byte goes to or comes from, and
// that nothing is lost or invented. Every input is free in every cycle,
// within the pacing the rest of the chip guarantees:
//   * exec lasts one cycle and is followed by a fetch (core proof: "exact
//     busy windows"), so it never comes in two cycles in a row;
//   * the lane pushes or pops at most one byte every 2 cycles (a byte is 8
//     bits of at least one cycle; a short first byte still has 1 bit);
//   * host strobes come at least 64 cycles apart (each is a whole host
//     frame: at least 40 TCK periods, and TCK is at most clk/8, so 320);
//   * a slot TX ('lane tx from S') is started with the lane idle, so the
//     lane pops nothing until 'go' starts it. A program rule (docs/lane.md):
//     started while a frame is still going out, that frame would take the
//     slot's first bytes before 'go' restarts the lane.
// The safety properties hold under exactly that. The bounded waits need one
// more fact, so they are checked only in traces where f_slow is set (a free
// constant): the lane moves at most one byte every 8 cycles, true inside a
// frame at any bit rate. Without it the port can be over-subscribed: rules
// using the memory every other cycle plus a byte each way every 2 cycles
// leave no cycle for the host, which then waits as long as that lasts.

logic f_pv;
initial f_pv = 1'b0;
always_ff @(posedge clk) f_pv <= 1'b1;

logic f_exec_q, f_push_q, f_pop_q;
(* anyconst *) logic f_slow;
logic [3:0] f_pgap, f_ogap;        // cycles since the last push / pop, saturating
logic [6:0] f_hgap;                // cycles since the last host strobe, saturating
logic f_hstrobe;
assign f_hstrobe = wr_addr | wr_data | rd_data | wr_tx | wr_rx;
always_ff @(posedge clk) begin
	f_exec_q <= exec;
	f_push_q <= b_push;
	f_pop_q  <= b_pop;
	f_hgap   <= f_hstrobe ? 7'd0 : ((f_hgap == 7'd127) ? f_hgap : f_hgap + 7'd1);
	f_pgap   <= b_push ? 4'd0 : ((f_pgap == 4'd15) ? f_pgap : f_pgap + 4'd1);
	f_ogap   <= b_pop  ? 4'd0 : ((f_ogap == 4'd15) ? f_ogap : f_ogap + 4'd1);
end
initial begin f_hgap = 7'd127; f_pgap = 4'd15; f_ogap = 4'd15; end

always_comb begin
	if (!f_pv) begin assume (!rst_n); end
	else       begin assume (rst_n); end
	if (f_pv && f_exec_q) assume (!exec);
	if (f_pv && f_push_q) assume (!b_push);
	if (f_pv && f_pop_q)  assume (!b_pop);
	if (f_hgap < 7'd64) assume (!f_hstrobe);
	if (f_slow && f_pgap < 4'd7) assume (!b_push);
	if (go_pend) assume (!b_pop);
	if (f_slow && f_ogap < 4'd7) assume (!b_pop);
	assume ($onehot0({wr_addr, wr_data, rd_data, wr_tx, wr_rx}));
end

// ---- RX: bytes written since the frame began, and the expected address
logic [11:0] f_wr;
logic        f_rx_start, f_tx_start;
assign f_rx_start = wr_rx | (is_rx & slot);
assign f_tx_start = wr_tx | (is_tx & slot);
always_ff @(posedge clk)
	if (!rst_n || f_rx_start) f_wr <= 12'd0;
	else if (g_w)             f_wr <= f_wr + 12'd1;

// ---- TX: the frame's base and length, bytes handed to the lane, and the
// address each prefetched byte came from
logic [10:0] f_tbase, f_raddr, f_baddr;
logic [11:0] f_tlen, f_tn;
logic        f_tdrop;              // the prefetch now returning belongs to an old frame
always_ff @(posedge clk) begin
	if (!rst_n) begin
		f_tbase <= 11'd0; f_tlen <= 12'd0; f_tn <= 12'd0;
	end else if (wr_tx) begin
		f_tbase <= wdata[10:0]; f_tlen <= wdata[22:11]; f_tn <= 12'd0;
	end else if (is_tx && slot) begin
		f_tbase <= cval[10:0]; f_tlen <= {7'd0, cval[15:11]}; f_tn <= 12'd0;
	end else if (b_pop && bvalid) f_tn <= f_tn + 12'd1;
	if (g_t) f_raddr <= m_addr;
	if (rd_who == W_TX) f_baddr <= f_raddr;
end

// ---- host: where the byte in hdata came from; how long requests wait
logic [10:0] f_hdaddr, f_hraddr;
logic [3:0]  f_hw_wait, f_hr_wait, f_t_wait;
always_ff @(posedge clk) begin
	if (g_hr) f_hraddr <= m_addr;
	if (rd_who == W_HOST) f_hdaddr <= f_hraddr;
	if (!rst_n) f_hdaddr <= 11'd0;     // hdata and hptr both reset to 0
	if (!rst_n) begin
		f_hw_wait <= 4'd0; f_hr_wait <= 4'd0; f_t_wait <= 4'd0;
	end else begin
		f_hw_wait <= (hwpend && !g_hw) ? f_hw_wait + 4'd1 : 4'd0;
		f_hr_wait <= (hrreq && !g_hr)  ? f_hr_wait + 4'd1 : 4'd0;
		f_t_wait  <= (treq && !g_t)    ? f_t_wait + 4'd1  : 4'd0;
	end
end

always_comb if (rst_n && f_pv) begin
	// one port: at most one user per cycle, never a read and a write at once
	assert ($onehot0({g_rule, g_w, g_t, g_hw, g_hr}));
	assert (!(m_ren && m_wen));
	// the executing rule never waits: its access happens in its own cycle,
	// at the rule pointer, and a load's byte reaches sr in the next
	if (rule_acc) begin
		assert (g_rule && m_addr == rptr);
		assert (mem_op == M_LOAD ? (m_ren && !m_wen) : (m_wen && m_din == sr_n));
	end
	assert (sr_load == (rd_who == W_RULE));

	// RX: no byte lost and none invented: every byte accepted since the
	// frame began is either written or waiting in the holding register;
	// they land at base, base+1, ... in order; never more than 2048
	assert (rx_cnt <= 12'd2048);
	assert (f_wr + {11'd0, wpend} == rx_cnt);
	if (g_w) assert (m_addr == rbase + f_wr[10:0] && m_din == wbyte);
	if (b_push && rx_buf && rx_cnt != 12'd2048 && !f_rx_start) assert (!wpend || g_w);

	// TX: the lane gets exactly the frame's length in bytes, from base,
	// base+1, ... in order, with 'last' on the final byte and only there
	assert (f_tn <= f_tlen);
	// a fetch is asked for only with nothing in hand or on the way, and
	// bytes left to fetch
	if (treq) assert (!bvalid && rd_who != W_TX && tleft != 12'd0);
	if (rd_who == W_TX) assert (!bvalid);
	if (bvalid) begin
		assert (f_tn < f_tlen);
		assert (f_baddr == f_tbase + f_tn[10:0]);
		assert (blast == (f_tn + 12'd1 == f_tlen));
	end
	// bytes still to fetch + handed over + in hand + on the way = length
	assert (tleft + f_tn + {11'd0, bvalid} + {11'd0, rd_who == W_TX} == f_tlen);
	if (g_t) assert (m_addr == f_tbase + f_tn[10:0] + {10'd0, bvalid});
	assert (tptr == f_tbase + f_tn[10:0] + {10'd0, bvalid} + {10'd0, rd_who == W_TX});
	// a slot TX starts the lane only with the slot's first byte in hand
	if (go) assert (bvalid && f_tn == 12'd0 && tsel);
	if (go_pend) assert (tsel && f_tn == 12'd0);
	// a plain TX op takes its bytes, the first one included, from the FIFO
	// (or from FBUF_TX when the host set it), never from an older slot
	if (is_tx && !slot) assert (tx_buf == tx_cfg[31]);

	// host (with the lane at most one byte every 8 cycles): requests are
	// served within a few cycles whatever the rules do, so a write is never
	// overwritten before it is stored, and a read strobe returns the byte
	// at the host pointer
	if (f_slow) begin
		if (wr_data) assert (!hwpend || g_hw);
		assert (f_hw_wait <= 4'd6);
		assert (f_hr_wait <= 4'd6);
		assert (f_t_wait  <= 4'd3);
		// (induction helpers: how long a request can have been waiting,
		// and that the prefetched byte is the one at hptr once all is done)
		if (hwpend) assert (f_hgap == {3'd0, f_hw_wait});
		if (hrreq && !hwpend) assert (f_hgap <= 7'd14);
		if (rd_who == W_HOST && !hrreq && !hwpend) assert (f_hraddr == hptr);
		if (rd_who != W_HOST && !hrreq && !hwpend) assert (f_hdaddr == hptr);
		// so the prefetch has landed before the next host read strobe
		if (rd_data) assert (!hrreq && rd_who != W_HOST && f_hdaddr == hptr);
	end
end

// non-vacuity (task 'cover')
always_ff @(posedge clk) if (rst_n && f_pv) begin
	cover (b_pop && bvalid && blast && f_tlen == 12'd3);          // a 3-byte frame sent
	cover (g_w && f_wr == 12'd2 && rule_acc == 1'b0);             // 3rd RX byte written
	cover (wpend && g_rule);                                       // RX write delayed by a rule
	cover (rd_data && f_hdaddr == 11'd5);                          // host read of address 5
	cover (go && go_crc);                                          // slot TX with CRC started
	cover (b_push && rx_buf && rx_cnt == 12'd3);                 // 4th RX byte accepted (2048 is proven, too deep to cover)
	// the wait bounds are reached, so they are the worst case, not loose
	cover (f_slow && f_hw_wait == 4'd6);
	cover (f_slow && f_hr_wait == 4'd6);
	cover (f_slow && f_t_wait == 4'd3);
end
`endif

endmodule
