// swr_unit.v -- E4: session-wise recalibration unit of a PCM explicit memory (one gain per programming session).
//
// Rule implemented (paper, contribution 3; E2 frozen plan, calibration section):
//   * one calibration group per programming session (group j = session j, columns bnd[j] .. bnd[j+1]-1);
//   * group j is read at ages (time since programming) T_m = round(60 s * r^m), m = 0, 1, ..., M_LUT-1 (log clock,
//     rtl/swr_lut.v); the read at m = 0 (60 s) is the reference ref_j, and the gain stays 1 until the next read;
//   * at every later read the gain becomes g_j = round(ref_j * 2^F / now_j) (rtl/swr_div.v) and is held until the next;
//   * inference: each column output is multiplied by the gain of its group (rtl/swr_lane.v), P columns per cycle.
// Read-out of a group = sum of |read-out samples| delivered by the array controller while cal_req is high (for the
// primary read-out of the paper, one sample per weight: |w| of every weight of the group, i.e. per-weight reads).
// The ratio of two sums over the same weights equals the ratio of the mean |w| used in the simulations (E1, E2).
// Time: now_s is the system's seconds counter (real-time clock); it is an input, not part of this unit.
// Interface assumptions (the write and array controllers, outside this unit):
//   * prog_valid is a one-cycle pulse; groups are programmed in increasing column order (group j's first column is
//     above group j-1's), so "highest programmed group whose first column <= c" is the group of column c;
//   * every rising edge of cal_req is answered by exactly one complete calibration stream (until cal_last), also when
//     the unit withdraws the request by an abort (cal_req is high for at least one cycle); in every beat, lanes that do
//     not belong to the requested group carry 0; the array controller derives the columns of cal_group from the first
//     columns of consecutive groups (and its own next free column for the newest group) and uses the ADC range of a
//     single-row read for per-weight reads;
//   * now_s never decreases; after a long stop, the clock entries that became due are read back to back;
//   * reprogramming a group while it is being calibrated aborts that calibration (no write-back; the stream and a
//     running division are drained first, state S_ABORT); the new session starts with gain 1 and m = 0.
// Bit-exact reference: sim/swr_golden.py (class Unit). Fake-data tests: tb/tb_swr_unit.v, tb/tb_swr_abort.v.
// Direct, unoptimized implementation (asynchronous reset on every register, 32-bit read-out sums, 29-bit linear time):
// its area is the cost of this RTL, not the minimum cost of the rule.
`timescale 1ns/1ps
module swr_unit #(
    parameter N_G   = 16,                    // calibration groups (programming sessions)
    parameter C_MAX = 1024,                  // columns (class vectors) addressable
    parameter P     = 1,                     // lanes: column outputs per cycle
    parameter W_S   = 8,                     // column output (ADC code), signed
    parameter I_G   = 3,                     // gain integer bits
    parameter F_G   = 12,                    // gain fraction bits
    parameter W_A   = 32,                    // read-out sum width
    parameter W_T   = 29,                    // time width (s)
    parameter M_LUT = 86,                    // log-clock entries (rtl/swr_lut.v must be generated for the same value)
    parameter GW    = (N_G > 1) ? $clog2(N_G) : 1,
    parameter CW    = $clog2(C_MAX),
    parameter W_M   = $clog2(M_LUT + 1),
    parameter W_G   = I_G + F_G,
    parameter W_O   = W_S + I_G
) (
    input  wire               clk,
    input  wire               rst_n,
    input  wire [W_T-1:0]     now_s,
    // programming events (write controller): group j programmed now, first column bnd
    input  wire               prog_valid,
    input  wire [GW-1:0]      prog_group,
    input  wire [CW-1:0]      prog_first_col,
    // calibration reads (array controller)
    output reg                cal_req,
    output reg  [GW-1:0]      cal_group,
    output reg  [W_M-1:0]     cal_m,
    output reg                cal_is_ref,
    input  wire               cal_valid,
    input  wire [P*W_S-1:0]   cal_samples,
    input  wire               cal_last,
    output wire               sched_idle,   // a full scan found no calibration due at the current time
    // inference: P column outputs, columns inf_col0 .. inf_col0+P-1
    input  wire               inf_valid,
    input  wire [CW-1:0]      inf_col0,
    input  wire [P*W_S-1:0]   inf_scores,
    output reg                out_valid,
    output reg  [CW-1:0]      out_col0,
    output reg  [P*W_O-1:0]   out_scores
);
    localparam [1:0] S_SCAN = 2'd0, S_CAL = 2'd1, S_DIV = 2'd2, S_ABORT = 2'd3;
    localparam [W_G-1:0] ONE = {{(I_G-1){1'b0}}, 1'b1, {F_G{1'b0}}};

    // ---------------------------------------------------------------- group state (flat vectors)
    reg  [N_G-1:0]      valid_f;
    reg  [N_G*W_T-1:0]  tp_f;                 // programming time
    reg  [N_G*W_M-1:0]  m_f;                  // next log-clock index
    reg  [N_G*CW-1:0]   bnd_f;                // first column
    reg  [N_G*W_A-1:0]  ref_f;                // reference read-out
    reg  [N_G*W_G-1:0]  gain_f;               // current gain

    // ---------------------------------------------------------------- scheduler
    reg  [1:0]     state;
    reg  [GW-1:0]  ptr;
    reg  [GW:0]    clean;                     // consecutive checks without a due calibration (saturates at N_G)
    reg  [W_T-1:0] now_q;
    reg  [W_A-1:0] acc;
    reg            div_start;
    reg            flush_cal;                 // S_ABORT: the aborted calibration stream has not ended yet

    wire [W_T-1:0] tp_p   = tp_f[ptr*W_T +: W_T];
    wire [W_M-1:0] m_p    = m_f[ptr*W_M +: W_M];
    wire           v_p    = valid_f[ptr];
    wire [W_T-1:0] age_p  = now_s - tp_p;
    wire [W_T-1:0] tcal_p;
    swr_lut #(.W_T(W_T), .W_M(W_M)) u_lut (.m(m_p), .t_cal(tcal_p));
    wire           due    = v_p && (m_p < M_LUT) && (age_p >= tcal_p);

    // |sample| summed over the P lanes of one beat
    reg  [W_A-1:0] beat_sum;
    reg  [W_S-1:0] smp, mag;
    integer l;
    always @* begin
        beat_sum = {W_A{1'b0}};
        for (l = 0; l < P; l = l + 1) begin
            smp = cal_samples[l*W_S +: W_S];
            mag = smp[W_S-1] ? (~smp + 1'b1) : smp;          // |-2^(W_S-1)| = 2^(W_S-1) as W_S-bit unsigned
            beat_sum = beat_sum + {{(W_A-W_S){1'b0}}, mag};
        end
    end
    wire [W_A-1:0] acc_nx = acc + beat_sum;

    wire           div_busy, div_done;
    wire [W_G-1:0] div_q;
    swr_div #(.W_A(W_A), .F(F_G), .W_G(W_G)) u_div (
        .clk(clk), .rst_n(rst_n), .start(div_start),
        .num(ref_f[cal_group*W_A +: W_A]), .den(acc),
        .busy(div_busy), .done(div_done), .q(div_q));

    assign sched_idle = (state == S_SCAN) && (clean == N_G) && (now_s == now_q) && !prog_valid;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            valid_f <= {N_G{1'b0}}; tp_f <= {(N_G*W_T){1'b0}}; m_f <= {(N_G*W_M){1'b0}};
            bnd_f <= {(N_G*CW){1'b0}}; ref_f <= {(N_G*W_A){1'b0}}; gain_f <= {N_G{ONE}};
            state <= S_SCAN; ptr <= {GW{1'b0}}; clean <= {(GW+1){1'b0}}; now_q <= {W_T{1'b0}};
            acc <= {W_A{1'b0}}; div_start <= 1'b0; flush_cal <= 1'b0;
            cal_req <= 1'b0; cal_group <= {GW{1'b0}}; cal_m <= {W_M{1'b0}}; cal_is_ref <= 1'b0;
        end else begin
            div_start <= 1'b0;
            now_q     <= now_s;
            if (prog_valid) begin                               // a session was programmed now
                valid_f[prog_group]              <= 1'b1;
                tp_f[prog_group*W_T +: W_T]      <= now_s;
                m_f[prog_group*W_M +: W_M]       <= {W_M{1'b0}};
                bnd_f[prog_group*CW +: CW]       <= prog_first_col;
                ref_f[prog_group*W_A +: W_A]     <= {W_A{1'b0}};
                gain_f[prog_group*W_G +: W_G]    <= ONE;
            end
            case (state)
                S_SCAN: begin
                    if (due && !prog_valid) begin
                        cal_req    <= 1'b1;
                        cal_group  <= ptr;
                        cal_m      <= m_p;
                        cal_is_ref <= (m_p == {W_M{1'b0}});
                        acc        <= {W_A{1'b0}};
                        clean      <= {(GW+1){1'b0}};
                        state      <= S_CAL;
                    end else begin
                        ptr   <= (ptr == N_G - 1) ? {GW{1'b0}} : ptr + 1'b1;
                        clean <= ((now_s != now_q) || prog_valid) ? {(GW+1){1'b0}} :
                                 ((clean == N_G) ? clean : clean + 1'b1);
                    end
                end
                S_CAL: begin
                    if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed while being read: abort
                        cal_req   <= 1'b0;
                        flush_cal <= !(cal_valid && cal_last);
                        state     <= S_ABORT;
                    end else if (cal_valid) begin
                        acc <= acc_nx;
                        if (cal_last) begin
                            cal_req <= 1'b0;
                            if (cal_is_ref) begin
                                ref_f[cal_group*W_A +: W_A]  <= acc_nx;
                                gain_f[cal_group*W_G +: W_G] <= ONE;
                                m_f[cal_group*W_M +: W_M]    <= cal_m + 1'b1;
                                state <= S_SCAN;
                            end else begin
                                div_start <= 1'b1;          // divider samples ref and acc (final) next cycle
                                state     <= S_DIV;
                            end
                        end
                    end
                end
                S_DIV: begin
                    if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed during the division: abort
                        flush_cal <= 1'b0;
                        state     <= S_ABORT;
                    end else if (div_done) begin
                        gain_f[cal_group*W_G +: W_G] <= div_q;
                        m_f[cal_group*W_M +: W_M]    <= cal_m + 1'b1;
                        state <= S_SCAN;
                    end
                end
                S_ABORT: begin                                          // drain the stream and the divider, no write-back
                    if (flush_cal && cal_valid && cal_last) flush_cal <= 1'b0;
                    if (!flush_cal && !div_busy && !div_start) state <= S_SCAN;
                end
            endcase
        end
    end

    // ---------------------------------------------------------------- inference lanes
    wire [P*W_O-1:0] lane_out;
    genvar gl;
    generate
        for (gl = 0; gl < P; gl = gl + 1) begin : LANE
            wire [CW-1:0] col = inf_col0 + gl;
            reg  [GW-1:0] grp;
            integer j;
            always @* begin                                     // highest programmed group whose first column <= col
                grp = {GW{1'b0}};
                for (j = 0; j < N_G; j = j + 1)
                    if (valid_f[j] && (bnd_f[j*CW +: CW] <= col)) grp = j;
            end
            swr_lane #(.W_S(W_S), .I_G(I_G), .F(F_G)) u_lane (
                .score(inf_scores[gl*W_S +: W_S]), .gain(gain_f[grp*W_G +: W_G]), .out(lane_out[gl*W_O +: W_O]));
        end
    endgenerate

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
