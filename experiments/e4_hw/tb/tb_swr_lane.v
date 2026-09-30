// tb_swr_lane.v -- E4 fake-data test of rtl/swr_lane.v: vectors "score gain expected_out" from sim/e4_selftest_rtl.py.
`timescale 1ns/1ps
module tb_swr_lane;
    parameter W_S = 8, I_G = 3, F = 12;
    localparam W_G = I_G + F, W_O = W_S + I_G;
    reg  [W_S-1:0] score = 0;
    reg  [W_G-1:0] gain = 0;
    wire [W_O-1:0] out;
    swr_lane #(.W_S(W_S), .I_G(I_G), .F(F)) dut (.score(score), .gain(gain), .out(out));
    integer fd, code, n, bad, s, g, e;
    reg [8*512-1:0] vec_file;
    initial begin
        if (!$value$plusargs("VEC=%s", vec_file)) vec_file = "lane_vectors.txt";
        fd = $fopen(vec_file, "r");
        n = 0; bad = 0;
        code = $fscanf(fd, "%d %d %d", s, g, e);
        while (code == 3) begin
            score = s; gain = g;
            #1;
            n = n + 1;
            if ($signed(out) !== e) begin
                bad = bad + 1;
                if (bad <= 10) $display("MISMATCH score=%0d gain=%0d out=%0d expected=%0d", s, g, $signed(out), e);
            end
            code = $fscanf(fd, "%d %d %d", s, g, e);
        end
        $display("tb_swr_lane W_S=%0d I_G=%0d F=%0d: %0d vectors, %0d mismatches", W_S, I_G, F, n, bad);
        $finish;
    end
endmodule
