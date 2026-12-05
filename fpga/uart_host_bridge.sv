/**************************************************************
* Filename: uart_host_bridge.sv
* Description: FPGA only (not in the ASIC): drives REFLEX's 3-pin host
*              port (TCK, TMS, TDI; TDO back) from a PC over the board's
*              USB-UART. Every byte from the PC is one step:
*                bit 0  TDI
*                bit 1  TMS
*                bit 2  sample TDO and send it back (byte 0x30 | TDO)
*                bit 3  pulse TCK high after the half period
*              A step drives TCK low with TMS/TDI, waits HALF cycles,
*              samples TDO if asked, then raises TCK (bit 3) for HALF more.
*              This is exactly how test/bench.py drives the port, so the
*              PC tool (fpga/reflex_link.py) sends the same frames.
*              8N1 at BAUD; replies go through a small FIFO.
*
* Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
* Revision Date: 12/04/2026
**************************************************************/

`default_nettype none

module uart_host_bridge #(
    parameter int CLK_HZ = 60_000_000,
    parameter int BAUD   = 3_000_000,
    parameter int HALF   = 4             // clock cycles per TCK half period
) (
    input  wire  clk,
    input  wire  rst_n,
    input  wire  rxd,                    // from the PC
    output logic txd,                    // to the PC
    output logic tck,
    output logic tms,
    output logic tdi,
    input  wire  tdo
);

localparam int DIV = CLK_HZ / BAUD;      // cycles per UART bit

// ------------------------------------------------------------ UART RX
logic [1:0]  rx_s;                        // synchronizer
logic        rx_busy, rx_vld;
logic [15:0] rx_cnt;
logic [3:0]  rx_bit;
logic [7:0]  rx_sh, rx_byte;
always_ff @(posedge clk) begin
	if (!rst_n) begin
		rx_s <= 2'b11; rx_busy <= 1'b0; rx_vld <= 1'b0; rx_cnt <= '0;
		rx_bit <= '0; rx_sh <= '0; rx_byte <= '0;
	end else begin
		rx_s   <= {rx_s[0], rxd};
		rx_vld <= 1'b0;
		if (!rx_busy) begin
			if (!rx_s[1]) begin                       // start bit
				rx_busy <= 1'b1;
				rx_cnt  <= 16'(DIV + DIV / 2 - 1);     // to the middle of bit 0
				rx_bit  <= 4'd0;
			end
		end else if (rx_cnt != 0) begin
			rx_cnt <= rx_cnt - 16'd1;
		end else if (rx_bit == 4'd8) begin            // stop bit
			rx_busy <= 1'b0;
			if (rx_s[1]) begin rx_byte <= rx_sh; rx_vld <= 1'b1; end
		end else begin
			rx_sh  <= {rx_s[1], rx_sh[7:1]};
			rx_bit <= rx_bit + 4'd1;
			rx_cnt <= 16'(DIV - 1);
		end
	end
end

// ------------------------------------------------------------ command FIFO
// The PC may send a long burst; each step takes 2 * HALF cycles, far less
// than one UART byte (10 * DIV), so a short FIFO is plenty.
logic [7:0] cq [0:15];
logic [3:0] cq_w, cq_r;
logic [4:0] cq_n;
logic       c_pop;
always_ff @(posedge clk) begin
	if (!rst_n) begin
		cq_w <= '0; cq_r <= '0; cq_n <= '0;
	end else begin
		if (rx_vld && cq_n != 5'd16) begin cq[cq_w] <= rx_byte; cq_w <= cq_w + 4'd1; end
		if (c_pop) cq_r <= cq_r + 4'd1;
		cq_n <= cq_n + {4'd0, rx_vld && cq_n != 5'd16} - {4'd0, c_pop};
	end
end

// ------------------------------------------------------------ steps
typedef enum logic [1:0] {S_IDLE, S_LOW, S_HIGH} st_t;
st_t         st;
logic [7:0]  cmd;
logic [15:0] wcnt;
logic        rep_vld;
logic [7:0]  rep_byte;
assign c_pop = (st == S_IDLE) && (cq_n != 5'd0);
always_ff @(posedge clk) begin
	if (!rst_n) begin
		st <= S_IDLE; cmd <= '0; wcnt <= '0; tck <= 1'b0; tms <= 1'b1; tdi <= 1'b0;
		rep_vld <= 1'b0; rep_byte <= '0;
	end else begin
		rep_vld <= 1'b0;
		case (st)
		S_IDLE: if (c_pop) begin
			cmd  <= cq[cq_r];
			tck  <= 1'b0;
			tms  <= cq[cq_r][1];
			tdi  <= cq[cq_r][0];
			wcnt <= 16'(HALF - 1);
			st   <= S_LOW;
		end
		S_LOW: if (wcnt != 0) wcnt <= wcnt - 16'd1;
		else begin
			if (cmd[2]) begin rep_vld <= 1'b1; rep_byte <= {7'b0011000, tdo}; end
			if (cmd[3]) begin tck <= 1'b1; wcnt <= 16'(HALF - 1); st <= S_HIGH; end
			else st <= S_IDLE;
		end
		S_HIGH: if (wcnt != 0) wcnt <= wcnt - 16'd1;
		else st <= S_IDLE;
		default: st <= S_IDLE;
		endcase
	end
end

// ------------------------------------------------------------ UART TX
logic [7:0] tq [0:15];
logic [3:0] tq_w, tq_r;
logic [4:0] tq_n;
logic       tx_busy, t_pop;
logic [15:0] tx_cnt;
logic [3:0]  tx_bit;
logic [9:0]  tx_sh;
assign t_pop = !tx_busy && (tq_n != 5'd0);
always_ff @(posedge clk) begin
	if (!rst_n) begin
		tq_w <= '0; tq_r <= '0; tq_n <= '0; tx_busy <= 1'b0; tx_cnt <= '0;
		tx_bit <= '0; tx_sh <= '1; txd <= 1'b1;
	end else begin
		if (rep_vld && tq_n != 5'd16) begin tq[tq_w] <= rep_byte; tq_w <= tq_w + 4'd1; end
		tq_n <= tq_n + {4'd0, rep_vld && tq_n != 5'd16} - {4'd0, t_pop};
		if (t_pop) begin
			tx_sh   <= {1'b1, tq[tq_r], 1'b0};
			tq_r    <= tq_r + 4'd1;
			tx_busy <= 1'b1;
			tx_bit  <= 4'd0;
			tx_cnt  <= 16'(DIV - 1);
			txd     <= 1'b0;
		end else if (tx_busy) begin
			if (tx_cnt != 0) tx_cnt <= tx_cnt - 16'd1;
			else if (tx_bit == 4'd9) begin
				tx_busy <= 1'b0;
				txd     <= 1'b1;
			end else begin
				tx_bit <= tx_bit + 4'd1;
				txd    <= tx_sh[tx_bit + 4'd1];
				tx_cnt <= 16'(DIV - 1);
			end
		end
	end
end

endmodule

`default_nettype wire
