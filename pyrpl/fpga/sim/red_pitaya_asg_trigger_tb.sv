`timescale 1ns / 1ps

// Triggers of the two ASG channels.
// - advanced trigger: each channel follows its own settings, and its output
//   lasts for the programmed duration;
// - bursts: number and length of the bursts of a trigger, with and without
//   delay between them;
// - trigger module: a continuous waveform runs while the channel is active, a
//   burst starts each time the channel becomes active.
module red_pitaya_asg_trigger_tb;

localparam integer HOLD_A = 1000;
localparam integer HOLD_B = 300;

reg clk = 1'b0;
reg rstn = 1'b0;
reg pin = 1'b0;
reg [1:0] channel_active = 2'b00;
reg [31:0] addr = 0;
reg [31:0] wdata = 0;
reg wen = 1'b0;
wire [13:0] dac_a, dac_b, phase;
wire [31:0] rdata;
wire err, ack;
wire [1:0] trig_out;

always #4 clk = ~clk;

red_pitaya_asg dut (
   .dac_a_o(dac_a), .dac_b_o(dac_b), .dac_clk_i(clk), .dac_rstn_i(rstn),
   .trig_a_i(pin), .trig_b_i(pin), .trig_dsp_i(channel_active), .trig_out_o(trig_out),
   .trig_scope_i(1'b0), .asg1phase_o(phase),
   .sys_addr(addr), .sys_wdata(wdata), .sys_sel(4'hf), .sys_wen(wen),
   .sys_ren(1'b0), .sys_rdata(rdata), .sys_err(err), .sys_ack(ack)
);

// bits of the configuration register (channel B: shifted by 16)
localparam [31:0] WRAP    = 32'h010;
localparam [31:0] RESET   = 32'h040;
localparam [31:0] AT_RST  = 32'h200;
localparam [31:0] AT_INV  = 32'h400;
localparam [31:0] AT_AUTO = 32'h800;
localparam [31:0] EXT_RAW = 32'h004;
localparam [31:0] SOFTWARE = 32'h001;
localparam [31:0] TRIGGER_MODULE = 32'h006;

integer errors = 0;
integer hold_a, hold_b;    // clocks during which the trigger of the channel is high
integer run_a, run_b;      // clocks during which the channel runs
integer gaps;              // clocks without output of channel A during its hold time
integer i, period;
integer starts_a, starts_b, repetitions, delay, cycles;
reg last_a, last_b;

task write(input [31:0] address, input [31:0] value);
   begin
      @(negedge clk);
      addr = address; wdata = value; wen = 1'b1;
      @(negedge clk);
      wen = 1'b0;
      repeat (3) @(negedge clk);
   end
endtask

task check(input condition, input [8*48-1:0] name);
   begin
      if (!condition) begin
         errors = errors + 1;
         $display("FAIL: %0s (hold %0d/%0d, run %0d/%0d, gaps %0d)",
                  name, hold_a, hold_b, run_a, run_b, gaps);
      end
   end
endtask

// the settings of Asg.enable_advanced_trigger, on both channels
task arm(input [31:0] flags, input integer period_clocks);
   integer channel;
   begin
      write(32'h0, (RESET | AT_RST) | ((RESET | AT_RST) << 16));
      for (channel = 0; channel < 2; channel = channel + 1) begin
         write(32'h08 + 32'h20*channel, 32'h3fffffff);                    // table size
         write(32'h0c + 32'h20*channel, 0);                               // start phase
         write(32'h10 + 32'h20*channel, (32'h1 << 30) / period_clocks);   // step
         write(32'h18 + 32'h20*channel, 1);                               // cycles_per_burst
         write(32'h1c + 32'h20*channel, 0);                               // bursts
      end
      write(32'h118, HOLD_A);
      write(32'h138, HOLD_B);
      write(32'h0, (WRAP | EXT_RAW | flags) | ((WRAP | EXT_RAW | flags) << 16));
      repeat (10) @(negedge clk);
   end
endtask

// a software trigger of both channels, then counts the bursts. Channel B
// makes one repetition more than channel A.
task software_bursts;
   integer channel;
   begin
      write(32'h0, (RESET | AT_RST) | ((RESET | AT_RST) << 16));
      for (channel = 0; channel < 2; channel = channel + 1) begin
         write(32'h10 + 32'h20*channel, 32'h01000000);             // period: 64 clocks
         write(32'h18 + 32'h20*channel, cycles);
         write(32'h1c + 32'h20*channel, repetitions + channel);
         write(32'h20 + 32'h20*channel, delay);
      end
      starts_a = 0; starts_b = 0; run_a = 0; run_b = 0; last_a = 1'b0; last_b = 1'b0;
      write(32'h0, (WRAP | AT_RST | SOFTWARE) | ((WRAP | AT_RST | SOFTWARE) << 16));
      for (i = 0; i < 4000; i = i + 1) begin
         @(negedge clk);
         starts_a = starts_a + (dut.ch[0].dac_do && !last_a);
         starts_b = starts_b + (dut.ch[1].dac_do && !last_b);
         last_a = dut.ch[0].dac_do;
         last_b = dut.ch[1].dac_do;
      end
   end
endtask

// settings of channel A for the trigger module, period of 64 clocks. Channel B
// has the same settings, but its channel of the trigger module stays inactive.
task use_trigger_module(input active_before);
   integer channel;
   begin
      channel_active = {1'b0, active_before};
      write(32'h0, (RESET | AT_RST) | ((RESET | AT_RST) << 16));
      for (channel = 0; channel < 2; channel = channel + 1) begin
         write(32'h10 + 32'h20*channel, 32'h01000000);
         write(32'h18 + 32'h20*channel, cycles);
         write(32'h1c + 32'h20*channel, repetitions);
         write(32'h20 + 32'h20*channel, 0);
      end
      write(32'h0, (WRAP | AT_RST | TRIGGER_MODULE) | ((WRAP | AT_RST | TRIGGER_MODULE) << 16));
   end
endtask

// channel A active for some clocks, then counts until the given number of clocks
task activate(input integer active_clocks, input integer clocks);
   begin
      starts_a = 0; run_a = 0; run_b = 0; last_a = dut.ch[0].dac_do;
      channel_active[0] = 1'b1;
      for (i = 0; i < clocks; i = i + 1) begin
         if (i == active_clocks) channel_active[0] = 1'b0;
         @(negedge clk);
         starts_a = starts_a + (dut.ch[0].dac_do && !last_a);
         last_a = dut.ch[0].dac_do;
         run_a = run_a + dut.ch[0].dac_do;
         run_b = run_b + dut.ch[1].dac_do;
      end
   end
endtask

// one short pulse on the pin, then counts for the given number of clocks
task pulse_and_count(input integer clocks);
   begin
      hold_a = 0; hold_b = 0; run_a = 0; run_b = 0; gaps = 0;
      pin = 1'b1;
      for (i = 0; i < clocks; i = i + 1) begin
         @(negedge clk);
         if (i == 3) pin = 1'b0;
         hold_a = hold_a + dut.ch[0].trig_in;
         hold_b = hold_b + dut.ch[1].trig_in;
         run_a = run_a + dut.ch[0].dac_do;
         run_b = run_b + dut.ch[1].dac_do;
         if (i > 5 && i < HOLD_A - 5 && !dut.ch[0].dac_do) gaps = gaps + 1;
      end
   end
endtask

initial begin
   for (i = 0; i < 16384; i = i + 1) begin
      dut.ch[0].dac_buf[i] = 0;
      dut.ch[1].dac_buf[i] = 0;
   end
   repeat (5) @(negedge clk);
   rstn = 1'b1;
   repeat (5) @(negedge clk);

   for (period = 63; period <= 66; period = period + 1) begin
      arm(0, period);
      pulse_and_count(4000);
      check(hold_a == HOLD_A + 1, "ASG0 uses its own duration");
      check(hold_b == HOLD_B + 1, "ASG1 uses its own duration");
      check(run_a >= HOLD_A && run_a <= HOLD_A + period + 4, "ASG0 runs for its duration");
      check(run_b >= HOLD_B && run_b <= HOLD_B + period + 4, "ASG1 runs for its duration");
      check(!dut.ch[0].dac_do && !dut.ch[1].dac_do, "both ASGs stop");
      check(gaps == 0, "no interruption between the periods");
      $display("period %0d: hold %0d/%0d, run %0d/%0d, gaps %0d",
               period, hold_a, hold_b, run_a, run_b, gaps);
      pulse_and_count(2000);
      check(run_a == 0 && run_b == 0, "single shot: no second start");
   end

   arm(AT_AUTO, 64);
   pulse_and_count(4000);
   pulse_and_count(4000);
   check(hold_a == HOLD_A + 1 && hold_b == HOLD_B + 1, "autorearm: second start");

   arm(AT_AUTO | AT_INV, 64);
   pulse_and_count(4000);
   check(hold_a == 4000 - HOLD_A - 1, "invert: ASG0 pauses for its duration");
   check(hold_b == 4000 - HOLD_B - 1, "invert: ASG1 pauses for its duration");

   arm(AT_RST, 64);
   pulse_and_count(1000);
   check(hold_a == 4 && hold_b == 4, "disabled: the raw pin is the trigger");

   for (delay = 0; delay <= 2; delay = delay + 1)
      for (cycles = 1; cycles <= 3; cycles = cycles + 1)
         for (repetitions = 0; repetitions <= 2; repetitions = repetitions + 1) begin
            software_bursts;
            check(!dut.ch[0].dac_do && !dut.ch[1].dac_do, "the bursts end");
            check(starts_a == repetitions + 1 && starts_b == repetitions + 2, "number of bursts");
         end

   // continuous waveform: runs while the channel is active, then ends its period,
   // whatever the number of bursts
   for (repetitions = 0; repetitions <= 3; repetitions = repetitions + 3) begin
      cycles = 0;
      use_trigger_module(1'b0);
      for (period = 1; period <= 641; period = period + 32) begin
         activate(period, 1000);
         check(starts_a == 1 && !dut.ch[0].dac_do, "continuous: one start, then stops");
         check(run_a >= period && run_a <= period + 67 && run_a % 64 <= 1,
               "continuous: ends the period in progress");
         check(run_b == 0, "continuous: ASG1 has its own channel");
         check(dut.ch[0].dac_pnt == 0, "continuous: stops at the start of the waveform");
      end
      use_trigger_module(1'b1);
      repeat (500) @(negedge clk);
      check(dut.ch[0].dac_do, "continuous: starts if the channel is already active");
      channel_active = 2'b00;
      repeat (100) @(negedge clk);
      check(!dut.ch[0].dac_do, "continuous: stops with the channel");
   end

   // bursts: one series each time the channel becomes active
   for (cycles = 1; cycles <= 2; cycles = cycles + 1)
      for (repetitions = 0; repetitions <= 2; repetitions = repetitions + 1) begin
         use_trigger_module(1'b0);
         activate(1, 1000);
         check(starts_a == repetitions + 1 && !dut.ch[0].dac_do, "burst: short activation");
         check(run_a >= 64*cycles*(repetitions + 1) && run_a <= (64*cycles + 2)*(repetitions + 1),
               "burst: number of periods");
         activate(1000, 1000);
         check(starts_a == repetitions + 1 && !dut.ch[0].dac_do, "burst: only one while active");
         check(run_b == 0, "burst: ASG1 has its own channel");
         use_trigger_module(1'b1);
         repeat (500) @(negedge clk);
         check(!dut.ch[0].dac_do, "burst: waits if the channel is already active");
         channel_active = 2'b00;
         repeat (10) @(negedge clk);
      end

   if (errors == 0) $display("ASG_TRIGGER_TEST_PASS");
   else $display("ASG_TRIGGER_TEST_FAIL: %0d errors", errors);
   $finish;
end

endmodule
