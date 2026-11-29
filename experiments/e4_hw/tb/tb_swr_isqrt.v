// tb_swr_isqrt.v -- E4.4 fake-data test of rtl/swr_isqrt.v: vectors "radicand expected_root" from sim/e44_selftest_rtl.py.
// Plusargs: +VEC=<vector file>. Prints the number of vectors, mismatches and wrong latencies (the result must come
// exactly W_R cycles after the start cycle).
`timescale 1ns/1ps
module tb_swr_isqrt;
    parameter W_R = 24;
    reg clk = 1'b0, rst_n = 1'b0;
    always #5 clk = ~clk;
    reg start = 1'b0;
    reg  [2*W_R-1:0] rad = 0;
    wire busy, done;
    wire [W_R-1:0] root;
    swr_isqrt #(.W_R(W_R)) dut (.clk(clk), .rst_n(rst_n), .start(start), .rad(rad), .busy(busy), .done(done), .root(root));
    integer fd, code, n, bad, lat_bad, cyc;
    reg [127:0] a, e;
    reg [8*512-1:0] vec_file;
    initial begin
        if (!$value$plusargs("VEC=%s", vec_file)) vec_file = "isqrt_vectors.txt";
        fd = $fopen(vec_file, "r");
        n = 0; bad = 0; lat_bad = 0;
        repeat (3) @(negedge clk);
        rst_n = 1'b1;
        @(negedge clk);
        code = $fscanf(fd, "%d %d", a, e);
        while (code == 2) begin
            rad = a; start = 1'b1;
            @(negedge clk);
            start = 1'b0; rad = ~a;                     // the radicand must have been sampled in the start cycle
            cyc = 1;
            while (!done) begin @(negedge clk); cyc = cyc + 1; end
            n = n + 1;
            if (root !== e[W_R-1:0]) begin
                bad = bad + 1;
                if (bad <= 10) $display("MISMATCH rad=%0d root=%0d expected=%0d", a, root, e);
            end
            if (cyc != W_R + 1) lat_bad = lat_bad + 1;
            @(negedge clk);
            code = $fscanf(fd, "%d %d", a, e);
        end
        $display("tb_swr_isqrt W_R=%0d: %0d vectors, %0d mismatches, %0d wrong latencies", W_R, n, bad, lat_bad);
        $finish;
    end
endmodule
