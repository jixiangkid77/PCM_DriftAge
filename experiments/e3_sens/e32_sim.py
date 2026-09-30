"""E3.2 simulation engine (NumPy only): TEEN prototype calibration of the class vectors (part T) and the dynamic
weight-aligning / cosine-normalization policies (part W). Part O uses the E3 engine (e3_sim) unchanged.

simulate_last32() is e3_sim.simulate_last (E3 code, frozen) with three additions and nothing else changed:
  S2n / H2n   the newest/older grouping of E2 (e2_sim.gain_of 'newest', unchanged); e3_sim does not list it
  WAd / HWAd  dynamic weight aligning (Zhao et al., CVPR 2020, Eqs. 6-7, re-applied at every evaluation): the newest
              session's columns get gamma = mean L2 norm of the older columns / mean L2 norm of the newest columns of the
              weights read at the evaluation time; older columns keep gain 1
  CNd / HCNd  dynamic cosine normalization (Hou et al., CVPR 2019, re-applied at every evaluation): every column gets
              1 / (L2 norm of the column read at the evaluation time)
The new policies use the reads that E2/E3 already make (IND: the separate calibration read at the evaluation time,
stream CALREAD; SAME: the inference read, stream READ). No random draw is added, removed or reordered, so every
policy shared with E3 is bit-identical to e3_sim.simulate_last (checked by e32_selftest.py on synthetic data and, on
the real features, by the E2 regression check of e32_simulation.py).

TEEN (Wang et al., NeurIPS 2023; official code github.com/wangkiw/TEEN, commit 2ba5165, models/teen/Network.py,
MYNET.soft_calibration) is transcribed line by line in teen_calibrate(); see e32_config.json 'teen'.
"""
import numpy as np

import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs

DAY = e3s.DAY
CAL_DELAY = e3s.CAL_DELAY
READ_MODELS = e3s.READ_MODELS                     # ('IND', 'SAME')
METRICS = e3s.METRICS
POLICY_SPECS32 = dict(e3s.POLICY_SPECS)           # name: (scenario, grouping, timing)
POLICY_SPECS32.update({'S2n': ('S', 'newest', 'eval'), 'H2n': ('H', 'newest', 'eval'),
                       'WAd': ('S', 'wa', 'eval'), 'HWAd': ('H', 'wa', 'eval'),
                       'CNd': ('S', 'cos', 'eval'), 'HCNd': ('H', 'cos', 'eval')})
E2_POLICIES = ('S0', 'S1', 'S2n', 'S2', 'S2c', 'S3', 'H', 'H2n', 'Hs', 'Hc', 'F')   # policies E2 simulated (regression)
NEW_KINDS = ('wa', 'cos')


# ---------------------------------------------------------------- TEEN (part T)
def l2n_rows(X):
    """Row-wise L2 normalization (torch.nn.functional.normalize(p=2, dim=-1) for non-zero rows)."""
    return X / np.linalg.norm(X, axis=1, keepdims=True)


def softmax_rows(Z):
    """Row-wise softmax (torch.softmax(dim=1); the row maximum is subtracted for numerical stability)."""
    E = np.exp(Z - Z.max(axis=1, keepdims=True))
    return E / E.sum(axis=1, keepdims=True)


def teen_calibrate(P, sess, formula, weight, softmax_t):
    """TEEN soft calibration of every novel session against the base class vectors. Returns (P_new, W) with W the
    softmax weights of every novel class (rows in the order of the novel classes, columns = the base classes).

    Official code (Network.py, soft_calibration), line by line:
      base_protos = F.normalize(fc[:base_class])                      -> base = l2n_rows(P[sess == 0])
      cur_protos  = F.normalize(fc[session classes])                  -> cur  = l2n_rows(P[idx])
      weights = cur_protos @ base_protos.T * softmax_t                -> cur @ base.T * softmax_t
      norm_weights = softmax(weights, dim=1)                          -> w = softmax_rows(...)
      delta_protos = F.normalize(norm_weights @ base_protos)          -> l2n_rows(w @ base)
      updated = (1 - shift_weight) * cur + shift_weight * delta       -> formula 'code', weight = shift_weight
    Paper Eq. 7: c = alpha c + (1 - alpha) sum_e w_e c_e (no normalization of the sum) -> formula 'paper', weight = alpha.
    The result is normalized to unit norm (the memory stores unit-norm vectors; TEEN's inference is cosine). The base
    rows are returned unchanged (bit-identical)."""
    assert formula in ('code', 'paper'), formula
    P = np.asarray(P, dtype=np.float64)
    base = l2n_rows(P[sess == 0])
    out = P.copy()
    W = []
    for k in range(1, int(sess.max()) + 1):
        idx = np.where(sess == k)[0]
        cur = l2n_rows(P[idx])
        w = softmax_rows(cur @ base.T * softmax_t)
        mix = w @ base
        if formula == 'code':
            new = (1.0 - weight) * cur + weight * l2n_rows(mix)
        else:
            new = weight * cur + (1.0 - weight) * mix
        out[idx] = l2n_rows(new)
        W.append(w)
    return out, np.concatenate(W, axis=0)


def make_variant(task, variant, hp=None):
    """Task of a part-T variant: 'plain' returns the task itself; a TEEN variant replaces the novel class vectors."""
    if variant == 'plain':
        return task, None
    Pn, W = teen_calibrate(task['P'], task['sess'], hp['formula'], hp['weight'], hp['softmax_t'])
    return dict(P=Pn, sess=task['sess'], Q=task['Q'], L=task['L']), W


def clip_loss(P, sess):
    """Weights beyond the base maximum w_ref (clipped by the E1 mapping) and the relative norm each novel class vector loses
    by the clipping: 1 - ||clip(P_c, -w_ref, w_ref)|| / ||P_c||."""
    w_ref = np.abs(P[sess == 0]).max()
    Pn = P[sess > 0]
    loss = 1.0 - np.linalg.norm(np.clip(Pn, -w_ref, w_ref), axis=1) / np.linalg.norm(Pn, axis=1)
    return dict(n_weights_beyond_base_max=int((np.abs(Pn) > w_ref * (1 + 1e-9)).sum()), max_rel_norm_loss=float(loss.max()),
                mean_rel_norm_loss=float(loss.mean()))


def teen_checks(task_plain, task_var, W, tol_norm, tol_sum):
    """Validity checks of a TEEN variant (e32_config.json validity.teen_checks)."""
    sess = task_plain['sess']
    base_same = bool(np.array_equal(task_var['P'][sess == 0], task_plain['P'][sess == 0]))
    norm_dev = float(np.abs(np.linalg.norm(task_var['P'][sess > 0], axis=1) - 1.0).max())    # calibrated rows
    sum_dev = float(np.abs(W.sum(1) - 1.0).max())
    moved = np.linalg.norm(task_var['P'][sess > 0] - task_plain['P'][sess > 0], axis=1)
    cos_moved = (task_var['P'][sess > 0] * task_plain['P'][sess > 0]).sum(1)
    return dict(base_unchanged=base_same, max_unit_norm_dev=norm_dev, max_softmax_sum_dev=sum_dev,
                ok=bool(base_same and norm_dev <= tol_norm and sum_dev <= tol_sum),
                novel_shift_l2_mean=float(moved.mean()), novel_cos_to_plain_min=float(cos_moved.min()),
                novel_cos_to_plain_mean=float(cos_moved.mean()), softmax_max_weight_mean=float(W.max(1).mean()))


def static_identities(P, sess):
    """W0: class-vector norms and the static WA factor of every write (gamma_k = mean norm of sessions < k / mean norm of
    session k) on the class vectors that are programmed."""
    norms = np.linalg.norm(P, axis=1)
    K = int(sess.max())
    gam = np.array([norms[sess < k].mean() / norms[sess == k].mean() for k in range(1, K + 1)])
    return dict(max_norm_dev=float(np.abs(norms - 1.0).max()), max_static_wa_gamma_dev=float(np.abs(gam - 1.0).max()))


# ---------------------------------------------------------------- dynamic WA / cosine gains (part W)
def wa_gain(l2, new_cols):
    """Dynamic WA: gamma = mean L2 norm of the older columns / mean L2 norm of the newest columns, applied to the newest."""
    g = np.ones(len(l2))
    gamma = l2[~new_cols].mean() / l2[new_cols].mean()
    g[new_cols] = gamma
    return g, float(gamma)


def cos_gain(l2):
    """Dynamic cosine normalization: 1 / L2 norm of every column."""
    return 1.0 / l2


# ---------------------------------------------------------------- simulation after the last write
def simulate_last32(task, model, seeds, write_times, dts, policies, log=None):
    """e3_sim.simulate_last with the policies S2n/H2n, WAd/HWAd and CNd/HCNd (no floor mapping, no open loop).
    Returns res as e3_sim.simulate_last plus res['wa_gamma'] (seeds, read models, scenario S/H, offsets): the dynamic
    WA factor of the newest session (nan if the policy is not requested)."""
    K = len(write_times) - 1
    specs = [POLICY_SPECS32[p] for p in policies]
    assert not any(t in ('ol1', 'ol2', 'ol2t') for _, _, t in specs), 'open loop: use e3_sim.simulate_last'
    assert not any(s == 'F' and kd in NEW_KINDS for s, kd, _ in specs)
    need_H = any(s == 'H' for s, _, _ in specs)
    need_F = any(s == 'F' for s, _, _ in specs)
    need_cal = any(t == 's3' for _, _, t in specs)
    need_l2 = any(kd in NEW_KINDS for _, kd, _ in specs)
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
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, res['n_clipped'][si] = e3s.program(model, task, seed, None)
        res['min_target'][si] = float(arr.g_target.min())
        t_write = np.asarray(write_times, dtype=float)[sess]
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
        Yfp = Qk @ P[cols].T
        pred = Yfp.argmax(1)
        res['acc_nodrift'][si] = [(pred == Lk)[base_q].mean(), (pred == Lk)[novel_q].mean(), (pred == Lk).mean()]
        if need_cal:
            t_cal = write_times[k] + CAL_DELAY
            W_cal = arr.weights_at(cols, t_cal - t_write[cols], fs.rng_for(seed, es.STREAM_CAL, k).standard_normal((2, Ck, d)))
            abs_cal = np.abs(W_cal).mean(1)
        nb = sc > 0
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
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                abs_H = np.abs(W_H).mean(1)
                absc_H = absc_S.copy()
                if need_l2:
                    l2_H = np.linalg.norm(W_H, axis=1)
                    l2c_H = l2c_S.copy()
                if nb.any():
                    Wc_Hn = arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]), zc[:, nb])
                    absc_H[nb] = np.abs(Wc_Hn).mean(1)
                    if need_l2:
                        l2c_H[nb] = np.linalg.norm(Wc_Hn, axis=1)
            if need_F:
                W_F = arr.weights_at(cols, np.full(Ck, float(dt)), z)
                Y_F = Qk @ W_F.T
                abs_F = np.abs(W_F).mean(1)
                absc_F = np.abs(arr.weights_at(cols, np.full(Ck, float(dt)), zc)).mean(1)
            for ri_m, rm in enumerate(READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = ({'S': abs_S, 'H': abs_H, 'F': abs_F} if rm == 'SAME' else {'S': absc_S, 'H': absc_H, 'F': absc_F})
                l2_eval = ({'S': l2_S, 'H': l2_H} if rm == 'SAME' else {'S': l2c_S, 'H': l2c_H})
                preds = {}
                for pi, (pname, (scen, kind, tim)) in enumerate(zip(policies, specs)):
                    Y = Y_S if scen == 'S' else (Y_H if scen == 'H' else Y_F)
                    if kind is None:
                        g = None
                    elif kind == 'wa':
                        g, gamma = wa_gain(l2_eval[scen], new_cols)
                        res['wa_gamma'][si, ri_m, 0 if scen == 'S' else 1, j] = gamma
                    elif kind == 'cos':
                        g = cos_gain(l2_eval[scen])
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
