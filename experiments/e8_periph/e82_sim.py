"""E8.2 engine (NumPy only): e81_sim.simulate_periph81 with errors of the calibration read. Without them the arrays
are those of E8.1.

Additions (keys of a cell; all steps are steps of the calibration read named by 'cal', which must be a 'dev_' read)
  cal_col_off      static offset of every column of the calibration converter, standard deviation in steps; the same in
                   the reference read and in every current read (a column read twice sees its own offset twice)
  cal_col_gain     static relative gain error of every column of the calibration converter, standard deviation
  cal_shift        offset of every current read relative to the reference reads, in steps (the same for all columns:
                   for example a change of temperature between the write and the evaluation)
  cal_event_off    random offset of every read event, standard deviation in steps, the same for all columns of the
                   event: the reference read of a session is one event (at its write), every evaluation is one event
                   (S: one reference event per session; H: one for all sessions, written together; F: one)
  cal_event_gain   the same for a relative gain error of every read event
  cal_trend_off    an offset of the calibration converter that drifts linearly in time: the reference read of a
                   session written at t_k carries cal_trend_off * (t_K - t_k) / (t_K - t_0) steps relative to the current
                   read (base session the full value, newest none; H all sessions the full value; F none). Unlike the
                   random events this error is ordered by the write time, the same on every device
  cal_trend_gain   the same for a relative gain error
  dnl, inl         a static non-ideal transfer of the calibration converter, drawn once per device and resolution (the same draw for every level): every code
                   threshold moves by dnl / sqrt(2) * N(0, 1) steps (code widths with standard deviation dnl), and a
                   bow of the transfer with a peak of inl steps in the middle of each half of the range (odd, zero at
                   0 and at the ends of the range; a positive inl compresses, a negative one expands); the same transfer
                   for every read. dnl is a standard deviation (a datasheet maximum of 0.5 LSB is an sd of about 0.15)
The calibration read senses the differential weight of a device pair with one converter per column.
Random streams of E8 / E8.1 are unchanged; streams 66 (static column draws), 67 (reference events), 68 (transfer) and
69 (current events) are new. Score paths, gains, policies and metrics are those of E8.1.
"""
import numpy as np

import e81_sim as s81               # first: it sets up the import paths
import e8_sim as e8s
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs

STREAM_CALMIS, STREAM_EVENT, STREAM_TRANSFER, STREAM_EVENT_CUR = 66, 67, 68, 69
POLICIES, METRICS, CONV = s81.POLICIES, s81.METRICS, s81.CONV
NEW_KEYS = ('cal_col_off', 'cal_col_gain', 'cal_shift', 'cal_event_off', 'cal_event_gain', 'cal_trend_off', 'cal_trend_gain', 'dnl', 'inl')


def parse_dev(kind):
    f = kind.split('_')
    assert f[0] == 'dev', 'the calibration errors of E8.2 are defined for dev_ reads'
    return 2 ** int(f[1]) - 2, float(f[2]), (float(f[3][1:]) if len(f) == 4 else 0.0)


def transfer(steps, dnl, inl, rng):
    """Code thresholds (in steps, codes -steps/2 .. steps/2) of a non-ideal converter; None if ideal."""
    if not dnl and not inl:
        return None
    k = np.arange(-steps // 2, steps // 2) + 0.5                          # ideal thresholds between neighbour codes
    shift = np.zeros_like(k)
    if dnl:
        # every threshold moves on its own by dnl / sqrt(2) * N(0, 1), so a code width differs from one step with a
        # standard deviation of dnl and the integral error stays of the same size (a random walk of the widths
        # would give an integral error of about dnl * sqrt(steps), far beyond the datasheets of such converters)
        shift += dnl / np.sqrt(2.0) * rng.standard_normal(len(k))
    if inl:
        u = k / (steps / 2.0)                                               # -1 .. 1
        shift += inl * np.sign(u) * (1.0 - (2.0 * np.abs(u) - 1.0) ** 2)    # peak inl at |u| = 0.5, 0 at 0 and +-1
    return np.sort(k + shift)


def simulate_periph82(task, model, seeds, write_times, dts, cells, n_streams=4, in_std=1.0 / 3.0, log=None):
    """As e81_sim.simulate_periph81 (same arrays, same streams), with the cell keys above."""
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
    extended = [any(k in c for k in NEW_KEYS) for c in cells]          # a key with value 0 takes the extended path too
    trend = (wt[K] - wt) / (wt[K] - wt[0])                                 # 1 for the base session, 0 for the newest
    frac = {'S': trend[sc], 'H': np.ones(C), 'F': np.zeros(C)}
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, e8s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        cm = fs.rng_for(seed, s81.STREAM_COLMIS).standard_normal((2, C))
        ccal = fs.rng_for(seed, STREAM_CALMIS).standard_normal((2, C))          # static column offset, gain of the calibration converter
        ev_ref = fs.rng_for(seed, STREAM_EVENT).standard_normal((2, K + 2))  # reference events: sessions 0..K, F
        thr = {}
        for ci, cell in enumerate(cells):
            if cell.get('dnl') or cell.get('inl'):
                steps, _, _ = parse_dev(cell['cal'])
                thr[ci] = transfer(steps, cell.get('dnl', 0.0), cell.get('inl', 0.0), fs.rng_for(seed, STREAM_TRANSFER, steps))
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            W = {s: arr.weights_at(cols, age[s], z) for s in age}
            Wc = {s: arr.weights_at(cols, age[s], zc) for s in age}
            exact = {s: e8s.cal_read('exact', Wc[s], None) for s in age}
            ref_exact = e8s.cal_read('exact', Wref, None)
            g_exact = es.gain_of('session', ref_exact[0], exact['S'][0], GR)
            for ci, cell in enumerate(cells):
                acc = np.zeros((len(POLICIES), len(METRICS)))
                noisy = cell['score'] in noisy_paths or cell['cal'] != 'exact'
                n_st = n_streams if noisy else 1
                for st in range(n_st):
                    r_adc = fs.rng_for(seed, e8s.STREAM_ADC, j, st)
                    zy = r_adc.standard_normal((len(Q), C)) if cell['score'] in noisy_paths else None
                    norm = 1.0 if cell['score'] == 'ideal' else ws
                    cc = [0, 0]
                    Y = {s: s81.score_path81(cell, Q, W[s] / norm, zy, y_max0, in_std, cm[0], cm[1], cc) for s in age}
                    res['clip'][ci] += cc
                    if not extended[ci]:
                        r_ref = fs.rng_for(seed, e8s.STREAM_REFADC, 0, st)
                        ref = s81.cal_read(cell['cal'], Wref / ws, r_ref)
                        refs = {s: ref for s in age}
                        cur = {s: s81.cal_read(cell['cal'], Wc[s] / ws, fs.rng_for(seed, e8s.STREAM_CALADC, j, st) if cell['cal'] != 'exact' else None)
                               for s in age}
                    else:
                        co = cell.get('cal_col_off', 0.0) * ccal[0]
                        cg = cell.get('cal_col_gain', 0.0) * ccal[1]
                        eo, eg = cell.get('cal_event_off', 0.0), cell.get('cal_event_gain', 0.0)
                        ev_cur = fs.rng_for(seed, STREAM_EVENT_CUR, j, st).standard_normal(2)
                        # the reference read: one draw of the read noise for all columns, as in E8; its offset and gain
                        # come from the event of each column's write
                        r_ref = fs.rng_for(seed, e8s.STREAM_REFADC, 0, st)
                        zref = r_ref.standard_normal(Wref.shape)
                        refs = {}
                        for s, ev_col in (('S', sc), ('H', np.zeros(C, dtype=int)), ('F', np.full(C, K + 1))):
                            off_c = eo * ev_ref[0, ev_col] + cell.get('cal_trend_off', 0.0) * frac[s]
                            gain_c = eg * ev_ref[1, ev_col] + cell.get('cal_trend_gain', 0.0) * frac[s]
                            refs[s] = dev_read_fixed(Wref / ws, cell['cal'], zref, co, cg, off_c, gain_c, thr.get(ci))
                        cur = {}
                        zcur = fs.rng_for(seed, e8s.STREAM_CALADC, j, st).standard_normal(Wref.shape)
                        for s in age:
                            cur[s] = dev_read_fixed(Wc[s] / ws, cell['cal'], zcur, co, cg, cell.get('cal_shift', 0.0) + eo * ev_cur[0], eg * ev_cur[1], thr.get(ci))
                    g = {'S1': es.gain_of('global', refs['S'][0], cur['S'][0], GR), 'H': es.gain_of('global', refs['H'][0], cur['H'][0], GR),
                         'S2': es.gain_of('session', refs['S'][0], cur['S'][0], GR), 'Hs': es.gain_of('session', refs['H'][0], cur['H'][0], GR),
                         'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', refs['F'][0], cur['F'][0], GR)}
                    if st == 0:
                        gs = np.array([g['S2'][sc == k][0] for k in range(K + 1)])
                        ge = np.array([g_exact[sc == k][0] for k in range(K + 1)])
                        gain_err[si, ci, j] = gs / ge - 1.0
                    for pi, p in enumerate(POLICIES):
                        scen = 'S' if p in ('S1', 'S2', 'CNd') else ('F' if p == 'F' else 'H')
                        mv = s81.metrics_of(Y[scen] * g[p], L, qs, sc, K)
                        acc[pi] += mv
                        if p == 'S2':
                            res['per_stream'][si, ci, st, j] = (mv[2], mv[0], mv[5])
                acc /= n_st
                for mi, m in enumerate(METRICS):
                    res[m][si, ci, :, j] = acc[:, mi]
        if log is not None:
            log(f'  seed {seed}: done')
    return res, gain_err


def dev_read_fixed(Wn, kind, znoise, col_off, col_gain, off, gain, thr):
    """dev_read with a given standard-normal draw of the read noise; off and gain are scalars or per column."""
    steps, noise, off0 = parse_dev(kind)
    step = 2.0 / steps
    off = np.broadcast_to(np.asarray(off, dtype=float), (Wn.shape[0],))
    gain = np.broadcast_to(np.asarray(gain, dtype=float), (Wn.shape[0],))
    x = Wn * ((1.0 + col_gain) * (1.0 + gain))[:, None] + (off0 + off[:, None] + col_off[:, None] + noise * znoise) * step
    if thr is None:
        v = e8s.quantize(x, 1.0, steps)
    else:
        code = np.searchsorted(thr, np.clip(x, -1.0, 1.0) / step) - steps // 2
        v = code * step
    return np.abs(v).mean(1), np.linalg.norm(v, axis=1)
