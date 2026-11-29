"""E8.1 engine (NumPy only): e8_sim.simulate_periph with three additions. Without them the arrays are those of E8.

Additions (keys of a cell)
  in_k       converter B with an input range of in_k standard deviations of the base-class training inputs (E8: 3);
             with out_match the output bound is 10 * 3 / in_k, so that the output range follows the input range
             (a narrower input range gives larger outputs). Score path 'Bmax' is converter B with every query
             scaled by its own largest |x| (no clipping)
  clip_k     ideal score path with the inputs clipped at clip_k standard deviations (clipping alone, no converter)
  col_off    static offset of every column of the score-path converter, standard deviation in output steps
  col_gain   static relative gain error of every column of the score-path converter, standard deviation
             Both are drawn once per device, added before the rounding, the same for every read, policy and
             control; score paths A, B (range of E8) and M8. They are on the score path, not on the calibration read, so no
             policy measures them.
Calibration reads, gains, policies, metrics and random streams 1-10 and 60-64 are those of E8; stream 65 is new.
"""
import numpy as np

import e8_sim as e8s                # first: it sets up the import paths
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs

STREAM_COLMIS = 65
POLICIES, METRICS, CONV = e8s.POLICIES, e8s.METRICS, e8s.CONV
quantize, cal_read, metrics_of = e8s.quantize, e8s.cal_read, e8s.metrics_of


def score_path81(cell, Qk, Wn, z, y_max0, in_std, cg, co, clip_count=None):
    """Scores [query, column]. cg, co: standard normal draws per column (static gain and offset of the converter)."""
    path = cell['score']
    mis = bool(cell.get('col_off') or cell.get('col_gain'))
    if path == 'ideal' and cell.get('clip_k'):
        r = cell['clip_k'] * in_std
        return np.clip(Qk, -r, r) @ Wn.T
    if path == 'Bmax':
        c = CONV['B']
        s = np.abs(Qk).max(1, keepdims=True)
        v = quantize(Qk / s, 1.0, c['in_steps']) @ Wn.T + c['out_noise'] * z
        if clip_count is not None:
            clip_count[0] += int((np.abs(v) > c['out_bound']).sum())
            clip_count[1] += v.size
        return quantize(v, c['out_bound'], c['out_steps']) * s
    if path == 'B' and cell.get('out_match'):
        c = CONV['B']
        r, bound = cell['in_k'] * in_std, c['out_bound'] * 3.0 / cell['in_k']
        v = quantize(Qk / r, 1.0, c['in_steps']) @ Wn.T + c['out_noise'] * (3.0 / cell['in_k']) * z   # noise is a fixed share of the range
        if clip_count is not None:
            clip_count[0] += int((np.abs(v) > bound).sum())
            clip_count[1] += v.size
        return quantize(v, bound, c['out_steps']) * r
    if not mis:
        return e8s.score_path(path, Qk, Wn, z, y_max0, in_range=cell.get('in_k', 3.0) * in_std, clip_count=clip_count)
    g = 1.0 + cell.get('col_gain', 0.0) * cg[None, :]
    if path in ('A', 'B'):
        c = CONV[path]
        s = np.abs(Qk).max(1, keepdims=True) if path == 'A' else np.full((len(Qk), 1), 3.0 * in_std)
        step = 2.0 * c['out_bound'] / c['out_steps']
        v = (quantize(Qk / s, 1.0, c['in_steps']) @ Wn.T) * g + c['out_noise'] * z + cell.get('col_off', 0.0) * step * co[None, :]
        if clip_count is not None:
            clip_count[0] += int((np.abs(v) > c['out_bound']).sum())
            clip_count[1] += v.size
        return quantize(v, c['out_bound'], c['out_steps']) * s
    if path.startswith('M'):
        steps = 2 ** int(path[1:]) - 2
        return quantize((Qk @ Wn.T) * g + cell.get('col_off', 0.0) * (2.0 * y_max0 / steps) * co[None, :], y_max0, steps)
    raise ValueError(f'no column mismatch for score path {path}')


def simulate_periph81(task, model, seeds, write_times, dts, cells, n_streams=4, in_std=1.0 / 3.0, log=None):
    """As e8_sim.simulate_periph (same arrays, same streams), with the cell keys above. in_std: standard deviation
    of the base-class training inputs. Returns res, gain_err as there."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    ws = np.abs(P[sess == 0]).max()
    res = {m: np.full((len(seeds), len(cells), len(POLICIES), len(dts)), np.nan) for m in METRICS}
    gain_err = np.full((len(seeds), len(cells), len(dts), K + 1), np.nan)
    res['per_stream'] = np.full((len(seeds), len(cells), n_streams, len(dts), 3), np.nan)
    res['clip'] = np.zeros((len(cells), 2), dtype=np.int64)
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    y_max0 = float(np.abs(Q @ np.clip(P / ws, -1.0, 1.0).T).max())
    noisy_paths = set(CONV) | {'Bmax'}
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, e8s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        cm = fs.rng_for(seed, STREAM_COLMIS).standard_normal((2, C))
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            W = {s: arr.weights_at(cols, age[s], z) for s in age}
            Wc = {s: arr.weights_at(cols, age[s], zc) for s in age}
            exact = {s: cal_read('exact', Wc[s], None) for s in age}
            ref_exact = cal_read('exact', Wref, None)
            g_exact = es.gain_of('session', ref_exact[0], exact['S'][0], GR)
            for ci, cell in enumerate(cells):
                acc = np.zeros((len(POLICIES), len(METRICS)))
                noisy = cell['score'] in noisy_paths or cell['cal'] != 'exact'
                n_st = n_streams if noisy else 1
                for st in range(n_st):
                    r_adc = fs.rng_for(seed, e8s.STREAM_ADC, j, st)
                    r_ref = fs.rng_for(seed, e8s.STREAM_REFADC, 0, st)
                    zy = r_adc.standard_normal((len(Q), C)) if cell['score'] in noisy_paths else None
                    norm = 1.0 if cell['score'] == 'ideal' else ws
                    cc = [0, 0]
                    Y = {s: score_path81(cell, Q, W[s] / norm, zy, y_max0, in_std, cm[0], cm[1], cc) for s in age}
                    res['clip'][ci] += cc
                    ref = cal_read(cell['cal'], Wref / ws, r_ref)
                    cur = {s: cal_read(cell['cal'], Wc[s] / ws, fs.rng_for(seed, e8s.STREAM_CALADC, j, st) if cell['cal'] != 'exact' else None)
                           for s in age}
                    g = {'S1': es.gain_of('global', ref[0], cur['S'][0], GR), 'H': es.gain_of('global', ref[0], cur['H'][0], GR),
                         'S2': es.gain_of('session', ref[0], cur['S'][0], GR), 'Hs': es.gain_of('session', ref[0], cur['H'][0], GR),
                         'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', ref[0], cur['F'][0], GR)}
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
