"""E8.3 engine (NumPy only): the score path through aihwkit's time-domain IR-drop tile (e83_irdrop.py), on the arrays,
gains, policies and metrics of E8 / E8.1. The calibration reads are exact (E8.1 and E8.2 treat them).

What the tile model is: every row is tied to a source (0.6, 0.2 or 0.4 V) at every time step, so the network is
linear and the wire is a static attenuation per segment and column. It depends on the age of the column through its
conductances, not on the query: aihwkit's model has no input-dependent IR drop.

Score paths of a cell ('score' key)
  ideal   Q @ W.T (as E8)
  Qideal  the inputs of the tile (scaled by their largest magnitude, rounded to 7 bits, inp_res 1/126) times W, i.e.
          aihwkit's read with ir_drop = 0 (no output noise or quantization)
  tile    the time-domain tile: 64 time steps, column held at v_read (key, default 0.4005 V), integrated current
          rounded down to oscillator ticks if 'adc' (default True), wire resistance r_s (key, Ohm per cell; 0 = P0)
Departures from IOParametersIRDropT defaults, on purpose: no output noise (out_noise 0.06), no output quantization
(out_res 1/510, out_bound 12) and no bound management (converters: E8, E8.1); the conductances of both devices of every
pair enter as they are (drifted, with read noise, the residual of the device at 0 included), not re-mapped to g_max
before every read as aihwkit does; with them the oscillator tick grows relative to the signal as a column drifts.
Two known properties of the tile without wire: every nonzero pulse is integrated as j + 1/2 time steps (a bias of
sign(x) @ w / 126), and v_read = 0.4005 V adds an input-independent offset per column (the current of a read with zero
input), which a chip would subtract with a zero-input read; the cells with v_read 0.4 remove it.
F (full rewrite) is computed for the ideal and Qideal paths only.
"""
import numpy as np

import e81_sim as s81               # first: it sets up the import paths
import e8_sim as e8s
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs
import e83_irdrop as ir

POLICIES, METRICS = s81.POLICIES, s81.METRICS
INP_RES = 1.0 / 126.0
TIME_STEPS = ir.time_grid(INP_RES, 1.0)
NORM = 0.2 * (1.0 / INP_RES / 2.0)                                       # aihwkit: / 0.2 V / (bit_res / 2)


def prepare_queries(Q):
    """aihwkit's noise management ABS_MAX and input rounding: x = round(q / max|q| * 63) / 63, and the scale."""
    m = np.abs(Q).max(1, keepdims=True)
    assert np.all(m > 0), 'a query of zeros'
    return np.round(Q / m / (2.0 * INP_RES)) * (2.0 * INP_RES), m


def tile_scores(cell, Qn, qmax, G, scale, dur=None):
    """Scores of one read through the tile: G [2, cols, rows] conductances (uS), scale = g_max / w_ref; dur the
    pulse times of Qn (e83_irdrop.pulse_times), computed once per task."""
    I = ir.column_currents_linear(Qn, G[0].T, G[1].T, cell.get('r_s', 0.0), time_steps=TIME_STEPS,
                                  v_read=cell.get('v_read', 0.4005), adc_quantization=cell.get('adc', True), dur=dur)
    return I / scale / NORM * qmax, I / scale / NORM


def identity_checks(Qn, qmax, G, scale, W):
    """On one read: (1) the tile without wire, at 0.4 V and without ticks, equals Qn @ W + sign(Qn) @ W / 126;
    (2) superposition: the 0.4005 V read minus the 0.4 V read equals the read of a zero input (no ticks);
    (3) the closed form equals the time-step loop of aihwkit (first 100 queries, 0.15 Ohm, without ticks).
    (2) and (3) use the first 100 queries."""
    a = ir.column_currents_linear(Qn, G[0].T, G[1].T, 0.0, time_steps=TIME_STEPS, v_read=0.4, adc_quantization=False) / scale / NORM
    b = Qn @ W.T + np.sign(Qn) @ W.T / 126.0
    c1 = float(np.abs(a - b).max() / np.abs(b).max())
    # with the time-step loop (in the closed form v_read enters as a constant term, so the identity would hold there
    # by construction)
    q = Qn[:100]
    zq = np.zeros((1, Qn.shape[1]))
    v1 = ir.column_currents(q, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, adc_quantization=False)
    v0 = ir.column_currents(q, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, v_read=0.4, adc_quantization=False)
    z0 = ir.column_currents(zq, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, adc_quantization=False) - \
        ir.column_currents(zq, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, v_read=0.4, adc_quantization=False)
    c2 = float(np.abs((v1 - v0) - z0).max() / np.abs(v1).max())
    lp = ir.column_currents(q, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, adc_quantization=False)     # without ticks:
    li = ir.column_currents_linear(q, G[0].T, G[1].T, 0.15, time_steps=TIME_STEPS, adc_quantization=False)  # they hide small errors
    c3 = float(np.abs(lp - li).max() / np.abs(lp).max())
    ok = bool(c1 < 1e-12 and c2 < 1e-12 and c3 < 1e-9)
    return dict(ok=ok, half_step=c1, superposition=c2, loop=c3)


def simulate_ir(task, model, seeds, write_times, dts, cells, checks=True, log=None):
    """res[metric][seed, cell, policy, offset] as e81_sim; res['session_gain'][seed, cell, offset, session]: mean
    true-class score of the session on the cell's path over the same on the ideal path, staggered (S);
    res['max_out'][cell]: largest |tile output| for the weights scaled to max |w| = 1 (the units of aihwkit's out_bound 12,
    above which its default bound management would read the query again with halved inputs)."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    Qn, qmax = prepare_queries(Q)
    dur, _ = ir.pulse_times(Qn, TIME_STEPS)
    res = {m: np.full((len(seeds), len(cells), len(POLICIES), len(dts)), np.nan) for m in METRICS}
    res['session_gain'] = np.full((len(seeds), len(cells), len(dts), K + 1), np.nan)
    res['max_out'] = np.zeros(len(cells))
    res['checks'] = None
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        scale = float(arr.scale[0, 0])
        assert np.allclose(arr.scale, scale), 'one scale for the array'
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, e8s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_abs, ref_l2 = e8s.cal_read('exact', Wref, None)
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            G = {s: model.drift_and_read(arr.g_prog, arr.nu, np.asarray(age[s], dtype=float)[None, :, None], z) for s in age}
            W = {s: (G[s][0] - G[s][1]) / arr.scale for s in age}
            assert np.array_equal(W['S'], arr.weights_at(cols, age['S'], z)), 'conductances and weights of the same read'
            if checks and si == 0 and j == 0:
                res['checks'] = identity_checks(Qn, qmax, G['S'], scale, W['S'])
                assert res['checks']['ok'], f"identity checks of the tile failed: {res['checks']}"
            cur = {s: e8s.cal_read('exact', arr.weights_at(cols, age[s], zc), None) for s in age}
            g = {'S1': es.gain_of('global', ref_abs, cur['S'][0], GR), 'H': es.gain_of('global', ref_abs, cur['H'][0], GR),
                 'S2': es.gain_of('session', ref_abs, cur['S'][0], GR), 'Hs': es.gain_of('session', ref_abs, cur['H'][0], GR),
                 'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', ref_abs, cur['F'][0], GR)}
            true_ideal = np.bincount(qs, weights=(Q * W['S'][L]).sum(1), minlength=K + 1)
            for ci, cell in enumerate(cells):
                if cell['score'] == 'ideal':
                    Y = {s: Q @ W[s].T for s in age}
                elif cell['score'] == 'Qideal':
                    Y = {s: (Qn @ W[s].T) * qmax for s in age}
                else:
                    Y = {}
                    for s in ('S', 'H'):
                        Y[s], yn = tile_scores(cell, Qn, qmax, G[s], scale, dur)
                        res['max_out'][ci] = max(res['max_out'][ci], float(np.abs(yn).max()) * scale / model.g_max)
                for pi, p in enumerate(POLICIES):
                    s = 'S' if p in ('S1', 'S2', 'CNd') else ('F' if p == 'F' else 'H')
                    if s not in Y:
                        continue
                    mv = s81.metrics_of(Y[s] * g[p], L, qs, sc, K)
                    for mi, m in enumerate(METRICS):
                        res[m][si, ci, pi, j] = mv[mi]
                res['session_gain'][si, ci, j] = np.bincount(qs, weights=Y['S'][np.arange(len(L)), L], minlength=K + 1) / true_ideal
        if log is not None:
            log(f'  seed {seed}: done')
    return res
