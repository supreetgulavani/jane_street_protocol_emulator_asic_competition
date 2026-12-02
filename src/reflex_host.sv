/**************************************************************
* Filename: reflex_host.sv
* Description: serial loader and control/status/error registers
* 
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 11/19/2026
**************************************************************/

`default_nettype none

module reflex_host (
    input  logic        clk,
    input  logic        rst_n,

    input  logic        tck,
    input  logic        tms,
    input  logic        tdi,
    output logic        tdo,

    // engine control
    output logic        run,
    output logic        init,
    output logic        step,
    output logic        go_evt,
    output logic        srst,
    input  logic        halt_req,

    // configuration
    output logic [7:0]  cfg_od,
    output logic [7:0]  cfg_init_oe,
    output logic [12:0] cfg_init_val,
    output logic        cfg_msb_first,
    output logic [7:0]  cfg_match,
    output logic [7:0]  cfg_mask,
    output logic [12:0] cfg_filter,   // glitch filter on, per input pin

    // rule memory, host side
    output logic        mem_wen,
    output logic        mem_ren,
    output logic [7:0]  mem_addr,
    output logic [63:0] mem_din,
    input  logic [63:0] mem_dout,
    input  logic        mem_busy,     // the rule fetch owns the port this cycle

    // constant table, host side
    output logic        const_we,
    output logic [3:0]  const_addr,
    output logic [15:0] const_wdata,
    input  logic [15:0] const_rdata,

    // FIFOs, host side
    output logic        tx_push,
    output logic [7:0]  tx_wdata,
    output logic        rx_pop,
    input  logic [8:0]  rx_rdata,

    // status
    input  logic [5:0]  state,
    input  logic [1:0]  phase,
    input  logic        tx_empty,
    input  logic        tx_full,
    input  logic        rx_empty,
    input  logic        rx_full,
    input  logic [7:0]  cnt,
    input  logic [7:0]  sr,
    input  logic [15:0] now,
    input  logic [15:0] meas,

    // sticky flags
    input  logic [4:0]  err_set,      // {rx_ovf, tx_unf, tx_ovf, overrun, rule}
    input  logic        evt_set,
    output logic        evt,
    output logic        err_any
);

localparam logic [6:0] CSR_CTRL = 7'd0, CSR_STATUS = 7'd1, CSR_RULE_ADDR = 7'd2,
						CSR_RULE_LO = 7'd3, CSR_RULE_HI = 7'd4, CSR_CONST_ADDR = 7'd5,
						CSR_CONST_DATA = 7'd6, CSR_TX_FIFO = 7'd7, CSR_RX_FIFO = 7'd8,
						CSR_TIMESTAMP = 7'd9, CSR_ERROR = 7'd10, CSR_CHAN_CFG = 7'd11,
						CSR_MATCH = 7'd12, CSR_ID = 7'd13, CSR_FILTER = 7'd14;
localparam logic [31:0] ID_VALUE = 32'h52464C58;  // "RFLX"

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

assign csr_re = sh_q & (bitcnt == 6'd8) & ~shin[7];
assign csr_we = sh_q & (bitcnt == 6'd40) & shin[39];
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

	if (csr_re) begin
	tdo_sr <= rdata;
	end else if (sel && tck_fall && (bitcnt >= 6'd9)) begin
	tdo_sr <= {tdo_sr[30:0], 1'b0};
	end
end
end

assign tdo = tdo_sr[31];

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

assign const_we    = csr_we & (waddr == CSR_CONST_DATA);
assign const_wdata = wdata[15:0];

assign tx_push  = csr_we & (waddr == CSR_TX_FIFO);
assign tx_wdata = wdata[7:0];
assign rx_pop   = csr_re & (raddr == CSR_RX_FIFO);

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
	CSR_RX_FIFO:    rdata = {23'd0, rx_rdata};
	CSR_TIMESTAMP:  rdata = {now, meas};
	CSR_ERROR:      rdata = {23'd0, evt, 3'd0, err};
	CSR_CHAN_CFG:   rdata = {cfg_msb_first, 2'd0, cfg_init_val, cfg_init_oe, cfg_od};
	CSR_MATCH:      rdata = {16'd0, cfg_mask, cfg_match};
	CSR_ID:         rdata = ID_VALUE;
	CSR_FILTER:     rdata = {19'd0, cfg_filter};
	default:        rdata = 32'd0;
endcase
end

endmodule
