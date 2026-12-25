`timescale 1ns / 1ps

// IIR filter with the parameters of the default and iir32 profiles.
// - arithmetic: the output is compared, bit by bit, with a reference that
//   rounds the four products to the nearest value, like the Python model
//   (IIR.simulate_filter_int);
// - offset: a 1 kHz low-pass filter has no offset when its input has none.
module red_pitaya_iir_tb;

reg clk = 1'b0;
always #4 clk = ~clk;

wire done_24, done_32;
integer errors;

red_pitaya_iir_check #(.IIRBITS(24), .IIRSHIFT(21), .IIRSTAGES(8)) check_24 (.clk(clk), .done(done_24));
red_pitaya_iir_check #(.IIRBITS(32), .IIRSHIFT(29), .IIRSTAGES(14)) check_32 (.clk(clk), .done(done_32));

initial begin
   wait (done_24 && done_32);
   errors = check_24.errors + check_32.errors;
   if (errors == 0) $display("IIR_TEST_PASS");
   else $display("IIR_TEST_FAIL: %0d errors", errors);
   $finish;
end

endmodule


module red_pitaya_iir_check #(
   parameter IIRBITS = 24,        // also the width of the internal signals
   parameter IIRSHIFT = 21,
   parameter IIRSTAGES = 8
) (
   input clk,
   output reg done
);

localparam OUTPUT_SHIFT = IIRBITS - 15;
localparam LATENCY = 6;           // clocks between the last biquad and dat_o

reg rstn = 1'b0;
reg [15:0] addr = 16'h0;
reg wen = 1'b0;
reg [31:0] wdata = 32'h0;
reg signed [13:0] x = 14'sd0;
wire signed [13:0] y;

red_pitaya_iir_block #(
   .IIRBITS(IIRBITS), .IIRSHIFT(IIRSHIFT), .IIRSTAGES(IIRSTAGES), .IIRSIGNALBITS(IIRBITS)
) dut (
   .clk_i(clk), .rstn_i(rstn), .dat_i(x), .dat_o(y),
   .addr(addr), .wen(wen), .ren(1'b0), .ack(), .rdata(), .wdata(wdata)
);

integer errors, compared, saturated, seed, amplitude, loops, i, n, test;
real scale, r, theta, mean;

//---------------------------------------------------------------------------------
//  Reference
reg signed [63:0] b0 [0:IIRSTAGES-1], b1 [0:IIRSTAGES-1], a1 [0:IIRSTAGES-1], a2 [0:IIRSTAGES-1];
reg signed [63:0] x1 [0:IIRSTAGES-1], y1 [0:IIRSTAGES-1], y2 [0:IIRSTAGES-1];
reg signed [63:0] sum, y_ref, x_ref;
reg signed [63:0] expected [0:LATENCY];
reg [LATENCY:0] valid = 0;

function signed [63:0] saturate(input signed [63:0] value, input integer bits);
   reg signed [63:0] limit;
   begin
      limit = 64'sd1 <<< (bits - 1);
      saturate = (value > limit - 1) ? limit - 1 : (value < -limit) ? -limit : value;
   end
endfunction

function signed [63:0] product(input signed [63:0] signal, input signed [63:0] coefficient);
   product = saturate((signal * coefficient + (64'sd1 <<< (IIRSHIFT - 1))) >>> IIRSHIFT, IIRBITS);
endfunction

always @(posedge clk) begin
   valid = valid << 1;
   for (i = LATENCY; i > 0; i = i - 1) expected[i] = expected[i-1];
   if (!dut.on) begin
      valid = 0;
      for (i = 0; i < IIRSTAGES; i = i + 1) begin x1[i] = 0; y1[i] = 0; y2[i] = 0; end
   end
   else if (dut.stage0 < IIRSTAGES) begin
      n = dut.stage0;
      x_ref = dut.x0;
      y_ref = saturate(product(y1[n], a1[n]) + product(y2[n], a2[n])
                       + product(x_ref, b0[n]) + product(x1[n], b1[n]), IIRBITS);
      x1[n] = x_ref; y2[n] = y1[n]; y1[n] = y_ref;
      sum = (n == loops - 1 || n == IIRSTAGES - 1) ? y_ref : sum + y_ref;
      expected[0] = saturate(sum >>> OUTPUT_SHIFT, 14);
      valid[0] = (n == 0);
   end
end

always @(negedge clk) if (valid[LATENCY]) begin
   compared = compared + 1;
   if (y == 14'sd8191 || y == -14'sd8192) saturated = saturated + 1;
   if (y !== expected[LATENCY][13:0]) begin
      errors = errors + 1;
      if (errors <= 5) $display("FAIL: %0d bits, test %0d: output %0d instead of %0d", IIRBITS, test, y, $signed(expected[LATENCY][13:0]));
   end
end

//---------------------------------------------------------------------------------
//  Stimuli
task write(input [15:0] address, input [31:0] value);
   begin
      @(negedge clk); addr = address; wdata = value; wen = 1'b1;
      @(negedge clk); wen = 1'b0;
   end
endtask

// coefficients of y[n] = a1*y[n-1] + a2*y[n-2] + b0*x[n] + b1*x[n-1]
task set_biquad(input integer index, input real c_b0, input real c_b1, input real c_a1, input real c_a2);
   begin
      b0[index] = $rtoi(c_b0*scale); b1[index] = $rtoi(c_b1*scale);
      a1[index] = $rtoi(c_a1*scale); a2[index] = $rtoi(c_a2*scale);
      write(16'h8000 + 32*index, b0[index][31:0]);
      write(16'h8008 + 32*index, b1[index][31:0]);
      write(16'h8010 + 32*index, a1[index][31:0]);
      write(16'h8018 + 32*index, a2[index][31:0]);
   end
endtask

task run(input integer clocks);
   integer k;
   begin
      mean = 0.0;
      for (k = 0; k < clocks; k = k + 1) begin
         @(negedge clk);
         x = $dist_uniform(seed, -amplitude, amplitude);
         mean = mean + $itor(y)/clocks;
      end
   end
endtask

integer index;
initial begin
   done = 1'b0; errors = 0; compared = 0; saturated = 0; seed = 1234; test = 0;
   scale = 2.0**IIRSHIFT;
   repeat (4) @(negedge clk);
   rstn = 1'b1;

   // random resonances, up to outputs that saturate
   for (test = 1; test <= 12; test = test + 1) begin
      write(16'h104, 32'h0);
      loops = (test % 3 == 0) ? IIRSTAGES + 3 : (test % 3 == 1) ? IIRSTAGES : 4;
      for (index = 0; index < IIRSTAGES; index = index + 1) begin
         r = 1.0 - $dist_uniform(seed, 1, 1000)/10000.0;
         theta = $dist_uniform(seed, 0, 3141)/1000.0;
         set_biquad(index, $dist_uniform(seed, -1000, 1000)/4000.0, $dist_uniform(seed, -1000, 1000)/4000.0,
                    2.0*r*$cos(theta), -r*r);
      end
      write(16'h100, loops);
      amplitude = (test <= 6) ? 100 : 8191;
      write(16'h104, 32'h1);
      run(6000);
   end
   $display("%0d bits: %0d outputs compared, %0d saturated", IIRBITS, compared, saturated);
   if (compared < 5000 || saturated == 0 || saturated == compared) begin
      errors = errors + 1;
      $display("FAIL: %0d bits: the test does not cover enough outputs", IIRBITS);
   end

   // 1 kHz low-pass filter, input noise without offset
   write(16'h104, 32'h0);
   loops = 4;
   for (index = 0; index < IIRSTAGES; index = index + 1) set_biquad(index, 0.0, 0.0, 0.0, 0.0);
   r = $exp(-2.0*3.14159265*1000.0*loops*8e-9);
   set_biquad(0, 1.0 - r, 0.0, r, 0.0);
   write(16'h100, loops);
   amplitude = 3;
   write(16'h104, 32'h1);
   run(150000);
   run(50000);
   $display("%0d bits: mean output of the low-pass filter: %0.2f counts", IIRBITS, mean);
   if (mean > 1.5 || mean < -1.5) begin
      errors = errors + 1;
      $display("FAIL: %0d bits: offset of the low-pass filter", IIRBITS);
   end
   done = 1'b1;
end

endmodule
