`default_nettype none
`timescale 1ns / 1ps

/* Smoke test for REFLEX in plain Verilog: no Python, no cocotb.
 *
 *   make smoke        (Icarus, RTL with IHP's SRAM model; a few seconds)
 *
 * It does what a host does, over the same 4-wire host port (TCK, TMS, TDI on
 * ui_in[2:0], TDO on uo_out[0]), and checks three things:
 *
 *   1. the ID register reads "RFLX";
 *   2. echo.rfx (follow in[0] on out[0] and on open-drain uio[3]): 20 input
 *      edges, each answered in exactly 4 clock edges, the chip's headline;
 *   3. programs/uart_tx.rfx at 115200 baud: two bytes pushed into the TX
 *      FIFO come out on out[0] as 8N1 frames with the right data, start and
 *      stop bits, and a bit time within 1% of 115200 baud.
 *
 * The programs arrive as CSR load images (echo.csr, uart.csr) written by
 * test/smoke/gen.py from the compiler; they are committed, so this test runs
 * on a machine with only Icarus. make compiler checks they are up to date.
 * Prints "SMOKE: PASS" or "SMOKE: FAIL (n errors)" and exits 1 on failure.
 */
module tb_smoke ();

  localparam real CLK_NS   = 1000.0 / 60.0;   // 60 MHz
  localparam integer TCK_HALF = 4;            // clk cycles per TCK half period
  localparam integer CSR_CTRL = 0, CSR_TX_FIFO = 7, CSR_ID = 13;
  localparam [31:0] ID_VALUE = 32'h52464C58;  // "RFLX"
  localparam integer FIFO_LAST = 1 << 8;
  localparam real BIT_CYC = 60.0e6 / 115200.0;  // 520.8 clocks per UART bit

  reg        clk = 1'b0;
  reg        rst_n = 1'b0;
  reg  [7:0] ui_raw = 8'h02;      // TMS idles high
  reg  [7:0] ext_low = 8'h00;     // 1 = the outside pulls that uio line low
  reg  [7:0] ui_in = 8'h02;
  reg  [7:0] uio_in = 8'hFF;
  wire [7:0] uo_out, uio_out, uio_oe;
  // uio lines: wired-AND with pull-ups, as in test/tb.v
  wire [7:0] uio_line = ~((uio_oe & ~uio_out) | ext_low);

  always #(CLK_NS / 2.0) clk = ~clk;

  // inputs reach the chip through one falling-edge register, as in test/tb.v
  always @(negedge clk) begin
    ui_in  <= ui_raw;
    uio_in <= uio_line;
  end

  tt_um_supreetgulavani_reflex dut (
      .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out),
      .uio_oe(uio_oe), .ena(1'b1), .clk(clk), .rst_n(rst_n));

  integer errors = 0;
  task check(input cond, input [8*72-1:0] what);
    if (!cond) begin
      errors = errors + 1;
      $display("  FAIL  %0s", what);
    end
  endtask

  task cycles(input integer n);
    repeat (n) @(posedge clk);
  endtask

  // ------------------------------------------------------------ host port
  // One frame: TMS low, bits out MSB first on TDI (sampled on TCK rise),
  // then n_in bits in from TDO, then TMS high.
  task frame(input [39:0] bits, input integer n_out, input integer n_in,
             output [31:0] val);
    integer i;
    begin
      val = 32'd0;
      @(posedge clk);
      ui_raw[0] = 1'b0; ui_raw[1] = 1'b0;
      cycles(TCK_HALF);
      for (i = n_out - 1; i >= 0; i = i - 1) begin
        ui_raw[0] = 1'b0; ui_raw[2] = bits[i];
        cycles(TCK_HALF);
        ui_raw[0] = 1'b1;
        cycles(TCK_HALF);
      end
      for (i = 0; i < n_in; i = i + 1) begin
        ui_raw[0] = 1'b0; ui_raw[2] = 1'b0;
        cycles(TCK_HALF);
        val = {val[30:0], uo_out[0]};
        ui_raw[0] = 1'b1;
        cycles(TCK_HALF);
      end
      ui_raw[0] = 1'b0;
      cycles(2);
      ui_raw[1] = 1'b1;
      cycles(TCK_HALF);
    end
  endtask

  task csr_write(input [6:0] addr, input [31:0] data);
    reg [31:0] unused;
    frame({1'b1, addr, data}, 40, 0, unused);
  endtask

  task csr_read(input [6:0] addr, output [31:0] data);
    frame({32'd0, 1'b0, addr}, 8, 32, data);
  endtask

  // load a CSR image written by gen.py: first line the count, then frames
  task load(input [8*64-1:0] file);
    integer fd, i, n, r;
    reg [39:0] w;
    begin
      fd = $fopen(file, "r");
      if (fd == 0) $fatal(1, "SMOKE: cannot open %0s (run from the repository root)", file);
      r = $fscanf(fd, "%h\n", w);
      n = w;
      for (i = 0; i < n; i = i + 1) begin
        r = $fscanf(fd, "%h\n", w);
        if (r != 1) $fatal(1, "SMOKE: %0s is short", file);
        csr_write(w[38:32], w[31:0]);
      end
      $fclose(fd);
    end
  endtask

  // ------------------------------------------------------------ helpers
  // Set in[0] (ui_in[3]) and count rising edges until out[0] (uo_out[3])
  // shows it. Edge 1 is the first edge at which the chip sees the new level,
  // as in edge_to_response() in test/test_core.py.
  task echo_latency(input lvl, output integer n);
    begin
      ui_raw[3] = lvl;
      @(posedge clk);                  // now in the falling-edge register
      n = 0;
      while (uo_out[3] !== lvl && n < 40) begin
        @(posedge clk);
        n = n + 1;
      end
    end
  endtask

  // receive one 8N1 frame on out[0]: wait for the start edge, then sample at
  // mid-bit with the nominal bit time; also measure the start bit's length
  // (the first data bit of each byte sent here is 1, so it ends with an edge)
  task uart_rx(output [7:0] data, output integer start_cyc, output stop_ok);
    integer i, t0, wait_n;
    begin
      wait_n = 0;
      while (uo_out[3] !== 1'b0 && wait_n < 20000) begin
        @(posedge clk); wait_n = wait_n + 1;
      end
      t0 = 0;
      while (uo_out[3] === 1'b0 && t0 < 2000) begin
        @(posedge clk); t0 = t0 + 1;
      end
      start_cyc = t0;
      // now at the start of data bit 0; sample each bit in its middle
      cycles($rtoi(BIT_CYC / 2.0));
      for (i = 0; i < 8; i = i + 1) begin
        data[i] = uo_out[3];
        cycles($rtoi(BIT_CYC + 0.5));
      end
      stop_ok = (uo_out[3] === 1'b1);
    end
  endtask

  // ------------------------------------------------------------ the test
  integer k, n, worst, start_cyc;
  reg [31:0] id;
  reg [7:0] got;
  reg stop_ok, lvl;
  reg [7:0] sent [0:1];

  initial begin
    if ($test$plusargs("dump")) begin
      $dumpfile("build/smoke.vcd");
      $dumpvars(0, tb_smoke);
    end
    cycles(5);
    rst_n = 1'b1;
    cycles(3);

    // 1. host port
    csr_read(CSR_ID, id);
    $display("1. ID register: %h", id);
    check(id == ID_VALUE, "ID register is not 52464c58 (\"RFLX\")");

    // 2. fixed reaction time
    load("test/smoke/echo.csr");
    cycles(20);
    worst = 0;
    for (k = 0; k < 20; k = k + 1) begin
      cycles(3 + (k * 7) % 10);
      lvl = ~k[0];
      echo_latency(lvl, n);
      check(n == 4, "echo: output did not follow in exactly 4 clock edges");
      check(uio_oe[3] == lvl && uio_out[3] == 1'b0,
            "echo: open-drain channel did not move with the output");
      if (n > worst) worst = n;
    end
    $display("2. echo: 20 edges, each answered in 4 clock edges (worst %0d)", worst);

    // 3. UART transmitter
    load("test/smoke/uart.csr");
    cycles(20);
    sent[0] = 8'hA5; sent[1] = 8'h3D;          // both have bit 0 = 1
    fork
      begin                                    // the host pushes both bytes ...
        csr_write(CSR_TX_FIFO, sent[0]);
        csr_write(CSR_TX_FIFO, sent[1] | FIFO_LAST);
      end
      for (k = 0; k < 2; k = k + 1) begin      // ... while the line is watched
        uart_rx(got, start_cyc, stop_ok);
        $display("3. uart: byte %0d = %h (sent %h), start bit %0d clocks (%0.1f nominal), stop %0s",
                 k, got, sent[k], start_cyc, BIT_CYC, stop_ok ? "ok" : "BAD");
        check(got == sent[k], "uart: wrong data byte");
        check(stop_ok, "uart: stop bit is not 1");
        check(start_cyc > BIT_CYC * 0.99 && start_cyc < BIT_CYC * 1.01,
              "uart: start bit not within 1% of 115200 baud");
      end
    join
    check(uo_out[2] == 1'b0, "ERROR output is set");

    if (errors != 0) $fatal(1, "SMOKE: FAIL (%0d errors)", errors);
    $display("SMOKE: PASS");
    $finish;
  end

  initial begin
    #(CLK_NS * 400000);
    $fatal(1, "SMOKE: FAIL (timeout)");
  end

endmodule
