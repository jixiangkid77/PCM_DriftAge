// tb_swr_div.v -- E4 fake-data test of rtl/swr_div.v: vectors "num den expected_q" from sim/e4_selftest_rtl.py.
// Plusargs: +VEC=<vector file>. Prints the number of vectors and mismatches.
`timescale 1ns/1ps
module tb_swr_div;
    parameter W_A = 32, F = 12, W_G = 15;
    reg clk = 1'b0, rst_n = 1'b0;
    always #5 clk = ~clk;
    reg start = 1'b0;
    reg  [W_A-1:0] num = 0, den = 0;
    wire busy, done;
    wire [W_G-1:0] q;
    swr_div #(.W_A(W_A), .F(F), .W_G(W_G)) dut (.clk(clk), .rst_n(rst_n), .start(start), .num(num), .den(den),
                                                .busy(busy), .done(done), .q(q));
    integer fd, code, n, bad;
    reg [63:0] a, b, e;
    reg [8*512-1:0] vec_file;
    initial begin
        if (!$value$plusargs("VEC=%s", vec_file)) vec_file = "div_vectors.txt";
        fd = $fopen(vec_file, "r");
        n = 0; bad = 0;
        repeat (3) @(negedge clk);
        rst_n = 1'b1;
        @(negedge clk);
        code = $fscanf(fd, "%d %d %d", a, b, e);
        while (code == 3) begin
            num = a; den = b; start = 1'b1;
            @(negedge clk);
            start = 1'b0;
            while (!done) @(negedge clk);
            n = n + 1;
            if (q !== e[W_G-1:0]) begin
                bad = bad + 1;
                if (bad <= 10) $display("MISMATCH num=%0d den=%0d q=%0d expected=%0d", a, b, q, e);
            end
            @(negedge clk);
            code = $fscanf(fd, "%d %d %d", a, b, e);
        end
        $display("tb_swr_div W_A=%0d F=%0d W_G=%0d: %0d vectors, %0d mismatches", W_A, F, W_G, n, bad);
        $finish;
    end
endmodule
