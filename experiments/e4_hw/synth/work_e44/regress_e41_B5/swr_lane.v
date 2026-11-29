// swr_lane.v -- E4 session-wise recalibration unit: gain applied to one column output (one lane).
//   out = floor((score * gain + 2^(F-1)) / 2^F)   (rounding half up; arithmetic shift)
//   score: signed W_S bits (ADC code of the column output); gain: unsigned fixed point with I_G integer and F fraction bits.
//   |score * gain| < 2^(W_S - 1 + I_G), so the result fits in W_S + I_G signed bits.
// Bit-exact reference: sim/swr_golden.py, apply_gain().
`timescale 1ns/1ps
module swr_lane #(
    parameter W_S = 8,
    parameter I_G = 3,
    parameter F   = 12
) (
    input  wire [W_S-1:0]     score,
    input  wire [I_G+F-1:0]   gain,
    output wire [W_S+I_G-1:0] out
);
    localparam W_G = I_G + F;
    localparam W_P = W_S + W_G + 1;
    wire signed [W_P-1:0] prod = $signed(score) * $signed({1'b0, gain});
    wire signed [W_P-1:0] rnd  = prod + $signed({{(W_P-F){1'b0}}, 1'b1, {(F-1){1'b0}}});
    wire signed [W_P-1:0] sh   = rnd >>> F;
    assign out = sh[W_S+I_G-1:0];
endmodule
