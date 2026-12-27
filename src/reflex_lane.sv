/**************************************************************
* Filename: reflex_lane.sv
* Description: serial lane: a bit-serial transmitter and receiver
*              beside the rule engine. The rules decide what and
*              when; the lane does every bit: bit timing, line code
*              (NRZ, NRZI, Manchester, biphase mark), bit stuffing,
*              CRC (1 to 32 bits), sync-byte hunt and end-of-frame
*              patterns. See docs/lane.md. The reference model
*              (compiler/reflex_c/model.py) mirrors it cycle for
*              cycle.
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/21/2026
**************************************************************/

`default_nettype none

module reflex_lane (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         init,

    // configuration (host registers)
    input  wire  [31:0] cfg,          // LANE_CFG, fields below
    input  wire  [15:0] period,       // cycles per bit (per half-bit in Manchester and BMC)
    input  wire  [31:0] poly,         // CRC polynomial (reflected when cfg.crc_refl)
    input  wire  [31:0] crc_init,     // CRC start value
    input  wire  [31:0] residue,      // RX: CRC value after a good frame
    input  wire  [20:0] sync,         // [8] RX hunts for sync byte [7:0] first;
                                      // [12:9] TX, [15:13] RX: bytes at the start
                                      // of a frame that the CRC does not cover;
                                      // [18:16] bits in a frame's first byte (0: 8);
                                      // [19] TX check: the line must equal the bit
                                      // sent at mid-bit; [20] RX ends after a CAN
                                      // frame (length from the DLC)

    // operation of the executing rule
    input  wire         exec,
    input  wire  [2:0]  op,

    // TX FIFO, read side
    input  wire         tx_empty,
    input  wire  [8:0]  tx_head,      // {last, byte}
    output logic        tx_pop,

    // RX FIFO, write side
    output logic        rx_push,
    output logic [7:0]  rx_byte,

    // pins
    input  wire  [12:0] pin_lvl,      // what the matcher sees (synchronized, filtered)
    output logic        own_p,        // the lane drives channel ch_p ...
    output logic        own_n,        // ... and ch_n
    output logic        lvl_p,
    output logic        lvl_n,

    // to the matcher
    output logic        ev_done,      // TX: last bit (and CRC, end pattern) sent
    output logic        ev_byte,      // RX: a byte went into the RX FIFO
    output logic        ev_end,       // RX: Manchester or BMC line went idle (frame over),
                                      // or an HDLC flag (stuffing mode 3; RX goes on)
    output logic        ev_err,       // TX underrun, RX stuffing, Manchester or BMC error,
                                      // HDLC abort
    output logic        crc_ok,       // RX CRC equals the residue (level); in stuffing
                                      // mode 3, as it was after the last whole byte
    output logic        busy,         // TX or RX running (level)
    output logic [31:0] crc_value     // RX CRC, readable by the host
);

// ---------------------------------------------------------------- config
// line codes: 0 NRZ, 1 NRZI, 2 Manchester, 3 biphase mark (BMC: the line
// changes at every bit boundary, and at mid-bit for a 1); stuffing: 0 none, 1 after N ones,
// 2 after N equal bits, 3 after N ones with HDLC flags on RX (N+1 ones then a 0
// is a flag, N+2 ones an abort; TX is the same as 1); end patterns: 0 none,
// 1 USB (SE0 SE0 J), 2 hold 1
localparam logic [1:0] C_NRZI = 2'd1, C_MAN = 2'd2, C_BMC = 2'd3;
localparam logic [1:0] S_ONES = 2'd1, S_EQUAL = 2'd2, S_FLAGS = 2'd3;
localparam logic [1:0] E_NONE = 2'd0, E_USB = 2'd1;
localparam logic [2:0] L_TX = 3'd1, L_TX_CRC = 3'd2, L_ABORT = 3'd3, L_RX = 3'd4,
                       L_RX_STOP = 3'd5, L_CRC_RESET = 3'd6;
localparam logic [1:0] P_DATA = 2'd0, P_CRC = 2'd1, P_END = 2'd2;

logic [1:0] code, smode, endm;
logic [2:0] sn;
logic       lsb, pen, nen, crefl, cinv;
logic [3:0] rxpin;
logic [5:0] cw;
logic [2:0] fb;                    // bits in the first byte of a frame, 0 = 8
logic       chk, canf;
logic       sones, hflag;          // stuffing after N ones (modes 1 and 3); HDLC flags (3)
assign fb    = sync[18:16];
assign chk   = sync[19];
assign canf  = sync[20];
assign code  = cfg[1:0];
assign smode = cfg[3:2];
assign sones = (smode == S_ONES) || (smode == S_FLAGS);
assign hflag = (smode == S_FLAGS);
assign sn    = cfg[6:4];
assign lsb   = cfg[7];
assign pen   = cfg[16];
assign nen   = cfg[17];
assign rxpin = cfg[21:18];
assign endm  = cfg[23:22];
assign cw    = cfg[29:24];
assign crefl = cfg[30];
assign cinv  = cfg[31];

// cmask: the low cw bits; ctop: one-hot, bit cw-1 (mod 32) of the CRC,
// the bit that leaves it MSB-first. Both are registered from LANE_CFG: the
// shift and the variable index were the chip's worst setup path, and the
// host changes cfg only while the lane is idle, frames before any use.
logic [31:0] cmask, ctop;
always_ff @(posedge clk) begin
	if (!rst_n) begin
		cmask <= 32'd0;
		ctop  <= 32'd0;
	end else begin
		cmask <= (cw >= 6'd32) ? 32'hFFFF_FFFF : ((32'd1 << cw) - 32'd1);
		ctop  <= 32'd1 << (cw[4:0] - 5'd1);
	end
end

logic [15:0] per1;                 // period - 1, at least 0
assign per1 = (period == 16'd0) ? 16'd0 : period - 16'd1;

// one CRC step on bit d. TX and RX each have their own copy, with no local
// variables: Icarus shares a function's variables between the processes
// that call it, and two always_comb blocks calling one function in the same
// cycle then wake each other forever (a zero-time loop, seen in simulation).
function automatic logic [31:0] crc_step_tx(input logic [31:0] c, input logic d,
                                            input logic refl, input logic [31:0] t,  // one-hot top bit
                                            input logic [31:0] p, input logic [31:0] m);
	crc_step_tx = refl ? (((c >> 1) ^ ((c[0] ^ d) ? p : 32'd0)) & m)
	                   : (((c << 1) ^ (((|(c & t)) ^ d) ? p : 32'd0)) & m);
endfunction
function automatic logic [31:0] crc_step_rx(input logic [31:0] c, input logic d,
                                            input logic refl, input logic [31:0] t,
                                            input logic [31:0] p, input logic [31:0] m);
	crc_step_rx = refl ? (((c >> 1) ^ ((c[0] ^ d) ? p : 32'd0)) & m)
	                   : (((c << 1) ^ (((|(c & t)) ^ d) ? p : 32'd0)) & m);
endfunction

logic op_tx, op_abort, op_rx, op_rx_stop, op_crc_reset;
assign op_tx        = exec & ((op == L_TX) | (op == L_TX_CRC));
assign op_abort     = exec & (op == L_ABORT);
assign op_rx        = exec & (op == L_RX);
assign op_rx_stop   = exec & (op == L_RX_STOP);
assign op_crc_reset = exec & (op == L_CRC_RESET);

// =================================================================== TX
// x: the RX pin, also what the TX check reads back
logic        x, edge_x, xq;
assign x      = (rxpin < 4'd13) ? pin_lvl[rxpin] : 1'b0;
assign edge_x = x ^ xq;

// One "slot" is one bit (one half-bit in Manchester and BMC, one end-pattern
// step). code[1] is set for both half-bit codes.
// A slot lasts 'period' cycles; at its end the next slot starts.
logic        tx_on, crc_app, half, cur, lvl, se0, lastb, spend, sbit, runb, ein, tfst;
logic [1:0]  tph;
logic [15:0] tcnt;
logic [7:0]  sh;
logic [3:0]  nb;
logic [2:0]  run, ei;
logic [5:0]  cleft;
logic [31:0] tcrc;
logic [3:0]  tskip;

// next values
logic        n_tx_on, n_crc_app, n_half, n_cur, n_lvl, n_se0, n_lastb, n_spend,
             n_sbit, n_runb, n_ein, n_tfst;
logic [1:0]  n_tph;
logic [15:0] n_tcnt;
logic [7:0]  n_sh;
logic [3:0]  n_nb;
logic [2:0]  n_run, n_ei;
logic [5:0]  n_cleft;
logic [31:0] n_tcrc;
logic [3:0]  n_tskip;
logic        t_done, t_err;

// working values: a start first puts the transmitter in its start state
// ("base" values), then the slot logic below runs from those
logic        b_spend, b_crc_app, b_runb, b_lvl, b_lastb;
logic [1:0]  b_tph;
logic [3:0]  b_nb;
logic [2:0]  b_run;
logic [31:0] b_tcrc;
logic [3:0]  b_tskip;
logic        take, bit_v, have_bit, is_stuff, last_v;
logic [7:0]  byte_v;
logic [3:0]  bits_v;
logic [31:0] cv;
logic [2:0]  elen, ei_now;

always_comb begin
	n_tx_on = tx_on;  n_crc_app = crc_app; n_half = half;   n_cur = cur;
	n_lvl   = lvl;    n_se0     = se0;     n_lastb = lastb; n_spend = spend;
	n_sbit  = sbit;   n_runb    = runb;    n_ein   = ein;   n_tph   = tph;
	n_tcnt  = tcnt;   n_sh      = sh;      n_nb    = nb;    n_run   = run;
	n_ei    = ei;     n_cleft   = cleft;   n_tcrc  = tcrc;  n_tskip = tskip;
	n_tfst  = tfst;
	t_done  = 1'b0;   t_err     = 1'b0;    tx_pop  = 1'b0;
	bit_v   = 1'b0;   have_bit  = 1'b0;    is_stuff = 1'b0; last_v = 1'b0;
	byte_v  = 8'd0;   bits_v    = 4'd0;    cv      = 32'd0;
	// BMC with no end pattern still sends one end slot: the edge that closes
	// the last bit, which the receiver needs to decode it
	elen    = (endm == E_USB) ? 3'd3 : (endm == E_NONE) ? 3'd1 : 3'd6;
	ei_now  = ein ? ei + 3'd1 : 3'd0;

	b_spend = spend; b_crc_app = crc_app; b_runb = runb;
	b_lvl  = lvl;   b_lastb = lastb; b_tph = tph; b_nb = nb; b_run = run;
	b_tcrc = tcrc; b_tskip = tskip;
	if (op_tx) begin
		b_spend = 1'b0; b_crc_app = (op == L_TX_CRC); b_runb = 1'b0;
		// the line idles at 1 (J for USB); BMC idles at 0, so the first
		// bit starts with a change to 1
		b_lvl  = (code != C_BMC);
		b_lastb = 1'b0; b_tph = P_DATA; b_nb = 4'd0; b_run = 3'd0;
		b_tcrc = crc_init & cmask; b_tskip = sync[12:9];
		n_tskip = b_tskip;
		n_tx_on = 1'b1; n_crc_app = b_crc_app; n_ein = 1'b0; n_se0 = 1'b0;
		n_half = 1'b0; n_spend = 1'b0; n_runb = 1'b0; n_run = 3'd0;
		n_tph = P_DATA; n_nb = 4'd0; n_tcrc = b_tcrc; n_lvl = 1'b1; n_lastb = 1'b0;
		n_tfst = 1'b1;
	end

	// a slot ends (or a start begins the first one). A Manchester or BMC
	// first half becomes its second half; every other slot end takes the
	// next bit.
	take = op_tx | (tx_on & (tcnt == 16'd0));
	// (end-pattern slots, ein, are whole slots; the last bit before them
	// still gets its second half)
	if (take && !op_tx && code[1] && !half && !ein) begin
		n_half = 1'b1;
		// Manchester: the bit itself; BMC: a 1 changes the line at mid-bit
		n_lvl  = (code == C_BMC) ? (lvl ^ cur) : cur;
		n_tcnt = per1;
	end else if (take) begin
		n_half = 1'b0;
		n_tcnt = per1;
		if (b_spend) begin
			bit_v = sbit; have_bit = 1'b1; is_stuff = 1'b1;
			n_spend = 1'b0;
		end else if (b_tph == P_DATA) begin
			if (b_nb == 4'd0) begin
				if (tx_empty) begin
					n_tx_on = 1'b0; t_err = 1'b1;          // underrun: stop
				end else begin
					tx_pop = 1'b1;
					byte_v = tx_head[7:0]; last_v = tx_head[8]; bits_v = 4'd8;
					// a short first byte: its low fb bits, in send order
					if (n_tfst && fb != 3'd0) begin
						bits_v = {1'b0, fb};
						if (!lsb) byte_v = tx_head[7:0] << (4'd8 - {1'b0, fb});
					end
					n_tfst = 1'b0;
				end
			end else begin
				byte_v = sh; last_v = b_lastb; bits_v = b_nb;
			end
			if (bits_v != 4'd0) begin
				bit_v    = lsb ? byte_v[0] : byte_v[7];
				have_bit = 1'b1;
				n_sh     = lsb ? {1'b0, byte_v[7:1]} : {byte_v[6:0], 1'b0};
				n_nb     = bits_v - 4'd1;
				n_lastb  = last_v;
				if (b_tskip == 4'd0)
					n_tcrc = crc_step_tx(b_tcrc, bit_v, crefl, ctop, poly, cmask);
				else if (bits_v == 4'd1)
					n_tskip = b_tskip - 4'd1;           // a byte the CRC skips
				if (bits_v == 4'd1 && last_v) begin
					n_tph   = b_crc_app ? P_CRC : P_END;
					n_cleft = cw;
				end
			end
		end else if (b_tph == P_CRC) begin
			cv       = cinv ? ~b_tcrc : b_tcrc;
			bit_v    = crefl ? cv[0] : |(cv & ctop);
			have_bit = 1'b1;
			n_tcrc   = crefl ? (b_tcrc >> 1) : ((b_tcrc << 1) & cmask);
			n_cleft  = cleft - 6'd1;
			if (cleft == 6'd1) n_tph = P_END;
		end else begin
			// end pattern: USB = SE0, SE0, J; HOLD = six slots at 1. BMC
			// changes the line in the first end slot (it closes the last
			// bit), then holds it: HOLD is six slots at that level.
			if ((endm == E_NONE && code != C_BMC) || (ein && ei_now == elen)) begin
				n_tx_on = 1'b0; t_done = 1'b1; n_se0 = 1'b0; n_ein = 1'b0;
			end else begin
				n_ei  = ei_now;
				n_ein = 1'b1;
				n_se0 = (endm == E_USB) && (ei_now < 3'd2);
				n_lvl = (code != C_BMC) ? 1'b1 : (ein ? lvl : ~lvl);
			end
		end

		if (have_bit) begin
			// stuffing (data and CRC bits; a stuff bit starts a new run)
			if (sones) begin
				n_run = (is_stuff || !bit_v) ? 3'd0 : b_run + 3'd1;
				if (!is_stuff && bit_v && n_run == sn) begin n_spend = 1'b1; n_sbit = 1'b0; end
			end else if (smode == S_EQUAL) begin
				n_run  = (is_stuff || b_run == 3'd0 || bit_v != b_runb) ? 3'd1 : b_run + 3'd1;
				n_runb = bit_v;
				if (!is_stuff && n_run == sn) begin n_spend = 1'b1; n_sbit = ~bit_v; end
			end
			// line code
			case (code)
				C_NRZI:  n_lvl = bit_v ? b_lvl : ~b_lvl;
				C_MAN:   begin n_lvl = ~bit_v; n_cur = bit_v; end
				C_BMC:   begin n_lvl = ~b_lvl; n_cur = bit_v; end
				default: n_lvl = bit_v;
			endcase
		end
	end else if (tx_on) begin
		n_tcnt = tcnt - 16'd1;
		// TX check (NRZ): at mid-bit the line must be what is sent; a
		// recessive 1 read as 0 is lost arbitration. Stop, error event.
		if (chk && tcnt == {1'b0, period[15:1]} && x != lvl) begin
			n_tx_on = 1'b0; t_err = 1'b1;
		end
	end

	if (op_abort || init) begin
		n_tx_on = 1'b0; n_se0 = 1'b0; t_done = 1'b0; t_err = 1'b0; tx_pop = 1'b0;
	end
end

always_ff @(posedge clk) begin
	if (!rst_n) begin
		tx_on <= 1'b0; crc_app <= 1'b0; half <= 1'b0; cur <= 1'b0; lvl <= 1'b1;
		se0 <= 1'b0; lastb <= 1'b0; spend <= 1'b0; sbit <= 1'b0; runb <= 1'b0;
		ein <= 1'b0; tph <= P_DATA; tcnt <= 16'd0; sh <= 8'd0; nb <= 4'd0;
		run <= 3'd0; ei <= 3'd0; cleft <= 6'd0; tcrc <= 32'd0; tskip <= 4'd0;
		tfst <= 1'b0;
	end else begin
		tx_on <= n_tx_on; crc_app <= n_crc_app; half <= n_half; cur <= n_cur;
		lvl <= n_lvl; se0 <= n_se0; lastb <= n_lastb; spend <= n_spend;
		sbit <= n_sbit; runb <= n_runb; ein <= n_ein; tph <= n_tph;
		tcnt <= n_tcnt; sh <= n_sh; nb <= n_nb; run <= n_run; ei <= n_ei;
		cleft <= n_cleft; tcrc <= n_tcrc; tskip <= n_tskip; tfst <= n_tfst;
	end
end

assign own_p = tx_on & pen;
assign own_n = tx_on & nen;
assign lvl_p = ~se0 & lvl;
assign lvl_n = ~se0 & ~lvl;

// =================================================================== RX
logic        rx_on, rwait, rprev, rsync, msync, mmid;
logic [15:0] rcnt;
logic [7:0]  rsh, hs;
logic [3:0]  rnb;
logic [2:0]  rrun;
logic        rrunb;
logic [7:0]  mg;               // cycles since the last edge (Manchester, BMC)
logic [31:0] rcrc;
logic [2:0]  rskip;
// CAN frame end (sync[20]): rbc counts the header bytes; after the third
// (ID0 RTR IDE r0 DLC) rleft counts the data and CRC bits still to come;
// rph 0 header, 1 data and CRC, 2 a stuff bit after the CRC still to come.
// rfst: the next byte pushed is the first (short when fb != 0).
logic        rfst;
logic [1:0]  rph, rbc;
logic [6:0]  rleft;

logic        n_rfst;
logic [1:0]  n_rph, n_rbc;
logic [6:0]  n_rleft;
logic [3:0]  r_fnb;            // where the bit count of a frame's first byte starts
logic [3:0]  r_dlc;
logic        r_crcb;           // the bit just received is a CRC bit (CAN)
logic        n_rx_on, n_rwait, n_rprev, n_rsync, n_msync, n_mmid, n_rrunb;
logic [15:0] n_rcnt;
logic [7:0]  n_rsh, n_hs, n_mg;
logic [3:0]  n_rnb;
logic [2:0]  n_rrun;
logic [31:0] n_rcrc;
logic [2:0]  n_rskip;
logic        r_byte, r_end, r_err, raw_v, raw_ok, d_v, d_ok;
logic        r_flag, r_algn;   // HDLC: a flag; a flag or an abort (start a new frame)
logic [7:0]  t_iv, half_c, long_th, end_th;

always_comb begin
	n_rx_on = rx_on; n_rwait = rwait; n_rprev = rprev; n_rsync = rsync;
	n_msync = msync; n_mmid  = mmid;  n_rrunb = rrunb; n_rcnt  = rcnt;
	n_rsh   = rsh;   n_hs    = hs;    n_mg    = mg;    n_rnb   = rnb;
	n_rrun  = rrun;  n_rcrc  = rcrc;  n_rskip = rskip;
	n_rfst  = rfst;  n_rph   = rph;   n_rbc   = rbc;   n_rleft = rleft;
	r_fnb   = (fb == 3'd0) ? 4'd0 : 4'd8 - {1'b0, fb};
	r_dlc   = 4'd0;  r_crcb  = 1'b0;
	r_byte  = 1'b0;  r_end   = 1'b0;  r_err   = 1'b0;
	r_flag  = 1'b0;  r_algn  = 1'b0;
	raw_v   = 1'b0;  raw_ok  = 1'b0;  d_v     = 1'b0;  d_ok    = 1'b0;
	rx_push = 1'b0;  rx_byte = 8'd0;
	half_c  = (period[15:8] != 8'd0) ? 8'hFF : period[7:0];
	long_th = half_c + {1'b0, half_c[7:1]};          // 1.5 half-bits
	end_th  = (long_th > 8'd84) ? 8'hFE : long_th + long_th;   // 3 half-bits
	t_iv    = mg + 8'd1;

	if (op_rx) begin
		n_rx_on = 1'b1; n_rwait = 1'b1; n_rprev = x; n_rsync = ~sync[8];
		n_msync = 1'b0; n_mmid = 1'b0; n_rnb = 4'd0; n_rrun = 3'd0;
		n_rrunb = 1'b0; n_mg = 8'd0; n_rcrc = crc_init & cmask; n_hs = 8'd0;
		n_rskip = sync[15:13];
		n_rnb = r_fnb; n_rsh = 8'd0; n_rfst = 1'b1; n_rph = 2'd0; n_rbc = 2'd0;
	end else if (rx_on) begin
		if (code[1]) begin
			// Manchester and BMC: classify the spacing of edges
			n_mg = (mg == 8'hFF) ? mg : mg + 8'd1;
			if (edge_x) begin
				n_mg = 8'd0;
				if (rwait) begin
					n_rwait = 1'b0;                      // first edge: start timing
					// BMC: a frame from idle starts at a bit boundary
					if (code == C_BMC) n_msync = 1'b1;
				end else if (code == C_BMC) begin
					// BMC: a whole bit between edges is a 0, two halves a 1;
					// mmid: one half of a 1 seen. A whole bit always ends at
					// a boundary, so after an error the phase is right again.
					if (t_iv > long_th) begin
						if (mmid) r_err = 1'b1;
						else begin raw_v = 1'b0; raw_ok = 1'b1; end
						n_mmid = 1'b0;
					end else if (mmid) begin
						raw_v = 1'b1; raw_ok = 1'b1; n_mmid = 1'b0;
					end else begin
						n_mmid = 1'b1;
					end
				end else if (t_iv > long_th) begin       // a whole bit: mid to mid
					if (msync && !mmid) r_err = 1'b1;
					else begin raw_v = x; raw_ok = 1'b1; end
					n_msync = 1'b1; n_mmid = 1'b1;
				end else if (msync) begin               // half a bit
					if (mmid) n_mmid = 1'b0;             // a boundary edge
					else begin raw_v = x; raw_ok = 1'b1; n_mmid = 1'b1; end
				end
			end else if (msync && !rwait && mg >= end_th) begin
				n_rx_on = 1'b0; r_end = 1'b1;            // the line went idle
			end
		end else begin
			// NRZ and NRZI: resync to mid-bit on every edge
			if (rwait) begin
				if (edge_x) begin n_rwait = 1'b0; n_rcnt = {1'b0, period[15:1]}; end
			end else if (edge_x) begin
				n_rcnt = {1'b0, period[15:1]};
			end else if (rcnt == 16'd0) begin
				n_rcnt = per1;
				raw_ok = 1'b1;
				raw_v  = (code == C_NRZI) ? (x == rprev) : x;
				n_rprev = x;
			end else begin
				n_rcnt = rcnt - 16'd1;
			end
		end

		// remove stuff bits. With HDLC flags (S_FLAGS) a run of N+1 ones is
		// not an error yet: rrun holds N+1 until the next bit, a 0 (a flag)
		// or a 1 (an abort). After an abort rrun holds 7 (N is at most 5
		// then) and the ones that follow are not data, until a 0.
		if (raw_ok) begin
			if (sones) begin
				if (rrun == sn) begin
					// the stuff bit; a 1 instead is a stuffing error, or with
					// flags the (N+1)th one of a flag or an abort
					n_rrun = (raw_v && hflag) ? sn + 3'd1 : 3'd0;
					if (raw_v && !hflag) r_err = 1'b1;
				end else if (hflag && rrun == sn + 3'd1) begin
					r_algn = 1'b1;
					if (raw_v) begin r_err = 1'b1; n_rrun = 3'd7; end       // abort
					else begin r_flag = 1'b1; r_end = 1'b1; n_rrun = 3'd0; end   // flag
				end else if (hflag && rrun == 3'd7 && raw_v) begin
					n_rrun = 3'd7;                       // after an abort: still ones
				end else begin
					n_rrun = raw_v ? rrun + 3'd1 : 3'd0;
					d_v = raw_v; d_ok = 1'b1;
				end
			end else if (smode == S_EQUAL) begin
				if (rrun == sn) begin
					if (raw_v == rrunb) r_err = 1'b1;
					n_rrun = 3'd1; n_rrunb = raw_v;
				end else begin
					n_rrun  = (rrun == 3'd0 || raw_v != rrunb) ? 3'd1 : rrun + 3'd1;
					n_rrunb = raw_v;
					d_v = raw_v; d_ok = 1'b1;
				end
			end else begin
				d_v = raw_v; d_ok = 1'b1;
			end
		end

		// hunt for the sync byte, then assemble bytes
		if (d_ok) begin
			if (!rsync) begin
				n_hs = lsb ? {d_v, hs[7:1]} : {hs[6:0], d_v};
				if (n_hs == sync[7:0]) begin
					n_rsync = 1'b1; n_rnb = r_fnb; n_rskip = sync[15:13];
					n_rsh = 8'd0; n_rfst = 1'b1;
				end
			end else begin
				if (rskip == 3'd0) n_rcrc = crc_step_rx(rcrc, d_v, crefl, ctop, poly, cmask);
				n_rsh  = lsb ? {d_v, rsh[7:1]} : {rsh[6:0], d_v};
				n_rnb  = rnb + 4'd1;
				if (canf && rph == 2'd1) begin
					r_crcb  = (rleft <= {1'b0, cw});
					n_rleft = rleft - 7'd1;
					if (rleft == 7'd1) begin
						if (n_rrun == sn) n_rph = 2'd2;          // a stuff bit follows
						else begin n_rx_on = 1'b0; r_end = 1'b1; end
					end
				end
				if (rnb == 4'd7) begin
					n_rnb = 4'd0;
					// a short first byte, LSB first, arrives in the top bits
					rx_byte = (lsb && rfst && fb != 3'd0) ? (n_rsh >> r_fnb) : n_rsh;
					n_rfst = 1'b0;
					if (!r_crcb) begin rx_push = 1'b1; r_byte = 1'b1; end
					if (rskip != 3'd0) n_rskip = rskip - 3'd1;
					if (canf && rph == 2'd0) begin
						n_rbc = rbc + 2'd1;
						if (rbc == 2'd2) begin                  // ID0 RTR IDE r0 DLC
							r_dlc = (n_rsh[3:0] > 4'd8) ? 4'd8 : n_rsh[3:0];
							if (n_rsh[5]) begin                  // extended frame
								n_rx_on = 1'b0; r_err = 1'b1;
							end else begin
								n_rph   = 2'd1;
								n_rleft = (n_rsh[6] ? 7'd0 : {r_dlc[3:0], 3'd0}) + {1'b0, cw};
							end
						end
					end
				end
			end
		end
		// the stuff bit after the CRC: the frame is over
		if (canf && rph == 2'd2 && raw_ok) begin
			n_rx_on = 1'b0; r_end = 1'b1;
		end
		// an HDLC flag or abort ends the frame without stopping RX: the bits
		// since the last whole byte (the flag's 0 and first N ones) are
		// dropped, and the next data bit starts a new frame, as after the
		// sync byte, with the CRC restarted
		if (r_algn) begin n_rnb = r_fnb; n_rsh = 8'd0; n_rfst = 1'b1; n_rskip = sync[15:13];
			n_rcrc = crc_init & cmask;
		end
	end

	if (op_rx_stop || init) begin
		n_rx_on = 1'b0; rx_push = 1'b0; r_byte = 1'b0; r_end = 1'b0; r_err = 1'b0;
		r_flag = 1'b0;
	end
	if (op_crc_reset) n_rcrc = crc_init & cmask;
end

always_ff @(posedge clk) begin
	if (!rst_n) begin
		rx_on <= 1'b0; rwait <= 1'b0; xq <= 1'b0; rprev <= 1'b0; rsync <= 1'b0;
		msync <= 1'b0; mmid <= 1'b0; rrunb <= 1'b0; rcnt <= 16'd0; rsh <= 8'd0;
		hs <= 8'd0; mg <= 8'd0; rnb <= 4'd0; rrun <= 3'd0; rcrc <= 32'd0; rskip <= 3'd0;
		rfst <= 1'b0; rph <= 2'd0; rbc <= 2'd0; rleft <= 7'd0;
	end else begin
		xq <= x;
		rx_on <= n_rx_on; rwait <= n_rwait; rprev <= n_rprev; rsync <= n_rsync;
		msync <= n_msync; mmid <= n_mmid; rrunb <= n_rrunb; rcnt <= n_rcnt;
		rsh <= n_rsh; hs <= n_hs; mg <= n_mg; rnb <= n_rnb; rrun <= n_rrun;
		rcrc <= n_rcrc; rskip <= n_rskip;
		rfst <= n_rfst; rph <= n_rph; rbc <= n_rbc; rleft <= n_rleft;
	end
end

// crc_ok. In HDLC mode (S_FLAGS) a flag is recognised only after its first
// N+1 bits have gone through the CRC, so the level the rules see is the one
// it had after the last whole byte: rcok, taken the cycle after each byte
// (rpq), once that byte's last bit is in rcrc. A flag restarts the CRC but
// leaves rcok, so 'crc ok' after a flag tells whether the frame was good.
logic crc_live, rpq, rcok;
assign crc_live = ((rcrc ^ residue) & cmask) == 32'd0;
always_ff @(posedge clk) begin
	if (!rst_n) begin
		rpq <= 1'b0; rcok <= 1'b0;
	end else if (op_rx) begin
		rpq <= 1'b0; rcok <= 1'b0;
	end else begin
		rpq <= r_byte;
		if (rpq) rcok <= crc_live;
	end
end

assign ev_done   = t_done;
assign ev_byte   = r_byte;
assign ev_end    = r_end;
assign ev_err    = t_err | r_err;
assign crc_ok    = hflag ? rcok : crc_live;
assign busy      = tx_on | rx_on;
assign crc_value = rcrc;

logic _unused;
assign _unused = &{1'b0, cfg[15:8], r_flag};   // r_flag: for the proof

`ifdef FORMAL_LANE
// ======================================================== lane proof
// formal/reflex_lane.sby checks this module on its own. Every input is free
// in every cycle (rule ops, FIFO state and bytes, the RX pin, init) except
// the configuration: it is fixed for the whole trace (the host writes it
// while the lane is idle) and inside the ranges the compiler allows. Its own
// define, so these assumptions never constrain the core proof.

logic [1:0] f_age;                 // cycles since reset, saturating at 2
initial f_age = 2'd0;
always_ff @(posedge clk) if (f_age != 2'd2) f_age <= f_age + 2'd1;
logic f_ok;                        // cmask and ctop have been loaded
assign f_ok = (f_age == 2'd2);

always_comb begin
	if (f_age == 2'd0) begin assume (!rst_n); end
	else               begin assume (rst_n); end
	if (!f_ok) assume (!exec && !init);   // the engine needs cycles before its first op
	assume (cw >= 6'd1 && cw <= 6'd32);
	if (smode != 2'd0) assume (sn != 3'd0);
	if (smode == S_EQUAL) assume (sn >= 3'd2);   // the compiler refuses 'stuff equal 1'
	if (smode == S_FLAGS) assume (sn <= 3'd5);   // ... and flags with more than 5
end
always_ff @(posedge clk) if (f_age != 2'd0)
	assume ($stable(cfg) && $stable(period) && $stable(poly) && $stable(crc_init)
	        && $stable(residue) && $stable(sync));

// ---- reference CRC, written bit by bit from the textbook LFSR, unlike the
// RTL's mask and one-hot form. w is the width (1 to 32).
function automatic logic [31:0] f_crc_ref(input logic [31:0] c, input logic d,
                                          input logic refl, input logic [5:0] w,
                                          input logic [31:0] p);
	logic f_fb;
	f_fb = refl ? (c[0] ^ d) : (c[5'(w - 6'd1)] ^ d);
	for (int i = 0; i < 32; i++) begin
		if (i >= int'(w))  f_crc_ref[i] = 1'b0;
		else if (refl)     f_crc_ref[i] = ((i + 1 < int'(w)) ? c[(i + 1) % 32] : 1'b0) ^ (f_fb & p[i]);
		else               f_crc_ref[i] = ((i > 0) ? c[(i + 31) % 32] : 1'b0) ^ (f_fb & p[i]);
	end
endfunction
logic [31:0] f_mask, f_top;
always_comb
	for (int i = 0; i < 32; i++) begin
		f_mask[i] = (i < int'(cw));
		f_top[i]  = (i == int'(cw) - 1);
	end

// ---- shadows of the TX bit stream
logic       f_tx_bit;              // a bit (data, CRC or stuff) leaves now
assign f_tx_bit = have_bit & ~op_abort & ~init;
logic [3:0] f_run, f_run_b, f_nrun;  // run of equal bits (ones, for S_ONES)
logic       f_rb;
logic [31:0] f_craw;               // CRC value when the CRC phase began
logic [5:0] f_ck;                  // CRC bits sent so far
logic [31:0] f_cv;
always_comb begin
	f_run_b = op_tx ? 4'd0 : f_run;
	f_nrun  = f_run_b;
	if (sones)                 f_nrun = bit_v ? f_run_b + 4'd1 : 4'd0;
	else if (smode == S_EQUAL) f_nrun = (f_run_b == 4'd0 || bit_v != f_rb) ? 4'd1 : f_run_b + 4'd1;
	if (f_nrun == 4'd15) f_nrun = 4'd14;
	f_cv = cinv ? ~f_craw : f_craw;
end
always_ff @(posedge clk) begin
	if (!rst_n) begin
		f_run <= 4'd0; f_rb <= 1'b0; f_craw <= 32'd0; f_ck <= 6'd0;
	end else begin
		if (f_tx_bit) begin f_run <= f_nrun; f_rb <= bit_v; end
		else if (op_tx) f_run <= 4'd0;
		if (b_tph != P_CRC && n_tph == P_CRC) begin f_craw <= n_tcrc; f_ck <= 6'd0; end
		else if (have_bit && !is_stuff && b_tph == P_CRC) f_ck <= f_ck + 6'd1;
	end
end

// ---- shadow of the RX raw bit stream (before stuff bits are removed)
logic [3:0] f_rrun, f_rr_b, f_rr_n;
logic       f_rrb;
logic       f_rx_live;             // RX logic ran this cycle and was not cut off
assign f_rx_live = rx_on & ~op_rx & ~op_rx_stop & ~init;
always_comb begin
	f_rr_b = f_rrun;
	f_rr_n = f_rr_b;
	if (sones)                 f_rr_n = raw_v ? f_rr_b + 4'd1 : 4'd0;
	else if (smode == S_EQUAL) f_rr_n = (f_rr_b == 4'd0 || raw_v != f_rrb) ? 4'd1 : f_rr_b + 4'd1;
	if (f_rr_n == 4'd15) f_rr_n = 4'd14;
end
always_ff @(posedge clk) begin
	if (!rst_n || op_rx) begin
		f_rrun <= 4'd0; f_rrb <= 1'b0;
	end else if (rx_on && raw_ok) begin
		// after a flagged stuffing error the receiver starts a new run; with
		// HDLC flags the run of ones just goes on (a flag, an abort, idle)
		if (f_rr_n > {1'b0, sn} && (smode == S_ONES || smode == S_EQUAL))
			f_rrun <= (smode == S_ONES) ? 4'd0 : 4'd1;
		else f_rrun <= f_rr_n;
		f_rrb <= raw_v;
	end
end

// ---- HDLC flags (S_FLAGS): what the raw run of ones says this bit is
logic [3:0] f_sn1;                 // N + 1
logic       f_flag, f_abort, f_data;
assign f_sn1   = {1'b0, sn} + 4'd1;
assign f_flag  = (f_rr_b == f_sn1) && !raw_v;            // N+1 ones, then a 0
assign f_abort = (f_rr_b == f_sn1) && raw_v;             // the (N+2)th one
assign f_data  = (f_rr_b < {1'b0, sn}) || (f_rr_b > f_sn1 && !raw_v);

// ---- the CRC as it stood after the last byte pushed (for crc_ok, S_FLAGS)
logic        f_bv;                 // a byte has been pushed since lane rx
logic        f_fl;                 // a flag has been seen since lane rx (for a cover)
always_ff @(posedge clk) begin
	if (!rst_n || op_rx) f_fl <= 1'b0;
	else if (r_flag)     f_fl <= 1'b1;
end
logic [31:0] f_bcrc;
always_ff @(posedge clk) begin
	if (!rst_n || op_rx) f_bv <= 1'b0;
	else if (rx_push) begin f_bv <= 1'b1; f_bcrc <= n_rcrc; end
end

always_comb if (rst_n && f_ok) begin
	// configuration registers hold what LANE_CFG asks for
	assert (cmask == f_mask);
	assert (ctop == f_top);
	assert ((tcrc & ~cmask) == 32'd0);
	assert ((rcrc & ~cmask) == 32'd0);

	// CRC: every data bit the CRC covers updates it exactly as the
	// reference does; a bit in a skipped byte leaves it alone (TX and RX)
	if (have_bit && !is_stuff && b_tph == P_DATA) begin
		if (b_tskip == 4'd0) begin assert (n_tcrc == f_crc_ref(b_tcrc, bit_v, crefl, cw, poly)); end
		else                 begin assert (n_tcrc == b_tcrc); end
	end
	if (rx_on && !op_rx && !op_crc_reset && d_ok && rsync) begin
		if (rskip == 3'd0) assert (n_rcrc == f_crc_ref(rcrc, d_v, crefl, cw, poly));
		else               assert (n_rcrc == rcrc);
	end

	// CRC append: exactly cw bits, the CRC of the data (inverted when asked),
	// LSB first when reflected, else MSB first; only for lane tx_crc
	if (tx_on && tph == P_CRC) begin
		assert (crc_app);
		assert (f_ck < cw);
		assert (cleft == cw - f_ck);
		assert (tcrc == (crefl ? (f_craw >> f_ck) : ((f_craw << f_ck) & cmask)));
	end
	if (have_bit && !is_stuff && b_tph == P_CRC) begin
		assert (bit_v == (crefl ? f_cv[f_ck[4:0]] : f_cv[5'(cw - 6'd1 - f_ck)]));
		if (n_tph != P_CRC) assert (f_ck + 6'd1 == cw);
	end

	// stuffing (TX): the bits on the wire never hold a run longer than N,
	// counting data, CRC and stuff bits (ones for S_ONES, equal bits for S_EQUAL)
	if (f_tx_bit && smode != 2'd0) assert (f_nrun <= {1'b0, sn});
	if (tx_on && sones) begin
		assert (f_run == {1'b0, run});
		assert (spend ? (run == sn && !sbit) : (run < sn));
	end
	if (tx_on && smode == S_EQUAL) begin
		assert (f_run == {1'b0, run});
		if (run != 3'd0) assert (f_rb == runb);
		assert (spend ? (run == sn && sbit == ~runb) : (run < sn));
	end

	// stuffing (RX): the bit after N is the stuff bit and never becomes
	// data; a run longer than N is always reported
	if (f_rx_live && raw_ok && (smode == S_ONES || smode == S_EQUAL)) begin
		assert (d_ok == (f_rr_b != {1'b0, sn}));
		if (f_rr_n > {1'b0, sn}) assert (r_err);
	end
	if (rx_on && (smode == S_ONES || smode == S_EQUAL)) begin
		assert (f_rrun <= {1'b0, sn});
		assert (f_rrun == {1'b0, rrun});
		if (smode == S_EQUAL && rrun != 3'd0) assert (f_rrb == rrunb);
	end

	// HDLC flags (RX): fewer than N ones before a bit, it is data; after N,
	// a 0 is the stuff bit; N+1 ones then a 0 is a flag, and a further 1
	// an abort (the error event, and the only error with an NRZ line);
	// the ones after an abort are not data, the 0 that ends them is
	if (f_rx_live && raw_ok && hflag) begin
		assert (d_ok == f_data);
		assert (r_flag == f_flag);
		if (f_abort) assert (r_err);
		if (r_err && !canf) assert (f_abort);
	end
	if (rx_on && hflag) assert (rrun == ((f_rrun <= f_sn1) ? f_rrun[2:0] : 3'd7));
	assert (f_rrun != 4'd15);
	if (r_flag) assert (hflag && r_end && raw_ok);
	// a flag or an abort starts a new frame: the partial byte is dropped,
	// the next data bit is bit 0 of a new first byte, the CRC restarts
	if (f_rx_live && hflag && raw_ok && (f_flag || f_abort)) begin
		assert (n_rnb == r_fnb && n_rsh == 8'd0 && n_rfst);
		assert (n_rcrc == (crc_init & cmask));
		assert (n_rskip == sync[15:13]);
	end
	// crc_ok with flags: the CRC check as it was right after the last byte
	// (0 before any), taken the cycle after the byte
	if (rpq) assert (f_bv && rcrc == f_bcrc);
	if (hflag && !rpq) assert (crc_ok == (f_bv && ((f_bcrc ^ residue) & cmask) == 32'd0));

	// Manchester: the first half of a bit is its complement, the second
	// half the bit itself, so every bit has its mid-bit transition
	if (tx_on && code == C_MAN && !ein) assert (half ? (lvl == cur) : (lvl == ~cur));
	if (tx_on && code[1] && ein) assert (!half);
	// end-pattern slots come only after the last bit, its stuff bit included
	assert (tph != 2'd3);
	if (tx_on && ein) assert (tph == P_END && !spend);

	// TX: never pops an empty FIFO; never stops without saying why
	assert (!(tx_pop && tx_empty));
	if (tx_on && !n_tx_on && !op_abort && !init) assert (t_done || t_err);
	if (t_done) assert (tx_on && !n_tx_on);
	if (t_err)  assert (!n_tx_on);

	// RX: no byte outside a running receive, none in the cycle it is
	// stopped; a stop or init leaves no event behind
	assert (rx_push == r_byte);
	if (rx_push) assert (rx_on && !op_rx && !op_rx_stop && !init);
	if (op_rx_stop || init) assert (!n_rx_on && !r_end && !r_err);
	if (r_end && !r_flag) assert (rx_on && !n_rx_on);
	if (r_flag) assert (rx_on);
end

// the Manchester mid-bit transition, on the line itself
always_ff @(posedge clk)
	if (rst_n && f_ok && $past(rst_n) && tx_on && $past(tx_on) && code == C_MAN
	    && half && !$past(half))
		assert (lvl != $past(lvl));

// BMC, on the line itself: a change at every bit boundary (stuff bits and
// the first end slot, which closes the last bit, included); at mid-bit a
// change for a 1 and none for a 0; the rest of the end pattern holds
always_ff @(posedge clk)
	if (rst_n && f_ok && $past(rst_n) && tx_on && $past(tx_on) && code == C_BMC
	    && !$past(op_tx)) begin
		if (half && !$past(half)) assert (lvl == ($past(lvl) ^ cur));
		if (!half && $past(half)) assert (lvl != $past(lvl));
		if (ein && $past(ein))    assert (lvl == $past(lvl));
	end

// non-vacuity (task 'cover'): each of these must be reachable
always_ff @(posedge clk) if (rst_n && f_ok) begin
	cover (have_bit && !is_stuff && b_tph == P_CRC && n_tph == P_END && cw == 6'd5);
	cover (have_bit && is_stuff && smode == S_ONES);
	cover (have_bit && is_stuff && smode == S_EQUAL);
	cover (tx_on && code == C_MAN && half && !$past(half));
	cover (tx_on && code == C_BMC && half && cur && !$past(half));
	cover (tx_on && code == C_BMC && ein && !$past(ein) && endm == E_NONE);
	cover (rx_push && code == C_BMC);
	cover (rx_push && rsync);
	cover (f_rx_live && raw_ok && f_rr_n > {1'b0, sn} && smode == S_EQUAL);
	cover (t_done);
	cover (t_err && !tx_on);
	cover (f_rx_live && r_flag);
	cover (f_rx_live && f_abort && hflag);
	cover (rx_push && f_fl);                   // a byte after a flag
	cover (hflag && crc_ok && f_bv && rx_on && !rpq);
end
`endif

endmodule
