// tb_swr_abort.v -- E4 fake-data test of rtl/swr_unit.v: programming during a calibration (code self-test only).
// Directed and self-checking. sim/e4_selftest_rtl.py writes the event file with the golden model
// (swr_golden.make_stimulus with abort events). The testbench plays the array controller: hash-generated samples
// identical to swr_golden.cal_sample, and 0..2 idle cycles before the first beat and between beats.
// It writes a log:
//   C <now> <group> <m> <is_ref> <read-out sum> <gain>   every completed calibration
//   X <now> <group> <m> <phase> <ok> <stale> <q>          every aborted calibration
//        ok = 1 if the group state right after the abort is the new session's: valid, programming time, first
//               column, m = 0, ref = 0, gain = 1, no calibration request;
//        stale = 1 if the divider finished during the abort; q is its discarded result
//   O <col0> <out_0> ... <out_{P-1}>                      every inference output
// Events:
//   "A g c tg tm k"  arm a programming pulse for the next time step: program group g (first column c) at phase k
//                    of the calibration of group tg, clock index tm:
//                      k = 0         before its first beat (the array controller then waits 2 cycles);
//                      k = 1..nb     together with beat k (k = nb is the beat with cal_last);
//                      k = 100 + j   in cycle j + 1 of the division;
//                      k = 199       in the cycle in which the divider reports done.
//                    g == tg is an abort; g != tg programs another group during the calibration.
//   "T t"            set now_s.
//   "P g c"          program group g (waits until an armed pulse has been given).
//   "W"              wait until no pulse is armed and the scheduler is idle.
//   "I c s_0 .. s_{P-1}"  inference.
//   "E"              end.
// Plusargs: +EV=<event file> +LOG=<log file>. The summary line reports: events, aborts, self-check failures,
// programs given while the unit was in S_ABORT, and timeouts.
`timescale 1ns/1ps
module tb_swr_abort;
    parameter N_G = 16, C_MAX = 1024, P = 1, W_S = 8, I_G = 3, F_G = 12, W_A = 32, W_T = 29, M_LUT = 86;
    localparam GW = (N_G > 1) ? $clog2(N_G) : 1;
    localparam CW = $clog2(C_MAX);
    localparam W_M = $clog2(M_LUT + 1);
    localparam W_G = I_G + F_G;
    localparam W_O = W_S + I_G;
    localparam [1:0] S_SCAN = 2'd0, S_CAL = 2'd1, S_DIV = 2'd2, S_ABORT = 2'd3;
    localparam [W_G-1:0] ONE = {{(I_G-1){1'b0}}, 1'b1, {F_G{1'b0}}};
    localparam integer TIMEOUT = 400000;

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

    // ------------------------------------------------ hash (identical to swr_golden.h32 and tb_swr_unit.v)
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

    // ------------------------------------------------ programming pulses
    reg           armed = 1'b0;                     // a pulse is armed (event A) and has not been given yet
    integer       ab_g = 0, ab_c = 0, ab_tg = 0, ab_tm = 0, ab_k = 0;
    reg [W_T-1:0] last_t [0:N_G-1];                 // time and first column of the latest programming of each group
    reg [CW-1:0]  last_c [0:N_G-1];
    integer       n_prog_in_abort = 0;

    task automatic pulse_on(input integer g, input integer c);     // at a negative edge; one cycle long
        begin
            prog_valid = 1'b1; prog_group = g; prog_first_col = c;
            last_t[g] = now_s; last_c[g] = c;
            if (dut.state == S_ABORT) n_prog_in_abort = n_prog_in_abort + 1;
        end
    endtask

    // ------------------------------------------------ array controller model (serves every calibration request
    // with one complete stream, also when the request is withdrawn by an abort); gives armed pulses k = 0..nb
    integer ag, am, nb, lat, gap, bt, ln, iw;
    reg serving = 1'b0, tgt = 1'b0, inj_a = 1'b0;
    initial begin : ARRAY
        forever begin
            @(negedge clk);
            if (cal_req && !serving) begin
                serving = 1'b1;
                ag = cal_group; am = cal_m;
                tgt = armed && (ab_k < 100) && (ag == ab_tg) && (am == ab_tm);
                nb = 1 + (h32(ag, am, 999, 0) % 8);
                lat = (tgt && (ab_k == 0)) ? 2 : (h32(ag, am, 31, 0) % 3);
                if (tgt && (ab_k == 0)) begin pulse_on(ab_g, ab_c); inj_a = 1'b1; end
                for (iw = 0; iw < lat; iw = iw + 1) begin
                    @(negedge clk);
                    if (inj_a) begin prog_valid = 1'b0; inj_a = 1'b0; armed = 1'b0; end
                end
                for (bt = 0; bt < nb; bt = bt + 1) begin
                    for (ln = 0; ln < P; ln = ln + 1)
                        cal_samples[ln*W_S +: W_S] = sample(ag, am, bt, ln);
                    cal_valid = 1'b1;
                    cal_last  = (bt == nb - 1);
                    if (tgt && (ab_k == bt + 1)) begin pulse_on(ab_g, ab_c); inj_a = 1'b1; end
                    @(negedge clk);
                    if (inj_a) begin prog_valid = 1'b0; inj_a = 1'b0; armed = 1'b0; end
                    cal_valid = 1'b0; cal_last = 1'b0;
                    gap = (bt < nb - 1) ? (h32(ag, am, bt, 4242) % 3) : 0;
                    for (iw = 0; iw < gap; iw = iw + 1) @(negedge clk);
                end
                while (cal_req) @(negedge clk);
                serving = 1'b0;
            end
        end
    end

    // ------------------------------------------------ armed pulses during the division (k >= 100)
    integer dcnt = 0;
    reg inj_d = 1'b0;
    initial begin : DIVINJ
        forever begin
            @(negedge clk);
            if (inj_d) begin
                prog_valid = 1'b0; inj_d = 1'b0; armed = 1'b0;
            end else if (armed && (ab_k >= 100) && (dut.state == S_DIV) && (dut.cal_group == ab_tg) && (dut.cal_m == ab_tm)) begin
                if ((ab_k == 199) ? dut.div_done : (dcnt == ab_k - 100)) begin pulse_on(ab_g, ab_c); inj_d = 1'b1; end
            end
            dcnt = (dut.state == S_DIV) ? dcnt + 1 : 0;
        end
    end

    // ------------------------------------------------ monitors
    integer fo, lo, gg, n_abort = 0, n_err = 0;
    reg [1:0] st_prev = S_SCAN;
    reg stale = 1'b0, ok;
    reg [W_G-1:0] stale_q = 0;
    always @(posedge clk) begin
        #1;
        if (st_prev == S_SCAN && dut.state == S_CAL) stale = 1'b0;
        if (dut.div_done && (dut.state == S_DIV || dut.state == S_ABORT)) begin stale = 1'b1; stale_q = dut.div_q; end
        if ((st_prev == S_CAL || st_prev == S_DIV) && dut.state == S_SCAN)
            $fwrite(fo, "C %0d %0d %0d %0d %0d %0d\n", now_s, dut.cal_group, dut.cal_m, dut.cal_is_ref, dut.acc,
                    dut.gain_f[dut.cal_group*W_G +: W_G]);
        if (st_prev == S_ABORT && dut.state == S_SCAN) begin
            gg = dut.cal_group;
            ok = dut.valid_f[gg] && (dut.tp_f[gg*W_T +: W_T] == last_t[gg]) && (dut.bnd_f[gg*CW +: CW] == last_c[gg]) &&
                 (dut.m_f[gg*W_M +: W_M] == 0) && (dut.ref_f[gg*W_A +: W_A] == 0) &&
                 (dut.gain_f[gg*W_G +: W_G] == ONE) && !cal_req;
            n_abort = n_abort + 1;
            if (!ok) n_err = n_err + 1;
            $fwrite(fo, "X %0d %0d %0d %0d %0d %0d %0d\n", now_s, gg, dut.cal_m, ab_k, ok, stale, stale_q);
        end
        st_prev = dut.state;
        if (out_valid) begin
            $fwrite(fo, "O %0d", out_col0);
            for (lo = 0; lo < P; lo = lo + 1)
                $fwrite(fo, " %0d", $signed(out_scores[lo*W_O +: W_O]));
            $fwrite(fo, "\n");
        end
    end

    // ------------------------------------------------ stimulus
    integer fd, code, t, g, c, tg, tm, k, sv, kk, n_ev, n_to, wcnt;
    reg [8*8-1:0] tok;
    reg [8*512-1:0] ev_file, log_file;
    reg finished;
    initial begin
        if (!$value$plusargs("EV=%s", ev_file)) ev_file = "events.txt";
        if (!$value$plusargs("LOG=%s", log_file)) log_file = "rtl_log.txt";
        fd = $fopen(ev_file, "r");
        fo = $fopen(log_file, "w");
        if (fd == 0) begin $display("cannot open event file"); $finish; end
        finished = 1'b0; n_ev = 0; n_to = 0;
        repeat (3) @(negedge clk);
        rst_n = 1'b1;
        repeat (2) @(negedge clk);
        while (!finished) begin
            code = $fscanf(fd, "%s", tok);
            if (code != 1) finished = 1'b1;
            else begin
                n_ev = n_ev + 1;
                if (tok == "A") begin
                    code = $fscanf(fd, "%d %d %d %d %d", g, c, tg, tm, k);
                    ab_g = g; ab_c = c; ab_tg = tg; ab_tm = tm; ab_k = k;
                    armed = 1'b1;
                end else if (tok == "T") begin
                    code = $fscanf(fd, "%d", t);
                    now_s = t;
                    @(negedge clk);
                end else if (tok == "P") begin
                    code = $fscanf(fd, "%d %d", g, c);
                    wcnt = 0;
                    while (armed && wcnt < TIMEOUT) begin @(negedge clk); wcnt = wcnt + 1; end
                    if (armed) begin n_to = n_to + 1; armed = 1'b0; finished = 1'b1; end
                    pulse_on(g, c);
                    @(negedge clk);
                    prog_valid = 1'b0;
                    @(negedge clk);
                end else if (tok == "W") begin
                    @(negedge clk);
                    wcnt = 0;
                    while (!(sched_idle && !armed) && wcnt < TIMEOUT) begin @(negedge clk); wcnt = wcnt + 1; end
                    if (wcnt >= TIMEOUT) begin n_to = n_to + 1; armed = 1'b0; finished = 1'b1; end   // stop at the first timeout
                end else if (tok == "I") begin
                    code = $fscanf(fd, "%d", c);
                    for (kk = 0; kk < P; kk = kk + 1) begin
                        code = $fscanf(fd, "%d", sv);
                        inf_scores[kk*W_S +: W_S] = sv;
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
        $display("tb_swr_abort: %0d events, %0d aborts, %0d self-check failures, %0d programs during S_ABORT, %0d timeouts",
                 n_ev, n_abort, n_err, n_prog_in_abort, n_to);
        $finish;
    end
endmodule
