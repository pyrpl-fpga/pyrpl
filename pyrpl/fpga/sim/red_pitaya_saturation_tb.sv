`timescale 1ns / 1ps

// Signals near the ends of the 14-bit range must be limited, not wrapped to the
// opposite sign:
// - the high-pass filters, whose output is the difference of two signals. Their
//   output is compared bit by bit with a reference, as is the low-pass output;
// - the threshold +- hysteresis of the scope and of the trigger module. Noise
//   smaller than the hysteresis must give a single trigger, and a full-scale
//   signal one trigger per period, with any threshold.

// One filter stage next to its reference, with random full-scale steps.
module filter_check #(
    parameter SIGNALBITS = 14,
    parameter MINBW = 10,
    parameter MAXSHIFT = 24
) (
    input clk,
    input rstn,
    input [4:0] shift,
    input highpass,
    input check
);
    localparam longint MAX = (64'sd1 << (SIGNALBITS-1)) - 1;

    logic signed [SIGNALBITS-1:0] x = '0;
    wire signed [SIGNALBITS-1:0] out;
    longint y = 0;
    longint delta = 0;
    longint expected;
    integer errors = 0;
    integer limited = 0;
    integer compared = 0;

    red_pitaya_filter_block #(
        .STAGES(1), .SHIFTBITS(5), .SIGNALBITS(SIGNALBITS), .MINBW(MINBW)
    ) dut (
        .clk_i(clk), .rstn_i(rstn), .set_filter({24'd0, 1'b1, highpass, 1'b0, shift}),
        .dat_i(x), .dat_o(out)
    );

    // The low-pass output is the integer part of y.
    always @(posedge clk) begin
        if (!rstn) begin
            y <= 0;
            delta <= 0;
        end else begin
            delta <= longint'(x) - (y >>> MAXSHIFT);
            y <= y + (delta <<< shift);
        end
    end

    always_comb begin
        expected = highpass ? delta : (y >>> MAXSHIFT);
        if (expected > MAX) expected = MAX;
        if (expected < -MAX-1) expected = -MAX-1;
    end

    always @(negedge clk) begin
        if (check) begin
            compared = compared + 1;
            if (highpass && (delta > MAX || delta < -MAX-1)) limited = limited + 1;
            if (longint'(out) != expected) errors = errors + 1;
        end
        // A new level now and then, often at an end of the range.
        if ($urandom_range(39) == 0)
            case ($urandom_range(3))
                0: x = {1'b0, {SIGNALBITS-1{1'b1}}};
                1: x = {1'b1, {SIGNALBITS-1{1'b0}}};
                default: x = $urandom;
            endcase
    end
endmodule


module red_pitaya_saturation_tb;
    localparam HYSTERESIS = 164;  // 20 mV
    localparam int thresholds [5] = '{-8110, -6000, 0, 6000, 8110};

    logic clk = 1'b0;
    logic rstn = 1'b0;
    integer failures = 0;

    always #4 clk = ~clk;

    // ------------------------------------------------------------- filters
    logic [4:0] shift = '0;
    logic highpass = 1'b0;
    logic check = 1'b0;

    filter_check #(.SIGNALBITS(14)) signal_filter (.*);
    filter_check #(.SIGNALBITS(24)) quadrature_filter (.*);

    task check_filters;
        begin
            for (int mode = 0; mode < 2; mode++)
                // The widest bandwidth selected by PyRPL is MAXSHIFT-3 = 21.
                for (int s = 0; s <= 21; s = s + 3) begin
                    @(negedge clk);
                    rstn = 1'b0;
                    highpass = mode;
                    shift = s;
                    repeat (4) @(negedge clk);
                    rstn = 1'b1;
                    check = 1'b1;
                    repeat (5000) @(negedge clk);
                    check = 1'b0;
                end
            $display("filters, 14 bits: %0d errors in %0d outputs, %0d of them limited",
                signal_filter.errors, signal_filter.compared, signal_filter.limited);
            $display("filters, 24 bits: %0d errors in %0d outputs, %0d of them limited",
                quadrature_filter.errors, quadrature_filter.compared, quadrature_filter.limited);
            if (signal_filter.errors + quadrature_filter.errors > 0
                    || signal_filter.limited == 0 || quadrature_filter.limited == 0)
                failures = failures + 1;
        end
    endtask

    // ------------------------------------------------------------ triggers
    logic signed [13:0] signal = '0;
    logic [31:0] addr = '0;
    logic [31:0] wdata = '0;
    logic scope_wen = 1'b0;
    logic trigger_wen = 1'b0;

    red_pitaya_scope scope (
        .adc_clk_i(clk), .adc_rstn_i(rstn), .adc_a_i(signal), .adc_b_i(signal),
        .trig_ext_i(1'b0), .trig_asg_i(2'b00), .trig_dsp_i(1'b0), .trig_scope_o(),
        .axi0_werr_i(1'b0), .axi0_wrdy_i(1'b1), .axi1_werr_i(1'b0), .axi1_wrdy_i(1'b1),
        .sys_addr(addr), .sys_wdata(wdata), .sys_sel(4'hf), .sys_wen(scope_wen), .sys_ren(1'b0),
        .sys_rdata(), .sys_err(), .sys_ack()
    );

    red_pitaya_trigger_block trigger (
        .clk_i(clk), .rstn_i(rstn), .dat_i(signal), .phase1_i(14'd0),
        .dat_o(), .signal_o(),
        .expansion_i(16'd0), .trig_asg_i(2'b00), .trig_scope_i(1'b0), .always_i(16'hFFFF), .active_o(),
        .addr(addr[15:0]), .wen(trigger_wen), .ren(1'b0), .ack(), .rdata(), .wdata(wdata)
    );

    // Triggers counted in the scope (channel 1 and 2, rising and falling edge)
    // and in the trigger module (one edge at a time).
    integer counts [0:4];
    always @(posedge clk) begin
        counts[0] <= counts[0] + scope.adc_trig_ap;
        counts[1] <= counts[1] + scope.adc_trig_an;
        counts[2] <= counts[2] + scope.adc_trig_bp;
        counts[3] <= counts[3] + scope.adc_trig_bn;
        counts[4] <= counts[4] + trigger.trigger_signal;
    end

    task write(input is_scope, input [31:0] address, input [31:0] value);
        begin
            @(negedge clk);
            addr = address;
            wdata = value;
            scope_wen = is_scope;
            trigger_wen = !is_scope;
            @(negedge clk);
            scope_wen = 1'b0;
            trigger_wen = 1'b0;
            repeat (3) @(negedge clk);
        end
    endtask

    // Square wave between two levels: 20 periods, starting from the first.
    task check_triggers(input string name, input integer threshold, input integer low,
                        input integer high, input falling, input integer expected);
        begin
            write(1'b1, 32'h08, threshold);
            write(1'b1, 32'h20, HYSTERESIS);
            write(1'b0, 32'h118, threshold);
            write(1'b0, 32'h11C, HYSTERESIS);
            write(1'b0, 32'h108, falling ? 2 : 1);
            // Start far on the side from which the first edge is expected.
            signal = falling ? 14'sd8191 : -14'sd8192;
            repeat (60) @(negedge clk);
            foreach (counts[i]) counts[i] = 0;
            for (int i = 0; i < 40; i++) begin
                signal = (i[0] ^ falling) ? low : high;
                repeat (20) @(negedge clk);
            end
            repeat (20) @(negedge clk);
            $display("%s, threshold %0d, %s edge: scope %0d and %0d triggers, trigger module %0d (expected %0d)",
                name, threshold, falling ? "falling" : "rising",
                counts[falling], counts[2 + falling], counts[4], expected);
            if (counts[falling] != expected || counts[2 + falling] != expected
                    || counts[4] != expected)
                failures = failures + 1;
        end
    endtask

    initial begin
        check_filters();

        write(1'b1, 32'h14, 1);    // scope: no decimation
        write(1'b0, 32'h104, 1);   // trigger module: re-arm after each trigger
        for (int falling = 0; falling < 2; falling++) begin
            foreach (thresholds[i]) begin
                check_triggers("noise", thresholds[i], thresholds[i] - 5, thresholds[i] + 5,
                    falling, 1);
                check_triggers("full scale", thresholds[i], -8192, 8191, falling, 20);
            end
        end

        if (failures == 0)
            $display("SATURATION_TEST_PASS");
        else
            $display("SATURATION_TEST_FAIL: %0d checks failed", failures);
        $finish;
    end
endmodule
