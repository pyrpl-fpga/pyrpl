`timescale 1ns / 1ps

// Trigger module, with the ASGs and the scope connected as in red_pitaya_top.
// - every channel follows the source and the mode that it selects;
// - random settings, pins and re-arming, compared with a model of the modes;
// - scope: one trigger each time its channel becomes active, and phase of the
//   ASGs stored at the trigger that starts the acquisition.
module red_pitaya_trigger_tb;

localparam [15:0] CHANNELS = 16'h07E7;
localparam integer PID0 = 0, IQ0 = 5, IQ2 = 7, ASG0 = 8, ASG1 = 9, SCOPE = 10;
localparam integer OFF = 0, ALWAYS = 1, TRIG = 2, TRIG_LEVEL = 3, EVENT_ASG0 = 4, EVENT_ASG1 = 5,
                   EVENT_SCOPE = 6, P0 = 16, N7 = 31;
// modes, in the bits of the register: {mode, invert}
localparam [2:0] WHILE_HIGH = 0, WHILE_LOW = 1, START_ON_RISE = 2, START_ON_FALL = 3,
                 FLIP_ON_RISE = 4, FLIP_ON_FALL = 5;

logic clk = 1'b0;
logic rstn = 1'b0;
always #4 clk = ~clk;

logic [31:0] addr = 0, wdata = 0;
logic trigger_wen = 0, asg_wen = 0, scope_wen = 0, trigger_ren = 0, asg_ren = 0;
wire  [31:0] trigger_rdata, asg_rdata;
logic signed [13:0] signal = -14'sd1000;
logic [15:0] pins = 0;
logic [15:0] always_on = 16'hFFFF;
logic [1:0]  other_asg_events = 0;     // in addition to the events of the ASGs
logic        other_scope_event = 0;
wire  [15:0] active;
wire  [1:0]  asg_events;
wire         scope_event;
wire  [13:0] signal_o, asg1phase;

red_pitaya_trigger_block #(.CHANNELS(CHANNELS)) trigger (
   .clk_i(clk), .rstn_i(rstn), .dat_i(signal), .phase1_i(asg1phase), .dat_o(), .signal_o(signal_o),
   .expansion_i(pins), .trig_asg_i(asg_events | other_asg_events),
   .trig_scope_i(scope_event | other_scope_event), .always_i(always_on), .active_o(active),
   .addr(addr[15:0]), .wen(trigger_wen), .ren(trigger_ren), .ack(), .rdata(trigger_rdata),
   .wdata(wdata)
);

red_pitaya_asg asg (
   .dac_a_o(), .dac_b_o(), .dac_clk_i(clk), .dac_rstn_i(rstn), .trig_a_i(1'b0), .trig_b_i(1'b0),
   .trig_dsp_i(active[ASG1:ASG0]), .trig_out_o(asg_events), .trig_scope_i(scope_event),
   .asg1phase_o(asg1phase), .sys_addr(addr), .sys_wdata(wdata), .sys_sel(4'hf),
   .sys_wen(asg_wen), .sys_ren(asg_ren), .sys_rdata(asg_rdata), .sys_err(), .sys_ack()
);

red_pitaya_scope scope (
   .adc_clk_i(clk), .adc_rstn_i(rstn), .adc_a_i(14'd0), .adc_b_i(14'd0), .trig_ext_i(1'b0),
   .trig_asg_i(asg_events), .trig_dsp_i(active[SCOPE]), .trig_scope_o(scope_event),
   .axi0_werr_i(1'b0), .axi0_wrdy_i(1'b1), .axi1_werr_i(1'b0), .axi1_wrdy_i(1'b1),
   .sys_addr(addr), .sys_wdata(wdata), .sys_sel(4'hf), .sys_wen(scope_wen), .sys_ren(1'b0),
   .sys_rdata(), .sys_err(), .sys_ack()
);

integer errors = 0;
integer checks = 0;

task check(input condition, input string description);
   checks++;
   if (condition !== 1'b1) begin
      errors++;
      if (errors < 30) $display("FAIL at %0t: %s", $time, description);
   end
endtask

task ticks(input integer n);
   repeat (n) @(negedge clk);
endtask

// Targets: trigger module (0), ASG (1), scope (2). The write takes place at the
// rising edge that follows.
task write(input integer target, input [31:0] address, input [31:0] value);
   addr = address; wdata = value;
   {scope_wen, asg_wen, trigger_wen} = 3'b001 << target;
   ticks(1);
   {scope_wen, asg_wen, trigger_wen} = 3'b000;
endtask

task read_trigger(input [31:0] address, output [31:0] value);
   addr = address; trigger_ren = 1;
   ticks(1);
   value = trigger_rdata; trigger_ren = 0;
endtask

task read_asg(input [31:0] address, output [31:0] value);
   addr = address; asg_ren = 1;
   ticks(3);
   value = asg_rdata; asg_ren = 0;
endtask

function [31:0] settings(input integer source, input [2:0] mode);
   settings = (mode << 8) | source;
endfunction

task configure(input integer channel, input integer source, input [2:0] mode);
   write(0, 32'h180 + 4*channel, settings(source, mode));
endtask

// ------------------------------------------------------------ random settings
// Model of the modes, for channels that follow a pin. The history is needed
// for the delay of the channels: 2 cycles for a level, 3 cycles for an edge.
integer     model_source [16];
logic [2:0] model_mode [16];
integer     age [16];                  // cycles since the last write
logic [2:0] level_history [16];
logic [2:0] gate_history [16];
integer     activity = 0;

always @(posedge clk) begin
   for (int k = 0; k < 11; k++) begin
      logic level, gate;
      level = pins[(model_source[k] - P0) & 15] ^ model_mode[k][0];
      gate = gate_history[k][0];
      if (trigger_wen && addr == 32'h180 + 4*k) begin
         model_source[k] = wdata[4:0];
         model_mode[k] = wdata[10:8];
         age[k] = 0;
         gate = 0;
      end else begin
         age[k]++;
         // the re-arming acts one cycle sooner than an edge
         if (trigger_wen && addr == 32'h170 && wdata[k]) begin
            gate = 0;
            gate_history[k][0] = 0;
         end
         // two samples of the selected pin are needed to see an edge
         if (age[k] >= 2 && level && !level_history[k][0])
            gate = model_mode[k][2] ? !gate : 1'b1;
      end
      level_history[k] = {level_history[k][1:0], level};
      gate_history[k] = {gate_history[k][1:0], gate};
   end
end

task random_test(input integer cycles);
   for (int k = 0; k < 11; k++) if (CHANNELS[k]) configure(k, P0 + k, k % 6);
   for (int n = 0; n < cycles; n++) begin
      integer k;
      k = $urandom_range(10);
      case ($urandom_range(49))
         0: if (CHANNELS[k]) begin
               addr = 32'h180 + 4*k;
               wdata = settings($urandom_range(N7, P0), $urandom_range(5));
               trigger_wen = 1;
            end
         1: begin addr = 32'h170; wdata = $urandom; trigger_wen = 1; end
      endcase
      for (int i = 0; i < 16; i++) if ($urandom_range(5) == 0) pins[i] = !pins[i];
      ticks(1);
      trigger_wen = 0;
      for (int c = 0; c < 11; c++) if (CHANNELS[c] && age[c] >= 3) begin
         activity += active[c];
         check(active[c] === (model_mode[c][2:1] == 0 ? level_history[c][1] : gate_history[c][2]),
               $sformatf("random test, channel %0d, source %0d, mode %0d", c, model_source[c],
                         model_mode[c]));
      end
   end
endtask

// ---------------------------------------------------------- one source at a time
task drive(input integer source, input value);
   case (source)
      TRIG, TRIG_LEVEL: signal = value ? 14'sd1000 : -14'sd1000;
      EVENT_ASG0:       other_asg_events[0] = value;
      EVENT_ASG1:       other_asg_events[1] = value;
      EVENT_SCOPE:      other_scope_event = value;
      default:          if (source >= P0) pins[source - P0] = value;
   endcase
endtask

task check_active(input [15:0] expected, input string description);
   check(active === expected, $sformatf("%s: active %b, expected %b", description, active, expected));
endtask

task all_off;
   for (int k = 0; k < 11; k++) configure(k, OFF, WHILE_HIGH);
   pins = 0; signal = -14'sd1000;
   ticks(12);
endtask

task test_sources;
   all_off();
   check_active(0, "all channels off");
   for (int k = 0; k < 11; k++) if (CHANNELS[k]) begin
      for (int source = 2; source < 32; source++) begin
         integer other;
         if (source > EVENT_SCOPE && source < P0) continue;
         other = (source == N7) ? P0 : source + 1;
         configure(k, source, START_ON_RISE);
         ticks(6);
         check_active(0, $sformatf("channel %0d waits for source %0d", k, source));
         if (other >= P0) begin
            drive(other, 1); ticks(12); drive(other, 0); ticks(12);
            check_active(0, $sformatf("channel %0d, source %0d ignores the source %0d", k, source, other));
         end
         drive(source, 1); ticks(12);
         check_active(1 << k, $sformatf("source %0d starts channel %0d", source, k));
         drive(source, 0); ticks(12);
         check_active(1 << k, $sformatf("channel %0d remains active after source %0d", k, source));
         write(0, 32'h170, 16'hFFFF & ~(1 << k)); ticks(6);
         check_active(1 << k, $sformatf("channel %0d is not re-armed by the others", k));
         write(0, 32'h170, 1 << k); ticks(6);
         check_active(0, $sformatf("channel %0d is re-armed", k));
         if (source != TRIG) begin  // one cycle long
            configure(k, source, WHILE_HIGH);
            drive(source, 1); ticks(12);
            check_active(1 << k, $sformatf("channel %0d active while source %0d is high", k, source));
            drive(source, 0); ticks(12);
            check_active(0, $sformatf("channel %0d inactive while source %0d is low", k, source));
         end
      end
      configure(k, OFF, WHILE_HIGH);
      ticks(6);
   end
endtask

task test_always;
   // whatever the mode, 'always' follows the synchronization and 'off' stays low
   for (int mode = 0; mode < 6; mode++) begin
      for (int k = 0; k < 11; k++) configure(k, ALWAYS, mode);
      ticks(6);
      check_active(CHANNELS, "always active");
      always_on = 16'hFF1F;             // synchronization of the IQs
      ticks(6);
      check_active(CHANNELS & 16'hFF1F, "IQ synchronization");
      always_on = 16'hFFFF;
      ticks(6);
      check_active(CHANNELS, "end of the IQ synchronization");
      for (int k = 0; k < 11; k++) configure(k, OFF, mode);
      ticks(6);
      check_active(0, "off");
   end
   // a triggered IQ keeps running while the other ones are synchronized
   configure(IQ0, P0, START_ON_RISE);
   configure(IQ2, ALWAYS, WHILE_HIGH);
   ticks(4); pins[0] = 1; ticks(6);
   check_active((1 << IQ0) | (1 << IQ2), "IQ0 started by its pin");
   always_on = 16'hFF1F; ticks(6);
   check_active(1 << IQ0, "synchronization without effect on a triggered IQ");
   always_on = 16'hFFFF; ticks(6);
   check_active((1 << IQ0) | (1 << IQ2), "IQ2 restarts");
endtask

// Re-arming and starting several channels takes place in the same cycle.
task test_simultaneous;
   integer first, last;
   all_off();
   for (int k = 0; k < 11; k++) configure(k, P0 + 3, START_ON_RISE);
   for (int repetition = 0; repetition < 2; repetition++) begin
      write(0, 32'h170, 32'hFFFF); ticks(5);
      check_active(0, "all the channels are armed, whatever the level of the pin");
      pins[3] = 0; ticks(5);
      check_active(0, "a falling edge does not start");
      pins[3] = 1; first = -1; last = -1;
      for (int i = 0; i < 8; i++) begin
         ticks(1);
         if (active != 0 && first < 0) first = i;
         if (active == CHANNELS && last < 0) last = i;
      end
      check(first == 2 && last == 2, "all the channels start three cycles after the pin");
   end
endtask

// ----------------------------------------------------------- scope and ASG phase
integer      events = 0;
logic [13:0] phase_at_trigger;
always @(negedge clk) if (rstn) begin
   if (scope.adc_trig && scope.adc_we && scope.pretrig_ok && !scope.adc_dly_do)
      phase_at_trigger = asg.buf_a_rpnt;
   events += scope_event;
end

task test_scope;
   logic [31:0] value, stored;
   all_off();
   // ASG0 runs all the time, and changes of table point every 4 cycles
   write(1, 32'h08, 32'h3FFFFFFF); write(1, 32'h10, 32'h4000); write(1, 32'h18, 0);
   write(1, 32'h00, 32'h15);
   write(2, 32'h14, 1); write(2, 32'h10, 100);
   configure(SCOPE, P0 + 5, WHILE_HIGH);
   ticks(10); events = 0;
   read_asg(32'h114, stored);
   write(2, 32'h00, 1); write(2, 32'h04, 10);
   ticks(200); pins[5] = 1; ticks(50); pins[5] = 0; ticks(50);
   read_asg(32'h114, value);
   check(events == 0 && scope.adc_we, "no trigger before the pre-trigger data");
   check(value == stored, "phase of the ASG unchanged by a rejected trigger");
   ticks(17000);
   pins[5] = 1; ticks(20);
   check(events == 1 && scope.adc_dly_do, "trigger when the channel becomes active");
   read_asg(32'h114, stored);
   check(((stored[13:0] - phase_at_trigger) & 14'h3FFF) <= 1, "phase of the ASG at the trigger");
   ticks(500);
   read_asg(32'h114, value);
   check(events == 1 && !scope.adc_we, "one trigger, then the acquisition ends");
   check(value == stored, "phase of the ASG kept until the next trigger");
   // the channel is still active: the next acquisition waits for the next time
   write(2, 32'h00, 1); write(2, 32'h04, 10);
   ticks(17500);
   check(events == 1 && scope.adc_we, "no trigger while the channel stays active");
   pins[5] = 0; ticks(20); pins[5] = 1; ticks(500);
   check(events == 2 && !scope.adc_we, "second acquisition");
   read_asg(32'h114, value);
   check(value != stored, "phase of the ASG at the second trigger");
endtask

initial begin
   logic [31:0] value;
   for (int i = 0; i < 16384; i++) begin asg.ch[0].dac_buf[i] = 0; asg.ch[1].dac_buf[i] = 0; end
   for (int k = 0; k < 16; k++) begin
      model_source[k] = P0; model_mode[k] = 0; age[k] = 0; level_history[k] = 0; gate_history[k] = 0;
   end
   ticks(5); rstn = 1; ticks(5);
   check_active(16'h00E7, "after a reset, the PIDs and the IQs run");
   read_trigger(32'h170, value); check(value == CHANNELS, "channels of the image");
   read_trigger(32'h174, value); check(value == 32'hE7, "register of the active channels");
   read_trigger(32'h180 + 4*IQ0, value); check(value == settings(ALWAYS, 0), "settings of an IQ after a reset");
   read_trigger(32'h180 + 4*SCOPE, value); check(value == settings(TRIG, 0), "settings of the scope after a reset");
   configure(ASG1, N7, FLIP_ON_FALL);
   read_trigger(32'h180 + 4*ASG1, value); check(value == settings(N7, FLIP_ON_FALL), "settings read back");
   read_trigger(32'h180 + 4*3, value); check(value == 0, "missing channel");

   // threshold 0, hysteresis 20 counts, rising edge, automatic re-arming
   write(0, 32'h104, 1); write(0, 32'h108, 1); write(0, 32'h11C, 20);
   write(0, 32'h10C, 2);                // output: signal above the threshold
   signal = 14'sd5;   ticks(10); check(signal_o == 14'h1FFF, "output high above the threshold");
   signal = -14'sd15; ticks(10); check(signal_o == 14'h1FFF, "output high inside the hysteresis");
   signal = -14'sd25; ticks(10); check(signal_o == 14'h0000, "output low under the hysteresis");
   signal = -14'sd5;  ticks(10); check(signal_o == 14'h0000, "output low under the threshold");

   test_sources();
   test_always();
   test_simultaneous();
   test_scope();
   all_off();
   random_test(60000);
   check(activity > 150000, "the random test activates the channels");

   if (errors == 0) $display("TRIGGER_TEST_PASS (%0d checks)", checks);
   else $display("TRIGGER_TEST_FAIL: %0d errors in %0d checks", errors, checks);
   $finish;
end

endmodule
