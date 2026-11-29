"""Time-domain IR drop of a crossbar read (NumPy port of aihwkit 1.2.0, AnalogMVMIRDropT: _thev_equiv with the
Python path, _matmul_irdrop for one conductance pair, mv_type ONE_PASS, and the output normalization).

Model (as in aihwkit): an input x in [-1, 1] is a pulse of length |x| on its row; while the pulse is on, a row with
x > 0 drives the device of the positive weight at 0.6 V and the other at 0.2 V (reversed for x < 0), otherwise both
at 0.4 V; the column is held at v_read (0.4005 V). The rows are lumped into segments; the wire between neighbour
segments has the resistance r_s * rows per segment; the column current is collected at one end (even columns at the
end of the last row, odd columns at the other end, as a tile with converters on both sides). At every time step the
segments are reduced to one Thevenin source from the far end to the converter; the column current is integrated
over the time steps (trapezoid, with the first sample repeated, as aihwkit does) and optionally rounded down to the
ticks of a current-controlled oscillator (adc_quantization).

The one difference from aihwkit on purpose: aihwkit re-maps the drifted tile weights to conductances with their
current largest value at g_max before every read, so the wire sees conductances that do not decay with drift. I
pass the conductances of the devices as they are (drifted), which is what the wires of a chip see. With the same
conductances the two codes give the same currents (followup/e8_f5_irdrop_port_check.py).
"""
import numpy as np


def time_grid(inp_res=1.0 / 126.0, scale=1.0):
    """aihwkit ONE_PASS: time_steps = int((1 / res + 2) / 2 * scale) points on [0, 1]."""
    return int((1.0 / inp_res + 2.0) / 2.0 * scale)


def column_currents(x, gp, gm, r_s, segments=8, phys_rows=512, time_steps=64, t_max=1.0, v_read=0.4005,
                    adc_quantization=True, adc_frequency=6.24):
    """Integrated column currents. x [batch, rows] in [-1, 1]; gp, gm [rows, cols] in uS; r_s in Ohm.
    Returns [batch, cols] (uA x time steps; aihwkit's mvm before the division by the scale ratio)."""
    B, n = x.shape
    C = gp.shape[1]
    assert gp.shape == gm.shape == (n, C)
    rows_per_seg = phys_rows // segments
    assert rows_per_seg * segments == phys_rows and n <= phys_rows
    pad1 = (phys_rows - n) // 2
    seg_of = (np.arange(n) + pad1) // rows_per_seg                       # segment of every row after the symmetric padding
    rw = 1e-6 * r_s * rows_per_seg                                       # MOhm
    # the grid exactly as torch.linspace builds it (from both ends): the inputs lie on a grid of the same step, so
    # the comparison x > t is decided at ties and must use the same floating-point values
    assert time_steps % 2 == 0
    st_ = t_max / (time_steps - 1)
    i_ = np.arange(time_steps)
    t = np.where(i_ < time_steps // 2, i_ * st_, t_max - (time_steps - 1 - i_) * st_)
    w = np.ones(time_steps)
    w[0], w[-1] = 1.5, 0.5                                               # trapezoid over [i0, i0, i1, ..., i_last]
    out = np.zeros((B, C))
    for half, cols in ((0, np.arange(0, C, 2)), (1, np.arange(1, C, 2))):
        if len(cols) == 0:
            continue
        if half == 0:
            xs, sg = x, seg_of
        else:                                                            # the other end: rows in reverse order
            xs, sg = x[:, ::-1], (segments - 1) - seg_of[::-1]
        gpc, gmc = (gp if half == 0 else gp[::-1])[:, cols], (gm if half == 0 else gm[::-1])[:, cols]
        segs = [np.where(sg == s)[0] for s in range(segments)]
        tot = [gpc[r].sum(0) + gmc[r].sum(0) for r in segs]              # [cols] per segment
        acc = np.zeros((B, len(cols)))
        for k in range(time_steps):
            pos, neg = (xs > t[k]).astype(float), (xs < -t[k]).astype(float)
            vth = rth = None
            for s, r in enumerate(segs):
                if len(r):
                    pp = pos[:, r] @ gpc[r] + neg[:, r] @ gmc[r]
                    mm = pos[:, r] @ gmc[r] + neg[:, r] @ gpc[r]
                    zz = tot[s][None, :] - pp - mm
                else:
                    pp = mm = zz = np.zeros((B, len(cols)))
                gth = pp + mm + zz + 1e-12
                v_s = (0.6 * pp + 0.2 * mm + 0.4 * zz) / gth
                if s == 0:
                    vth, rth = v_s, 1.0 / gth
                else:
                    r1, r2 = rth + rw, 1.0 / gth
                    rth = (r1 * r2) / (r1 + r2)
                    vth = (vth / r1 + v_s / r2) * rth
            rth = rth + 0.5 * rw
            acc += w[k] * (vth - v_read) / rth
        if adc_quantization:
            acc = np.trunc(acc / 100.0 * adc_frequency) * 100.0 / adc_frequency
        out[:, cols] = acc
    return out


def scores(Qn, Gp, Gm, scale, r_s, time_steps, inp_res=1.0 / 126.0, **kw):
    """Scores in weight units for queries Qn already scaled to [-1, 1] and quantized: aihwkit's normalization
    (/ scale ratio / 0.2 V / (bit_res / 2), bit_res = 1 / inp_res). Gp, Gm [cols, rows] (array layout of
    pcm_model), scale = g_max / w_ref per column or scalar."""
    I = column_currents(Qn, Gp.T, Gm.T, r_s, time_steps=time_steps, **kw)
    return I / np.asarray(scale).reshape(1, -1) / 0.2 / (1.0 / inp_res / 2.0)


def column_currents_no_wire(x, gp, gm, time_steps=64, t_max=1.0, v_read=0.4005, adc_quantization=True, adc_frequency=6.24):
    """column_currents with r_s = 0 in closed form: without wire resistance the column is a parallel connection, so
    the integrated current is sum_i (weighted pulse time of row i) * 0.2 V * (gp_i - gm_i) * sign(x_i) plus
    (0.4 V - v_read) * (sum of the trapezoid weights) * sum_i (gp_i + gm_i). Equal to the loop up to rounding of the
    summation (and, rarely, the rounding down of the oscillator ticks at a tie)."""
    assert time_steps % 2 == 0
    st_ = t_max / (time_steps - 1)
    i_ = np.arange(time_steps)
    t = np.where(i_ < time_steps // 2, i_ * st_, t_max - (time_steps - 1 - i_) * st_)
    w = np.ones(time_steps)
    w[0], w[-1] = 1.5, 0.5
    cw = np.concatenate([[0.0], np.cumsum(w)])                          # cw[k] = sum of the first k weights
    on = (np.abs(x)[..., None] > t).sum(-1)                              # steps with the pulse on (t_k < |x|)
    dur = cw[on] * np.sign(x)
    acc = 0.2 * (dur @ (gp - gm)) + (0.4 - v_read) * w.sum() * (gp + gm).sum(0)[None, :]
    if adc_quantization:
        acc = np.trunc(acc / 100.0 * adc_frequency) * 100.0 / adc_frequency
    return acc


def pulse_times(x, time_steps=64, t_max=1.0):
    """Trapezoid-weighted time steps with the pulse on, with the sign of the input [batch, rows]."""
    assert time_steps % 2 == 0
    st_ = t_max / (time_steps - 1)
    i_ = np.arange(time_steps)
    t = np.where(i_ < time_steps // 2, i_ * st_, t_max - (time_steps - 1 - i_) * st_)
    w = np.ones(time_steps)
    w[0], w[-1] = 1.5, 0.5
    cw = np.concatenate([[0.0], np.cumsum(w)])
    return cw[(np.abs(x)[..., None] > t).sum(-1)] * np.sign(x), float(w.sum())


def column_currents_linear(x, gp, gm, r_s, segments=8, phys_rows=512, time_steps=64, t_max=1.0, v_read=0.4005,
                           adc_quantization=True, adc_frequency=6.24, dur=None):
    """column_currents in closed form. In aihwkit's circuit every device is always tied to 0.6, 0.2 or 0.4 V, so
    the conductance of a segment is its total conductance at every time step and the network is linear in the
    source voltages: the current of a column is a fixed weighted sum of its devices (one transfer factor per
    segment and column, which depends on the conductances but not on the input). The wire is therefore a static
    attenuation that changes with drift, not an input-dependent IR drop. Equal to the loop up to rounding (checked in
    followup/e8_f5_irdrop_port_check.py)."""
    B, n = x.shape
    C = gp.shape[1]
    assert C % 2 == 0, 'aihwkit interleaves the two ends column by column and needs an even number of columns'
    rows_per_seg = phys_rows // segments
    pad1 = (phys_rows - n) // 2
    seg_of = (np.arange(n) + pad1) // rows_per_seg
    rw = 1e-6 * r_s * rows_per_seg
    wsum = time_steps - 1.0 + 1.0                                         # trapezoid weights 1.5, 1, ..., 1, 0.5
    if dur is None:
        dur, _ = pulse_times(x, time_steps, t_max)                       # weighted pulse time with its sign [B, n]
    out = np.zeros((B, C))
    for half, cols in ((0, np.arange(0, C, 2)), (1, np.arange(1, C, 2))):
        sg = seg_of if half == 0 else (segments - 1) - seg_of             # segment of every row seen from this end
        gpc, gmc = gp[:, cols], gm[:, cols]
        tot = np.stack([(gpc[sg == s] + gmc[sg == s]).sum(0) for s in range(segments)]) + 1e-12
        # Thevenin voltage = sum_s coef_s * (source voltage of segment s); I follow the reduction of aihwkit
        coef = np.zeros((segments, len(cols)))
        coef[0] = 1.0
        rth = 1.0 / tot[0]
        for s in range(1, segments):
            r1, r2 = rth + rw, 1.0 / tot[s]
            rn = r1 * r2 / (r1 + r2)
            coef *= rn / r1
            coef[s] += rn / r2
            rth = rn
        rth = rth + 0.5 * rw
        beta = coef / tot / rth                                            # current per (uS x V) of a device in segment s
        b_row = beta[sg]
        acc = 0.2 * dur @ ((gpc - gmc) * b_row) + 0.4 * wsum * ((gpc + gmc) * b_row).sum(0) - v_read * wsum / rth
        if adc_quantization:
            acc = np.trunc(acc / 100.0 * adc_frequency) * 100.0 / adc_frequency
        out[:, cols] = acc
    return out
