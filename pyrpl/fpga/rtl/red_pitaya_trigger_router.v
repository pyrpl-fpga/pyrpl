/*
 * Trigger router: one channel for each module that can be triggered.
 *
 * Each channel selects a source and a mode, and tells its module when it is
 * active. What this means depends on the module: an IQ oscillator or a PID
 * runs, an ASG outputs its waveform or a burst, the scope is triggered.
 *
 * Sources (all synchronous to clk_i):
 *   0  off:    never active, whatever the mode
 *   1  always: follows always_i, whatever the mode
 *   2 to 31    sources_i, see red_pitaya_trigger_block
 *
 * Modes, for the high level or the rising edge of the source (for its low
 * level or its falling edge if the source is inverted):
 *   LEVEL  active while the source is high
 *   START  active from the first rising edge, until the channel is re-armed
 *   FLIP   inactive when armed, then changes at each rising edge
 *
 * Writing the settings of a channel re-arms it. A source that is already high
 * at that time must first go low: selecting another source is not an edge.
 *
 * Registers: 0x170         write: re-arm the channels whose bit is set
 *                          read:  channels of this FPGA image
 *            0x174         read:  channels that are active
 *            0x180 + 4*n   settings of the channel n: source (bits 4 to 0),
 *                          invert (bit 8), mode (bits 10 to 9)
 */
module red_pitaya_trigger_router #(
   parameter [16-1:0] CHANNELS = 16'h07E7,       // the other channels are left out
   parameter [16-1:0] EVENT_CHANNELS = 16'h0700  // source after a reset: 2 instead of always
)
(
   input                  clk_i,
   input                  rstn_i,
   input      [ 32-1: 0]  sources_i,
   input      [ 16-1: 0]  always_i,
   output reg [ 16-1: 0]  active_o,

   // communication with PS
   input      [ 16-1: 0]  addr,
   input                  wen,
   output     [ 32-1: 0]  settings_o,  // settings of the channel selected by addr
   input      [ 32-1: 0]  wdata
);

localparam LEVEL = 2'd0;
localparam START = 2'd1;
localparam FLIP  = 2'd2;

wire [16-1:0] rearm = (wen && (addr == 16'h170)) ? wdata[16-1:0] : 16'd0;
wire [ 8-1:0] settings [16-1:0];
wire [ 8-1:0] settings_selected = settings[addr[6-1:2]];
assign settings_o = {21'd0, settings_selected[8-1:5], 3'd0, settings_selected[5-1:0]};

genvar k;
generate for (k = 0; k < 16; k = k+1) begin : channel
   if (CHANNELS[k]) begin : implemented
      reg [5-1:0] source;
      reg         invert;
      reg [2-1:0] mode;
      reg         signal;
      reg         signal_d;
      reg         write_d;
      reg         gate;
      wire        write = wen && (addr == 16'h180 + 4*k);

      always @(posedge clk_i) begin
         if (!rstn_i) begin
            source      <= EVENT_CHANNELS[k] ? 5'd2 : 5'd1;
            invert      <= 1'b0;
            mode        <= LEVEL;
            signal      <= 1'b0;
            signal_d    <= 1'b0;
            write_d     <= 1'b0;
            gate        <= 1'b0;
            active_o[k] <= 1'b0;
         end else begin
            if (write)
               {mode, invert, source} <= {wdata[11-1:8], wdata[5-1:0]};
            write_d  <= write;
            signal   <= sources_i[source] ^ invert;
            // the new source reaches signal one cycle after the write: write_d
            // hides this change from the edge detection
            signal_d <= signal || write_d;
            if (write || write_d || rearm[k])
               gate <= 1'b0;
            else if (signal && !signal_d)
               gate <= (mode == FLIP) ? !gate : 1'b1;

            if (source[5-1:1] == 4'd0)  // off or always
               active_o[k] <= source[0] && always_i[k];
            else
               active_o[k] <= (mode == LEVEL) ? signal : gate;
         end
      end
      assign settings[k] = {mode, invert, source};
   end else begin : missing
      always @(posedge clk_i) active_o[k] <= 1'b0;
      assign settings[k] = 8'd0;
   end
end endgenerate

endmodule
