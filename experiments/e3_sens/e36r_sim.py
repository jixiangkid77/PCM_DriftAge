"""E3.6R engine of the pre-specified control run (plan e36r_config.json, items.CNdr_run): the 19 policies of E3.6 from
e36_sim.simulate_last36, unchanged, and the two log-clock policies applied to the simultaneous-write array.

  Hsr1.2_p0    the rule of S2r1.2_p0 on the simultaneous-write array (every column written at the first write time, as H,
               Hs and HCNd): one clock per session from its programming, which in this array is the first write time for
               every session, so every session is read at 60 s and 60 s * 1.2**m after the first write; the gain of session
               j is mean |w| against the reference (as Hs), held between reads
  HCNdr1.2_p0  the same reads; every column gets 1 / its L2 norm (as HCNd, held on the clock)

So the control holds its factors on the clock of the rule as the policy does, and every column of the control has the
same age, so the holding error is common to all columns. The read that a session of the control uses at an evaluation
takes the random draws of the clock read that the same session of the staggered array uses then (stream
e36_sim.CLOCK_STREAM = e2_sim.STREAM_LOG0, keyed by seed, session and calibration index of the staggered clock), which
pairs the read noise of policy and control; the base session, written at the first write time in both arrays, gets the
same reads. The evaluation reads, the reference reads and the programming are those of e36_sim. My pass recomputes Hs and HCNd with the
expressions of e36_sim; they must equal the arrays of e36_sim bit for bit, which checks that the pass sees the same
array and the same draws. The column-by-column write of E3.6 (col_step_s) is not used here (run T of E3.6: all
columns of a session at once). synthetic_task() is the small synthetic task of the code tests (seeds 900-909).
"""
import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es
import fscil_sim as fs
import e32_sim as e32s
import e36_sim as e36s

NEW_POLICIES = ('Hsr1.2_p0', 'HCNdr1.2_p0')
CHECK_POLICIES = ('Hs', 'HCNd')
POLICIES_RUN = tuple(e36s.E36_POLICIES) + NEW_POLICIES
METRICS = list(e3s.METRICS)
KEYS = METRICS + ['acc_sess']
SPECS = {'Hs': ('H', 'session', 'eval'), 'HCNd': ('H', 'cos', 'eval'), 'Hsr1.2_p0': ('H', 'session', 'logH1'), 'HCNdr1.2_p0': ('H', 'cos', 'logH1')}


def synthetic_task(n_base, way, n_sess, d=16, n_test=10, seed=909):
    """unit-norm class vectors and noisy unit-norm queries for any split (synthetic data of the code tests only)."""
    r = np.random.default_rng(seed)
    C = n_base + way * n_sess
    M = r.normal(0, 1, (C, d))
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    L = np.repeat(np.arange(C), n_test)
    Q = P[L] * np.sqrt(d) + r.normal(0, 1.3, (len(L), d))
    Q = Q / np.linalg.norm(Q, axis=1, keepdims=True)
    sess = np.array([0] * n_base + [k for k in range(1, n_sess + 1) for _ in range(way)])
    return dict(P=P, sess=sess, Q=Q, L=L)


def _pass(task, model, seeds, write_times, dts, policies):
    """The policies in SPECS (simultaneous-write array) with the expressions and draws of e36_sim.simulate_last36."""
    K = len(write_times) - 1
    nS, nR, nP, nJ = len(seeds), len(e36s.READ_MODELS), len(policies), len(dts)
    res = {m: np.full((nS, nR, nP, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), np.nan)
    need_log = any(SPECS[p][2] == 'logH1' for p in policies)
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, _ = e3s.program(model, task, seed, None)
        t_write = np.asarray(write_times, dtype=float)[sess]
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)
        W_ref = arr.weights_at(np.arange(C), np.full(C, e36s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        REF = {'IND': np.abs(W_ref).mean(1), 'SAME': ref_same}
        blocks = es.block_ids(sess)
        qsess = sess[L]
        k = K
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
        nb = sc > 0
        log_cache = {}
        for j, dt in enumerate(dts):
            t_eval = write_times[k] + dt
            z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
            W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
            Y_S = Qk @ W_S.T
            zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
            Wc_S = arr.weights_at(cols, t_eval - t_write[cols], zc)
            absc_S = np.abs(Wc_S).mean(1)
            l2c_S = np.linalg.norm(Wc_S, axis=1)
            W_H = arr.weights_at(cols, t_eval - write_times[0] + np.zeros(Ck), z)
            Y_H = Y_S.copy()
            if nb.any():
                Y_H[:, nb] = Qk @ W_H[nb].T
            abs_H = np.abs(W_H).mean(1)
            l2_H = np.linalg.norm(W_H, axis=1)
            absc_H = absc_S.copy()
            l2c_H = l2c_S.copy()
            if nb.any():
                Wc_Hn = arr.weights_at(cols[nb], t_eval - write_times[0] + np.zeros(int(nb.sum())), zc[:, nb])
                absc_H[nb] = np.abs(Wc_Hn).mean(1)
                l2c_H[nb] = np.linalg.norm(Wc_Hn, axis=1)
            abs_logH = l2_logH = None
            if need_log:            # the rule on the simultaneous array: every session on the clock of the first write
                key0, age0 = es.clock_index(t_eval - write_times[0], e36s.CLOCK_RATIO, e36s.CLOCK_PHASE)
                abs_logH, l2_logH = np.empty(Ck), np.empty(Ck)
                for jj in range(k + 1):
                    key_m, _ = es.clock_index(t_eval - write_times[jj], e36s.CLOCK_RATIO, e36s.CLOCK_PHASE)   # staggered read in use: its draws
                    if (jj, key_m, key0) not in log_cache:
                        cj = cols[sess_idx[jj]]
                        zl = fs.rng_for(seed, e36s.CLOCK_STREAM, jj, key_m).standard_normal((2, len(cj), d))
                        Wl = arr.weights_at(cj, np.full(len(cj), age0), zl)
                        log_cache[(jj, key_m, key0)] = (np.abs(Wl).mean(1), np.linalg.norm(Wl, axis=1))
                    abs_logH[sess_idx[jj]], l2_logH[sess_idx[jj]] = log_cache[(jj, key_m, key0)]
            for ri_m, rm in enumerate(e36s.READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = abs_H if rm == 'SAME' else absc_H
                l2_eval = l2_H if rm == 'SAME' else l2c_H
                for pi, pname in enumerate(policies):
                    scen, kind, tim = SPECS[pname]
                    if tim == 'logH1':
                        g = es.gain_of('session', ref, abs_logH, GR) if kind == 'session' else e32s.cos_gain(l2_logH)
                    elif kind == 'cos':
                        g = e32s.cos_gain(l2_eval)
                    else:
                        g = es.gain_of(kind, ref, ro_eval, GR)
                    Yg = Y_H * g
                    pr = Yg.argmax(1)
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
    return res


def simulate_last36r(task, model, seeds, write_times, dts, policies):
    """Arrays of the policies in `policies` (E3.6 policies first, then any of NEW_POLICIES), in that order. The E3.6
    policies come from e36_sim.simulate_last36 unchanged; the new ones from my pass. Returns (res, check): check is
    dict(ok, mismatching) for my Hs and HCNd against those of e36_sim (only when both are among the E3.6 policies)."""
    old = [p for p in policies if p not in NEW_POLICIES]
    new = [p for p in policies if p in NEW_POLICIES]
    assert list(policies) == old + new, 'the new policies come last'
    r36 = e36s.simulate_last36(task, model, seeds, write_times, dts, old)
    chk = [p for p in CHECK_POLICIES if p in old]
    rp = _pass(task, model, seeds, write_times, dts, chk + new)
    bad = [f'{p} {m}' for i, p in enumerate(chk) for m in KEYS if not np.array_equal(rp[m][:, :, i], r36[m][:, :, old.index(p)], equal_nan=True)]
    res = dict(r36)
    for m in KEYS:
        res[m] = np.concatenate([r36[m], rp[m][:, :, len(chk):]], axis=2)
    return res, dict(ok=not bad, mismatching=bad, checked=chk)
