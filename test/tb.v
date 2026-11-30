`default_nettype none
`timescale 1ns / 1ps

/* Testbench wrapper for REFLEX.
 *
 * cocotb drives:
 *   ui_raw[7:0]   the dedicated inputs as the outside world drives them
 *   ext_low[7:0]  1 = the outside world pulls that uio line low
 *
 * The 8 uio lines are modelled as wired-AND with pull-ups, which covers both
 * open-drain buses and point-to-point push-pull wiring:
 *   line = 0 if the chip drives 0 or the outside pulls low, else 1.
 *
 * Inputs reach the chip through one falling-edge register. Real pins are
 * asynchronous; this stage only makes simulation free of races at the rising
 * edge, so the chip (RTL or gates) and the Python reference model always
 * sample the same value.
 */
module tb ();

  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  reg        clk;
  reg        rst_n;
  reg        ena;
  reg  [7:0] ui_raw;
  reg  [7:0] ext_low;

  reg  [7:0] ui_in;
  reg  [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  wire [7:0] uio_line = ~((uio_oe & ~uio_out) | ext_low);

  initial begin
    ui_in  = 8'h02;
    uio_in = 8'hFF;
  end

  always @(negedge clk) begin
    ui_in  <= ui_raw;
    uio_in <= uio_line;
  end

  tt_um_supreetgulavani_reflex user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

endmodule
