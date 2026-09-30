// tb_swr_unit.v -- E4 fake-data test of rtl/swr_unit.v (code self-test only; no real data).
// Reads an event file (sim/e4_selftest_rtl.py writes it with the golden model), drives the unit, plays the array
// controller for calibration reads (hash-generated samples, identical to swr_golden.cal_sample; 0..2 idle cycles
// before the first beat and between beats) and writes a log:
//   C <now> <group> <m> <is_ref> <read-out sum> <gain>   at every completed calibration (order within a step is free)
//   O <col0> <out_0> ... <out_{P-1}>                      at every inference output
// Event file: "T t" set now_s; "P g c" program group g (first column c); "W" wait for sched_idle;
//             "I c s_0 .. s_{P-1}" inference; "E" end.   Plusargs: +EV=<event file> +LOG=<log file>
`timescale 1ns/1ps
module tb_swr_unit;
    parameter N_G = 16, C_MAX = 1024, P = 1, W_S = 8, I_G = 3, F_G = 12, W_A = 32, W_T = 29, M_LUT = 86;
    localparam GW = (N_G > 1) ? $clog2(N_G) : 1;
    localparam CW = $clog2(C_MAX);
    localparam W_M = $clog2(M_LUT + 1);
    localparam W_G = I_G + F_G;
    localparam W_O = W_S + I_G;

    reg clk = 1'b0, rst_n = 1'b0;
    always #5 clk = ~clk;

    reg  [W_T-1:0]   now_s = 0;
    reg              prog_valid = 1'b0;
    reg  [GW-1:0]    prog_group = 0;
    reg  [CW-1:0]    prog_first_col = 0;
    wire             cal_req, cal_is_ref;
    wire [GW-1:0]    cal_group;
    wire [W_M-1:0]   cal_m;
    reg              cal_valid = 1'b0, cal_last = 1'b0;
    reg  [P*W_S-1:0] cal_samples = 0;
    wire             sched_idle;
    reg              inf_valid = 1'b0;
    reg  [CW-1:0]    inf_col0 = 0;
    reg  [P*W_S-1:0] inf_scores = 0;
    wire             out_valid;
    wire [CW-1:0]    out_col0;
    wire [P*W_O-1:0] out_scores;

    swr_unit #(.N_G(N_G), .C_MAX(C_MAX), .P(P), .W_S(W_S), .I_G(I_G), .F_G(F_G), .W_A(W_A), .W_T(W_T), .M_LUT(M_LUT)) dut (
        .clk(clk), .rst_n(rst_n), .now_s(now_s),
        .prog_valid(prog_valid), .prog_group(prog_group), .prog_first_col(prog_first_col),
        .cal_req(cal_req), .cal_group(cal_group), .cal_m(cal_m), .cal_is_ref(cal_is_ref),
        .cal_valid(cal_valid), .cal_samples(cal_samples), .cal_last(cal_last), .sched_idle(sched_idle),
        .inf_valid(inf_valid), .inf_col0(inf_col0), .inf_scores(inf_scores),
        .out_valid(out_valid), .out_col0(out_col0), .out_scores(out_scores));

    // ------------------------------------------------ hash (identical to swr_golden.h32)
    function [31:0] xs32(input [31:0] x0);
        reg [31:0] x;
        begin
            x = x0;
            x = x ^ (x << 13);
            x = x ^ (x >> 17);
            x = x ^ (x << 5);
            xs32 = x;
        end
    endfunction
    function [31:0] h32(input [31:0] a, input [31:0] b, input [31:0] c, input [31:0] d);
        reg [31:0] x;
        begin
            x = (a * 32'd73856093) ^ (b * 32'd19349663) ^ (c * 32'd83492791) ^ (d * 32'd2654435761);
            h32 = xs32(xs32(x ^ 32'h9E3779B9));
        end
    endfunction
    function [W_S-1:0] sample(input [31:0] g, input [31:0] m, input [31:0] beat, input [31:0] lane);
        begin
            if (((g * 7 + m) % 11) == 5) sample = {W_S{1'b0}};
            else sample = h32(g, m, beat, lane);        // low W_S bits
        end
    endfunction

    // ------------------------------------------------ array controller model: serves calibration reads
    // (0..2 idle cycles before the first beat and between beats, from the hash; the sums do not depend on them)
    integer ag, am, nb, lat, gap, bt, ln, iw;
    reg serving = 1'b0;
    initial begin : ARRAY
        forever begin
            @(negedge clk);
            if (cal_req && !serving) begin
                serving = 1'b1;
                ag = cal_group; am = cal_m;
                nb = 1 + (h32(ag, am, 999, 0) % 8);
                lat = h32(ag, am, 31, 0) % 3;
                for (iw = 0; iw < lat; iw = iw + 1) @(negedge clk);
                for (bt = 0; bt < nb; bt = bt + 1) begin
                    for (ln = 0; ln < P; ln = ln + 1)
                        cal_samples[ln*W_S +: W_S] = sample(ag, am, bt, ln);
                    cal_valid = 1'b1;
                    cal_last  = (bt == nb - 1);
                    @(negedge clk);
                    cal_valid = 1'b0; cal_last = 1'b0;
                    gap = (bt < nb - 1) ? (h32(ag, am, bt, 4242) % 3) : 0;
                    for (iw = 0; iw < gap; iw = iw + 1) @(negedge clk);
                end
                while (cal_req) @(negedge clk);
                serving = 1'b0;
            end
        end
    end

    // ------------------------------------------------ monitors
    integer fo;
    reg [1:0] st_prev = 2'd0;
    integer lo;
    always @(posedge clk) begin
        #1;
        if (st_prev != 2'd0 && dut.state == 2'd0)
            $fwrite(fo, "C %0d %0d %0d %0d %0d %0d\n", now_s, dut.cal_group, dut.cal_m, dut.cal_is_ref, dut.acc,
                    dut.gain_f[dut.cal_group*W_G +: W_G]);
        st_prev = dut.state;
        if (out_valid) begin
            $fwrite(fo, "O %0d", out_col0);
            for (lo = 0; lo < P; lo = lo + 1)
                $fwrite(fo, " %0d", $signed(out_scores[lo*W_O +: W_O]));
            $fwrite(fo, "\n");
        end
    end

    // ------------------------------------------------ stimulus
    integer fd, code, t, g, c, sv, k, n_ev;
    reg [8*8-1:0] tok;
    reg [8*512-1:0] ev_file, log_file;
    reg finished;
    initial begin
        if (!$value$plusargs("EV=%s", ev_file)) ev_file = "events.txt";
        if (!$value$plusargs("LOG=%s", log_file)) log_file = "rtl_log.txt";
        fd = $fopen(ev_file, "r");
        fo = $fopen(log_file, "w");
        if (fd == 0) begin $display("cannot open event file"); $finish; end
        finished = 1'b0; n_ev = 0;
        repeat (3) @(negedge clk);
        rst_n = 1'b1;
        repeat (2) @(negedge clk);
        while (!finished) begin
            code = $fscanf(fd, "%s", tok);
            if (code != 1) finished = 1'b1;
            else begin
                n_ev = n_ev + 1;
                if (tok == "T") begin
                    code = $fscanf(fd, "%d", t);
                    now_s = t;
                    @(negedge clk);
                end else if (tok == "P") begin
                    code = $fscanf(fd, "%d %d", g, c);
                    prog_valid = 1'b1; prog_group = g; prog_first_col = c;
                    @(negedge clk);
                    prog_valid = 1'b0;
                    @(negedge clk);
                end else if (tok == "W") begin
                    @(negedge clk);
                    while (!sched_idle) @(negedge clk);
                end else if (tok == "I") begin
                    code = $fscanf(fd, "%d", c);
                    for (k = 0; k < P; k = k + 1) begin
                        code = $fscanf(fd, "%d", sv);
                        inf_scores[k*W_S +: W_S] = sv;
                    end
                    inf_col0 = c; inf_valid = 1'b1;
                    @(negedge clk);
                    inf_valid = 1'b0;
                    @(negedge clk);
                end else if (tok == "E") begin
                    finished = 1'b1;
                end else begin
                    $display("unknown event token");
                    finished = 1'b1;
                end
            end
        end
        repeat (5) @(negedge clk);
        $fclose(fo);
        $display("tb_swr_unit: %0d events processed", n_ev);
        $finish;
    end
endmodule
