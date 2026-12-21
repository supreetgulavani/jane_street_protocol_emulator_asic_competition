/**************************************************************
* Filename: reflex_host.sv
* Description: the serial host port (program loader) and the
*              control, status and error registers
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/21/2026
**************************************************************/

`default_nettype none

module reflex_host (
    input  wire         clk,
    input  wire         rst_n,

    input  wire         tck,
    input  wire         tms,
    input  wire         tdi,
    output logic        tdo,

    // engine control
    output logic        run,
    output logic        init,
    output logic [5:0]  start_state,  // START: the state init starts from
    output logic [31:0] pass_cfg,     // PASS: two pin-to-pin routes
    output logic        step,
    output logic        go_evt,
    output logic        srst,
    input  wire         halt_req,

    // configuration
    output logic [7:0]  cfg_od,
    output logic [7:0]  cfg_init_oe,
    output logic [12:0] cfg_init_val,
    output logic        cfg_msb_first,
    output logic [7:0]  cfg_match,
    output logic [7:0]  cfg_mask,
    output logic [12:0] cfg_filter,   // glitch filter on, per input pin
    output logic [11:0] tmr_scale,    // TIMER_SCALE: {measure, B, A} shifts
    output logic [12:0] inv_in,       // PIN_INV: pin inputs inverted
    output logic [12:0] inv_out,      // PIN_INV: push-pull outputs inverted

    // serial lane configuration (docs/lane.md)
    output logic [31:0] lane_cfg,
    output logic [15:0] lane_period,
    output logic [31:0] crc_poly,
    output logic [31:0] crc_init,
    output logic [31:0] crc_residue,
    output logic [20:0] lane_sync,
    input  wire  [31:0] crc_value,

    // frame buffer (reflex_frame owns its registers; the host decodes them)
    output logic        fb_wr_addr,
    output logic        fb_wr_data,
    output logic        fb_rd_data,
    output logic        fb_wr_tx,
    output logic        fb_wr_rx,
    output logic [31:0] fb_wdata,
    input  wire  [10:0] fb_hptr,
    input  wire  [7:0]  fb_hdata,
    input  wire  [31:0] fb_tx_cfg,
    input  wire  [31:0] fb_rx_cfg,
    input  wire  [11:0] fb_rx_cnt,

    // rule memory, host side
    output logic        mem_wen,
    output logic        mem_ren,
    output logic [7:0]  mem_addr,
    output logic [63:0] mem_din,
    input  wire  [63:0] mem_dout,
    input  wire         mem_busy,     // the rule fetch owns the port this cycle

    // constant table, host side
    output logic        const_we,
    output logic [3:0]  const_addr,
    output logic [15:0] const_wdata,
    input  wire  [15:0] const_rdata,

    // FIFOs, host side
    output logic        tx_push,
    output logic [8:0]  tx_wdata,     // {last, byte}
    output logic        rx_pop,
    input  wire  [9:0]  rx_rdata,     // {valid, last, byte}

    // status
    input  wire  [5:0]  state,
    input  wire  [5:0]  link,         // the return state of a call (read in START)
    input  wire  [1:0]  phase,
    input  wire         tx_empty,
    input  wire         tx_full,
    input  wire         rx_empty,
    input  wire         rx_full,
    input  wire  [7:0]  cnt,
    input  wire  [7:0]  sr,
    input  wire  [15:0] now,
    input  wire  [15:0] meas,

    // sticky flags
    input  wire  [4:0]  err_set,      // {rx_ovf, tx_unf, tx_ovf, overrun, rule}
    input  wire         evt_set,
    output logic        evt,
    output logic        err_any
);

localparam logic [6:0] CSR_CTRL = 7'd0, CSR_STATUS = 7'd1, CSR_RULE_ADDR = 7'd2,
						CSR_RULE_LO = 7'd3, CSR_RULE_HI = 7'd4, CSR_CONST_ADDR = 7'd5,
						CSR_CONST_DATA = 7'd6, CSR_TX_FIFO = 7'd7, CSR_RX_FIFO = 7'd8,
						CSR_TIMESTAMP = 7'd9, CSR_ERROR = 7'd10, CSR_CHAN_CFG = 7'd11,
						CSR_MATCH = 7'd12, CSR_ID = 7'd13, CSR_FILTER = 7'd14,
						// 15 and 16 are the stream commands 0x8F/0x0F and 0x90
						CSR_LANE_CFG = 7'd17, CSR_LANE_BIT = 7'd18, CSR_CRC_POLY = 7'd19,
						CSR_CRC_INIT = 7'd20, CSR_CRC_RESIDUE = 7'd21, CSR_LANE_SYNC = 7'd22,
						CSR_CRC_VALUE = 7'd23, CSR_FBUF_ADDR = 7'd24, CSR_FBUF_DATA = 7'd25,
						CSR_FBUF_TX = 7'd26, CSR_FBUF_RX = 7'd27, CSR_FBUF_RXCNT = 7'd28,
						CSR_START = 7'd29, CSR_PASS = 7'd30, CSR_VERSION = 7'd31,
						CSR_TIMER_SCALE = 7'd32, CSR_PIN_INV = 7'd33;
localparam logic [31:0] ID_VALUE = 32'h52464C58;  // "RFLX"
// VERSION: [7:0] revision, [31:8] one bit per feature a program may check
//   8 lane, 9 frame buffer, 10 pass-through, 11 glitch filter,
//   12 subroutines (START, call/return), 13 timer scale, 14 pin inversion,
//   15 BMC line code, 16 HDLC flags on lane RX, 17 parity bit
localparam logic [31:0] VERSION_VALUE = 32'h0003_FF02;

//serial front
logic [2:0]  h_s1, h_s2;            // (tdi, tms, tck)
logic        tck_p;
logic [5:0]  bitcnt;
logic [39:0] shin;
logic        sh_q;
logic [31:0] tdo_sr;

logic        tck_s, sel, tdi_s, tck_rise, tck_fall;
assign tck_s    = h_s2[0];
assign sel      = ~h_s2[1];
assign tdi_s    = h_s2[2];
assign tck_rise = tck_s & ~tck_p;
assign tck_fall = ~tck_s & tck_p;

logic        csr_re, csr_we;
logic [6:0]  raddr, waddr;
logic [31:0] wdata;
logic [31:0] rdata;

// STREAMING FRAMES. The first byte of a frame picks the mode, then the frame
// stays open in 10-TCK slots for as long as TMS is low:
//   0x8F TX stream   TDI slot {valid, last, byte}: a valid slot is pushed into
//                    the TX FIFO. TDO shows tx_full, live, for flow control.
//   0x0F RX stream   TDO slot {valid, last, byte}: the RX FIFO head. It is
//                    popped only once the host has clocked the whole slot, so
//                    ending the frame never loses a byte.
//   0x90 duplex      both at once.
// Normal 40-bit write and 8+32-bit read frames are unchanged.
logic       cmd_b, st_tx, st_rx, slot_end, ld_next, skip, pres_v;
logic [3:0] st_n;
logic       st_push, st_pop;
assign cmd_b    = sh_q & (bitcnt == 6'd8);
assign slot_end = sh_q & (st_tx | st_rx) & (st_n == 4'd9);
assign st_push  = slot_end & st_tx & shin[9];
assign st_pop   = slot_end & st_rx & pres_v;

always_ff @(posedge clk) begin
	if (!rst_n || !sel) begin
		st_tx <= 1'b0;
		st_rx <= 1'b0;
		st_n  <= 4'd0;
	end else if (cmd_b) begin
		st_tx <= (shin[7:0] == 8'h8F) | (shin[7:0] == 8'h90);
		st_rx <= (shin[7:0] == 8'h0F) | (shin[7:0] == 8'h90);
		st_n  <= 4'd0;
	end else if (sh_q && (st_tx || st_rx)) begin
		st_n  <= (st_n == 4'd9) ? 4'd0 : st_n + 4'd1;
	end
end

assign csr_re = cmd_b & ~shin[7];
assign csr_we = sh_q & (bitcnt == 6'd40) & shin[39] & ~st_tx & ~st_rx;
assign raddr  = shin[6:0];
assign waddr  = shin[38:32];
assign wdata  = shin[31:0];

always_ff @(posedge clk) begin
if (!rst_n) begin
	h_s1   <= 3'b010;
	h_s2   <= 3'b010;
	tck_p  <= 1'b0;
	bitcnt <= 6'd0;
	shin   <= 40'd0;
	sh_q   <= 1'b0;
	tdo_sr <= 32'd0;
	ld_next <= 1'b0;
	skip   <= 1'b0;
	pres_v <= 1'b0;
end else begin
	h_s1  <= {tdi, tms, tck};
	h_s2  <= h_s1;
	tck_p <= tck_s;
	sh_q  <= sel & tck_rise;

	if (!sel) begin
	bitcnt <= 6'd0;
	end else if (tck_rise) begin
	shin   <= {shin[38:0], tdi_s};
	bitcnt <= (bitcnt == 6'd63) ? 6'd63 : bitcnt + 6'd1;
	end

	// RX streams present the FIFO head at the start of each slot (at the
	// command, then one cycle after the pop at each slot end) and skip the
	// shift on the falling edge that follows, as a normal read does.
	ld_next <= slot_end & st_rx;
	if (cmd_b && ((shin[7:0] == 8'h0F) || (shin[7:0] == 8'h90))) begin
	// first slot: the falling edge after the command is skipped anyway
	// (bitcnt is still 8), exactly as for a normal read
	tdo_sr <= {rx_rdata, 22'd0};
	pres_v <= rx_rdata[9];
	end else if (ld_next) begin
	tdo_sr <= {rx_rdata, 22'd0};
	pres_v <= rx_rdata[9];
	skip   <= 1'b1;
	end else if (csr_re) begin
	tdo_sr <= rdata;
	end else if (sel && tck_fall && (bitcnt >= 6'd9)) begin
	if (skip) skip <= 1'b0;
	else      tdo_sr <= {tdo_sr[30:0], 1'b0};
	end
end
end

assign tdo = (st_tx & ~st_rx) ? tx_full : tdo_sr[31];

// registers
logic [7:0]  rule_addr;
logic [31:0] rule_lo, rule_hi;
logic        rb_q;
logic [4:0]  err;
logic        go_q;

logic wr_ctrl;
assign wr_ctrl = csr_we & (waddr == CSR_CTRL);

assign init   = wr_ctrl & wdata[1];
assign step   = wr_ctrl & wdata[2];
assign srst   = wr_ctrl & wdata[4];
assign go_evt = go_q;

// a host access that collides with a rule fetch waits (at most 4 cycles).
// wdata stays valid meanwhile: TCK is at most clk/8, so the shift register
// does not move for at least 8 cycles after a frame completes.
logic       want_w, want_r, wpend, rpend;
logic [7:0] paddr;
assign want_w   = csr_we & (waddr == CSR_RULE_HI);
assign want_r   = csr_we & (waddr == CSR_RULE_ADDR) & wdata[31];
assign mem_wen  = (want_w | wpend) & ~mem_busy;
assign mem_ren  = (want_r | rpend) & ~mem_busy;
assign mem_addr = (wpend | rpend) ? paddr : want_w ? rule_addr : wdata[7:0];
always_ff @(posedge clk) begin
	if (!rst_n) begin
		wpend <= 1'b0;
		rpend <= 1'b0;
		paddr <= 8'd0;
	end else begin
		wpend <= (want_w | wpend) & mem_busy;
		rpend <= (want_r | rpend) & mem_busy;
		if (want_w) paddr <= rule_addr;
		else if (want_r) paddr <= wdata[7:0];
	end
end
assign mem_din  = {wdata, rule_lo};

assign fb_wr_addr = csr_we & (waddr == CSR_FBUF_ADDR);
assign fb_wr_data = csr_we & (waddr == CSR_FBUF_DATA);
assign fb_rd_data = csr_re & (raddr == CSR_FBUF_DATA);
assign fb_wr_tx   = csr_we & (waddr == CSR_FBUF_TX);
assign fb_wr_rx   = csr_we & (waddr == CSR_FBUF_RX);
assign fb_wdata   = wdata;

assign const_we    = csr_we & (waddr == CSR_CONST_DATA);
assign const_wdata = wdata[15:0];

assign tx_push  = (csr_we & (waddr == CSR_TX_FIFO)) | st_push;
assign tx_wdata = st_push ? shin[8:0] : wdata[8:0];      // {last, byte}
assign rx_pop   = (csr_re & (raddr == CSR_RX_FIFO)) | st_pop;

assign err_any = |err;

always_ff @(posedge clk) begin
if (!rst_n) begin
	run           <= 1'b0;
	go_q          <= 1'b0;
	rb_q          <= 1'b0;
	rule_addr     <= 8'd0;
	rule_lo       <= 32'd0;
	rule_hi       <= 32'd0;
	const_addr    <= 4'd0;
	cfg_od        <= 8'd0;
	cfg_init_oe   <= 8'd0;
	cfg_init_val  <= 13'd0;
	cfg_msb_first <= 1'b0;
	cfg_match     <= 8'd0;
	cfg_mask      <= 8'd0;
	cfg_filter    <= 13'd0;
	lane_cfg      <= 32'd0;
	lane_period   <= 16'd0;
	crc_poly      <= 32'd0;
	crc_init      <= 32'd0;
	crc_residue   <= 32'd0;
	lane_sync     <= 21'd0;
	start_state   <= 6'd0;
	pass_cfg      <= 32'd0;
	tmr_scale     <= 12'd0;
	inv_in        <= 13'd0;
	inv_out       <= 13'd0;
	err           <= 5'd0;
	evt           <= 1'b0;
end else begin
	go_q <= wr_ctrl & wdata[3];
	rb_q <= mem_ren;

	if (halt_req) run <= 1'b0;
	err <= err | err_set;
	if (evt_set) evt <= 1'b1;

	if (rb_q) begin
	rule_lo <= mem_dout[31:0];
	rule_hi <= mem_dout[63:32];
	end

	if (csr_we) begin
	case (waddr)
		CSR_CTRL:
			run <= wdata[0];
		CSR_RULE_ADDR:  
			rule_addr <= wdata[7:0];
		CSR_RULE_LO:    
			rule_lo <= wdata;
		CSR_RULE_HI: begin
			rule_hi   <= wdata;
			rule_addr <= rule_addr + 8'd1;
		end
		CSR_CONST_ADDR: 
			const_addr <= wdata[3:0];
		CSR_CONST_DATA: 
			const_addr <= const_addr + 4'd1;
		CSR_ERROR: begin
			err <= (err | err_set) & ~wdata[4:0];
			if (wdata[8]) evt <= 1'b0;
		end
		CSR_CHAN_CFG: begin
			cfg_od        <= wdata[7:0];
			cfg_init_oe   <= wdata[15:8];
			cfg_init_val  <= wdata[28:16];
			cfg_msb_first <= wdata[31];
		end
		CSR_MATCH: begin
			cfg_match <= wdata[7:0];
			cfg_mask  <= wdata[15:8];
		end
		CSR_FILTER:
			cfg_filter <= wdata[12:0];
		CSR_LANE_CFG:    lane_cfg    <= wdata;
		CSR_LANE_BIT:    lane_period <= wdata[15:0];
		CSR_CRC_POLY:    crc_poly    <= wdata;
		CSR_CRC_INIT:    crc_init    <= wdata;
		CSR_CRC_RESIDUE: crc_residue <= wdata;
		CSR_LANE_SYNC:   lane_sync   <= wdata[20:0];
		CSR_START:       start_state <= wdata[5:0];
		CSR_PASS:        pass_cfg    <= wdata & 32'h01FF_01FF;
		CSR_TIMER_SCALE: tmr_scale   <= wdata[11:0];
		CSR_PIN_INV: begin
			inv_in  <= wdata[12:0];
			inv_out <= wdata[28:16];
		end
		default: ;
	endcase
	end

	if (srst) begin
	err <= 5'd0;
	evt <= 1'b0;
	end
end
end

// read mux
always_comb begin
rdata = 32'd0;
case (raddr)
	CSR_CTRL:       rdata = {31'd0, run};
	CSR_STATUS:     rdata = {sr, cnt, 1'b0, err_any, evt, rx_full, rx_empty, tx_full, tx_empty, run, phase, state};
	CSR_RULE_ADDR:  rdata = {24'd0, rule_addr};
	CSR_RULE_LO:    rdata = rule_lo;
	CSR_RULE_HI:    rdata = rule_hi;
	CSR_CONST_ADDR: rdata = {28'd0, const_addr};
	CSR_CONST_DATA: rdata = {16'd0, const_rdata};
	CSR_RX_FIFO:    rdata = {22'd0, rx_rdata[8], rx_rdata[9], rx_rdata[7:0]};  // [9] last, [8] valid
	CSR_TIMESTAMP:  rdata = {now, meas};
	CSR_ERROR:      rdata = {23'd0, evt, 3'd0, err};
	CSR_CHAN_CFG:   rdata = {cfg_msb_first, 2'd0, cfg_init_val, cfg_init_oe, cfg_od};
	CSR_MATCH:      rdata = {16'd0, cfg_mask, cfg_match};
	CSR_ID:         rdata = ID_VALUE;
	CSR_FILTER:     rdata = {19'd0, cfg_filter};
	CSR_LANE_CFG:   rdata = lane_cfg;
	CSR_LANE_BIT:   rdata = {16'd0, lane_period};
	CSR_CRC_POLY:   rdata = crc_poly;
	CSR_CRC_INIT:   rdata = crc_init;
	CSR_CRC_RESIDUE: rdata = crc_residue;
	CSR_LANE_SYNC:  rdata = {11'd0, lane_sync};
	CSR_CRC_VALUE:  rdata = crc_value;
	CSR_FBUF_ADDR:  rdata = {21'd0, fb_hptr};
	CSR_FBUF_DATA:  rdata = {24'd0, fb_hdata};
	CSR_FBUF_TX:    rdata = fb_tx_cfg;
	CSR_FBUF_RX:    rdata = fb_rx_cfg;
	CSR_FBUF_RXCNT: rdata = {20'd0, fb_rx_cnt};
	CSR_START:      rdata = {18'd0, link, 2'd0, start_state};
	CSR_PASS:       rdata = pass_cfg;
	CSR_VERSION:    rdata = VERSION_VALUE;
	CSR_TIMER_SCALE: rdata = {20'd0, tmr_scale};
	CSR_PIN_INV:    rdata = {3'd0, inv_out, 3'd0, inv_in};
	default:        rdata = 32'd0;
endcase
end

endmodule
