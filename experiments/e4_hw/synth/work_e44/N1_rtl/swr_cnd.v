// swr_cnd.v -- E4.4: per-column normalization at read time (CNd) as digital hardware: every column's output is
// multiplied by a factor proportional to the reciprocal L2 norm of that column's read weights, measured before an
// evaluation. It reuses rtl/swr_div.v (the divider of the gain) for the reciprocal and rtl/swr_lane.v (inside
// rtl/swr_cnd_lane.v) for the multiply, both of E4 unchanged; rtl/swr_isqrt.v forms the norm.
//
// Arithmetic (bit-exact reference sim/swr_t_golden.py, class CndT):
//   acc_c  = sum over the d per-weight reads of column c of sample^2            (W_A bits; rtl/swr_cnd_lane.v)
//   n_c    = floor(sqrt(acc_c * 2^(2 X_N)))  = floor(2^X_N * ||w_c||)            (rtl/swr_isqrt.v)
//   f_c    = round(K * 2^F / n_c), saturated to I_G + F bits (all ones for n_c = 0) (rtl/swr_div.v)
//   out_c  = floor((score_c * f_c + 2^(F-1)) / 2^F)                            (rtl/swr_lane.v)
// so f_c = (K / 2^X_N) / ||w_c|| in the gain format (I_G integer and F fraction bits): K (input nrm_k, units of 2^-X_N)
// is the column norm, in read-out units, that maps to a factor of 1; one value for all columns, so the ranking of the
// outputs is that of score_c / ||w_c||, up to rounding.
// Operation: a pulse on nrm_start (columns 0 .. nrm_ncols-1, nrm_ncols <= C_F; larger values are clamped to C_F) reads
// the columns in groups of P: for the group of first column nrm_col0, nrm_req is held high until the array controller
// has delivered one stream of beats (cal_valid, cal_last; lane l carries the per-weight read-out samples of column
// nrm_col0 + l, one sample per beat; lanes of columns >= nrm_ncols are ignored); then the factors of the group are
// formed one lane after the other (square root, then division) and written; then the next group. nrm_busy is high
// from the cycle after nrm_start until the last factor is written; nrm_start is ignored while busy.
// Inference: P column outputs per cycle as in rtl/swr_unit.v; a column >= C_F has the factor 0. The factors are 1 after
// reset (like the gains of rtl/swr_unit.v).
// Interface assumptions (array controller, outside this unit): every rising edge of nrm_req is answered by exactly one
// stream that ends with cal_last; the stream of one group has the same number of beats d on every lane.
// Direct, unoptimized implementation (factors in flip-flops, 32-bit squared sums): its area is the cost of this RTL.
`timescale 1ns/1ps
module swr_cnd #(
    parameter C_F   = 100,                    // columns with a stored factor
    parameter P     = 1,                      // lanes: column outputs (and read-out samples) per cycle
    parameter W_S   = 8,                      // read-out sample and column output (ADC codes), signed
    parameter I_G   = 3,                      // factor integer bits
    parameter F_G   = 8,                      // factor fraction bits
    parameter W_A   = 32,                     // squared-sum and divider width (even)
    parameter X_N   = 8,                      // fraction bits of the column norm
    parameter CW    = (C_F > 1) ? $clog2(C_F) : 1,
    parameter LW    = (P > 1) ? $clog2(P) : 1,
    parameter W_G   = I_G + F_G,
    parameter W_O   = W_S + I_G,
    parameter W_RT  = (W_A + 2 * X_N) / 2     // root width
) (
    input  wire               clk,
    input  wire               rst_n,
    // normalization before an evaluation
    input  wire               nrm_start,
    input  wire [CW:0]        nrm_ncols,
    input  wire [W_A-1:0]     nrm_k,
    output reg                nrm_busy,
    output reg                nrm_req,
    output reg  [CW-1:0]      nrm_col0,
    input  wire               cal_valid,
    input  wire [P*W_S-1:0]   cal_samples,
    input  wire               cal_last,
    // inference: P column outputs, columns inf_col0 .. inf_col0+P-1
    input  wire               inf_valid,
    input  wire [CW-1:0]      inf_col0,
    input  wire [P*W_S-1:0]   inf_scores,
    output reg                out_valid,
    output reg  [CW-1:0]      out_col0,
    output reg  [P*W_O-1:0]   out_scores
);
    localparam [2:0] N_IDLE = 3'd0, N_REQ = 3'd1, N_ACC = 3'd2, N_SQ = 3'd3, N_SQW = 3'd4, N_DIVW = 3'd5;
    localparam [W_G-1:0] ONE = {{(I_G-1){1'b0}}, 1'b1, {F_G{1'b0}}};
    localparam [CW:0]    C_FX = C_F;

    reg  [2:0]       nst;
    reg  [CW:0]      ncols;                   // columns of this normalization (clamped to C_F)
    reg  [W_A-1:0]   kq;                      // K of this normalization
    reg  [CW:0]      col;                     // first column of the current group
    reg  [LW-1:0]    li;                      // lane whose factor is being formed
    reg              sq_start, div_start;
    reg  [C_F*W_G-1:0] factor_f;

    // ---------------------------------------------------------------- lanes: squared sums and outputs
    wire [P*W_A-1:0] lacc;
    wire [P*W_O-1:0] lane_out;
    wire             lclr = (nst == N_REQ) && (col < ncols);
    wire             len  = (nst == N_ACC) && cal_valid;
    genvar gl;
    generate
        for (gl = 0; gl < P; gl = gl + 1) begin : LANE
            wire [CW:0]     colx = {1'b0, inf_col0} + gl;
            wire [W_G-1:0]  fac  = (colx < C_FX) ? factor_f[colx[CW-1:0]*W_G +: W_G] : {W_G{1'b0}};
            swr_cnd_lane #(.W_S(W_S), .W_Q(W_A), .I_G(I_G), .F(F_G)) u_lane (
                .clk(clk), .rst_n(rst_n), .clr(lclr), .en(len), .sample(cal_samples[gl*W_S +: W_S]),
                .acc(lacc[gl*W_A +: W_A]), .score(inf_scores[gl*W_S +: W_S]), .factor(fac),
                .out(lane_out[gl*W_O +: W_O]));
        end
    endgenerate

    // ---------------------------------------------------------------- norm and reciprocal (shared)
    wire [W_A-1:0]    acc_sel = lacc[li*W_A +: W_A];
    wire              sq_busy, sq_done;
    wire [W_RT-1:0]   sq_root;
    swr_isqrt #(.W_R(W_RT)) u_sqrt (.clk(clk), .rst_n(rst_n), .start(sq_start), .rad({acc_sel, {(2*X_N){1'b0}}}),
                                     .busy(sq_busy), .done(sq_done), .root(sq_root));
    wire [W_A-1:0]    den_x = sq_root;        // zero-extended
    wire              div_busy, div_done;
    wire [W_G-1:0]    div_q;
    swr_div #(.W_A(W_A), .F(F_G), .W_G(W_G)) u_div (
        .clk(clk), .rst_n(rst_n), .start(div_start), .num(kq), .den(den_x),
        .busy(div_busy), .done(div_done), .q(div_q));

    wire [CW+1:0] col_li   = col + li;
    wire          last_ln  = (li == P - 1) || (col_li + 1'b1 >= {1'b0, ncols});

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            nst <= N_IDLE; ncols <= {(CW+1){1'b0}}; kq <= {W_A{1'b0}}; col <= {(CW+1){1'b0}}; li <= {LW{1'b0}};
            sq_start <= 1'b0; div_start <= 1'b0; factor_f <= {C_F{ONE}};
            nrm_busy <= 1'b0; nrm_req <= 1'b0; nrm_col0 <= {CW{1'b0}};
        end else begin
            sq_start  <= 1'b0;
            div_start <= 1'b0;
            case (nst)
                N_IDLE: if (nrm_start) begin
                    ncols    <= (nrm_ncols > C_FX) ? C_FX : nrm_ncols;
                    kq       <= nrm_k;
                    col      <= {(CW+1){1'b0}};
                    nrm_busy <= 1'b1;
                    nst      <= N_REQ;
                end
                N_REQ: if (col < ncols) begin              // the lanes clear their sums in this cycle
                    nrm_req  <= 1'b1;
                    nrm_col0 <= col[CW-1:0];
                    nst      <= N_ACC;
                end else begin
                    nrm_busy <= 1'b0;
                    nst      <= N_IDLE;
                end
                N_ACC: if (cal_valid && cal_last) begin       // the lanes add the last beat in this cycle
                    nrm_req <= 1'b0;
                    li      <= {LW{1'b0}};
                    nst     <= N_SQ;
                end
                N_SQ: begin
                    sq_start <= 1'b1;                       // the square root samples lane li next cycle
                    nst      <= N_SQW;
                end
                N_SQW: if (sq_done) begin
                    div_start <= 1'b1;                      // the divider samples K and the root next cycle
                    nst       <= N_DIVW;
                end
                N_DIVW: if (div_done) begin
                    factor_f[col_li[CW-1:0]*W_G +: W_G] <= div_q;
                    if (last_ln) begin
                        col <= col + P;
                        nst <= N_REQ;
                    end else begin
                        li  <= li + 1'b1;
                        nst <= N_SQ;
                    end
                end
                default: nst <= N_IDLE;
            endcase
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            out_valid <= 1'b0; out_col0 <= {CW{1'b0}}; out_scores <= {(P*W_O){1'b0}};
        end else begin
            out_valid <= inf_valid;
            if (inf_valid) begin
                out_col0   <= inf_col0;
                out_scores <= lane_out;
            end
        end
    end
endmodule
