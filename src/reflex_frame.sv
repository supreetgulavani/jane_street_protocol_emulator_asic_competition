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
* Revision Date: 12/03/2026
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
assign tx_buf = tx_cfg[31] | tsel;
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
		if (is_tx && !slot) tsel <= 1'b0;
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
			tx_cfg  <= wdata;
			tptr    <= wdata[10:0];
			tleft   <= wdata[22:11];
			bvalid  <= 1'b0;
			treq    <= (wdata[22:11] != 12'd0);
			tsel    <= 1'b0;
			go_pend <= 1'b0;
			if (g_t) rd_who <= W_NONE;
		end
		if (wr_rx) begin
			rx_cfg <= wdata;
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

endmodule
