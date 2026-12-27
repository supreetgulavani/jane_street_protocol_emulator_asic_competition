/**************************************************************
* Filename: reflex_seq.sv
* Description: current state and phase; fetches a new state's 4
*              rules; run, halt and single-step
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/05/2026
**************************************************************/

`default_nettype none

// Property blocks: on for the proofs (FORMAL) and for simulation with
// assertions (REFLEX_SVA, make sim-assert). A harden defines neither.
`ifdef FORMAL
`define REFLEX_PROPS
`elsif REFLEX_SVA
`define REFLEX_PROPS
`endif

module reflex_seq (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        run,          // CTRL.run
    input  wire        init,         // restart at the START state
    input  wire  [5:0] start,        // START register: where init restarts
    input  wire        step,         // allow one rule to fire then stop

    input  wire        fire,         // a rule matched (only when armed)
    input  wire  [5:0] nxt_state,    // decided in the EXEC cycle

    output logic [5:0] state,
    output logic [1:0] phase,
    output logic       active,
    output logic       armed,
    output logic       exec,

    output logic       fetch_ren,
    output logic [7:0] fetch_addr,
    output logic [3:0] cache_we
);

localparam logic [1:0] PH_IDLE = 2'd0, PH_FETCH = 2'd1, PH_READY = 2'd2, PH_EXEC = 2'd3;

logic [2:0] fcnt;
logic       stepping;

assign active = (run | stepping) & (phase != PH_IDLE);
assign armed  = active & (phase == PH_READY);
assign exec   = (phase == PH_EXEC);

assign fetch_ren  = (phase == PH_FETCH) & (fcnt <= 3'd3);
assign fetch_addr = {state, fcnt[1:0]};

always_comb begin
cache_we = 4'b0000;
if (phase == PH_FETCH) begin
	case (fcnt)
	3'd1: cache_we = 4'b0001;
	3'd2: cache_we = 4'b0010;
	3'd3: cache_we = 4'b0100;
	3'd4: cache_we = 4'b1000;
	default: cache_we = 4'b0000;
	endcase
end
end

always_ff @(posedge clk) begin
if (!rst_n) begin
	state    <= 6'd0;
	phase    <= PH_IDLE;
	fcnt     <= 3'd0;
	stepping <= 1'b0;
end else if (init) begin
	state    <= start;
	phase    <= PH_FETCH;
	fcnt     <= 3'd0;
	stepping <= step;
end else begin
	if (step) stepping <= 1'b1;
	case (phase)
	PH_FETCH: begin
		fcnt <= fcnt + 3'd1;
		if (fcnt == 3'd4) phase <= PH_READY;
	end
	PH_READY: begin
		if (fire) phase <= PH_EXEC;
	end
	PH_EXEC: begin
		state    <= nxt_state;
		stepping <= step;
		if (nxt_state != state) begin
		phase <= PH_FETCH;
		fcnt  <= 3'd0;
		end else begin
		phase <= PH_READY;
		end
	end
	default: ;
	endcase
end
end

`ifdef REFLEX_PROPS
// The two busy windows the compiler reasons with are exact:
// EXEC lasts 1 cycle, FETCH lasts 5 cycles (fcnt 0..4), nothing else
logic       f_valid;
logic [1:0] f_phase_q;
logic [2:0] f_fcnt_q;
logic       f_init_q, f_fire_q, f_same_q;
always_ff @(posedge clk) begin
f_valid   <= rst_n;
f_phase_q <= phase;
f_fcnt_q  <= fcnt;
f_init_q  <= init;
f_fire_q  <= fire;
f_same_q  <= (nxt_state == state);
end
always_ff @(posedge clk) begin
if (rst_n) begin
	if (phase == PH_FETCH) assert (fcnt <= 3'd4);
end
if (rst_n && f_valid && !f_init_q) begin
	if (f_phase_q == PH_EXEC)
	assert (phase == (f_same_q ? PH_READY : PH_FETCH));
	if (f_phase_q == PH_EXEC && !f_same_q) assert (fcnt == 3'd0);
	if (f_phase_q == PH_FETCH && f_fcnt_q != 3'd4)
	assert (phase == PH_FETCH && fcnt == f_fcnt_q + 3'd1);
	if (f_phase_q == PH_FETCH && f_fcnt_q == 3'd4) assert (phase == PH_READY);
	if (f_phase_q == PH_READY) assert (phase == (f_fire_q ? PH_EXEC : PH_READY));
	if (f_phase_q == PH_IDLE) assert (phase == PH_IDLE);
end
if (rst_n && !f_valid) assert (phase == PH_IDLE);
end
`endif

endmodule
