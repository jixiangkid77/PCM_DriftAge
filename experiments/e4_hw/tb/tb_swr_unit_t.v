// tb_swr_unit_t.v -- E4.4 fake-data test of rtl/swr_unit_t.v against the cycle-accurate model sim/swr_t_golden.py
// (code self-test only; no real data). sim/e44_selftest_rtl.py writes the event file from a closed-loop run of the
// model (class UnitT with class ArrayEnv) and compares the log written here with the model's log line for line.
// Cycle n starts at a falling edge: the array controller (the code of swr_t_golden.ArrayEnv) sets cal_valid,
// cal_last and cal_samples from the registered outputs cal_req and cal_group; then the events of cycle n are applied
// (pulses last one cycle); 1 ns later the log is written; the rising edge in the middle of the cycle updates the unit.
// Cycle 0 is the first cycle after reset.
// Event file, one event per line, sorted by cycle:
//   "<n> T <s> <f>"            now_s = s, now_f = f from cycle n on
//   "<n> P <g> <c>"            prog_valid in cycle n: group g, first column c
//   "<n> R"                    trig in cycle n
//   "<n> Q"                    rd_req in cycle n (evaluation request)
//   "<n> I <c> <s_0> .. <s_P-1>"   inf_valid in cycle n: first column c, scores s_l
//   "<n> E"                    end after the log of cycle n
// Log, a line whenever a value changed since the previous cycle (first cycle: all lines):
//   "<n> O rd_start cal_req cal_group cal_is_ref sched_idle out_valid out_col0 out_0 .. out_P-1"
//   "<n> S state ev_pend rs_on rs_k rs_org acc flush_cal"
//   "<n> G j valid tp m bnd ref gain rf"   for every group j
// Plusargs: +EV=<event file> +LOG=<log file>.
`timescale 1ns/1ps
module tb_swr_unit_t;
    parameter N_G = 16, C_MAX = 1024, P = 1, W_S = 8, I_G = 3, F_G = 8, W_A = 32, W_T = 29, M_LUT = 86;
    parameter W_F = 10, M_R = 116, W_R = 30;
    localparam GW = (N_G > 1) ? $clog2(N_G) : 1;
    localparam CW = $clog2(C_MAX);
    localparam W_M = $clog2(M_LUT + 1);
    localparam W_K = $clog2(M_R + 1);
    localparam W_G = I_G + F_G;
    localparam W_O = W_S + I_G;
    localparam W_TT = W_T + W_F;

    reg clk = 1'b0, rst_n = 1'b0;
    always #5 clk = ~clk;

    reg  [W_T-1:0]   now_s = 0;
    reg  [W_F-1:0]   now_f = 0;
    reg              prog_valid = 1'b0;
    reg  [GW-1:0]    prog_group = 0;
    reg  [CW-1:0]    prog_first_col = 0;
    reg              trig = 1'b0;
    reg              rd_req = 1'b0;
    wire             rd_start, cal_req, cal_is_ref;
    wire [GW-1:0]    cal_group;
    reg              cal_valid = 1'b0, cal_last = 1'b0;
    reg  [P*W_S-1:0] cal_samples = 0;
    wire             sched_idle;
    reg              inf_valid = 1'b0;
    reg  [CW-1:0]    inf_col0 = 0;
    reg  [P*W_S-1:0] inf_scores = 0;
    wire             out_valid;
    wire [CW-1:0]    out_col0;
    wire [P*W_O-1:0] out_scores;

    swr_unit_t #(.N_G(N_G), .C_MAX(C_MAX), .P(P), .W_S(W_S), .I_G(I_G), .F_G(F_G), .W_A(W_A), .W_T(W_T), .M_LUT(M_LUT),
                 .W_F(W_F), .M_R(M_R), .W_R(W_R)) dut (
        .clk(clk), .rst_n(rst_n), .now_s(now_s), .now_f(now_f),
        .prog_valid(prog_valid), .prog_group(prog_group), .prog_first_col(prog_first_col),
        .trig(trig), .rd_req(rd_req), .rd_start(rd_start),
        .cal_req(cal_req), .cal_group(cal_group), .cal_is_ref(cal_is_ref),
        .cal_valid(cal_valid), .cal_samples(cal_samples), .cal_last(cal_last), .sched_idle(sched_idle),
        .inf_valid(inf_valid), .inf_col0(inf_col0), .inf_scores(inf_scores),
        .out_valid(out_valid), .out_col0(out_col0), .out_scores(out_scores));

    // ------------------------------------------------ hashes (identical to swr_golden.h32 and swr_t_golden.mix32)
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
    function [31:0] mix32(input [31:0] a, input [31:0] b, input [31:0] c, input [31:0] d);   // swr_t_golden.mix32
        begin
            mix32 = h32(a, b, c, d) + h32(d + 32'd7, c + 32'd3, b, a);
        end
    endfunction
    function [W_S-1:0] sample(input [31:0] g, input [31:0] s, input [31:0] beat, input [31:0] lane);
        begin
            if (((g * 7 + s) % 11) == 5) sample = {W_S{1'b0}};
            else sample = mix32(g, s, beat, lane);      // low W_S bits
        end
    endfunction

    // ------------------------------------------------ array controller (swr_t_golden.ArrayEnv)
    integer est = 0, eseq = 0, eag = 0, enb = 0, ebt = 0, ewt = 0;
    task env_step(input integer n);
        integer l;
        begin
            cal_valid = 1'b0; cal_last = 1'b0;
            for (l = 0; l < P; l = l + 1) cal_samples[l*W_S +: W_S] = mix32(n, 77, 88, l);
            if (est == 0 && cal_req) begin
                eseq = eseq + 1; eag = cal_group; est = 1; ebt = 0;
                enb = 1 + (h32(eag, eseq, 999, 0) % 8);
                ewt = h32(eag, eseq, 31, 0) % 3;
            end
            if (est == 1) begin
                if (ewt > 0) ewt = ewt - 1;
                else begin
                    cal_valid = 1'b1;
                    for (l = 0; l < P; l = l + 1) cal_samples[l*W_S +: W_S] = sample(eag, eseq, ebt, l);
                    cal_last = (ebt == enb - 1);
                    if (cal_last) est = 2;
                    else begin ebt = ebt + 1; ewt = h32(eag, eseq, ebt, 4242) % 3; end
                end
            end else if (est == 2) begin
                if (!cal_req) est = 0;
            end
        end
    endtask

    // ------------------------------------------------ log
    integer fo, j, lo;
    reg first = 1'b1;
    reg  p_rd, p_req, p_ref, p_idle, p_ov;
    reg  [GW-1:0]    p_grp;
    reg  [CW-1:0]    p_col;
    reg  [P*W_O-1:0] p_sc;
    reg  [2:0]       p_st;
    reg              p_ev, p_on, p_fl;
    reg  [W_K-1:0]   p_k;
    reg  [W_TT-1:0]  p_org;
    reg  [W_A-1:0]   p_acc;
    reg  [N_G-1:0]   p_v, p_rf;
    reg  [N_G*W_T-1:0] p_tp;
    reg  [N_G*W_M-1:0] p_m;
    reg  [N_G*CW-1:0]  p_bnd;
    reg  [N_G*W_A-1:0] p_refv;
    reg  [N_G*W_G-1:0] p_gain;
    task log_cycle(input integer n);
        begin
            if (first || {rd_start, cal_req, cal_is_ref, sched_idle, out_valid} !== {p_rd, p_req, p_ref, p_idle, p_ov} ||
                cal_group !== p_grp || out_col0 !== p_col || out_scores !== p_sc) begin
                $fwrite(fo, "%0d O %0d %0d %0d %0d %0d %0d %0d", n, rd_start, cal_req, cal_group, cal_is_ref, sched_idle,
                        out_valid, out_col0);
                for (lo = 0; lo < P; lo = lo + 1) $fwrite(fo, " %0d", $signed(out_scores[lo*W_O +: W_O]));
                $fwrite(fo, "\n");
                {p_rd, p_req, p_ref, p_idle, p_ov} = {rd_start, cal_req, cal_is_ref, sched_idle, out_valid};
                p_grp = cal_group; p_col = out_col0; p_sc = out_scores;
            end
            if (first || dut.state !== p_st || {dut.ev_pend, dut.rs_on, dut.flush_cal} !== {p_ev, p_on, p_fl} ||
                dut.rs_k !== p_k || dut.rs_org !== p_org || dut.acc !== p_acc) begin
                $fwrite(fo, "%0d S %0d %0d %0d %0d %0d %0d %0d\n", n, dut.state, dut.ev_pend, dut.rs_on, dut.rs_k, dut.rs_org,
                        dut.acc, dut.flush_cal);
                p_st = dut.state; {p_ev, p_on, p_fl} = {dut.ev_pend, dut.rs_on, dut.flush_cal};
                p_k = dut.rs_k; p_org = dut.rs_org; p_acc = dut.acc;
            end
            if (first || dut.valid_f !== p_v || dut.rf_f !== p_rf || dut.tp_f !== p_tp || dut.m_f !== p_m || dut.bnd_f !== p_bnd ||
                dut.ref_f !== p_refv || dut.gain_f !== p_gain)
            for (j = 0; j < N_G; j = j + 1) begin
                if (first || dut.valid_f[j] !== p_v[j] || dut.rf_f[j] !== p_rf[j] || dut.tp_f[j*W_T +: W_T] !== p_tp[j*W_T +: W_T] ||
                    dut.m_f[j*W_M +: W_M] !== p_m[j*W_M +: W_M] || dut.bnd_f[j*CW +: CW] !== p_bnd[j*CW +: CW] ||
                    dut.ref_f[j*W_A +: W_A] !== p_refv[j*W_A +: W_A] || dut.gain_f[j*W_G +: W_G] !== p_gain[j*W_G +: W_G]) begin
                    $fwrite(fo, "%0d G %0d %0d %0d %0d %0d %0d %0d %0d\n", n, j, dut.valid_f[j], dut.tp_f[j*W_T +: W_T],
                            dut.m_f[j*W_M +: W_M], dut.bnd_f[j*CW +: CW], dut.ref_f[j*W_A +: W_A], dut.gain_f[j*W_G +: W_G],
                            dut.rf_f[j]);
                    p_v[j] = dut.valid_f[j]; p_rf[j] = dut.rf_f[j]; p_tp[j*W_T +: W_T] = dut.tp_f[j*W_T +: W_T];
                    p_m[j*W_M +: W_M] = dut.m_f[j*W_M +: W_M]; p_bnd[j*CW +: CW] = dut.bnd_f[j*CW +: CW];
                    p_refv[j*W_A +: W_A] = dut.ref_f[j*W_A +: W_A]; p_gain[j*W_G +: W_G] = dut.gain_f[j*W_G +: W_G];
                end
            end
            first = 1'b0;
        end
    endtask

    // ------------------------------------------------ stimulus
    integer fd, code, ecyc, a1, a2, k, n, n_ev, n_end;
    reg [8*8-1:0] tok;
    reg [8*512-1:0] ev_file, log_file;
    reg ev_done;
    task read_event;
        begin
            code = $fscanf(fd, "%d %s", ecyc, tok);
            if (code != 2) ev_done = 1'b1;
        end
    endtask
    initial begin
        if (!$value$plusargs("EV=%s", ev_file)) ev_file = "events.txt";
        if (!$value$plusargs("LOG=%s", log_file)) log_file = "rtl_log.txt";
        fd = $fopen(ev_file, "r");
        fo = $fopen(log_file, "w");
        if (fd == 0) begin $display("cannot open event file"); $finish; end
        ev_done = 1'b0; n_ev = 0; n_end = -1;
        read_event;
        repeat (3) @(negedge clk);
        rst_n = 1'b1;
        n = 0;
        while (n_end < 0) begin
            prog_valid = 1'b0; trig = 1'b0; rd_req = 1'b0; inf_valid = 1'b0;
            env_step(n);
            while (!ev_done && ecyc == n) begin
                n_ev = n_ev + 1;
                if (tok == "T") begin
                    code = $fscanf(fd, "%d %d", a1, a2);
                    now_s = a1; now_f = a2;
                end else if (tok == "P") begin
                    code = $fscanf(fd, "%d %d", a1, a2);
                    prog_valid = 1'b1; prog_group = a1; prog_first_col = a2;
                end else if (tok == "R") begin
                    trig = 1'b1;
                end else if (tok == "Q") begin
                    rd_req = 1'b1;
                end else if (tok == "I") begin
                    code = $fscanf(fd, "%d", a1);
                    inf_col0 = a1;
                    for (k = 0; k < P; k = k + 1) begin
                        code = $fscanf(fd, "%d", a2);
                        inf_scores[k*W_S +: W_S] = a2;
                    end
                    inf_valid = 1'b1;
                end else if (tok == "E") begin
                    n_end = n;
                end else begin
                    $display("unknown event token at cycle %0d", n);
                    n_end = n;
                end
                read_event;
            end
            #1;
            log_cycle(n);
            @(negedge clk);
            n = n + 1;
        end
        $fclose(fo);
        $display("tb_swr_unit_t: %0d events, %0d cycles", n_ev, n);
        $finish;
    end
endmodule
