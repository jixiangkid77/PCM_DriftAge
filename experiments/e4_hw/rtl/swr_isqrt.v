// swr_isqrt.v -- E4.4 CNd normalizer: sequential integer square root (restoring, one root bit per cycle).
//   root = floor(sqrt(rad)) for a radicand of 2*W_R bits and a root of W_R bits; the radicand is sampled in the cycle of
//   start (when not busy); W_R cycles later done pulses for one cycle and root is valid from then on.
// Bit-exact reference: sim/swr_t_golden.py (math.isqrt, and class Isqrt for the cycle timing).
`timescale 1ns/1ps
module swr_isqrt #(
    parameter W_R = 24                        // root width (radicand 2*W_R bits)
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire             start,
    input  wire [2*W_R-1:0] rad,
    output reg              busy,
    output reg              done,
    output reg  [W_R-1:0]   root
);
    localparam W_C = $clog2(W_R + 1);

    reg  [2*W_R-1:0] x;                       // radicand, shifted out two bits per cycle (most significant first)
    reg  [W_R+1:0]   rem;                     // partial remainder (<= 2 * partial root)
    reg  [W_R-1:0]   q;                       // partial root
    reg  [W_C-1:0]   cnt;

    wire [W_R+1:0] rem_sh = {rem[W_R-1:0], x[2*W_R-1 -: 2]};
    wire [W_R+1:0] trial  = {q, 2'b01};       // 4 q + 1
    wire           ge     = (rem_sh >= trial);
    wire [W_R+1:0] rem_nx = ge ? (rem_sh - trial) : rem_sh;
    wire [W_R-1:0] q_nx   = {q[W_R-2:0], ge};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            busy <= 1'b0; done <= 1'b0; root <= {W_R{1'b0}};
            x <= {(2*W_R){1'b0}}; rem <= {(W_R+2){1'b0}}; q <= {W_R{1'b0}}; cnt <= {W_C{1'b0}};
        end else begin
            done <= 1'b0;
            if (start && !busy) begin
                x    <= rad;
                rem  <= {(W_R+2){1'b0}};
                q    <= {W_R{1'b0}};
                cnt  <= W_R[W_C-1:0];
                busy <= 1'b1;
            end else if (busy) begin
                x   <= {x[2*W_R-3:0], 2'b00};
                rem <= rem_nx;
                q   <= q_nx;
                cnt <= cnt - 1'b1;
                if (cnt == {{(W_C-1){1'b0}}, 1'b1}) begin
                    busy <= 1'b0;
                    done <= 1'b1;
                    root <= q_nx;
                end
            end
        end
    end
endmodule
