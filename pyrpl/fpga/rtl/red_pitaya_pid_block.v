/**
 * $Id: red_pitaya_pid_block.v 961 2014-01-21 11:40:39Z matej.oblak $
 *
 * @brief Red Pitaya PID controller.
 *
 * @Author Matej Oblak
 *
 * (c) Red Pitaya  http://www.redpitaya.com
 *
 * This part of code is written in Verilog hardware description language (HDL).
 * Please visit http://en.wikipedia.org/wiki/Verilog
 * for more details on the language used herein.
 */
/*
###############################################################################
#    pyrpl - DSP servo controller for quantum optics with the RedPitaya
#    Copyright (C) 2014-2016  Leonhard Neuhaus  (neuhaus@spectro.jussieu.fr)
#
#    This program is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program.  If not, see <http://www.gnu.org/licenses/>.
############################################################################### 
*/


/*
 * GENERAL DESCRIPTION:
 *
 * Proportional-integral-derivative (PID) controller.
 *
 *
 *        /---\         /---\      /-----------\
 *   IN --| - |----+--> | P | ---> | SUM & SAT | ---> OUT
 *        \---/    |    \---/      \-----------/
 *          ^      |                   ^  ^
 *          |      |    /---\          |  |
 *   set ----      +--> | I | ---------   |
 *   point         |    \---/             |
 *                 |                      |
 *                 |    /---\             |
 *                 ---> | D | ------------
 *                      \---/
 *
 *
 * Proportional-integral-derivative (PID) controller is made from three parts. 
 *
 * Error which is difference between set point and input signal is driven into
 * propotional, integral and derivative part. Each calculates its own value which
 * is then summed and saturated before given to output.
 *
 * Integral part has also separate input to reset integrator value to 0.
 * 
 */

module red_pitaya_pid_block #(
   //parameters for gain control (binary points and total bitwidth)
   parameter     PSR = 12         ,
   parameter     ISR = 32         ,//official redpitaya: 18
   parameter     DSR = 10         ,
   parameter     GAINBITS = 24    ,
   parameter     DERIVATIVE = 0   , //disables differential gain if 0
   parameter     DERIVATIVE_FILTER_SHIFT = 4,
   parameter     INPUT_REGISTER = 0,
   
   //parameters for input pre-filter
   parameter     FILTERSTAGES = 0 ,
   parameter     FILTERSHIFTBITS = 5,
   parameter     FILTERMINBW = 10,
   
   //enable arbitrary output saturation or not
   parameter     ARBITRARY_SATURATION = 1
)
(
   // data
   input                 clk_i           ,  // clock
   input                 rstn_i          ,  // reset - active low
   input                 sync_i          ,  // synchronization input, active high
   input                 run_i           ,  // the PID runs, or holds its state and output
   input signed     [ 14-1: 0] dat_i           ,  // input data
   output signed    [ 14-1: 0] dat_o           ,  // output data
   input signed     [ 14-1: 0] diff_dat_i      ,  // input data for differential mode
   output signed    [ 14-1: 0] diff_dat_o      ,  // input data for differential mode

   // communication with PS
   input      [ 16-1: 0] addr,
   input                 wen,
   input                 ren,
   output reg   		 ack,
   output reg [ 32-1: 0] rdata,
   input      [ 32-1: 0] wdata
);

reg signed [ 14-1: 0] set_sp;   // set point
reg signed [ 16-1: 0] set_ival;   // integral value to set
reg            ival_write;
reg [  3-1: 0] pause_pid_on_sync;  // register to specify which gains (P, I, and/or D) are paused during active sync signal
reg enable_differential_mode;  // register to specify which gains (P, I, and/or D) are paused during active sync signal
wire pause_i_on_sync;
assign pause_i = pause_pid_on_sync[0] & !sync_i;
wire pause_p_on_sync;
assign pause_p = pause_pid_on_sync[1] & !sync_i;
wire pause_d_on_sync;
assign pause_d = pause_pid_on_sync[2] & !sync_i;
reg [ GAINBITS-1: 0] set_kp;   // Kp
reg [ GAINBITS-1: 0] set_ki;   // Ki
reg [ GAINBITS-1: 0] set_kd;   // Kd
reg [ 32-1: 0] set_filter;
reg [  6-1: 0] set_derivative_filter_shift;
wire signed [16-1:0] int_shr;   // integral readback; declared before bus use
// limits if arbitrary saturation is enabled
reg signed [ 14-1:0] out_max;
reg signed [ 14-1:0] out_min;

//  System bus connection
always @(posedge clk_i) begin
   if (rstn_i == 1'b0) begin
      set_sp <= 14'd0;
      set_ival <= 14'd0;
      pause_pid_on_sync <= {3{1'b1}};  // by default, all gains are paused on sync signal
      enable_differential_mode <= 1'b0; // by default no differential mode
      set_kp <= {GAINBITS{1'b0}};
      set_ki <= {GAINBITS{1'b0}};
      set_kd <= {GAINBITS{1'b0}};
      set_filter <= 32'd0;
      set_derivative_filter_shift <= DERIVATIVE_FILTER_SHIFT;
      ival_write <= 1'b0;
      out_min <= {1'b1,{14-1{1'b0}}};
      out_max <= {1'b0,{14-1{1'b1}}};
   end
   else begin
      if (wen) begin
         if (addr==16'h100)   set_ival <= wdata[16-1:0];
         if (addr==16'h104)   set_sp  <= wdata[14-1:0];
         if (addr==16'h108)   set_kp  <= wdata[GAINBITS-1:0];
         if (addr==16'h10C)   set_ki  <= wdata[GAINBITS-1:0];
         if (addr==16'h110)   set_kd  <= wdata[GAINBITS-1:0];
         if ((DERIVATIVE != 0) && (addr==16'h114))
            set_derivative_filter_shift <= wdata[6-1:0];
         if ((FILTERSTAGES > 0) && (addr==16'h120))
            set_filter <= wdata;
         if (addr==16'h124)   out_min  <= wdata;
         if (addr==16'h128)   out_max  <= wdata;
         if (addr==16'h12C)   {enable_differential_mode,pause_pid_on_sync} <= wdata[4-1:0];
      end
      if (addr==16'h100 && wen)
         ival_write <= 1'b1;
      else
         ival_write <= 1'b0;

	  casez (addr)
	     16'h100 : begin ack <= wen|ren; rdata <= int_shr; end
	     16'h104 : begin ack <= wen|ren; rdata <= {{32-14{1'b0}},set_sp}; end
	     16'h108 : begin ack <= wen|ren; rdata <= {{32-GAINBITS{1'b0}},set_kp}; end
	     16'h10C : begin ack <= wen|ren; rdata <= {{32-GAINBITS{1'b0}},set_ki}; end
	     16'h110 : begin ack <= wen|ren; rdata <= {{32-GAINBITS{1'b0}},set_kd}; end
	     16'h114 : begin ack <= wen|ren; rdata <= (DERIVATIVE != 0) ?
                    {{32-6{1'b0}},set_derivative_filter_shift} : DERIVATIVE_FILTER_SHIFT; end
	     16'h120 : begin ack <= wen|ren; rdata <= (FILTERSTAGES > 0) ? set_filter : 32'd0; end
	     16'h124 : begin ack <= wen|ren; rdata <= {{32-14{1'b0}},out_min}; end
	     16'h128 : begin ack <= wen|ren; rdata <= {{32-14{1'b0}},out_max}; end
	     16'h12C : begin ack <= wen|ren; rdata <= {{32-4{1'b0}},enable_differential_mode,pause_pid_on_sync}; end
	     16'h200 : begin ack <= wen|ren; rdata <= PSR; end
	     16'h204 : begin ack <= wen|ren; rdata <= ISR; end
	     16'h208 : begin ack <= wen|ren; rdata <= DSR; end
	     16'h20C : begin ack <= wen|ren; rdata <= GAINBITS; end
	     16'h210 : begin ack <= wen|ren; rdata <= DERIVATIVE; end
	     16'h214 : begin ack <= wen|ren; rdata <= DERIVATIVE_FILTER_SHIFT; end
	     16'h220 : begin ack <= wen|ren; rdata <= FILTERSTAGES; end
	     16'h224 : begin ack <= wen|ren; rdata <= FILTERSHIFTBITS; end
	     16'h228 : begin ack <= wen|ren; rdata <= FILTERMINBW; end
	     
	     default: begin ack <= wen|ren;  rdata <=  32'h0; end 
	  endcase	     
   end
end


wire signed [14-1:0] dat_i_registered;
wire signed [14-1:0] dat_i_filtered;

// Break the timing path from the DSP input selector and output saturation
// logic into the cascaded PID input filters.  This is enabled only by the
// full-featured derivative profile and adds one sample of fixed PID latency.
generate
   if (INPUT_REGISTER > 0) begin: pid_input_register
      reg signed [14-1:0] dat_i_reg;
      always @(posedge clk_i) begin
         if (rstn_i == 1'b0)
            dat_i_reg <= 14'd0;
         else if (run_i)
            dat_i_reg <= dat_i;
      end
      assign dat_i_registered = dat_i_reg;
   end else begin: no_pid_input_register
      assign dat_i_registered = dat_i;
   end
endgenerate

generate
   if (FILTERSTAGES > 0) begin: pid_input_filter
      red_pitaya_filter_block #(
         .STAGES(FILTERSTAGES),
         .SHIFTBITS(FILTERSHIFTBITS),
         .SIGNALBITS(14),
         .MINBW(FILTERMINBW)
      ) inputfilter (
         .clk_i(clk_i),
         .rstn_i(rstn_i),
         .set_filter(set_filter),
         .dat_i(dat_i_registered),
         .dat_o(dat_i_filtered)
      );
   end else begin: no_pid_input_filter
      assign dat_i_filtered = dat_i_registered;
   end
endgenerate

//---------------------------------------------------------------------------------
//  Set point error calculation - 1 cycle delay

reg signed [ 15-1: 0] error        ;

always @(posedge clk_i) begin
   if (rstn_i == 1'b0) begin
      error <= 15'h0 ;
   end
   else if (run_i) begin
      if (enable_differential_mode == 1'b1)
         error <= $signed(dat_i_filtered) - $signed(diff_dat_i) ;
      else
         error <= $signed(dat_i_filtered) - $signed(set_sp) ;
   end
end

// send filtered signal to other pid module for differential processing
assign diff_dat_o = dat_i_filtered;

//---------------------------------------------------------------------------------
//  Proportional part - 1 cycle delay

reg signed  [15+GAINBITS-PSR-1: 0] kp_reg        ;
wire signed [15+GAINBITS-1: 0] kp_mult       ;

always @(posedge clk_i) begin
   if (rstn_i == 1'b0) begin
      kp_reg  <= {15+GAINBITS-PSR{1'b0}};
   end
   else if (run_i) begin
      kp_reg <= kp_mult[15+GAINBITS-1:PSR] ;
   end
end

assign kp_mult = (pause_p==1'b1) ? $signed({15+GAINBITS{1'b0}}) : $signed(error) * $signed(set_kp);

//---------------------------------------------------------------------------------
// Integrator - 2 cycles delay (but treat similar to proportional since it
// will become negligible at high frequencies where delay is important)
//
// Anti-wind-up: the integrator stays between the output limits. It stops at a
// limit while the error pushes it further out, and leaves it as soon as the
// error changes sign. It is also brought back to the limit when a value beyond
// it is written, or when the limit is moved past it.
// Only the integrator is compared with the limits, not the output: noise times
// the proportional gain may bring the output to a limit in normal operation,
// and stopping the integrator then would shift the lock point.
// If out_min > out_max, out_max applies, as for the output.

localparam IBW = ISR+16; //integrator bit-width: a sign bit and 2 bits above the output range, for the values written to set_ival
reg signed  [16+GAINBITS-1: 0] ki_mult ;
wire signed [IBW-1: 0] int_sum       ;
reg signed  [IBW-1: 0] int_reg       ;
wire                   int_hold      ;

always @(posedge clk_i) begin
   if (rstn_i == 1'b0) begin
      ki_mult  <= {16+GAINBITS{1'b0}};
      int_reg  <= {IBW{1'b0}};
   end
   else begin
      if (run_i && !ival_write)
         ki_mult <= $signed(error) * $signed(set_ki) ;

      if (ival_write)
         int_reg <= { {IBW-16-ISR{set_ival[16-1]}},set_ival[16-1:0],{ISR{1'b0}}};
      else if (int_shr > out_max)
         int_reg <= { {IBW-14-ISR{out_max[14-1]}},out_max,{ISR{1'b0}}};
      else if (int_shr < out_min && int_shr < out_max)
         int_reg <= { {IBW-14-ISR{out_min[14-1]}},out_min,{ISR{1'b0}}};
      else if (run_i && !int_hold)
         int_reg <= int_sum;
   end
end

// One step is at most 1/256 V: the sum of an integrator within the limits and
// of a step cannot overflow.
assign int_sum = (pause_i==1'b1) ? $signed(int_reg) : $signed(ki_mult) + $signed(int_reg);
assign int_shr = $signed(int_reg[IBW-1:ISR]) ;
assign int_hold = (int_shr >= out_max && ki_mult > 0) || (int_shr <= out_min && ki_mult < 0);

//---------------------------------------------------------------------------------
// Band-limited derivative. One DSP computes Kd * (error[n]-error[n-1]).
// A shift-based pipelined low-pass then limits ADC and quantization noise.
// Its transfer function is modeled exactly in Pid._pid_transfer_function.

localparam DERIVATIVE_BITS = 16+GAINBITS-DSR;
localparam DERIVATIVE_FILTER_MAX_SHIFT = 24;
wire signed [DERIVATIVE_BITS-1:0] derivative_term;

generate
   if (DERIVATIVE == 1) begin: derivative
      reg signed [15-1:0] error_previous;
      wire signed [16-1:0] error_delta;
      reg signed [16+GAINBITS-1:0] kd_product;
      wire signed [DERIVATIVE_BITS-1:0] derivative_target;
      reg signed [DERIVATIVE_BITS:0] filter_delta;
      reg signed [DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT-1:0] filter_accumulator;
      wire signed [DERIVATIVE_BITS-1:0] filter_output;
      wire [6-1:0] filter_shift;
      wire signed [DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT-1:0] filter_delta_extended;
      wire signed [DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT-1:0] shifted_filter_delta;

      assign error_delta = $signed({error[14], error})
                         - $signed({error_previous[14], error_previous});
      assign derivative_target = kd_product[16+GAINBITS-1:DSR];
      assign filter_output = filter_accumulator[
         DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT-1:DERIVATIVE_FILTER_MAX_SHIFT];
      assign filter_shift = (set_derivative_filter_shift < 1) ? 1 :
                            (set_derivative_filter_shift > DERIVATIVE_FILTER_MAX_SHIFT) ?
                            DERIVATIVE_FILTER_MAX_SHIFT : set_derivative_filter_shift;
      assign filter_delta_extended = {{DERIVATIVE_FILTER_MAX_SHIFT-1{filter_delta[DERIVATIVE_BITS]}},
                                      filter_delta};
      assign shifted_filter_delta = $signed(filter_delta_extended)
                                  <<< (DERIVATIVE_FILTER_MAX_SHIFT-filter_shift);
      assign derivative_term = pause_d ? {DERIVATIVE_BITS{1'b0}} : filter_output;

      always @(posedge clk_i) begin
         if (rstn_i == 1'b0) begin
            error_previous <= 15'd0;
            kd_product <= {(16+GAINBITS){1'b0}};
            filter_delta <= {(DERIVATIVE_BITS+1){1'b0}};
            filter_accumulator <= {(DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT){1'b0}};
         end else if (run_i) begin
            error_previous <= error;
            if (pause_d) begin
               kd_product <= {(16+GAINBITS){1'b0}};
               filter_delta <= {(DERIVATIVE_BITS+1){1'b0}};
               filter_accumulator <= {(DERIVATIVE_BITS+DERIVATIVE_FILTER_MAX_SHIFT){1'b0}};
            end else begin
               kd_product <= $signed(error_delta) * $signed(set_kd);
               filter_delta <= $signed({derivative_target[DERIVATIVE_BITS-1], derivative_target})
                             - $signed({filter_output[DERIVATIVE_BITS-1], filter_output});
               filter_accumulator <= $signed(filter_accumulator) + $signed(shifted_filter_delta);
            end
         end
      end
   end else begin: no_derivative
      assign derivative_term = {DERIVATIVE_BITS{1'b0}};
   end
endgenerate

//---------------------------------------------------------------------------------
//  Sum together - saturate output - 1 cycle delay


//maximum possible bitwidth for pid_sum
// = max( 15+GAINBITS(24)-PSR(12) = 27, // from kp_reg
//        IBW(48)-ISR(32) = 16,         // from int_shr
//        16+GAINBITS-DSR = 30)                 // from derivative_term
localparam MAXBW = (DERIVATIVE == 1) ? DERIVATIVE_BITS : 28;

wire signed [   MAXBW-1: 0] pid_sum;
reg signed  [   14-1: 0] pid_out;

always @(posedge clk_i) begin
   if (rstn_i == 1'b0) begin
      pid_out    <= 14'b0;
   end
   else if (run_i) begin
      if ({pid_sum[MAXBW-1],|pid_sum[MAXBW-2:13]} == 2'b01) //positive overflow
         pid_out <= 14'h1FFF;
      else if ({pid_sum[MAXBW-1],&pid_sum[MAXBW-2:13]} == 2'b10) //negative overflow
         pid_out <= 14'h2000;
      else
         pid_out <= pid_sum[14-1:0];
   end
end

assign pid_sum = $signed(kp_reg) + $signed(int_shr) + $signed(derivative_term);


generate 
	if (ARBITRARY_SATURATION == 0)
		assign dat_o = pid_out;
	else begin
		// Apply the user-configurable out_min/out_max limits after the fixed
		// full-scale saturation above. Registering this comparison keeps the
		// programmable limiter off the 125 MHz combinational timing path, at
		// the cost of one additional PID latency cycle. If
		// ARBITRARY_SATURATION is disabled, dat_o bypasses these programmable
		// limits and uses pid_out directly.
		reg signed [ 14-1:0] out_buffer;
		always @(posedge clk_i) begin
			if (rstn_i == 1'b0)
				out_buffer <= 14'd0;
			else if (run_i && pid_out >= out_max)
				out_buffer <= out_max;
			else if (run_i && pid_out <= out_min)
				out_buffer <= out_min;
			else if (run_i)
				out_buffer <= pid_out;
		end
		assign dat_o = out_buffer; 
	end
endgenerate

endmodule
