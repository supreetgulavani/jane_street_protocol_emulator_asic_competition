/**************************************************************
* Filename: reflex_timer.sv
* Description: Timer A, B, constant table, interval capture
*
* TIMER_SCALE: a timer loaded from a constant counts const << shift
* cycles (shift 0 to 15 per timer), so one 16-bit constant reaches 35 s.
* The counters are 31 bits and keep counting single cycles: expiry,
* the 2-cycle early event and the drift-free '+=' all stay exact.
* The measured interval is (cycles between captures) >> its own shift,
* saturated at 0xFFFF; a timer loaded from it shifts it back to cycles.
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/09/2026
**************************************************************/

`default_nettype none

module reflex_timer (
	input  wire         clk,
	input  wire         rst_n,

	input  wire         init,
	input  wire         en_a, en_b,   // engine active: time runs
	input  wire         exec,
	input  wire  [3:0]  tmr_op,
	input  wire  [3:0]  const_idx,
	input  wire  [3:0]  sh_a, sh_b,   // TIMER_SCALE: constant shift per timer
	input  wire  [3:0]  sh_m,         // TIMER_SCALE: measure shift

	// constant table, host side
	input  wire         const_we,
	input  wire  [3:0]  const_addr,
	input  wire  [15:0] const_wdata,
	output logic [15:0] const_rdata,

	output logic [7:0]  cval_lo,      // const[const_idx][7:0], for the data path
	output logic [15:0] cval16,       // const[const_idx], for the frame buffer (slot = {len, addr})
	output logic [1:0]  tmr_evt,      // {B, A} live expiry event
	output logic [1:0]  tmr_clr,      // {B, A} reloaded or stopped this cycle
	output logic        run_a,
	output logic        run_b,
	output logic        tmr_late,     // a '+=' reload was already past its deadline
	output logic [15:0] now,          // cycle counter, low 16 bits
	output logic [15:0] meas
);

localparam logic [3:0] T_A_CONST = 4'd1, T_B_CONST = 4'd2, T_A_MEAS = 4'd3, T_A_MEAS_HALF = 4'd4, T_A_MEAS_DBL = 4'd5, T_B_MEAS = 4'd6,
				T_B_MEAS_HALF = 4'd7, T_B_MEAS_DBL = 4'd8, T_CAPTURE = 4'd9, T_CAPTURE_A_CONST = 4'd10, T_CAPTURE_B_CONST = 4'd11,
				T_STOP_A = 4'd12, T_STOP_B = 4'd13, T_A_ADD = 4'd14, T_B_ADD = 4'd15;

logic [15:0] const_tab[0:15];
logic [30:0] t_a, t_b;            // cycles left
logic [30:0] now31, stamp;
assign now = now31[15:0];

integer i;
always_ff @(posedge clk) begin
	if (!rst_n) begin
		for (i = 0; i < 16; i = i + 1) const_tab[i] <= 16'd0;
		end else if (const_we) begin
			const_tab[const_addr] <= const_wdata;
		end
end

logic [15:0] cval;
assign cval        = const_tab[const_idx];
assign cval_lo     = cval[7:0];
assign cval16      = cval;
assign const_rdata = const_tab[const_addr];

// ------------------------------------------------------------ op decode
// A rule acts on one timer at most, so one shifter, one '+=' adder and one
// measure shifter serve both timers: on_b picks timer B's scale and state.
logic        ld_a, ld_b, stop_a, stop_b, capture;
logic        on_b;                // the op names timer B
logic [30:0] ld_val;
logic [15:0] meas_dbl, m_src;

always_comb begin
	case (tmr_op)
		T_B_CONST, T_B_MEAS, T_B_MEAS_HALF, T_B_MEAS_DBL,
		T_CAPTURE_B_CONST, T_B_ADD: on_b = 1'b1;
		default:                    on_b = 1'b0;
	endcase
end

// the constant in cycles for the named timer, the measure back in cycles
logic [30:0] cyc, m_cyc;
assign cyc      = {15'd0, cval} << (on_b ? sh_b : sh_a);
assign meas_dbl = meas[15] ? 16'hFFFF : {meas[14:0], 1'b0};
always_comb begin
	case (tmr_op)
		T_A_MEAS_HALF, T_B_MEAS_HALF: m_src = {1'b0, meas[15:1]};
		T_A_MEAS_DBL,  T_B_MEAS_DBL:  m_src = meas_dbl;
		default:                      m_src = meas;
	endcase
end
assign m_cyc = {15'd0, m_src} << sh_m;

// deadline-relative reload (timer A += N): cycles since the last expiry
logic [7:0]  late_a, late_b, late;
logic [30:0] t_sel, add;
logic        run_sel, miss;
assign t_sel   = on_b ? t_b : t_a;
assign run_sel = on_b ? run_b : run_a;
assign late    = on_b ? late_b : late_a;
assign add  = run_sel ? (t_sel - 31'd1 + cyc) : (late == 8'hFF) ? cyc
                      : (cyc - {23'd0, late});
assign miss = !run_sel && (late != 8'hFF) && (cyc <= {23'd0, late} + 31'd1);

// capture: cycles since the last capture, >> sh_m, saturated to 16 bits
logic [30:0] gap, gap_sh;
assign gap    = now31 - stamp;
assign gap_sh = gap >> sh_m;

always_comb begin
	ld_a     = 1'b0;
	ld_b     = 1'b0;
	stop_a   = 1'b0;
	tmr_late = 1'b0;
	stop_b   = 1'b0;
	capture  = 1'b0;
	ld_val   = cyc;
	if (exec) begin
		case (tmr_op)
			T_A_CONST:         ld_a = 1'b1;
			T_B_CONST:         ld_b = 1'b1;
			T_A_MEAS, T_A_MEAS_HALF, T_A_MEAS_DBL:
			                   begin ld_a = 1'b1; ld_val = m_cyc; end
			T_B_MEAS, T_B_MEAS_HALF, T_B_MEAS_DBL:
			                   begin ld_b = 1'b1; ld_val = m_cyc; end
			T_CAPTURE:         capture = 1'b1;
			T_CAPTURE_A_CONST: begin capture = 1'b1; ld_a = 1'b1; end
			T_CAPTURE_B_CONST: begin capture = 1'b1; ld_b = 1'b1; end
			T_A_ADD:           begin ld_a = 1'b1; ld_val = miss ? 31'd2 : add; tmr_late = miss; end
			T_B_ADD:           begin ld_b = 1'b1; ld_val = miss ? 31'd2 : add; tmr_late = miss; end
			T_STOP_A:          stop_a = 1'b1;
			T_STOP_B:          stop_b = 1'b1;
			default: ;
		endcase
	end
end

logic low_a, low_b;
assign low_a   = (t_a <= 31'd2);
assign low_b   = (t_b <= 31'd2);
assign tmr_evt = {run_b & low_b & en_b, run_a & low_a & en_a};   // no expiry while paused
assign tmr_clr = {ld_b | stop_b, ld_a | stop_a};

always_ff @(posedge clk) begin
	if (!rst_n) begin
		t_a    <= 31'd0;
		t_b    <= 31'd0;
		run_a  <= 1'b0;
		run_b  <= 1'b0;
		now31  <= 31'd0;
		stamp  <= 31'd0;
		meas   <= 16'd0;
		late_a <= 8'hFF;
		late_b <= 8'hFF;
	end else begin
		if (run_a && low_a && en_a) late_a <= 8'd0;
		else if (en_a && late_a != 8'hFF) late_a <= late_a + 8'd1;
		if (run_b && low_b && en_b) late_b <= 8'd0;
		else if (en_b && late_b != 8'hFF) late_b <= late_b + 8'd1;
		now31 <= now31 + 31'd1;
		if (capture) begin
			meas  <= (|gap_sh[30:16]) ? 16'hFFFF : gap_sh[15:0];
			stamp <= now31;
		end

		if (ld_a) begin
			t_a   <= ld_val;
			run_a <= 1'b1;
		end else if (stop_a) begin
			run_a <= 1'b0;
			end else if (run_a && en_a) begin
			if (low_a) run_a <= 1'b0;
			else t_a <= t_a - 31'd1;
		end

		if (ld_b) begin
			t_b   <= ld_val;
			run_b <= 1'b1;
		end else if (stop_b) begin
			run_b <= 1'b0;
			end else if (run_b && en_b) begin
			if (low_b) run_b <= 1'b0;
			else t_b <= t_b - 31'd1;
		end

		if (init) begin
			late_a <= 8'hFF;
			late_b <= 8'hFF;
			run_a <= 1'b0;
			run_b <= 1'b0;
		end
	end
end

endmodule
