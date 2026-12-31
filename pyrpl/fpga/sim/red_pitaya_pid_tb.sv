`timescale 1ns / 1ps

// Anti-wind-up of the PID: its integrator stays between the output limits.
// - random signals and settings: the integrator is compared bit by bit with a
//   reference. As long as no limit is reached, the reference is a plain sum;
// - values written beyond the limits, limits moved past the integrator, and
//   out_min above out_max;
// - the output leaves a limit without delay when the error changes sign;
// - closed loop: noise times the proportional gain that brings the output to a
//   limit does not shift the lock point, and the lock comes back quickly after
//   a disturbance beyond the output range.

module red_pitaya_pid_tb;
    localparam longint LSB = 64'sd1 <<< 32;  // of the output, in the integrator
    localparam real CYCLE = 8e-9;
    localparam real PI2 = 6.283185307;

    logic clk = 0;
    always #4 clk = !clk;

    logic rstn = 0, sync = 1, run = 1;
    logic signed [13:0] in = '0;
    wire signed [13:0] out;
    logic [15:0] addr = '0;
    logic wen = 0;
    logic [31:0] wdata = '0;
    integer errors = 0;

    red_pitaya_pid_block dut (
        .clk_i(clk), .rstn_i(rstn), .sync_i(sync), .run_i(run), .dat_i(in), .dat_o(out),
        .diff_dat_i(14'd0), .diff_dat_o(), .addr(addr), .wen(wen), .ren(1'b0), .ack(),
        .rdata(), .wdata(wdata)
    );

    // ---- reference of the integrator ----
    longint sum = 0, step = 0, next, high, low;
    logic compare = 0;
    integer compared = 0, limited = 0;

    always @(posedge clk) begin
        if (!rstn) begin
            sum <= 0;
            step <= 0;
        end else begin
            high = longint'(dut.out_max) * LSB;
            low = longint'(dut.out_min) * LSB;
            next = sum;
            if (dut.ival_write)
                next = longint'(dut.set_ival) * LSB;
            else if ((sum >>> 32) > dut.out_max)
                next = high;
            else if ((sum >>> 32) < dut.out_min && (sum >>> 32) < dut.out_max)
                next = low;
            else if (run && !(dut.pause_pid_on_sync[0] && !sync)
                     && !((sum >>> 32) >= dut.out_max && step > 0)
                     && !((sum >>> 32) <= dut.out_min && step < 0))
                next = sum + step;
            if (run && !dut.ival_write)
                step <= longint'(dut.error) * longint'($signed(dut.set_ki));
            if (next != sum + step) limited <= limited + 1;
            sum <= next;
        end
    end

    always @(negedge clk) if (compare) begin
        compared = compared + 1;
        if (longint'($signed(dut.int_reg)) != sum) begin
            errors = errors + 1;
            if (errors < 10)
                $display("ERROR at %0t: integrator %0d, expected %0d", $time, $signed(dut.int_reg), sum);
        end
    end

    // ---- helpers ----
    task write(input [15:0] a, input [31:0] value);
        @(negedge clk);
        addr = a; wdata = value; wen = 1;
        @(negedge clk);
        wen = 0;
    endtask
    function automatic [31:0] volt(input real v);
        volt = (v >= 1.0) ? 8191 : $rtoi(v * 8192.0);
    endfunction
    function automatic [31:0] gain_i(input real hz);
        gain_i = $rtoi(hz * 4294967296.0 * PI2 * CYCLE);
    endfunction
    function automatic real ival();
        ival = $itor($signed(dut.int_shr)) / 8192.0;
    endfunction
    task check(input logic ok, input string what);
        if (ok !== 1'b1) begin  // also if a signal is unknown (X)
            errors = errors + 1;
            $display("ERROR: %s (ival %.4f V, output %.4f V)", what, ival(), $itor(out) / 8192.0);
        end
    endtask
    task reset;
        @(negedge clk); rstn = 0; sync = 1; run = 1;
        repeat (3) @(negedge clk);
        rstn = 1;
        @(negedge clk);
    endtask

    // ---- closed loop: low-pass plant at 10 kHz, noise, 14-bit input ----
    logic closed = 0;
    real plant = 0, target = 0, noise = 0, x;
    integer seed = 7;
    always @(posedge clk) if (closed) begin
        plant = plant + ($itor(out) / 8192.0 - plant) * PI2 * 1e4 * CYCLE;
        x = plant - target;
        if (noise > 0) x = x + noise * $itor($dist_normal(seed, 0, 1000)) / 1000.0;
        if (x > 0.9998) x = 0.9998;
        if (x < -1.0) x = -1.0;
        in <= $rtoi(x * 8192.0 + (x > 0 ? 0.5 : -0.5));
    end

    integer n, last, samples, at_limit, seen_high, seen_low;
    real mean;

    initial begin
        // 1. random signals, gains, limits, written values, pauses and holds
        reset;
        write(16'h12C, 32'd1);  // the trigger pauses the integral gain
        compare = 1;
        for (n = 0; n < 4000; n = n + 1) begin
            case ($urandom_range(0, 9))
                0: write(16'h100, $urandom);
                1: write(16'h10C, $urandom);
                2: write(16'h10C, $urandom_range(0, 1) ? $urandom_range(0, 4000) : -$urandom_range(0, 4000));
                3: write(16'h128, $urandom_range(0, 8191));
                4: write(16'h124, -$urandom_range(0, 8192));
                5: write(16'h128, $urandom);  // may be below out_min
                6: write(16'h124, $urandom);
                7: sync = $urandom_range(0, 3) != 0;
                8: run = $urandom_range(0, 3) != 0;
                default: ;
            endcase
            repeat ($urandom_range(1, 60)) begin
                @(negedge clk);
                in = ($urandom_range(0, 1)) ? $urandom : $signed($urandom_range(0, 200)) - 100;
            end
        end
        check(limited > 10000, "the random test does not reach the limits");
        $display("random test: %0d samples compared, %0d of them limited", compared, limited);

        // 2. far from the limits, the integrator is a plain sum
        reset;
        write(16'h10C, gain_i(2e3));
        limited = 0;
        repeat (20000) begin @(negedge clk); in = $signed($urandom_range(0, 2000)) - 1000; end
        check(limited == 0, "the integrator is limited in the middle of its range");
        in = 0;

        // 3. written values and moved limits
        reset;
        write(16'h100, volt(0.99) + 4096);  // 1.49 V
        repeat (3) @(negedge clk);
        check(dut.int_shr == 8191, "a value written above the range is not limited to it");
        write(16'h100, -12288);
        repeat (3) @(negedge clk);
        check(dut.int_shr == -8192, "a value written below the range is not limited to it");
        write(16'h124, volt(-0.5));
        repeat (3) @(negedge clk);
        check(dut.int_shr == -4096, "the integrator does not follow the lower limit");
        write(16'h100, volt(0.75));
        write(16'h128, volt(0.25));
        repeat (3) @(negedge clk);
        check(dut.int_shr == 2048, "the integrator does not follow the upper limit");
        run = 0;
        write(16'h128, volt(0.125));
        repeat (3) @(negedge clk);
        check(dut.int_shr == 1024, "the integrator of a held PID does not follow the limit");
        run = 1;

        // out_min above out_max: the integrator and the output stay at out_max
        write(16'h124, volt(0.5));
        repeat (6) @(negedge clk);
        repeat (50) begin
            @(negedge clk);
            check(dut.int_shr == 1024 && out == 1024, "out_min > out_max: not at out_max");
        end

        // 4. the output leaves both limits as soon as the error changes sign
        reset;
        write(16'h128, volt(0.5));
        write(16'h124, volt(-0.5));
        write(16'h10C, gain_i(1e4));
        for (n = 0; n < 2; n = n + 1) begin
            in = n ? -819 : 819;  // 0.1 V
            repeat (125 * 250) @(negedge clk);  // from one limit to the other: 160 us
            check(out == (n ? -4096 : 4096), "the output does not reach its limit");
            in = -in;
            repeat (400) @(negedge clk);  // 3.2 us: 2 % of the way
            check(n ? (out > -4096) : (out < 4096), "the output does not leave its limit");
        end
        in = 0;

        // 5. lock with P = 10: noise brings the output to the limit
        reset;
        compare = 0;
        write(16'h108, -10 * 4096);
        write(16'h10C, -gain_i(2.2e4));
        target = 0.6; noise = 0.03; closed = 1;
        repeat (125 * 300) @(negedge clk);
        mean = 0; samples = 0; at_limit = 0;
        repeat (125 * 1000) begin
            @(negedge clk);
            mean = mean + plant - target;
            samples = samples + 1;
            if (out == 8191) at_limit = at_limit + 1;
        end
        mean = 1000.0 * mean / samples;
        $display("noisy lock: mean error %.3f mV, output at its limit %.1f %% of the time",
                 mean, 100.0 * at_limit / samples);
        check(at_limit > samples / 20, "the noise does not reach the limit");
        check(mean < 0.3 && mean > -0.3, "noise shifts the lock point");

        // 6. recovery after a disturbance beyond the output range
        noise = 0; target = 0.3;
        repeat (125 * 200) @(negedge clk);
        target = 1.3;
        repeat (125 * 200) @(negedge clk);
        check(out == 8191 && dut.int_shr >= 8191, "the disturbance does not saturate the output");
        target = 0.3; last = 0;
        for (n = 0; n < 125 * 400; n = n + 1) begin
            @(negedge clk);
            if (plant - target > 0.01 || plant - target < -0.01) last = n;
        end
        $display("recovery: error below 10 mV after %.0f us", last * 0.008);
        check(last < 125 * 130, "slow recovery after a saturation");

        if (errors == 0) $display("PID_TEST_PASS");
        else $display("PID_TEST_FAIL: %0d errors", errors);
        $finish;
    end
endmodule
