"""E6.3 engine (NumPy only): accuracy with read noise under the temperature rule of E6.1, and the joint clock against
the per-session clock at constant temperature. The temperature model, the device models, the read path, the policies,
the metrics and the random streams are those of E6 (e6_sim.py, unchanged; its functions are used here); the rule is
that of E6.1 (e61_sim.py, unchanged: triggers, restart_latest, the cached relaxation of History).

What is new:
  - a calibration mode ('rule', q, theta, r_r, restart, d0): joint calibration (every clock event of any session reads
    all sessions, mode 'joint' of E6), a trigger when the temperature differs by more than theta from the temperature at
    the latest read of all sessions (e61_sim.triggers), and one restart log clock from the latest trigger
    (e61_sim.restart_latest); every session uses the latest read. The source of a read decides its read noise exactly as
    in E6: a session's own clock event uses the stream of that event, every other read of all columns uses stream 83
    keyed by the instant in ms. After one step larger than theta the schedule equals 'jointrestart' of E6 with ratio
    1.2 and first delay 60 s, and so do the numbers (regression);
  - evaluation instants given per cell group (absolute offsets from t_base; the index of an instant in the list keys
    its read noise, as the offset index does in E6, so cells evaluated on one list are paired);
  - the weights are read through e61_sim.weights (the relaxation cached per history; equal to e6_sim.weights bit for
    bit at read_dT = 0, asserted on the first read of every group), so that long histories (a daily sine in pieces of
    72 s) stay affordable.
simulate is e6_sim.simulate_temp with these three changes; for the modes of E6 at the offsets of E6 it gives the arrays
of E6 bit for bit (regression in the driver).
"""
import numpy as np

import e6_sim as s6                 # first: it sets up the import paths
import e61_sim as s61
import e81_sim as s81
import e8_sim as e8s
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs

CAL = e8s.CAL_DELAY
POLICIES, METRICS = s6.POLICIES, s6.METRICS


def rule_calibration_times(q, t_ws, t_e, trigs, r_r, restart, d0):
    """For every write time: (time of the calibration in use at t_e, source) under the rule. The base is the joint clock
    of E6; a later read caused by the trigger (the trigger itself or an event of the restart clock) replaces it for
    every session written at least CAL before it. source = ('own', key) when the read in use is the session's own clock
    event, ('all', None) otherwise (as e6_sim.calibration_times)."""
    own = {tw: (tw + s6.last_event(t_e - tw, q)[1], ('own', s6.last_event(t_e - tw, q)[0])) for tw in t_ws}
    tj = max(own[x][0] for x in t_ws)
    t_r = s61.restart_latest(trigs, t_e, q, r_r, restart, d0)
    out = {}
    for tw in t_ws:
        t, src = own[tw]
        if tj > t:
            t, src = tj, ('all', None)
        if t_r is not None and t_r > t and t_r >= tw + CAL:
            t, src = t_r, ('all', None)
        out[tw] = (t, src)
    return out


def current_reads(arr, ea0, H, Hc, tw, sess, wt, K, t_e, seed, cal, zc, cell, cache, trigs, kind='lg2018', nf=False, scen=('S', 'H', 'F')):
    """Calibration readouts (mean |w|, L2 per column) of the scenarios S, H, F (or those in scen) for one calibration
    mode, as e6_sim.current_reads, with the mode 'rule' added; the weights are read through the cached history Hc."""
    C, d = arr.n_cols, arr.d
    if nf:
        zc = np.zeros((2, C, d))
    if cal == 'trig':                                      # read at the evaluation instant (the cache lives for one group and seed)
        if ('trig', nf, t_e) not in cache:
            cache[('trig', nf, t_e)] = {s: e8s.cal_read('exact', s61.weights(arr, ea0, Hc, tw[s], t_e, zc, kind=kind), None) for s in tw if s in scen}
        return cache[('trig', nf, t_e)]
    mode, q = cal[0], cal[1]
    out = {}
    for si_, s in enumerate(('S', 'H', 'F')):
        if s not in scen:
            continue
        ab, l2 = np.zeros(C), np.zeros(C)
        t_list = list(np.unique(tw[s]))
        if mode == 'rule':
            times = rule_calibration_times(q, t_list, t_e, trigs[s], cal[3], cal[4], cal[5])
        else:
            assert mode in ('clock', 'joint'), mode
            times = s6.calibration_times(mode, q, t_list, t_e, [], None)
        for t_w, (t_c, src) in times.items():
            c = tw[s] == t_w
            if src[0] == 'own':
                ck = ('own', q, s, float(t_w), src[1], nf)
                if ck not in cache:
                    zz = np.zeros((2, C, d))
                    if nf:
                        pass
                    elif s == 'S':
                        k = int(sess[c][0])
                        zz[:, c] = fs.rng_for(seed, es.STREAM_LOG0 + q, k, src[1]).standard_normal((2, int(c.sum()), d))
                    else:
                        zz = fs.rng_for(seed, s6.STREAM_CLOCK_H if s == 'H' else s6.STREAM_CLOCK_F, q, src[1]).standard_normal((2, C, d))
                    cache[ck] = e8s.cal_read('exact', s61.weights(arr, ea0, Hc, tw[s], t_c, zz, sel=c, kind=kind), None)
                r = cache[ck]
            else:
                ck = ('all', s, round(t_c * 1000.0), nf)
                if ck not in cache:
                    zz = np.zeros((2, C, d)) if nf else fs.rng_for(seed, s6.STREAM_ALL, si_, int(round(t_c * 1000.0))).standard_normal((2, C, d))
                    present = tw[s] < t_c
                    cache[ck] = e8s.cal_read('exact', s61.weights(arr, ea0, Hc, tw[s], t_c, zz, sel=present, kind=kind), None)
                    cache[('time',) + ck] = t_c
                elif cache[('time',) + ck] != t_c:          # reads within one millisecond are one read (as E6: noise keyed by ms)
                    gap = abs(cache[('time',) + ck] - t_c)
                    mr = cache.setdefault('merged_reads', [0, 0.0])
                    mr[0] += 1
                    mr[1] = max(mr[1], gap)
                r = cache[ck]
            ab[c], l2[c] = r[0][c], r[1][c]
        out[s] = (ab, l2)
    return out


def simulate(task, model, seeds, write_times, groups, log=None, gains_only=False):
    """groups: list of dict(hist=<list of (t_start, T)>, t_base, ea0, relax, offsets=[seconds after t_base], cells=[cell]),
    cell = dict(label, cal, policies (optional)); cal = 'trig' | ('clock', q) | ('joint', q) | ('rule', q, theta, r_r,
    restart, d0). Every cell of a group is evaluated at the group's instants with the group's history; the index of an
    instant in its list keys the read noise of the score read and of the 'trig' calibration read (as the offset index in
    E6), so two groups with the same offsets are paired instant by instant.
    Returns per group label (the first cell's group key is the group's index) a dict of arrays res[metric][seed, cell,
    policy, instant], res['gain'], res['gain_nf'][seed, cell, instant, session], 'triggers' per cell and scenario (S, H,
    F), 'merged_reads' (joint reads of different times within one millisecond are one read, as in E6 where the read
    noise is keyed by the millisecond: their count over devices and the largest time gap) and 'checks' (the identity
    checks of E6 on the first read; the cached weights against e6_sim.weights on the first read of every group).
    gains_only: only res['gain_nf'] (scenario S; no score read, no read noise, no checks), for the regression
    against E6.1."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    tw = {'S': wt[sess], 'H': np.full(C, wt[0]), 'F': np.full(C, wt[K])}
    out = []
    hists = []
    for g in groups:
        H = s6.merged(g.get('hist', []))
        s6.check_reference_window(H, wt)
        Hc = s61.History(H)
        t_end = float(g['t_base']) + max(float(x) for x in g['offsets'])
        trig = {}
        for c in g['cells']:
            cal = c['cal']
            if isinstance(cal, tuple) and cal[0] == 'rule':
                trig[c['label']] = {s: s61.triggers(Hc, [float(x) for x in np.unique(tw[s])], cal[1], cal[2], cal[3], cal[4], cal[5], t_end) for s in tw}
            else:
                trig[c['label']] = {s: [] for s in tw}
        hists.append((H, Hc, trig))
        n_i, n_c = len(g['offsets']), len(g['cells'])
        r = {m: np.full((len(seeds), n_c, len(POLICIES), n_i), np.nan) for m in METRICS}
        r['gain'] = np.full((len(seeds), n_c, n_i, K + 1), np.nan)
        r['gain_nf'] = np.full((len(seeds), n_c, n_i, K + 1), np.nan)
        r['triggers'] = {c['label']: {s: [float(x) for x in trig[c['label']][s]] for s in tw} for c in g['cells']}
        r['merged_reads'] = [0, 0.0]          # joint reads closer than 1 ms served by one read: count, largest gap (s)
        out.append(r)
    checks = dict(identity=None, weights_equal_e6=True, n_weight_checks=0)
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        Wref = arr.weights_at(cols, np.full(C, CAL), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_abs, _ = e8s.cal_read('exact', Wref, None)
        ref_nf, _ = e8s.cal_read('exact', arr.weights_at(cols, np.full(C, CAL), np.zeros((2, C, d))), None)
        ea0_cache = {}
        for gi, g in enumerate(groups):
            H, Hc, trig = hists[gi]
            spec, kind = tuple(g.get('ea0', ('none',))), g.get('relax', 'lg2018')
            if spec not in ea0_cache:
                ea0_cache[spec] = s6.ea0_of(model, arr.g_target, spec)
            ea0 = ea0_cache[spec]
            res = out[gi]
            cache = {}
            for j, dt in enumerate(g['offsets']):
                t_e = float(g['t_base']) + float(dt)
                if gains_only:
                    for ci, c in enumerate(g['cells']):
                        cn = current_reads(arr, ea0, H, Hc, tw, sess, wt, K, t_e, seed, c['cal'], None, c, cache, trig[c['label']], kind, nf=True, scen=('S',))
                        gn = es.gain_of('session', ref_nf, cn['S'][0], GR)
                        res['gain_nf'][si, ci, j] = np.array([gn[sc == k][0] for k in range(K + 1)])
                    continue
                z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
                zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
                W = {s: s61.weights(arr, ea0, Hc, tw[s], t_e, z, kind=kind) for s in tw}
                if j == 0 and (si == 0 or len(H) <= 500):
                    ok = all(np.array_equal(W[s], s6.weights(arr, ea0, H, tw[s], t_e, z, kind=kind)) for s in tw) if len(H) <= 500 else \
                        bool(np.array_equal(W['F'], s6.weights(arr, ea0, H, tw['F'], t_e, z, kind=kind)))
                    checks['weights_equal_e6'] &= bool(ok)
                    checks['n_weight_checks'] += 1
                if checks['identity'] is None:
                    checks['identity'] = s6.identity_checks(arr, cols, wt, sess, t_e, z, model)
                    assert checks['identity']['ok'], f"identity checks failed: {checks['identity']}"
                Y = {s: Q @ W[s].T for s in tw}
                for ci, c in enumerate(g['cells']):
                    cal = c['cal']
                    cur = current_reads(arr, ea0, H, Hc, tw, sess, wt, K, t_e, seed, cal, zc, c, cache, trig[c['label']], kind)
                    gg = {'S1': es.gain_of('global', ref_abs, cur['S'][0], GR), 'H': es.gain_of('global', ref_abs, cur['H'][0], GR),
                          'S2': es.gain_of('session', ref_abs, cur['S'][0], GR), 'Hs': es.gain_of('session', ref_abs, cur['H'][0], GR),
                          'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', ref_abs, cur['F'][0], GR)}
                    for pi, p in enumerate(POLICIES):
                        if p not in c.get('policies', POLICIES):
                            continue
                        s = 'S' if p in ('S1', 'S2', 'CNd') else ('F' if p == 'F' else 'H')
                        mv = s81.metrics_of(Y[s] * gg[p], L, qs, sc, K)
                        for mi, m in enumerate(METRICS):
                            res[m][si, ci, pi, j] = mv[mi]
                    res['gain'][si, ci, j] = np.array([gg['S2'][sc == k][0] for k in range(K + 1)])
                    cn = current_reads(arr, ea0, H, Hc, tw, sess, wt, K, t_e, seed, cal, zc, c, cache, trig[c['label']], kind, nf=True)
                    gn = es.gain_of('session', ref_nf, cn['S'][0], GR)
                    res['gain_nf'][si, ci, j] = np.array([gn[sc == k][0] for k in range(K + 1)])
            mr = cache.get('merged_reads')
            if mr:
                res['merged_reads'][0] += mr[0]
                res['merged_reads'][1] = max(res['merged_reads'][1], mr[1])
        if log is not None:
            log(f'  seed {seed}: done')
    if gains_only:
        return out, dict(gains_only=True, ok=True)
    checks['ok'] = bool(checks['identity'] is not None and checks['identity']['ok'] and checks['weights_equal_e6'])
    return out, checks
