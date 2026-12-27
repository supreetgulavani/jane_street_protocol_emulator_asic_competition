/**************************************************************
* Filename: reflex_io.sv
* Description: input synchronizers and glitch filters, edge
*              detect, held events, output and open-drain drive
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

module reflex_io (
    input   wire            clk,
    input   wire            rst_n,

    input   wire    [12:0]  pins_in,

    input   wire            active,             // engine running 
    input   wire            armed,              // match enabler this cycle
    input   wire            init,               // program start/restart
    input   wire    [1:0]   tmr_evt,            // live timer expiry
    input   wire            go_evt,             // live host GO
    input   wire    [1:0]   tmr_clr,            // timer stopped/reloaded
    input   wire    [32:0]  keep,               // matched but lost priority: serve later
    input   wire    [3:0]   lane_evt,           // lane events {error, RX end, RX byte, TX done}

    output  logic   [12:0]  pin_sync,          // synchronized pin level
    output  logic   [32:0]  seen,               // event visible to matcher
    output  logic           overrun,            // event was lost

    input   wire            exec,               // action cycle
    // pin actions of executing rule (ch, op)
    input   wire    [3:0]   p1_ch,
    input   wire    [2:0]   p1_op,
    input   wire    [3:0]   p2_ch,
    input   wire    [2:0]   p2_op,
    input   wire            bit_pre,            // data bit before data op
    input   wire            bit_post,           // data bit after data op
    input   wire            bit_smp,            // sampled bit

    input   wire    [7:0]   cfg_od,             // open drain set
    input   wire    [7:0]   cfg_init_oe,        // idle enables
    input   wire    [12:0]  cfg_init_val,       // idle values
    input   wire    [12:0]  cfg_filter,         // glitch filter on, per input pin

    output  logic   [12:0]  out_val,            // o/p flops
    output  logic   [7:0]   out_oe              // o/p enable flops - bidirectional channel 
);

localparam logic [2:0] P_NONE = 0, P_LOW = 1, P_HIGH = 2, P_RELEASE = 3, P_TOGGLE = 4, P_DATA = 5, P_NEXT = 6, P_SAMPLE = 7;


// INPUTS
logic [12:0] s1, s2, prev;      // synchronizer stage s1, s2 (safe level), s2 one cycle ago
logic [32:0] pend, live;        // events: [12:0] rise, [25:13] fall, 26/27 timers, 28 go, 32:29 lane

always_ff @(posedge clk) begin
    if(!rst_n) begin
        s1 <= 13'd0;
        s2 <= 13'd0;
        prev <= 13'd0;
    end else begin
        s1 <= pins_in;
        s2 <= s1;
        prev <= s2;
    end
end

// GLITCH FILTER, per pin, between the synchronizer and the edge detector.
// The filtered level fv only changes when 4 samples in a row (s2, prev, h2,
// h3) agree, so a spike of 1 to 3 samples (up to 50 ns at 60 MHz, as the
// I2C spec asks) never reaches the matcher. On a filtered pin every
// edge and level arrives exactly FILTER_DELAY = 4 cycles later than on an
// unfiltered one: a fixed delay, not a variable one.
logic [12:0] h2, h3;            // s2 delayed 2 and 3 cycles
logic [12:0] fv, fq;            // filtered level, and fv one cycle ago
logic [12:0] lvl, lvl_prev;     // what the matcher sees, per pin

always_ff @(posedge clk) begin
    if(!rst_n) begin
        h2 <= 13'd0;
        h3 <= 13'd0;
        fv <= 13'd0;
        fq <= 13'd0;
    end else begin
        h2 <= prev;
        h3 <= h2;
        fv <= (fv | (s2 & prev & h2 & h3)) & ~(~s2 & ~prev & ~h2 & ~h3);
        fq <= fv;
    end
end

assign lvl      = (s2 & ~cfg_filter) | (fv & cfg_filter);
assign lvl_prev = (prev & ~cfg_filter) | (fq & cfg_filter);

assign pin_sync = lvl;
assign live = {lane_evt, go_evt, tmr_evt, ~lvl & lvl_prev, lvl & ~lvl_prev};
assign seen = live | pend;

// an event arriving while the same event is still pending is lost
assign overrun = active & (|(pend & live));

always_ff @(posedge clk) begin
    if(!rst_n) begin
        pend <= 33'd0;
    end else if (init) begin
        pend <= 33'd0;
    end else if (!active) begin
      pend <= pend;                 // paused: keep what was held
    end else if (armed) begin
        // the winning rule consumed its event; events of rules that also
        // matched but lost priority stay pending and are served next
        pend <= keep;
    end else begin
        pend <= (pend | live) &~{5'd0, tmr_clr, 26'd0};
    end
end


// OUTPUTS
logic p1_bit, p2_bit;
logic p1_en, p2_en;

always_comb begin
    p1_bit = 1'b0;
    case(p1_op)
        P_LOW:      
            p1_bit = 1'b0;
        P_HIGH:     
            p1_bit = 1'b1;
        P_DATA:     
            p1_bit = bit_pre;
        P_NEXT:     
            p1_bit = bit_post;
        P_SAMPLE:   
            p1_bit = bit_smp;
        default:    
            p1_bit = 1'b0;
    endcase
    p2_bit = 1'b0;
    case(p2_op)
        P_LOW:      
            p2_bit = 1'b0;
        P_HIGH:     
            p2_bit = 1'b1;
        P_DATA:     
            p2_bit = bit_pre;
        P_NEXT:     
            p2_bit = bit_post;
        P_SAMPLE:   
            p2_bit = bit_smp;
        default:    
            p2_bit = 1'b0;
    endcase
end
    
assign p2_en = exec && (p2_op != P_NONE);
// if both actions name same channel, action 2 wins
assign p1_en = exec && (p1_op != P_NONE) && !(p2_en && (p1_ch == p2_ch));

genvar c;   // channel number 
generate
    for(c = 0; c < 13; c++) begin : g_chan
        logic hit, hit1, hit2;
        logic [2:0] op;
        logic b;

        assign hit1 = p1_en && (p1_ch == c);
        assign hit2 = p2_en && (p2_ch == c);
        assign hit  = hit1 | hit2;  
        assign op   = hit2 ? p2_op : p1_op;
        assign b    = hit2 ? p2_bit : p1_bit;

        if (c < 8) begin : g_bidir
            always_ff @(posedge clk) begin
                if (!rst_n) begin
                    out_val[c] <= 1'b0;
                    out_oe[c]  <= 1'b0;
                end else if (init) begin
                    out_val[c] <= cfg_init_val[c];
                    out_oe[c]  <= cfg_init_oe[c];
                end else if (hit) begin
                    if (cfg_od[c]) begin
                        // open drain: the only choices are "pull low" and "let go"
                        case (op)
                            P_RELEASE: out_oe[c] <= 1'b0;
                            P_TOGGLE:  out_oe[c] <= ~out_oe[c];
                            default:   out_oe[c] <= ~b;
                        endcase
                    end else begin
                        case (op)
                            P_RELEASE: out_oe[c] <= 1'b0;
                            P_TOGGLE: begin
                                out_val[c] <= ~out_val[c];
                                out_oe[c]  <= 1'b1;
                            end
                            default: begin
                                out_val[c] <= b;
                                out_oe[c]  <= 1'b1;
                            end
                        endcase
                    end
                end
            end
        end else begin : g_out
            always_ff @(posedge clk) begin
                if (!rst_n) begin
                    out_val[c] <= 1'b0;
                end else if (init) begin
                    out_val[c] <= cfg_init_val[c];
                end else if (hit) begin
                    case (op)
                        P_RELEASE: out_val[c] <= out_val[c];
                        P_TOGGLE:  out_val[c] <= ~out_val[c];
                        default:   out_val[c] <= b;
                    endcase
                end
            end
        end
    end   
endgenerate

`ifdef REFLEX_PROPS
  // ---- lemmas owned by this module (see formal/README.md) ----
    logic [3:0]  f_cnt;
    logic [12:0] f_in1, f_in2, f_in3, f_in4, f_in5, f_in6;
    always_ff @(posedge clk) begin
        if (!rst_n) f_cnt <= 4'd0;
        else if (f_cnt != 4'd15) f_cnt <= f_cnt + 4'd1;
            f_in1 <= pins_in;
            f_in2 <= f_in1;
            f_in3 <= f_in2;
            f_in4 <= f_in3;
            f_in5 <= f_in4;
            f_in6 <= f_in5;
        end

    logic [32:0] f_seen_q;
    logic        f_hold_q;      // last cycle: active, not armed, no init
    logic [1:0]  f_clr_q;
    always_ff @(posedge clk) begin
        f_seen_q <= seen;
        f_hold_q <= rst_n & active & ~armed & ~init;            f_clr_q  <= tmr_clr;
    end

    always_ff @(posedge clk) begin
        if (rst_n && f_cnt >= 4'd3) begin
        // synchronizer is exactly two flops; edge detect uses the third
        assert (s2 == f_in2);
        assert (prev == f_in3);
        // what the matcher reads as a level is the synchronized value too
        // (on every pin whose glitch filter is off)
        assert (((pin_sync ^ f_in2) & ~cfg_filter) == 13'd0);
        end
        if (rst_n && f_cnt >= 4'd8) begin
        // GLITCH FILTER, stated against the pins themselves:
        // its history is the input delayed 4 and 5 cycles,
        assert (h2 == f_in4);
        assert (h3 == f_in5);
        // a pin that held one value for 4 samples (inputs 3 to 6 cycles
        // ago) is seen at that value,
        assert ((f_in3 & f_in4 & f_in5 & f_in6 & ~fv) == 13'd0);
        assert ((~f_in3 & ~f_in4 & ~f_in5 & ~f_in6 & fv) == 13'd0);
        // and the filtered level only ever changes to a value the pin held
        // for 4 samples in a row: a shorter spike can never get through.
        assert (((fv ^ fq) & ~((f_in3 & f_in4 & f_in5 & f_in6 & fv)
                             | (~f_in3 & ~f_in4 & ~f_in5 & ~f_in6 & ~fv))) == 13'd0);
        end
        if (rst_n && f_cnt >= 4'd1 && f_hold_q) begin
        // NO LOST EVENTS: anything visible in a cycle where the engine could
        // not act is still visible in the next cycle. (A timer event is
         // dropped only when that same timer is reloaded or stopped.)
        assert ((f_seen_q[25:0] & ~seen[25:0]) == 26'd0);
        assert (!(f_seen_q[26] && !f_clr_q[0]) || seen[26]);
        assert (!(f_seen_q[27] && !f_clr_q[1]) || seen[27]);
        assert ((f_seen_q[32:28] & ~seen[32:28]) == 5'd0);
        end
    end

    // OPEN DRAIN / ACTION STAGE: one cycle after an action, the named channel
    // shows it. f_ch is an arbitrary channel chosen by the solver.
`ifdef FORMAL
    (* anyconst *) logic [3:0] f_ch;
`else
    logic [3:0] f_ch = 4'd0;      // simulation: channel 0
`endif
    logic       f_h1, f_h2, f_hit, f_b;
    logic [2:0] f_op;
    assign f_h1  = p1_en && (p1_ch == f_ch);
    assign f_h2  = p2_en && (p2_ch == f_ch);
    assign f_hit = (f_h1 | f_h2) && (f_ch < 4'd13);
    assign f_op  = f_h2 ? p2_op : p1_op;
    assign f_b   = f_h2 ? p2_bit : p1_bit;

    logic       f_act_q, f_od_q, f_oe_q, f_val_q;
    logic [2:0] f_op_q;
    logic       f_bit_q;
    always_ff @(posedge clk) begin
        f_act_q <= rst_n & ~init & f_hit;
        f_op_q  <= f_op;
        f_bit_q <= f_b;
        f_od_q  <= (f_ch < 4'd8) ? cfg_od[f_ch[2:0]] : 1'b0;
        f_oe_q  <= (f_ch < 4'd8) ? out_oe[f_ch[2:0]] : 1'b1;
        f_val_q <= out_val[f_ch];
    end
    always_ff @(posedge clk) begin
        assume (f_ch < 4'd13);
        if (rst_n && f_cnt >= 4'd1 && f_act_q) begin
            if (f_ch < 4'd8) begin
                if (f_od_q) begin
                    case (f_op_q)
                        P_RELEASE: assert (!out_oe[f_ch[2:0]]);
                        P_TOGGLE:  assert (out_oe[f_ch[2:0]] == !f_oe_q);
                        default:   assert (out_oe[f_ch[2:0]] == !f_bit_q);
                    endcase
                end else begin
                    case (f_op_q)
                        P_RELEASE: assert (!out_oe[f_ch[2:0]]);
                        P_TOGGLE:  assert (out_oe[f_ch[2:0]] && out_val[f_ch] == !f_val_q);
                        default:   assert (out_oe[f_ch[2:0]] && out_val[f_ch] == f_bit_q);
                    endcase
                end
            end else begin
                case (f_op_q)
                    P_RELEASE: assert (out_val[f_ch] == f_val_q);
                    P_TOGGLE:  assert (out_val[f_ch] == !f_val_q);
                    default:   assert (out_val[f_ch] == f_bit_q);
                endcase
            end
        end
        // RESET: the cycle after reset every output is released and low
        if (rst_n && f_cnt == 4'd0) begin
            assert (out_oe == 8'd0);
            assert (out_val == 13'd0);
            assert (pend == 33'd0);
        end
    end
`endif


endmodule
