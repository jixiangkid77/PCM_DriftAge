// swr_div.v -- E4 session-wise recalibration unit: sequential restoring divider for the gain.
//   q = round(num * 2^F / den), rounded half up, saturated to W_G bits (all ones if den == 0 or the gain >= 2^I_G).
//   Method: q2 = floor(num * 2^(F+1) / den) by restoring division (one quotient bit per cycle, W_A + F + 1 cycles),
//   then q = (q2 + 1) >> 1. Only the low W_G + 1 quotient bits are kept; a set bit shifted out of them means overflow.
// Bit-exact reference: sim/swr_golden.py, divide_gain().
`timescale 1ns/1ps
module swr_div #(
    parameter W_A = 32,           // width of the read-out sums (dividend num, divisor den)
    parameter F   = 12,           // fraction bits of the gain
    parameter W_G = 15            // gain width (integer bits + F)
) (
    input  wire           clk,
    input  wire           rst_n,
    input  wire           start,  // one-cycle request; num and den are sampled in this cycle
    input  wire [W_A-1:0] num,    // reference read-out of the group (60 s after programming)
    input  wire [W_A-1:0] den,    // current read-out of the group
    output reg            busy,
    output reg            done,   // one-cycle pulse; q is valid from this cycle on
    output reg  [W_G-1:0] q
);
    localparam W_N = W_A + F + 1;             // dividend = num << (F + 1)
    localparam W_C = $clog2(W_N + 1);
    localparam [W_G-1:0] QMAX = {W_G{1'b1}};

    reg  [W_N-1:0] dvd;                       // dividend, shifted out MSB first
    reg  [W_A:0]   rem;                       // partial remainder
    reg  [W_A-1:0] dsr;                       // divisor
    reg  [W_G:0]   quo;                       // low W_G + 1 bits of q2
    reg            ovf;                       // q2 >= 2^(W_G + 1)
    reg            dz;                        // divisor is zero
    reg  [W_C-1:0] cnt;

    wire [W_A:0]   rem_sh = {rem[W_A-1:0], dvd[W_N-1]};
    wire           ge     = (rem_sh >= {1'b0, dsr});
    wire [W_A:0]   rem_nx = ge ? (rem_sh - {1'b0, dsr}) : rem_sh;
    wire [W_G:0]   quo_nx = {quo[W_G-1:0], ge};
    wire           ovf_nx = ovf | quo[W_G];
    wire [W_G+1:0] qr     = {1'b0, quo_nx} + {{(W_G+1){1'b0}}, 1'b1};   // q2 + 1

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            busy <= 1'b0; done <= 1'b0; q <= {W_G{1'b0}};
            dvd <= {W_N{1'b0}}; rem <= {(W_A+1){1'b0}}; dsr <= {W_A{1'b0}};
            quo <= {(W_G+1){1'b0}}; ovf <= 1'b0; dz <= 1'b0; cnt <= {W_C{1'b0}};
        end else begin
            done <= 1'b0;
            if (start && !busy) begin
                dvd  <= {num, {(F+1){1'b0}}};
                rem  <= {(W_A+1){1'b0}};
                dsr  <= den;
                dz   <= (den == {W_A{1'b0}});
                quo  <= {(W_G+1){1'b0}};
                ovf  <= 1'b0;
                cnt  <= W_N[W_C-1:0];
                busy <= 1'b1;
            end else if (busy) begin
                dvd <= {dvd[W_N-2:0], 1'b0};
                rem <= rem_nx;
                quo <= quo_nx;
                ovf <= ovf_nx;
                cnt <= cnt - 1'b1;
                if (cnt == {{(W_C-1){1'b0}}, 1'b1}) begin
                    busy <= 1'b0;
                    done <= 1'b1;
                    q    <= (dz || ovf_nx || qr[W_G+1]) ? QMAX : qr[W_G:1];
                end
            end
        end
    end
endmodule
