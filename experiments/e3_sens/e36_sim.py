"""E3.6 simulation engine (NumPy only): e33_sim.simulate_last33 with three additions and nothing else changed.

  1. Session-wise recalibration on the logarithmic clock of the rule, evaluated after the last write:
       S2r1.2_p0   session j is calibrated at age 60 s and at ages 60 s * 1.2**m, m = 0, 1, 2, ...; each gain is held
                   until the next calibration. I use exactly the reads of e2_sim.simulate (same random streams, keyed
                   by seed, session and calibration index), so for the last session the numbers are those of E2 bit
                   for bit (checked on synthetic data by e36_selftest.py and on the real features by
                   e36_simulation.py against the E2 result files, seeds 0-9).
  2. Per-column length normalization held on the same clock:
       CNdr1.2_p0  every column gets 1 / (L2 norm of the column at the latest clock calibration of its session).
                   It takes the norm from the read that S2r1.2_p0 uses for its mean |w|, so no draw is added. This
                   policy was listed under not_included in e33_config.json; it is a descriptive addition.
  3. Columns of one session written one after another instead of at one instant (col_step_s): inside a session the
     last column is written at the session's write time and every earlier column col_step_s seconds before the next
     one. The clock of a session still starts at its write time. The reference read (IND) stays 60 s after each
     column's own write. With col_step_s = 0 (default) nothing changes.

No random draw of the earlier engines is added, removed or reordered: for the 17 policies of E3.3 and
col_step_s = 0 the arrays are bit-identical to simulate_last33.
"""
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e33_sim as e33s
import e2_sim as es
import fscil_sim as fs

CAL_DELAY = e3s.CAL_DELAY
READ_MODELS = e3s.READ_MODELS
METRICS = e3s.METRICS
CLOCK_RATIO, CLOCK_PHASE = 1.2, 0
CLOCK_STREAM = es.STREAM_LOG0                 # E2 stream of ratio index 0 (1.2) and phase index 0 (0)
POLICY_SPECS36 = dict(e33s.POLICY_SPECS33)
POLICY_SPECS36.update({'S2r1.2_p0': ('S', 'session', 'log'), 'CNdr1.2_p0': ('S', 'cos', 'log')})
E36_POLICIES = e33s.E33_POLICIES + ('S2r1.2_p0', 'CNdr1.2_p0')
assert es.clock_name(CLOCK_RATIO, CLOCK_PHASE) == 'S2r1.2_p0'


def column_offsets(sess, col_step_s):
    """Seconds by which each column is written before its session's write time (the last column of a session: 0)."""
    off = np.zeros(len(sess))
    if col_step_s:
        for s in np.unique(sess):
            idx = np.where(sess == s)[0]
            off[idx] = col_step_s * (len(idx) - 1 - np.arange(len(idx)))
    return off


def simulate_last36(task, model, seeds, write_times, dts, policies, col_step_s=0.0, log=None):
    """e33_sim.simulate_last33 with the log-clock policies and the optional column-by-column write. Same arrays."""
    K = len(write_times) - 1
    specs = [POLICY_SPECS36[p] for p in policies]
    assert not any(t in ('ol1', 'ol2', 'ol2t') for _, _, t in specs), 'open loop: use e3_sim.simulate_last'
    assert not any(s == 'F' and kd in e33s.NEW_KINDS for s, kd, _ in specs)
    need_H = any(s == 'H' for s, _, _ in specs)
    need_F = any(s == 'F' for s, _, _ in specs)
    need_cal = any(t == 's3' for _, _, t in specs)
    need_log = any(t == 'log' for _, _, t in specs)
    need_l2 = any(kd in e33s.NEW_KINDS for _, kd, _ in specs)
    nS, nR, nP, nJ = len(seeds), len(READ_MODELS), len(policies), len(dts)
    res = {m: np.full((nS, nR, nP, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), np.nan)
    res['gain_group'] = np.full((nS, nJ, K + 1), np.nan)
    res['s0_s1_pred_mismatch'] = np.zeros((nS, nR), dtype=np.int64)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['acc_nodrift'] = np.full((nS, 3), np.nan)
    res['min_target'] = np.full(nS, np.nan)
    res['max_target_mu_dev'] = np.full(nS, np.nan)
    res['wa_gamma'] = np.full((nS, nR, 2, nJ), np.nan)
    res['clock_gain_error'] = np.full((nS, nJ, K + 1), np.nan)     # held clock gain / gain measured at the evaluation - 1
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, res['n_clipped'][si] = e3s.program(model, task, seed, None)
        res['min_target'][si] = float(arr.g_target.min())
        off = column_offsets(sess, col_step_s)
        t_write = np.asarray(write_times, dtype=float)[sess] - off
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)
        W_ref = arr.weights_at(np.arange(C), np.full(C, CAL_DELAY),
                               fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        REF = {'IND': np.abs(W_ref).mean(1), 'SAME': ref_same}
        blocks = es.block_ids(sess)
        qsess = sess[L]
        k = K                                                               # the only evaluated session
        cols = np.where(sess <= k)[0]
        Ck = len(cols)
        qm = qsess <= k
        Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
        base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
        n_q_sess = np.bincount(qs, minlength=k + 1).astype(float)
        sc = sess[cols]
        new_cols = sc == k
        GR = es.groupings(sc, k, blocks[cols])
        sess_idx = [np.where(sc == jj)[0] for jj in range(k + 1)]
        Yfp = Qk @ P[cols].T
        pred = Yfp.argmax(1)
        res['acc_nodrift'][si] = [(pred == Lk)[base_q].mean(), (pred == Lk)[novel_q].mean(), (pred == Lk).mean()]
        if need_cal:
            t_cal = write_times[k] + CAL_DELAY
            W_cal = arr.weights_at(cols, t_cal - t_write[cols], fs.rng_for(seed, es.STREAM_CAL, k).standard_normal((2, Ck, d)))
            abs_cal = np.abs(W_cal).mean(1)
        nb = sc > 0
        log_cache = {}
        for j, dt in enumerate(dts):
            t_eval = write_times[k] + dt
            z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
            W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
            Y_S = Qk @ W_S.T
            abs_S = np.abs(W_S).mean(1)
            zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
            Wc_S = arr.weights_at(cols, t_eval - t_write[cols], zc)
            absc_S = np.abs(Wc_S).mean(1)
            l2_S = np.linalg.norm(W_S, axis=1) if need_l2 else None
            l2c_S = np.linalg.norm(Wc_S, axis=1) if need_l2 else None
            Y_H = abs_H = absc_H = Y_F = abs_F = absc_F = None
            l2_H = l2c_H = None
            if need_H:
                W_H = arr.weights_at(cols, t_eval - write_times[0] + off[cols], z)
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                abs_H = np.abs(W_H).mean(1)
                absc_H = absc_S.copy()
                if need_l2:
                    l2_H = np.linalg.norm(W_H, axis=1)
                    l2c_H = l2c_S.copy()
                if nb.any():
                    Wc_Hn = arr.weights_at(cols[nb], t_eval - write_times[0] + off[cols[nb]], zc[:, nb])
                    absc_H[nb] = np.abs(Wc_Hn).mean(1)
                    if need_l2:
                        l2c_H[nb] = np.linalg.norm(Wc_Hn, axis=1)
            if need_F:
                W_F = arr.weights_at(cols, float(dt) + off[cols], z)
                Y_F = Qk @ W_F.T
                abs_F = np.abs(W_F).mean(1)
                absc_F = np.abs(arr.weights_at(cols, float(dt) + off[cols], zc)).mean(1)
            abs_log = l2_log = None
            if need_log:                                                   # new in E3.6 (reads and streams of e2_sim.simulate)
                abs_log, l2_log = np.empty(Ck), np.empty(Ck)
                for jj in range(k + 1):
                    key_m, age_cal = es.clock_index(t_eval - write_times[jj], CLOCK_RATIO, CLOCK_PHASE)
                    if (jj, key_m) not in log_cache:
                        cj = cols[sess_idx[jj]]
                        zl = fs.rng_for(seed, CLOCK_STREAM, jj, key_m).standard_normal((2, len(cj), d))
                        Wl = arr.weights_at(cj, age_cal + off[cj], zl)
                        log_cache[(jj, key_m)] = (np.abs(Wl).mean(1), np.linalg.norm(Wl, axis=1))
                    abs_log[sess_idx[jj]], l2_log[sess_idx[jj]] = log_cache[(jj, key_m)]
                g_held = fs._group_factor(REF['IND'][cols], abs_log, sc, k + 1)
                g_now = fs._group_factor(REF['IND'][cols], absc_S, sc, k + 1)
                res['clock_gain_error'][si, j, :k + 1] = g_held / g_now - 1.0
            for ri_m, rm in enumerate(READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = ({'S': abs_S, 'H': abs_H, 'F': abs_F} if rm == 'SAME' else {'S': absc_S, 'H': absc_H, 'F': absc_F})
                l2_eval = ({'S': l2_S, 'H': l2_H} if rm == 'SAME' else {'S': l2c_S, 'H': l2c_H})
                preds = {}
                for pi, (pname, (scen, kind, tim)) in enumerate(zip(policies, specs)):
                    Y = Y_S if scen == 'S' else (Y_H if scen == 'H' else Y_F)
                    if kind is None:
                        g = None
                    elif tim == 'log':                                      # new in E3.6
                        g = es.gain_of('session', ref, abs_log, GR) if kind == 'session' else e32s.cos_gain(l2_log)
                    elif kind == 'wa':
                        g, gamma = e32s.wa_gain(l2_eval[scen], new_cols)
                        res['wa_gamma'][si, ri_m, 0 if scen == 'S' else 1, j] = gamma
                    elif kind == 'cos':
                        g = e32s.cos_gain(l2_eval[scen])
                    elif kind == 'cos_s':
                        g = e33s.cos_session_gain(l2_eval[scen], *GR['session'])
                    elif tim == 'eval':
                        g = es.gain_of(kind, ref, ro_eval[scen], GR)
                    elif tim == 's3':
                        g = es.gain_of('session', ref, abs_cal, GR)
                    else:
                        raise ValueError(tim)
                    Yg = Y if g is None else Y * g
                    pr = Yg.argmax(1)
                    preds[pname] = pr
                    ok = pr == Lk
                    sp = sc[pr]
                    res['acc_base'][si, ri_m, pi, j] = ok[base_q].mean()
                    res['acc_all'][si, ri_m, pi, j] = ok.mean()
                    res['acc_sess'][si, ri_m, pi, j, :k + 1] = np.bincount(qs, weights=ok, minlength=k + 1) / n_q_sess
                    res['acc_novel'][si, ri_m, pi, j] = ok[novel_q].mean()
                    into_new = new_cols[pr]
                    res['capture'][si, ri_m, pi, j] = into_new[base_q].mean()
                    res['old_to_new'][si, ri_m, pi, j] = into_new[old_q].mean()
                    res['to_younger'][si, ri_m, pi, j] = (sp > qs)[old_q].mean()
                if 'S0' in preds and 'S1' in preds:
                    res['s0_s1_pred_mismatch'][si, ri_m] += int((preds['S0'] != preds['S1']).sum())
            g_group = fs._group_factor(ref_same[cols], abs_S, sc, k + 1)
            res['gain_group'][si, j, :k + 1] = 1.0 / g_group
        if log is not None:
            log(f'  seed {seed}: done')
    return res
