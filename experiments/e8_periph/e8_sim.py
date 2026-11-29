"""E8 engine (NumPy only): converters on the score path and on the calibration path, gain errors, a static
column gradient. Evaluation after the last write, as E3-E3.6.

Units. Weights are normalized by the scale fixed at the base write (largest |w| of the base class vectors), so a
full-scale weight is 1; converter bounds, steps and noise are in these units, as in aihwkit.

Score paths (applied to the matrix-vector product of a query with all columns)
  ideal  floating point (E1-E9)
  A      aihwkit IOParameters defaults: input scaled by its largest |x| and rounded to 2**7 - 2 steps over [-1, 1];
         output noise 0.06, clipping at +-12, rounding to 2**9 - 2 steps over [-12, 12]; rescaled digitally
  B      forward parameters of aihwkit StandardHWATrainingPreset (Rasch et al., 2023) with a fixed input range:
         input divided by in_range (3 standard deviations of the base-class training inputs, the preset's initial
         input range), clipped to [-1, 1], 254 steps; output noise 0.04, clipping at +-10, 254 steps over
         [-10, 10]; scores multiplied back by in_range. Not modelled: the learned input range, the column-wise
         weight scaling, the IR-drop term and the extra weight read noise of the preset (the device model already
         has read noise)
  Braw   as B but with the input used as it is (no input range): the signal then fills a small part of the
         output range; kept as a description of a badly ranged converter
  Mb     range-matched, noise-free rounding to b bits (b = 6, 8, 10): bound = largest |score| of the freshly
         programmed array (the score width assumed for the gain unit in E4)
Calibration reads (reference 60 s after programming and current read, taken the same way, independent noise)
  exact      mean |w| and L2 norm from the analog weights (E1-E9, read model IND)
  rowA_N     every weight read on its own through converter A (one-hot input), N conversions averaged
  dev_b_n    every weight read through a path whose range is one full-scale weight: clipping at +-1, 2**b - 2
             steps, input-referred noise of n steps (b = 4, 6, 8, 10; n = 0, 0.5, 1). Converter A with a gain of
             12 in front would be such a path with about 0.64 steps of noise at 8 bits
  dev_b_n_o  the same with a static offset of o steps, identical in the reference and in the current read
In every converter read the device read noise is one draw (the analog value is held) and only the converter noise
is redrawn for the N conversions; the absolute value is taken after averaging.
Compensations: S1 / H (one gain), S2 / Hs (one gain per session, mean |w| against the reference), CNd / HCNd
(1 / L2 norm of every column), F (full rewrite, one gain). The controls use the same calibration read as their policy.

With the ideal score path and exact calibration reads the predictions are those of e36_sim.simulate_last36
(checked on synthetic data and, on the real features, against the E3.6 result files).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E3_DIR = os.path.normpath(os.path.join(HERE, '..', 'e3_sens'))
if E3_DIR not in sys.path:
    sys.path.insert(0, E3_DIR)
import e3_sim as e3s                # noqa: E402  first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es                 # noqa: E402
import fscil_sim as fs              # noqa: E402

CAL_DELAY = e3s.CAL_DELAY
STREAM_ADC, STREAM_CALADC, STREAM_REFADC, STREAM_GAIN, STREAM_CALH = 60, 61, 62, 63, 64   # new streams; 1-10 are untouched
POLICIES = ('S1', 'H', 'S2', 'Hs', 'CNd', 'HCNd', 'F')
METRICS = ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger', 'newest')
CONV = {'A': dict(in_steps=2 ** 7 - 2, in_scale='absmax', out_noise=0.06, out_bound=12.0, out_steps=2 ** 9 - 2),
        'B': dict(in_steps=254, in_scale='range', out_noise=0.04, out_bound=10.0, out_steps=254),
        'Braw': dict(in_steps=254, in_scale='none', out_noise=0.04, out_bound=10.0, out_steps=254)}


def quantize(v, bound, steps):
    step = 2.0 * bound / steps
    return np.round(np.clip(v, -bound, bound) / step) * step


def score_path(path, Qk, Wn, z, y_max0, in_range=1.0, clip_count=None):
    """Scores [query, column] of normalized weights Wn through a score path; z: standard normal draws, same shape.
    clip_count: optional list [clipped, total] of output values beyond the bound (before rounding)."""
    if path == 'ideal':
        return Qk @ Wn.T
    if path in CONV:
        c = CONV[path]
        if c['in_scale'] == 'absmax':
            s = np.abs(Qk).max(1, keepdims=True)
        elif c['in_scale'] == 'range':
            s = np.full((len(Qk), 1), float(in_range))
        else:
            s = np.ones((len(Qk), 1))
        x = quantize(Qk / s, 1.0, c['in_steps'])
        v = x @ Wn.T + c['out_noise'] * z
        if clip_count is not None:
            clip_count[0] += int((np.abs(v) > c['out_bound']).sum())
            clip_count[1] += v.size
        return quantize(v, c['out_bound'], c['out_steps']) * s
    if path.startswith('M'):
        return quantize(Qk @ Wn.T, y_max0, 2 ** int(path[1:]) - 2)
    raise ValueError(path)


def cal_read(kind, Wn, rng):
    """Calibration read of normalized weights: returns (mean |w| per column, L2 norm per column) in normalized units."""
    if kind == 'exact':
        v = Wn
    elif kind.startswith('rowA_'):
        n, c = int(kind[5:]), CONV['A']
        v = np.zeros_like(Wn)
        for _ in range(n):
            v += quantize(Wn + c['out_noise'] * rng.standard_normal(Wn.shape), c['out_bound'], c['out_steps'])
        v /= n
    elif kind.startswith('dev_'):
        f = kind.split('_')
        steps = 2 ** int(f[1]) - 2
        off = float(f[3][1:]) if len(f) == 4 else 0.0
        v = quantize(Wn + (off + float(f[2]) * rng.standard_normal(Wn.shape)) * (2.0 / steps), 1.0, steps)
    else:
        raise ValueError(kind)
    return np.abs(v).mean(1), np.linalg.norm(v, axis=1)


def metrics_of(Y, Lk, qs, sc, K):
    pr = Y.argmax(1)
    ok = pr == Lk
    sp = sc[pr]
    base_q, old_q = qs == 0, qs < K
    return (ok[base_q].mean(), ok[qs >= 1].mean(), ok.mean(), (sp == K)[base_q].mean(), (sp > qs)[old_q].mean(), ok[qs == K].mean())


def simulate_periph(task, model, seeds, write_times, dts, cells, n_streams=4, gradient=0.0, in_range=1.0, log=None):
    """cells: list of dicts (label, score, cal, and optionally gain_sd, gain_newest, cal_h_independent).
    Returns res[metric][seed, cell, policy, offset] (mean over the noise streams of a seed), with
    res['per_stream'][seed, cell, stream, offset, (all-class, base, newest)] of S2 for every stream,
    res['clip'][cell] = [clipped, total] output values of the converter, and
    gain_err[seed, cell, offset, session] = S2 gain / exact S2 gain - 1 (stream 0)."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    ws = np.abs(P[sess == 0]).max()
    grad = 1.0 + gradient * (np.arange(C) / (C - 1) - 0.5)            # static gain of every column (bit-line position)
    res = {m: np.full((len(seeds), len(cells), len(POLICIES), len(dts)), np.nan) for m in METRICS}
    gain_err = np.full((len(seeds), len(cells), len(dts), K + 1), np.nan)
    res['per_stream'] = np.full((len(seeds), len(cells), n_streams, len(dts), 3), np.nan)
    res['clip'] = np.zeros((len(cells), 2), dtype=np.int64)
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    nb = sc > 0
    # bound of the range-matched paths: largest |score| of the undrifted targets over the test queries (after weeks of
    # drift the scores are smaller, so the effective resolution is somewhat below the nominal number of bits)
    y_max0 = float(np.abs(Q @ np.clip(P / ws, -1.0, 1.0).T).max())
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d))) * grad[:, None]
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            W = {s: arr.weights_at(cols, age[s], z) * grad[:, None] for s in age}
            Wc = {s: arr.weights_at(cols, age[s], zc) * grad[:, None] for s in age}
            zh = fs.rng_for(seed, STREAM_CALH, K, j).standard_normal((2, C, d))
            Wc_H_ind = arr.weights_at(cols, age['H'], zh) * grad[:, None]      # H calibration read with its own read noise
            exact = {s: cal_read('exact', Wc[s], None) for s in age}
            ref_exact = cal_read('exact', Wref, None)
            g_exact = es.gain_of('session', ref_exact[0], exact['S'][0], GR)
            for ci, cell in enumerate(cells):
                acc = np.zeros((len(POLICIES), len(METRICS)))
                noisy = cell['score'] in CONV or cell['cal'] != 'exact' or bool(cell.get('gain_sd'))
                n_st = n_streams if noisy else 1                           # nothing random beyond the device: one pass
                for st in range(n_st):
                    r_adc = fs.rng_for(seed, STREAM_ADC, j, st)
                    r_ref = fs.rng_for(seed, STREAM_REFADC, 0, st)
                    zy = r_adc.standard_normal((len(Q), C)) if cell['score'] in CONV else None
                    norm = 1.0 if cell['score'] == 'ideal' else ws
                    cc = [0, 0]
                    Y = {s: score_path(cell['score'], Q, W[s] / norm, zy, y_max0, in_range, cc) for s in age}
                    res['clip'][ci] += cc
                    ref = cal_read(cell['cal'], Wref / ws, r_ref)
                    cur = {}
                    for s in age:
                        src = Wc_H_ind if (s == 'H' and cell.get('cal_h_independent')) else Wc[s]
                        # the same converter noise for the three scenarios, so columns of equal age read the same
                        cur[s] = cal_read(cell['cal'], src / ws, fs.rng_for(seed, STREAM_CALADC, j, st) if cell['cal'] != 'exact' else None)
                    g = {'S1': es.gain_of('global', ref[0], cur['S'][0], GR), 'H': es.gain_of('global', ref[0], cur['H'][0], GR),
                         'S2': es.gain_of('session', ref[0], cur['S'][0], GR), 'Hs': es.gain_of('session', ref[0], cur['H'][0], GR),
                         'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', ref[0], cur['F'][0], GR)}
                    if cell.get('gain_sd') or cell.get('gain_newest'):
                        r_g = fs.rng_for(seed, STREAM_GAIN, j, st)
                        for p in ('S2', 'Hs'):
                            e = 1.0 + cell.get('gain_sd', 0.0) * r_g.standard_normal(K + 1)
                            e[K] *= 1.0 + cell.get('gain_newest', 0.0)
                            g[p] = g[p] * e[sc]
                    if st == 0:
                        gs = np.array([g['S2'][sc == k][0] for k in range(K + 1)])
                        ge = np.array([g_exact[sc == k][0] for k in range(K + 1)])
                        gain_err[si, ci, j] = gs / ge - 1.0
                    for pi, p in enumerate(POLICIES):
                        scen = 'S' if p in ('S1', 'S2', 'CNd') else ('F' if p == 'F' else 'H')
                        mv = metrics_of(Y[scen] * g[p], L, qs, sc, K)
                        acc[pi] += mv
                        if p == 'S2':
                            res['per_stream'][si, ci, st, j] = (mv[2], mv[0], mv[5])
                acc /= n_st
                for mi, m in enumerate(METRICS):
                    res[m][si, ci, :, j] = acc[:, mi]
        if log is not None:
            log(f'  seed {seed}: done')
    return res, gain_err
