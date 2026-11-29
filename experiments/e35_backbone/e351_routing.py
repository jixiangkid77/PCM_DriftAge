"""E3.5.1: where the queries go (the routing of E7.1 on the episodes), for S1, H, S2 and the software classifier.

e36_sim.simulate_last36 forms the predictions of every policy but keeps only accuracies and shares. I recompute the
predictions of the IND read model at one evaluation offset for S1, H and S2 with exactly the reads of that function:
the same array (e3_sim.program, same streams), the same reference read (STREAM_REF), the evaluation read
(STREAM_READ, session K, offset index j), the calibration read (STREAM_CALREAD), the simultaneous-write read of H, and
the gain expressions of e2_sim.gain_of. The array model is deterministic given its draws, so nothing else is needed.
In every episode and device every derived accuracy and share that simulate_last36 stores (acc_base, acc_novel,
acc_all, acc_sess, capture, old_to_new, to_younger at that offset, IND) is recomputed from my predictions with the
engine's own expressions and must be equal bit for bit, the software predictions must give acc_nodrift, and two
identities tie the routing shares to the engine (base_into[newest] = capture; the query-weighted base and older parts
into the newest session = old_to_new). If any value differs the driver stops. The predictions themselves are compared
with the engine's own predictions (captured from simulate_last36) in e351_selftest.py, check 8.

Routing, per device (query groups: base = session 0, older = novel sessions 1..K-1, newest = session K):
  novel_to_base   share of all novel queries predicted into a base class (the "84.8 % of novel queries classified as
                  base" of the E3.5 review)
  newest_wrong    share of the newest-session queries that are wrong and predicted into a base class, an older novel
                  session or another class of the newest session (e71_sim errors, the same expression)
  older_into      share of the older-novel queries predicted into a base class, an older novel session, the newest
                  session (sums to 1)
  base_into       the same for the base queries
"""
import numpy as np

import e3_sim as e3s                # noqa: E402  (the import paths are set by the importing driver)
import e36_sim as e36s
import e2_sim as es
import fscil_sim as fs

ROUTE_POLICIES = ('SW', 'S1', 'H', 'S2')      # SW: the class vectors without PCM (software)
GROUPS = ('base', 'older', 'newest')
CHECK_METRICS = ('acc_base', 'acc_novel', 'acc_all', 'capture', 'old_to_new', 'to_younger')


def predictions(task, model, seed, write_times, dts, j, policies=('S1', 'H', 'S2')):
    """predictions of the IND read model at offset index j (simulate_last36 with col_step_s = 0), and the software ones."""
    K = len(write_times) - 1
    fs.check_task(task)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    assert int(sess.max()) == K
    C, d = P.shape
    arr, _ = e3s.program(model, task, seed, None)
    t_write = np.asarray(write_times, dtype=float)[sess] - e36s.column_offsets(sess, 0.0)
    W_ref = arr.weights_at(np.arange(C), np.full(C, e36s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
    ref_ind = np.abs(W_ref).mean(1)
    blocks = es.block_ids(sess)
    qsess = sess[L]
    k = K
    cols = np.where(sess <= k)[0]
    Ck = len(cols)
    qm = qsess <= k
    Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
    sc = sess[cols]
    GR = es.groupings(sc, k, blocks[cols])
    nb = sc > 0
    out = {'SW': (Qk @ P[cols].T).argmax(1)}
    t_eval = write_times[k] + dts[j]
    z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
    W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
    Y_S = Qk @ W_S.T
    zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
    absc_S = np.abs(arr.weights_at(cols, t_eval - t_write[cols], zc)).mean(1)
    off = e36s.column_offsets(sess, 0.0)
    W_H = arr.weights_at(cols, t_eval - write_times[0] + off[cols], z)
    Y_H = Y_S.copy()
    absc_H = absc_S.copy()
    if nb.any():
        Y_H[:, nb] = Qk @ W_H[nb].T
        Wc_Hn = arr.weights_at(cols[nb], t_eval - write_times[0] + off[cols[nb]], zc[:, nb])
        absc_H[nb] = np.abs(Wc_Hn).mean(1)
    ref = ref_ind[cols]
    for p in policies:
        scen, kind, tim = e36s.POLICY_SPECS36[p]
        assert scen in ('S', 'H') and tim == 'eval' and kind in ('global', 'session'), f'{p}: not a policy of this function'
        Y, ro = (Y_S, absc_S) if scen == 'S' else (Y_H, absc_H)
        out[p] = (Y * es.gain_of(kind, ref, ro, GR)).argmax(1)
    return out, dict(Lk=Lk, qs=qs, sc=sc, K=k)


def engine_metrics(pr, info):
    """the accuracies and shares of simulate_last36 from predictions, with its expressions."""
    Lk, qs, sc, k = info['Lk'], info['qs'], info['sc'], info['K']
    ok = pr == Lk
    sp = sc[pr]
    base_q, novel_q, old_q = qs == 0, qs >= 1, qs < k
    n_q_sess = np.bincount(qs, minlength=k + 1).astype(float)
    into_new = (sc == k)[pr]
    return dict(acc_base=ok[base_q].mean(), acc_all=ok.mean(), acc_sess=np.bincount(qs, weights=ok, minlength=k + 1) / n_q_sess,
                acc_novel=ok[novel_q].mean(), capture=into_new[base_q].mean(), old_to_new=into_new[old_q].mean(),
                to_younger=(sp > qs)[old_q].mean(), software=[ok[base_q].mean(), ok[novel_q].mean(), ok.mean()])


def routing(pr, info):
    Lk, qs, sc, k = info['Lk'], info['qs'], info['sc'], info['K']
    sp = sc[pr]
    pg = np.where(sp == 0, 0, np.where(sp < k, 1, 2))
    qg = np.where(qs == 0, 0, np.where(qs < k, 1, 2))
    into = np.array([[(pg[qg == a] == b).mean() for b in range(3)] for a in range(3)])
    newest = qs == k
    wrong = (pr != Lk)[newest]
    spn = sp[newest]
    return dict(novel_to_base=float((sp == 0)[qs >= 1].mean()),
                newest_wrong=np.array([(wrong & (spn == 0)).mean(), (wrong & (spn > 0) & (spn < k)).mean(), (wrong & (spn == k)).mean()]),
                older_into=into[1], base_into=into[0])


def route_seeds(task, model, seeds, write_times, dts, j, res=None, read_index=None, pol_index=None):
    """routing arrays over the devices `seeds`: novel_to_base (S, 4), newest_wrong, older_into, base_into (S, 4, 3).
    With res (the arrays of simulate_last36 on the same task and devices) every recomputed metric is compared with the
    engine; the list of differences is returned (empty = identical)."""
    nS, nP = len(seeds), len(ROUTE_POLICIES)
    out = dict(novel_to_base=np.full((nS, nP), np.nan), newest_wrong=np.full((nS, nP, 3), np.nan),
               older_into=np.full((nS, nP, 3), np.nan), base_into=np.full((nS, nP, 3), np.nan))
    bad = []
    for si, seed in enumerate(seeds):
        prs, info = predictions(task, model, seed, write_times, dts, j)
        for pi, p in enumerate(ROUTE_POLICIES):
            r = routing(prs[p], info)
            out['novel_to_base'][si, pi] = r['novel_to_base']
            for key in ('newest_wrong', 'older_into', 'base_into'):
                out[key][si, pi] = r[key]
            if res is None:
                continue
            em = engine_metrics(prs[p], info)
            if p == 'SW':
                if not np.array_equal(np.asarray(em['software']), res['acc_nodrift'][si]):
                    bad.append(f'seed {seed} SW acc_nodrift')
                continue
            pj = pol_index[p]
            # two identities that tie the routing shares to the engine's own shares into the newest session
            qs, k = info['qs'], info['K']
            n0, n_o = float((qs == 0).sum()), float(((qs >= 1) & (qs < k)).sum())
            cap, o2n = res['capture'][si, read_index, pj, j], res['old_to_new'][si, read_index, pj, j]
            if abs(r['base_into'][2] - cap) > 1e-12 or abs((n0 * cap + n_o * r['older_into'][2]) / (n0 + n_o) - o2n) > 1e-12:
                bad.append(f'seed {seed} {p} routing identities')
            for mname in CHECK_METRICS:
                if not em[mname] == res[mname][si, read_index, pj, j]:
                    bad.append(f'seed {seed} {p} {mname}')
            if not np.array_equal(em['acc_sess'], res['acc_sess'][si, read_index, pj, j]):
                bad.append(f'seed {seed} {p} acc_sess')
    return out, bad
