`timescale 1ns / 1ps

module red_pitaya_arithmetic_block_tb;
   reg clk = 1'b0;
   reg rstn = 1'b0;
   reg signed [13:0] input_a = 0;
   reg signed [13:0] input_b = 0;
   wire signed [13:0] output_signal;
   reg [15:0] addr = 0;
   reg wen = 0;
   reg ren = 0;
   reg [31:0] wdata = 0;
   wire ack;
   wire [31:0] rdata;
   integer failures = 0;

   always #4 clk = ~clk;

   red_pitaya_arithmetic_block dut (
      .clk_i(clk),
      .rstn_i(rstn),
      .dat_a_i(input_a),
      .dat_b_i(input_b),
      .dat_o(output_signal),
      .addr(addr),
      .wen(wen),
      .ren(ren),
      .ack(ack),
      .rdata(rdata),
      .wdata(wdata)
   );

   task automatic write_register;
      input [15:0] register_address;
      input [31:0] register_value;
      begin
         @(negedge clk);
         addr = register_address;
         wdata = register_value;
         wen = 1'b1;
         @(negedge clk);
         wen = 1'b0;
      end
   endtask

   task automatic check_output;
      input integer expected;
      input integer tolerance;
      input [127:0] label;
      integer error;
      begin
         error = $signed(output_signal) - expected;
         if (error < 0)
            error = -error;
         if (error > tolerance) begin
            $display("%0s mismatch: expected=%0d observed=%0d", label, expected, $signed(output_signal));
            failures = failures + 1;
         end
      end
   endtask

   // The same operations as the block, computed with 64-bit integers.
   function automatic longint limit;
      input longint value;
      input longint low;
      input longint high;
      limit = (value > high) ? high : (value < low) ? low : value;
   endfunction

   // Squares and products: rounded to 4 bits below the LSB of the signals.
   function automatic longint power;
      input longint x;
      input longint y;
      power = limit((x*y + 256) >>> 9, -131072, 131071);
   endfunction

   function automatic longint reference;
      input integer operation;
      input integer square_a;
      input integer square_b;
      input longint a;
      input longint b;
      input longint coefficient_a;
      input longint coefficient_b;
      longint term_a;
      longint term_b;
      longint numerator;
      longint denominator;
      begin
         if (operation == 2) begin
            // the sign is that of the three factors, the value is rounded
            // towards zero; denominator_min is 1
            numerator = a*coefficient_a;
            denominator = 8*((b < 0) ? -b : b);
            if (numerator < 0)
               numerator = -numerator;
            if (numerator == 0 && b == 0)
               reference = 0;
            else begin
               reference = (b == 0) ? 64'sd8192 : limit(numerator/denominator, 0, 8192);
               if ((a < 0) ^ (b < 0) ^ (coefficient_a < 0))
                  reference = -reference;
               else if (reference == 8192)
                  reference = 8191;
            end
         end else begin
            term_a = (operation == 1) ? power(a, b) : square_a ? power(a, a) : 16*a;
            term_b = (operation == 1) ? 0 : square_b ? power(b, b) : 16*b;
            reference = limit((term_a*coefficient_a + term_b*coefficient_b) >>> 20, -8192, 8191);
         end
      end
   endfunction

   // Signals of all sizes, and the ends of the range.
   function automatic integer random_signal;
      input integer unused;
      begin
         case ($urandom_range(9))
            0: random_signal = -8192;
            1: random_signal = 8191;
            2: random_signal = 0;
            3, 4, 5: random_signal = $signed($urandom_range(400)) - 200;
            default: random_signal = $signed($urandom_range(16383)) - 8192;
         endcase
      end
   endfunction

   // A new pair of samples at each clock: each result must be that of the
   // samples applied exactly latency clocks before, plus the input delays.
   task automatic check_stream;
      input integer operation;
      input integer square_a;
      input integer square_b;
      input integer coefficient_a;
      input integer coefficient_b;
      input integer delay_a;
      input integer delay_b;
      integer history_a [0:1023];
      integer history_b [0:1023];
      integer latency;
      integer n;
      integer errors;
      longint expected;
      begin
         write_register(16'h0100, operation);
         write_register(16'h0104, coefficient_a);
         write_register(16'h0108, coefficient_b);
         write_register(16'h010C, square_a);
         write_register(16'h0110, square_b);
         write_register(16'h0114, delay_a);
         write_register(16'h0118, delay_b);
         latency = (operation == 2) ? 17 : 5;
         errors = 0;
         for (n = 0; n < 1024; n = n+1) begin
            // at a falling edge, when write_register returns
            if (n >= latency+7) begin
               expected = reference(operation, square_a, square_b,
                                    history_a[n-latency-delay_a], history_b[n-latency-delay_b],
                                    coefficient_a, coefficient_b);
               if ($signed(output_signal) !== expected) begin
                  if (errors == 0)
                     $display("stream mismatch: operation=%0d squares=%0d,%0d coefficients=%0d,%0d delays=%0d,%0d sample=%0d expected=%0d observed=%0d",
                              operation, square_a, square_b, coefficient_a, coefficient_b,
                              delay_a, delay_b, n, expected, $signed(output_signal));
                  errors = errors+1;
               end
            end
            history_a[n] = random_signal(0);
            history_b[n] = random_signal(0);
            input_a = history_a[n];
            input_b = history_b[n];
            @(negedge clk);
         end
         if (errors != 0) begin
            $display("%0d wrong samples", errors);
            failures = failures+1;
         end
      end
   endtask

   integer index;

   initial begin
      repeat (3) @(posedge clk);
      rstn = 1'b1;

      // 1*0.25 + 0.5*(0.5^2) = 0.375 = 3072 Q1.13 counts.
      input_a = 14'sd2048;
      input_b = 14'sd4096;
      write_register(16'h0104, 24'h010000);
      write_register(16'h0108, 24'h008000);
      write_register(16'h010C, 0);
      write_register(16'h0110, 1);
      write_register(16'h0100, 0);
      repeat (8) @(posedge clk);
      #1 check_output(3072, 2, "polynomial");

      // 2*0.25*0.5 = 0.25 = 2048 counts.
      write_register(16'h0104, 24'h020000);
      write_register(16'h0100, 1);
      repeat (8) @(posedge clk);
      #1 check_output(2048, 2, "product");

      // 0.5*0.25/0.5 = 0.25 = 2048 counts.
      write_register(16'h0104, 24'h008000);
      write_register(16'h0100, 2);
      repeat (20) @(posedge clk);
      #1 check_output(2048, 2, "ratio");

      // Sign is carried alongside every divider pipeline sample.
      input_a = -14'sd2048;
      repeat (20) @(posedge clk);
      #1 check_output(-2048, 2, "negative ratio");

      // A nonzero numerator divided by zero saturates and raises status.
      input_a = 14'sd2048;
      input_b = 0;
      repeat (20) @(posedge clk);
      #1 check_output(8191, 0, "protected ratio");
      addr = 16'h0120;
      ren = 1'b1;
      @(posedge clk);
      #1;
      if (rdata[0] !== 1'b1) begin
         $display("Denominator protection status was not asserted");
         failures = failures + 1;
      end
      ren = 1'b0;

      // 100*x^2 with x = 127 counts: 197 counts, or 200 with a square rounded
      // to 1/16 count (100 when it was cut to whole counts).
      input_a = 14'sd127;
      input_b = 0;
      write_register(16'h0104, 24'h640000);
      write_register(16'h0108, 0);
      write_register(16'h010C, 1);
      write_register(16'h0100, 0);
      repeat (8) @(posedge clk);
      #1 check_output(197, 4, "small square");

      // x - 2*x^2 is zero for x = 0 and x = 1/2, hence at all times with a
      // square wave, if both terms come from the same sample.
      write_register(16'h0104, 24'h010000);
      write_register(16'h0108, -131072);
      write_register(16'h010C, 0);
      write_register(16'h0110, 1);
      for (index = 0; index < 64; index = index+1) begin
         input_a = index[2] ? 14'sd4096 : 14'sd0;
         input_b = input_a;
         @(negedge clk);
         if (index >= 8)
            check_output(0, 0, "aligned terms");
      end

      // polynomials with the four pairs of exponents, products and ratios, with
      // a coefficient of one, then with random ones and random input delays
      for (index = 0; index < 4; index = index+1)
         check_stream(0, index[0], index[1], 65536, 65536, 0, 0);
      check_stream(1, 0, 0, 65536, 0, 0, 0);
      check_stream(2, 0, 0, 65536, 0, 0, 0);
      check_stream(0, 1, 1, -8388608, -8388608, 0, 0);
      check_stream(0, 1, 1, 8388607, 8388607, 0, 0);
      check_stream(1, 0, 0, -8388608, 0, 0, 0);
      check_stream(2, 0, 0, -8388608, 0, 0, 0);
      for (index = 0; index < 200; index = index+1)
         check_stream($urandom_range(2), $urandom_range(1), $urandom_range(1),
                      ($signed($urandom) >>> 8) >>> $urandom_range(12),
                      ($signed($urandom) >>> 8) >>> $urandom_range(12),
                      $urandom_range(7), $urandom_range(7));

      if (failures == 0)
         $display("ARITHMETIC_TEST_PASS");
      else
         $fatal(1, "ARITHMETIC_TEST_FAIL: %0d failure(s)", failures);
      $finish;
   end
endmodule
