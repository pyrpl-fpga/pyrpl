`timescale 1ns / 1ps

/*
 * Phase detector of the IQ modules: iterative vectoring CORDIC.
 *
 * It takes the full-width filtered quadratures of the IQ module (before
 * quadrature_factor and the 14-bit saturation), so that its resolution does
 * not depend on the signal amplitude.
 *
 * One CORDIC iteration per clock cycle: a new phase every ITERATIONS + 1 = 17
 * cycles. I and Q are summed over these 17 cycles before the conversion, so
 * that the decimation does not alias the quadratures: the sum has zeros at
 * the multiples of 125 MHz / 17.
 *
 * phase_o is the unwrapped phase * 2**gain_i in units of 1/4096 turn (0.5 V
 * per turn on the DSP bus at gain 0), rounded and saturated. gain_i is 0 to 6
 * (7 acts as 6). The turn counter covers +-2 turns and holds at its ends. A
 * restart_i pulse restarts it in [-0.5, 0.5) turn at the next phase. Exact zero
 * magnitude holds the last phase.
 *
 * Latency: the samples of a window enter during cycles 0 to 16, the CORDIC
 * runs during cycles 17 to 33 and phase_o changes at the end of cycle 35, 36
 * cycles after the first sample of the window.
 */
module red_pitaya_iq_cordic_block #(
   parameter SIGNAL_BITS = 14,
   parameter INPUT_WIDTH = 24
) (
   input  wire                          clk_i,
   input  wire                          rstn_i,
   input  wire signed [INPUT_WIDTH-1:0] i_i,
   input  wire signed [INPUT_WIDTH-1:0] q_i,
   input  wire        [2:0]             gain_i,
   input  wire                          restart_i,
   output reg  signed [SIGNAL_BITS-1:0] phase_o
);

// The angle table below is for these values.
localparam ITERATIONS = 16;
localparam ANGLE_WIDTH = 20;  // angle in 2**-20 turn, 2 bits below the output LSB at gain 6
localparam TURN_WIDTH = 2;
localparam MAX_GAIN = 6;
localparam FULL_WIDTH = TURN_WIDTH + ANGLE_WIDTH;
// at gain 0, phase_o = {turns, angle} >>> DROP
localparam DROP = FULL_WIDTH - SIGNAL_BITS;

// Sum of 17 samples, divided by 16: one bit more than the inputs.
localparam SUM_WIDTH = INPUT_WIDTH + 5;
localparam MEAN_WIDTH = INPUT_WIDTH + 1;
// Two more bits for the pre-rotation (sqrt(2)) and the CORDIC gain (1.165).
localparam W = MEAN_WIDTH + 2;

reg [4:0] step;  // 0: load, 1..ITERATIONS: iteration with a shift of step

// ---------------------------------------------------------------------------
// sum of I and Q over the window
reg signed [SUM_WIDTH-1:0]  sum_i, sum_q;
reg signed [MEAN_WIDTH-1:0] mean_i, mean_q;
wire signed [SUM_WIDTH-1:0] next_sum_i = sum_i + i_i;
wire signed [SUM_WIDTH-1:0] next_sum_q = sum_q + q_i;

always @(posedge clk_i) begin
   if (!rstn_i) begin
      sum_i <= 0;
      sum_q <= 0;
      mean_i <= 0;
      mean_q <= 0;
   end else if (step == ITERATIONS) begin
      sum_i <= 0;
      sum_q <= 0;
      mean_i <= next_sum_i[SUM_WIDTH-1:SUM_WIDTH-MEAN_WIDTH];
      mean_q <= next_sum_q[SUM_WIDTH-1:SUM_WIDTH-MEAN_WIDTH];
   end else begin
      sum_i <= next_sum_i;
      sum_q <= next_sum_q;
   end
end

// ---------------------------------------------------------------------------
// CORDIC
wire [2:0] gain = (gain_i > MAX_GAIN) ? MAX_GAIN : gain_i;
// Half an output LSB, added to the start angle: phase_o is rounded.
wire [ANGLE_WIDTH-1:0] round_bias =
   {{(ANGLE_WIDTH-1){1'b0}}, 1'b1} << (DROP - 1 - gain);

reg [ANGLE_WIDTH-1:0] angle;
always @(*) begin
   case (step)
      5'd1:    angle = 20'd77376;  // atan(2**-1) / (2 pi) * 2**20
      5'd2:    angle = 20'd40884;
      5'd3:    angle = 20'd20753;
      5'd4:    angle = 20'd10417;
      5'd5:    angle = 20'd5213;
      5'd6:    angle = 20'd2607;
      5'd7:    angle = 20'd1304;
      5'd8:    angle = 20'd652;
      5'd9:    angle = 20'd326;
      5'd10:   angle = 20'd163;
      5'd11:   angle = 20'd81;
      5'd12:   angle = 20'd41;
      5'd13:   angle = 20'd20;
      5'd14:   angle = 20'd10;
      5'd15:   angle = 20'd5;
      5'd16:   angle = 20'd3;
      default: angle = 20'd0;
   endcase
end

wire signed [W-1:0] ext_i = {{(W-MEAN_WIDTH){mean_i[MEAN_WIDTH-1]}}, mean_i};
wire signed [W-1:0] ext_q = {{(W-MEAN_WIDTH){mean_q[MEAN_WIDTH-1]}}, mean_q};

reg signed [W-1:0]       x, y;
reg [ANGLE_WIDTH-1:0]    z;
reg                      vector_valid;
reg [ANGLE_WIDTH-1:0]    z_done;
reg                      done;

wire signed [W-1:0] x_shifted = x >>> step;
wire signed [W-1:0] y_shifted = y >>> step;
wire [ANGLE_WIDTH-1:0] z_next = y[W-1] ? z - angle : z + angle;

always @(posedge clk_i) begin
   if (!rstn_i) begin
      step <= 0;
      x <= 0;
      y <= 0;
      z <= 0;
      vector_valid <= 1'b0;
      z_done <= 0;
      done <= 1'b0;
   end else begin
      done <= 1'b0;
      if (step == 0) begin
         // Rotate the vector into [-45, +45] degrees. The start angle keeps
         // the inverse rotation, so that z ends at atan2(Q, I).
         vector_valid <= (|mean_i) || (|mean_q);
         case ({mean_i[MEAN_WIDTH-1], mean_q[MEAN_WIDTH-1]})
            2'b00: begin
               x <= ext_i + ext_q;
               y <= -ext_i + ext_q;
               z <= 20'h20000 | round_bias;  // +45 degrees
            end
            2'b01: begin
               x <= ext_i - ext_q;
               y <= ext_i + ext_q;
               z <= 20'hE0000 | round_bias;  // -45 degrees
            end
            2'b10: begin
               x <= -ext_i + ext_q;
               y <= -ext_i - ext_q;
               z <= 20'h60000 | round_bias;  // +135 degrees
            end
            default: begin
               x <= -ext_i - ext_q;
               y <= ext_i - ext_q;
               z <= 20'hA0000 | round_bias;  // -135 degrees
            end
         endcase
         step <= 5'd1;
      end else begin
         if (y[W-1]) begin
            x <= x - y_shifted;
            y <= y + x_shifted;
         end else begin
            x <= x + y_shifted;
            y <= y - x_shifted;
         end
         z <= z_next;
         if (step == ITERATIONS) begin
            step <= 5'd0;
            z_done <= z_next;
            done <= vector_valid;
         end else begin
            step <= step + 5'd1;
         end
      end
   end
end

// ---------------------------------------------------------------------------
// Unwrap: count the turns from the transitions between the first and the last
// quadrant of the angle.
reg signed [TURN_WIDTH-1:0] turns;
reg [ANGLE_WIDTH-1:0]       fraction;
reg                         phase_valid;
wire [1:0] last_quadrant = fraction[ANGLE_WIDTH-1:ANGLE_WIDTH-2];
wire [1:0] new_quadrant = z_done[ANGLE_WIDTH-1:ANGLE_WIDTH-2];

always @(posedge clk_i) begin
   if (!rstn_i) begin
      turns <= 0;
      fraction <= 0;
      phase_valid <= 1'b0;
   end else if (done) begin
      fraction <= z_done;
      if (!phase_valid || restart_i) begin
         // start in [-0.5, +0.5) turn
         turns <= z_done[ANGLE_WIDTH-1] ? {TURN_WIDTH{1'b1}} : {TURN_WIDTH{1'b0}};
         phase_valid <= 1'b1;
      end else if ((last_quadrant == 2'b00) && (new_quadrant == 2'b11) &&
                   (turns != {1'b1, {(TURN_WIDTH-1){1'b0}}})) begin
         turns <= turns - 1'b1;
      end else if ((last_quadrant == 2'b11) && (new_quadrant == 2'b00) &&
                   (turns != {1'b0, {(TURN_WIDTH-1){1'b1}}})) begin
         turns <= turns + 1'b1;
      end
   end else if (restart_i) begin
      phase_valid <= 1'b0;
   end
end

// ---------------------------------------------------------------------------
// Output: phase * 2**gain, saturated
wire signed [FULL_WIDTH-1:0] full_phase = {turns, fraction};
wire signed [FULL_WIDTH-1:0] scaled = full_phase >>> (DROP - gain);
// in range when the bits above the output are copies of its sign bit
wire [FULL_WIDTH-SIGNAL_BITS:0] scaled_top = scaled[FULL_WIDTH-1:SIGNAL_BITS-1];
wire in_range = (&scaled_top) || !(|scaled_top);

always @(posedge clk_i) begin
   if (!rstn_i)
      phase_o <= 0;
   else if (in_range)
      phase_o <= scaled[SIGNAL_BITS-1:0];
   else if (scaled[FULL_WIDTH-1])
      phase_o <= {1'b1, {(SIGNAL_BITS-1){1'b0}}};
   else
      phase_o <= {1'b0, {(SIGNAL_BITS-1){1'b1}}};
end

endmodule
