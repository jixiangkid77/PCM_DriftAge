// tb_swr_cnd.v -- E4.4 fake-data test of rtl/swr_cnd.v against the cycle-accurate model sim/swr_t_golden.py (class CndT
// with class NrmEnv; code self-test only, no real data). Same cycle convention and log rule as tb/tb_swr_unit_t.v.
// Event file, one event per line, sorted by cycle:
//   "<n> N <ncols> <k> <d>"        nrm_start in cycle n with nrm_ncols = ncols and nrm_k = k; the array controller
//                                  answers the following requests with d beats and zero samples for columns >= ncols
//   "<n> I <c> <s_0> .. <s_P-1>"   inf_valid in cycle n: first column c, scores s_l
//   "<n> E"                        end after the log of cycle n
// Log, a line whenever a value changed since the previous cycle (first cycle: all lines):
//   "<n> O nrm_busy nrm_req nrm_col0 out_valid out_col0 out_0 .. out_P-1"
//   "<n> S state ncols k col lane"
//   "<n> A acc_0 .. acc_P-1"
//   "<n> F c factor"               for every column c < C_F
// Plusargs: +EV=<event file> +LOG=<log file>.
`timescale 1ns/1ps
module tb_swr_cnd;
    parameter C_F = 100, P = 1, W_S = 8, I_G = 3, F_G = 8, W_A = 32, X_N = 8;
    localparam CW = (C_F > 1) ? $clog2(C_F) : 1;
    localparam LW = (P > 1) ? $clog2(P) : 1;
    localparam W_G = I_G + F_G;
    localparam W_O = W_S + I_G;

    reg clk = 1'b0, rst_n = 1'b0;
    always #5 clk = ~clk;

    reg              nrm_start = 1'b0;
    reg  [CW:0]      nrm_ncols = 0;
    reg  [W_A-1:0]   nrm_k = 0;
    wire             nrm_busy, nrm_req;
    wire [CW-1:0]    nrm_col0;
    reg              cal_valid = 1'b0, cal_last = 1'b0;
    reg  [P*W_S-1:0] cal_samples = 0;
    reg              inf_valid = 1'b0;
    reg  [CW-1:0]    inf_col0 = 0;
    reg  [P*W_S-1:0] inf_scores = 0;
    wire             out_valid;
    wire [CW-1:0]    out_col0;
    wire [P*W_O-1:0] out_scores;

    swr_cnd #(.C_F(C_F), .P(P), .W_S(W_S), .I_G(I_G), .F_G(F_G), .W_A(W_A), .X_N(X_N)) dut (
        .clk(clk), .rst_n(rst_n), .nrm_start(nrm_start), .nrm_ncols(nrm_ncols), .nrm_k(nrm_k), .nrm_busy(nrm_busy),
        .nrm_req(nrm_req), .nrm_col0(nrm_col0), .cal_valid(cal_valid), .cal_samples(cal_samples), .cal_last(cal_last),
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

    // ------------------------------------------------ array controller (swr_t_golden.NrmEnv)
    integer est = 0, eseq = 0, ec0 = 0, ebt = 0, ewt = 0, ed = 1, enc = 0;
    function [W_S-1:0] sample(input integer c, input integer s, input integer b);
        begin
            if (c >= enc || ((c + s) % 13) == 7) sample = {W_S{1'b0}};
            else if (((3 * c + b) % 17) == 0) sample = {1'b1, {(W_S-1){1'b0}}};
            else sample = mix32(c, s, b, 5);            // low W_S bits
        end
    endfunction
    task env_step(input integer n);
        integer l;
        begin
            cal_valid = 1'b0; cal_last = 1'b0;
            for (l = 0; l < P; l = l + 1) cal_samples[l*W_S +: W_S] = mix32(n, 77, 88, l);
            if (est == 0 && nrm_req) begin
                eseq = eseq + 1; ec0 = nrm_col0; est = 1; ebt = 0;
                ewt = h32(ec0, eseq, 31, 0) % 3;
            end
            if (est == 1) begin
                if (ewt > 0) ewt = ewt - 1;
                else begin
                    cal_valid = 1'b1;
                    for (l = 0; l < P; l = l + 1) cal_samples[l*W_S +: W_S] = sample(ec0 + l, eseq, ebt);
                    cal_last = (ebt == ed - 1);
                    if (cal_last) est = 2;
                    else begin ebt = ebt + 1; ewt = h32(ec0, eseq, ebt, 4242) % 3; end
                end
            end else if (est == 2) begin
                if (!nrm_req) est = 0;
            end
        end
    endtask

    // ------------------------------------------------ log
    integer fo, c, lo;
    reg first = 1'b1;
    reg  p_busy, p_req, p_ov;
    reg  [CW-1:0]    p_c0, p_col;
    reg  [P*W_O-1:0] p_sc;
    reg  [2:0]       p_st;
    reg  [CW:0]      p_nc, p_cl;
    reg  [W_A-1:0]   p_k;
    reg  [LW-1:0]    p_li;
    reg  [P*W_A-1:0] p_acc;
    reg  [C_F*W_G-1:0] p_fac;
    task log_cycle(input integer n);
        begin
            if (first || {nrm_busy, nrm_req, out_valid} !== {p_busy, p_req, p_ov} || nrm_col0 !== p_c0 ||
                out_col0 !== p_col || out_scores !== p_sc) begin
                $fwrite(fo, "%0d O %0d %0d %0d %0d %0d", n, nrm_busy, nrm_req, nrm_col0, out_valid, out_col0);
                for (lo = 0; lo < P; lo = lo + 1) $fwrite(fo, " %0d", $signed(out_scores[lo*W_O +: W_O]));
                $fwrite(fo, "\n");
                {p_busy, p_req, p_ov} = {nrm_busy, nrm_req, out_valid}; p_c0 = nrm_col0; p_col = out_col0; p_sc = out_scores;
            end
            if (first || dut.nst !== p_st || dut.ncols !== p_nc || dut.kq !== p_k || dut.col !== p_cl || dut.li !== p_li) begin
                $fwrite(fo, "%0d S %0d %0d %0d %0d %0d\n", n, dut.nst, dut.ncols, dut.kq, dut.col, dut.li);
                p_st = dut.nst; p_nc = dut.ncols; p_k = dut.kq; p_cl = dut.col; p_li = dut.li;
            end
            if (first || dut.lacc !== p_acc) begin
                $fwrite(fo, "%0d A", n);
                for (lo = 0; lo < P; lo = lo + 1) $fwrite(fo, " %0d", dut.lacc[lo*W_A +: W_A]);
                $fwrite(fo, "\n");
                p_acc = dut.lacc;
            end
            if (first || dut.factor_f !== p_fac)
            for (c = 0; c < C_F; c = c + 1) begin
                if (first || dut.factor_f[c*W_G +: W_G] !== p_fac[c*W_G +: W_G]) begin
                    $fwrite(fo, "%0d F %0d %0d\n", n, c, dut.factor_f[c*W_G +: W_G]);
                    p_fac[c*W_G +: W_G] = dut.factor_f[c*W_G +: W_G];
                end
            end
            first = 1'b0;
        end
    endtask

    // ------------------------------------------------ stimulus
    integer fd, code, ecyc, a1, a2, a3, k, n, n_ev, n_end;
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
            nrm_start = 1'b0; inf_valid = 1'b0;
            env_step(n);
            while (!ev_done && ecyc == n) begin
                n_ev = n_ev + 1;
                if (tok == "N") begin
                    code = $fscanf(fd, "%d %d %d", a1, a2, a3);
                    nrm_start = 1'b1; nrm_ncols = a1; nrm_k = a2; enc = a1; ed = a3;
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
        $display("tb_swr_cnd: %0d events, %0d cycles", n_ev, n);
        $finish;
    end
endmodule
