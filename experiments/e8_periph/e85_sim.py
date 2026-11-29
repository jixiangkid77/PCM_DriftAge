"""E8.5 engine (NumPy only): I take the readout of aihwkit's time-domain tile (E8.3) apart into three factors, on the
arrays, gains, policies and metrics of E8.3. I keep the loops, random streams, gains and metrics of
e83_sim.simulate_ir and take the column currents from e83_irdrop.column_currents_linear (both unchanged).

Factors of a tile cell (keys; the wire resistance r_s is 0 in E8.5 unless a cell gives it)
  ticks   True: the integrated current is quantized to the ticks of the 6.24 GHz oscillator; False: it is used as it is
  trunc   True: the readout loses half a tick toward zero before the grid: with ticks this is aihwkit's rounding
          toward zero (np.trunc in e83_irdrop, which equals rounding to the nearest tick of the current shifted by half
          a tick toward zero, except at ties); without ticks it is that shift alone, current - sign(current) * tick / 2,
          the expected error of np.trunc for a current spread over a tick (at least one tick in magnitude, its position
          within the tick uniform). False: no shift (with ticks: rounding to the nearest tick, zero mean; without
          ticks: nothing). Ties: np.trunc keeps a current that is an exact multiple of a tick, while the nearest
          rounding of the shifted value (a half-integer number of ticks, rounded half to even) keeps it only if the
          multiple is even; so the two differ by one tick at some ties only (mostly the odd multiples; in floating
          point a shifted value can fall just off the half, either way). A zero
          current stays at zero (sign 0) in every readout. Below one tick in magnitude np.trunc gives 0 and the split
          still holds, but the shift alone is not the expected error there (it gives at most half a tick, of the other
          sign below half a tick); decomposition_check counts both cases
  v_read  the voltage at which the column is held: 0.4005 V (aihwkit's default, an input-independent offset per
          column) or 0.4 V (no offset)
So the four combinations of ticks and trunc split aihwkit's rounding toward zero into its systematic part (half a
tick toward zero, fixed in current) and the grid itself. With ticks and trunc at 0.4005 V the cell is P0 of E8.3, at
0.4 V it is P0 v0.4, and without both at 0.4005 V it is P0 noADC: I compute them bit for bit as e83_sim does (the
same function for the current, the same expression for the ticks applied to the same numbers).
Every tile cell keeps the half step of the time-domain integration (every nonzero pulse counts j + 1/2 time steps);
without ticks, trunc and offset the tile is Qn @ W + sign(Qn) @ W / 126 (identity 1 of e83_sim.identity_checks).
"""
import inspect
import numpy as np

import e83_sim as s83               # I import it first: it sets up the import paths
import e81_sim as s81
import e8_sim as e8s
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs
import e83_irdrop as ir

POLICIES, METRICS = s81.POLICIES, s81.METRICS
ADC_FREQUENCY = inspect.signature(ir.column_currents_linear).parameters['adc_frequency'].default     # 6.24 (GHz)
TICK = 100.0 / ADC_FREQUENCY                                              # I express one tick in the units of the currents
V_READ_DEFAULT = inspect.signature(ir.column_currents_linear).parameters['v_read'].default           # 0.4005 V


def readout(I, ticks, trunc, f=ADC_FREQUENCY):
    """The readout of integrated currents I (units of e83_irdrop.column_currents_linear)."""
    if ticks and trunc:
        return np.trunc(I / 100.0 * f) * 100.0 / f                       # aihwkit (I use the expression of e83_irdrop)
    if ticks:
        return np.round(I / 100.0 * f) * 100.0 / f
    if trunc:
        return I - np.sign(I) * (0.5 * 100.0 / f)
    return I


def decomposition_check(I, f=ADC_FREQUENCY):
    """Rounding toward zero against rounding to the nearest tick after the shift of half a tick toward zero: the
    number of entries that differ (ties only) and the largest |difference| in ticks; and the currents at which the
    shift alone is not the expected error of np.trunc: exactly zero, and nonzero but below one tick in magnitude."""
    a = readout(I, True, True, f)
    b = readout(readout(I, False, True, f), True, False, f)
    t = 100.0 / f
    d = np.abs(a - b) / t
    return dict(n=int(I.size), differing=int((d > 1e-9).sum()), largest_ticks=float(d.max()) if I.size else 0.0,
                zero=int((I == 0).sum()), below_one_tick=int(((np.abs(I) < t) & (I != 0)).sum()))


def tile_reads(cells):
    """The distinct (r_s, v_read) of the tile cells: one current per read and scenario serves all readouts."""
    return sorted({(float(c.get('r_s', 0.0)), float(c.get('v_read', V_READ_DEFAULT))) for c in cells if c['score'] == 'tile'})


def simulate_factorial(task, model, seeds, write_times, dts, cells, checks=True, log=None):
    """As e83_sim.simulate_ir (same arrays, streams, gains, policies, metrics and outputs) for cells with 'score' in
    ('ideal', 'Qideal', 'tile'); a tile cell has the keys ticks, trunc and optionally v_read and r_s.
    res['checks']: the identity checks of e83_sim on the first read and the decomposition check of the readout on
    every current of that read."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    Qn, qmax = s83.prepare_queries(Q)
    dur, _ = ir.pulse_times(Qn, s83.TIME_STEPS)
    reads = tile_reads(cells)
    for c in cells:
        if c['score'] == 'tile':
            assert isinstance(c['ticks'], bool) and isinstance(c['trunc'], bool), 'a tile cell needs the keys ticks and trunc'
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
            # I integrate the currents without ticks once per read of the tile and scenario
            I = {(rs, v, s): ir.column_currents_linear(Qn, G[s][0].T, G[s][1].T, rs, time_steps=s83.TIME_STEPS, v_read=v, adc_quantization=False, dur=dur)
                 for rs, v in reads for s in ('S', 'H')}
            if checks and si == 0 and j == 0:
                ch = s83.identity_checks(Qn, qmax, G['S'], scale, W['S'])
                assert ch['ok'], f'identity checks of the tile failed: {ch}'
                dc = [decomposition_check(x) for x in I.values()]
                ch['decomposition'] = dict(n=sum(x['n'] for x in dc), differing=sum(x['differing'] for x in dc), largest_ticks=max([x['largest_ticks'] for x in dc] + [0.0]),
                                           zero=sum(x['zero'] for x in dc), below_one_tick=sum(x['below_one_tick'] for x in dc))
                res['checks'] = ch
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
                elif cell['score'] == 'tile':
                    Y = {}
                    key = (float(cell.get('r_s', 0.0)), float(cell.get('v_read', V_READ_DEFAULT)))
                    for s in ('S', 'H'):
                        Iq = readout(I[key + (s,)], cell['ticks'], cell['trunc'])
                        Y[s], yn = Iq / scale / s83.NORM * qmax, Iq / scale / s83.NORM        # as e83_sim.tile_scores does
                        res['max_out'][ci] = max(res['max_out'][ci], float(np.abs(yn).max()) * scale / model.g_max)
                else:
                    raise ValueError(cell['score'])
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
