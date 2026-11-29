// swr_cnd_lane.v -- E4.4 CNd normalizer, one lane: the squared-sum accumulator of the column read-out and the
// normalization factor applied to the column output.
//   acc <= 0 when clr; acc <= acc + sample^2 when en (sample signed W_S bits, acc W_Q bits, wraps at 2^W_Q)
//   out = floor((score * factor + 2^(F-1)) / 2^F)   (rtl/swr_lane.v of E4, unchanged; factor in the gain format)
// Bit-exact reference: sim/swr_t_golden.py (class CndT).
`timescale 1ns/1ps
module swr_cnd_lane #(
    parameter W_S = 8,                        // read-out sample and column output (ADC codes), signed
    parameter W_Q = 32,                       // squared-sum width
    parameter I_G = 3,                        // factor integer bits
    parameter F   = 8                         // factor fraction bits
) (
    input  wire               clk,
    input  wire               rst_n,
    input  wire               clr,
    input  wire               en,
    input  wire [W_S-1:0]     sample,
    output reg  [W_Q-1:0]     acc,
    input  wire [W_S-1:0]     score,
    input  wire [I_G+F-1:0]   factor,
    output wire [W_S+I_G-1:0] out
);
    wire signed [2*W_S-1:0] sq = $signed(sample) * $signed(sample);    // 0 .. 2^(2 W_S - 2): non-negative
    wire [W_Q-1:0] sq_x = {{(W_Q-2*W_S){1'b0}}, sq};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)   acc <= {W_Q{1'b0}};
        else if (clr) acc <= {W_Q{1'b0}};
        else if (en)  acc <= acc + sq_x;
    end

    swr_lane #(.W_S(W_S), .I_G(I_G), .F(F)) u_out (.score(score), .gain(factor), .out(out));
endmodule
