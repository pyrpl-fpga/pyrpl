`timescale 1ns / 1ps

module red_pitaya_iq_cordic_block_tb;
   localparam integer WINDOW = 17;
   localparam integer LATENCY = 36;  // first sample of a window -> phase_o
   localparam integer A = 1 << 22;
   localparam real PI = 3.14159265358979323846;

   reg clk = 1'b0;
   reg rstn = 1'b0;
   reg signed [23:0] i = 0;
   reg signed [23:0] q = 0;
   reg [2:0] gain = 0;
   reg restart = 1'b0;
   wire signed [13:0] phase;
   integer failures = 0;

   always #4 clk = ~clk;

   red_pitaya_iq_cordic_block dut (
      .clk_i(clk),
      .rstn_i(rstn),
      .i_i(i),
      .q_i(q),
      .gain_i(gain),
      .restart_i(restart),
      .phase_o(phase)
   );

   function automatic integer expected_counts(input real turns, input integer g);
      real counts;
      begin
         counts = turns * 4096.0 * (1 << g);
         if (counts > 8191.0)
            expected_counts = 8191;
         else if (counts < -8192.0)
            expected_counts = -8192;
         else
            expected_counts = $rtoi(counts + ((counts < 0.0) ? -0.5 : 0.5));
      end
   endfunction

   task automatic set_vector(input real amplitude, input real turns);
      begin
         i = $rtoi(amplitude * $cos(2.0 * PI * turns));
         q = $rtoi(amplitude * $sin(2.0 * PI * turns));
      end
   endtask

   // wait until phase_o shows windows that only contain the present input
   task automatic settle;
      begin
         repeat (3 * WINDOW + 4) @(posedge clk);
         #1;
      end
   endtask

   // restart the turn counter once the input is steady: the first phase
   // after the restart may come from a window that started before it
   task automatic pulse_restart;
      begin
         @(posedge clk);
         #1 restart = 1'b1;
         @(posedge clk);
         #1 restart = 1'b0;
      end
   endtask

   task automatic check(input integer expected, input integer tolerance, input [8*40-1:0] what);
      integer error;
      begin
         error = $signed(phase) - expected;
         if (error < 0)
            error = -error;
         if (error > tolerance) begin
            $display("CORDIC mismatch (%0s): gain=%0d expected=%0d observed=%0d",
                     what, gain, expected, $signed(phase));
            failures = failures + 1;
         end
      end
   endtask

   task automatic check_static(input real amplitude, input real turns, input integer g,
                               input integer tolerance);
      begin
         gain = g;
         set_vector(amplitude, turns);
         settle();
         pulse_restart();
         settle();
         check(expected_counts(turns, g), tolerance, "static vector");
      end
   endtask

   integer n;
   integer cycle;
   integer held_phase;
   integer changed_at;
   real turns;

   initial begin
      repeat (3) @(posedge clk);
      #1 rstn = 1'b1;

      // Output 0 until the first phase.
      repeat (LATENCY) @(posedge clk);
      #1;
      check(0, 0, "before the first phase");

      // Quadrants at gain 0: 4096 counts per turn.
      check_static(A, 0.05, 0, 1);
      check_static(A, 0.30, 0, 1);
      check_static(A, 0.45, 0, 1);
      check_static(A, -0.20, 0, 1);
      check_static(A, -0.45, 0, 1);
      // Small vectors keep the resolution (24-bit inputs).
      check_static(1000.0, 0.123, 0, 1);
      check_static(1000.0, -0.377, 0, 1);

      // Gains up to 2**6.
      check_static(A, 0.0123, 3, 1);
      check_static(A, -0.0277, 3, 1);
      check_static(A, 0.0021, 6, 2);
      check_static(A, -0.0057, 6, 2);
      check_static(30000.0, 0.0101, 6, 4);
      check_static(A, 0.30, 6, 0);   // saturates at +8191
      check_static(A, -0.30, 6, 0);  // saturates at -8192
      gain = 7;                      // acts as 6
      settle();
      check(-8192, 0, "gain 7");

      // Exact zero magnitude holds the last phase.
      check_static(A, 0.0021, 6, 2);
      held_phase = $signed(phase);
      i = 0;
      q = 0;
      settle();
      check(held_phase, 0, "zero magnitude");

      // Unwrap over +-2 turns, and restart in [-0.5, 0.5).
      gain = 0;
      turns = 0.1;
      set_vector(A, turns);
      settle();
      pulse_restart();
      settle();
      for (n = 0; n < 50; n = n + 1) begin
         turns = turns + 0.025;  // 0.1 + 1.25 = 1.35 turns
         set_vector(A, turns);
         repeat (2 * WINDOW) @(posedge clk);
      end
      settle();
      check(expected_counts(1.35, 0), 1, "unwrap +1.35 turns");
      pulse_restart();
      settle();
      check(expected_counts(0.35, 0), 1, "restart");
      for (n = 0; n < 80; n = n + 1) begin
         turns = turns - 0.025;  // 0.35 - 2.0 = -1.65 turns from the restart
         set_vector(A, turns);
         repeat (2 * WINDOW) @(posedge clk);
      end
      settle();
      check(expected_counts(-1.65, 0), 1, "unwrap -1.65 turns");
      for (n = 0; n < 20; n = n + 1) begin
         turns = turns - 0.025;  // -2.15 turns: the counter holds at -2
         set_vector(A, turns);
         repeat (2 * WINDOW) @(posedge clk);
      end
      settle();
      check(expected_counts(-1.15, 0), 1, "turn counter end");

      // Latency: change the vector at the first sample of a window.
      gain = 0;
      set_vector(A, 0.05);
      settle();
      pulse_restart();
      settle();
      do begin
         @(posedge clk);
         #1;
      end while (dut.step != 0);
      set_vector(A, 0.20);
      held_phase = $signed(phase);
      changed_at = -1;
      for (cycle = 1; cycle <= LATENCY + WINDOW; cycle = cycle + 1) begin
         @(posedge clk);
         #1;
         if ((changed_at < 0) && ($signed(phase) != held_phase))
            changed_at = cycle;
      end
      if (changed_at != LATENCY) begin
         $display("CORDIC latency: expected %0d cycles, observed %0d", LATENCY, changed_at);
         failures = failures + 1;
      end
      check(expected_counts(0.20, 0), 1, "latency step");

      // The sum over each window removes signals at multiples of 125 MHz / 17.
      gain = 6;
      set_vector(A, 0.0021);
      settle();
      pulse_restart();
      for (cycle = 0; cycle < 10 * WINDOW; cycle = cycle + 1) begin
         i = $rtoi(A * $cos(2.0 * PI * 0.0021) + 0.5 * A * $cos(2.0 * PI * cycle / 17.0 + 0.3));
         q = $rtoi(A * $sin(2.0 * PI * 0.0021) + 0.5 * A * $sin(2.0 * PI * 3.0 * cycle / 17.0));
         @(posedge clk);
         #1;
      end
      check(expected_counts(0.0021, 6), 3, "window sum");

      if (failures == 0)
         $display("IQ_CORDIC_TEST_PASS");
      else
         $fatal(1, "IQ_CORDIC_TEST_FAIL: %0d failure(s)", failures);
      $finish;
   end
endmodule
