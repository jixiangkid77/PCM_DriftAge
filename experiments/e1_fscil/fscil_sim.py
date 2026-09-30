"""Staggered-programming simulation of a PCM explicit memory (shared by E0.4 and E1.2).

One crossbar array stores one class vector per column. Session 0 (base classes) is written at
write_times[0]; session k (k = 1..K) at write_times[k]. Every column drifts from its own write time.
At each evaluation event (session k, offset dt after the k-th write) the same drifted conductances are
read with different gain vectors (compensation policies), so all policies see identical devices.

Scenarios (same devices, same random draws, only the write times differ):
  staggered : column c written at write_times[sess[c]]          -> policies S0, S1, S2, S2c, S3
  H         : every column written at write_times[0] (day 0)    -> policies H (global GDC), Hc (per column)
  F         : every present column rewritten at write_times[k]  -> policy F (global GDC)
Policies (gain applied to each column's output):
  S0  none
  S1  one global factor  ref / readout, recalibrated at evaluation time (aihwkit GlobalDriftCompensation)
  S2  one factor per write session, recalibrated at evaluation time
  S2c one factor per column, recalibrated at evaluation time (aihwkit PerColumnDriftCompensation)
  S3  one factor per write session, measured once 60 s after the newest write and then held
readout = mean |w| over the group's weights (aihwkit readout with one-hot inputs);
ref = mean |w| of the same weights right after programming (aihwkit init_baseline).
"""
import numpy as np
from pcm_model import DifferentialArray

DAY = 86400.0
POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hc', 'F']
METRICS = ['acc_base', 'acc_novel', 'acc_all', 'capture', 'old_to_new']
CAL_DELAY = 60.0                                   # S3: one-shot calibration 60 s after the newest write
STREAM_PROG, STREAM_NU, STREAM_READ, STREAM_CAL = 1, 2, 3, 4


def rng_for(seed, stream, a=0, b=0):
    """Independent random stream per (seed, purpose, event), independent of evaluation order.
    The entropy always has exactly 4 words (SeedSequence pads shorter entropy with zeros, so
    variable-length tags could alias)."""
    return np.random.default_rng(np.random.SeedSequence([int(seed), int(stream), int(a), int(b)]))


def check_task(task):
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    assert P.ndim == 2 and Q.ndim == 2 and P.shape[1] == Q.shape[1]
    assert np.all(np.diff(sess) >= 0), 'classes must be ordered by session'
    assert np.allclose(np.linalg.norm(P, axis=1), 1.0), 'class vectors must be unit norm'
    assert L.min() >= 0 and L.max() < P.shape[0]


def _group_factor(ref_abs, now_abs, groups, n_groups):
    """per-group ratio of mean |w| (equal column length, so column means can be averaged)."""
    num = np.bincount(groups, weights=ref_abs, minlength=n_groups)
    den = np.bincount(groups, weights=now_abs, minlength=n_groups)
    return num / np.maximum(den, 1e-12)


def _margins(Y, labels):
    """score of the true class minus the best other score (per query)."""
    idx = np.arange(len(labels))
    true = Y[idx, labels]
    Y2 = Y.copy()
    Y2[idx, labels] = -np.inf
    return true - Y2.max(1)


def simulate(task_for_seed, model, seeds, write_times, dts, primary=None, keep_margins=True, log=print,
             w_ref_mode='base'):
    """Run all seeds. task_for_seed(seed) -> dict(P, sess, Q, L). Returns a dict of numpy arrays.

    primary = (k, j): evaluation event at which margins and the session-to-session prediction matrix
    are stored (defaults to the last session and dt index 0).
    w_ref_mode = 'base': one weight-to-conductance scale for the whole array, fixed at the base write (E1);
                 'per_session': each session's columns mapped with their own max |w| (E0.3 part D only).
    """
    K = len(write_times) - 1
    nS, nP, nJ = len(seeds), len(POLICIES), len(dts)
    if primary is None:
        primary = (K, 0)
    res = {m: np.full((nS, nP, K + 1, nJ), np.nan) for m in METRICS}
    res['gain_group'] = np.full((nS, K + 1, nJ, K + 1), np.nan)        # staggered, raw gain per session group
    res['gain_group_s3'] = np.full((nS, K + 1, nJ, K + 1), np.nan)     # after the S3 one-shot factors
    res['gain_group_h'] = np.full((nS, K + 1, nJ, K + 1), np.nan)      # H scenario, raw gain per group
    res['s0_s1_pred_mismatch'] = np.zeros(nS, dtype=np.int64)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['acc_nodrift'] = np.full((nS, K + 1, 3), np.nan)               # software, no PCM: base, novel, all
    extras = {'margin_S1': [], 'margin_H': [], 'margin_labels': [], 'margin_classes': [], 'predmat_S1': [], 'predmat_H': []}
    for si, seed in enumerate(seeds):
        task = task_for_seed(seed)
        check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        C, d = P.shape
        if w_ref_mode == 'base':
            w_ref = np.abs(P[sess == 0]).max()                     # scale fixed at the base write
        else:
            w_ref = np.array([np.abs(P[sess == s]).max() for s in sess])
        arr = DifferentialArray(model, C, d, w_ref,
                                rng_for(seed, STREAM_PROG).standard_normal((2, C, d)),
                                rng_for(seed, STREAM_NU).standard_normal((2, C, d)))
        res['n_clipped'][si] = arr.program_columns(np.arange(C), P)
        t_write = np.asarray(write_times, dtype=float)[sess]
        W_prog = arr.programmed_weights(np.arange(C))
        ref_abs = np.abs(W_prog).mean(1)                           # per-column reference (programming)
        qsess = sess[L]
        for k in range(K + 1):
            cols = np.where(sess <= k)[0]
            Ck = len(cols)
            qm = qsess <= k
            Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
            base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
            new_cols = sess[cols] == k
            groups = sess[cols]
            Yfp = Qk @ P[cols].T
            pred = Yfp.argmax(1)
            res['acc_nodrift'][si, k] = [(pred == Lk)[base_q].mean(),
                                         (pred == Lk)[novel_q].mean() if novel_q.any() else np.nan,
                                         (pred == Lk).mean()]
            # S3: one-shot calibration of every session group 60 s after the k-th write, then held
            t_cal = write_times[k] + CAL_DELAY
            W_cal = arr.weights_at(cols, t_cal - t_write[cols],
                                   rng_for(seed, STREAM_CAL, k).standard_normal((2, Ck, d)))
            f_once = _group_factor(ref_abs[cols], np.abs(W_cal).mean(1), groups, k + 1)
            for j, dt in enumerate(dts):
                t_eval = write_times[k] + dt
                z = rng_for(seed, STREAM_READ, k, j).standard_normal((2, Ck, d))
                W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                W_F = arr.weights_at(cols, np.full(Ck, float(dt)), z)
                Y_S = Qk @ W_S.T
                Y_H = Y_S.copy()
                nb = sess[cols] > 0                                  # base columns are identical in S and H
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                Y_F = Qk @ W_F.T
                abs_S, abs_H, abs_F = np.abs(W_S).mean(1), np.abs(W_H).mean(1), np.abs(W_F).mean(1)
                r = ref_abs[cols]
                g_group = _group_factor(r, abs_S, groups, k + 1)     # per-group compensation factor
                gains = {
                    'S0': (Y_S, None),
                    'S1': (Y_S, r.mean() / abs_S.mean()),
                    'S2': (Y_S, g_group[groups]),
                    'S2c': (Y_S, r / abs_S),
                    'S3': (Y_S, f_once[groups]),
                    'H': (Y_H, r.mean() / abs_H.mean()),
                    'Hc': (Y_H, r / abs_H),
                    'F': (Y_F, r.mean() / abs_F.mean()),
                }
                preds = {}
                for pi, pol in enumerate(POLICIES):
                    Y, g = gains[pol]
                    Yg = Y if g is None else Y * g
                    pr = Yg.argmax(1)
                    preds[pol] = pr
                    ok = pr == Lk
                    res['acc_base'][si, pi, k, j] = ok[base_q].mean()
                    res['acc_all'][si, pi, k, j] = ok.mean()
                    if k >= 1:
                        res['acc_novel'][si, pi, k, j] = ok[novel_q].mean()
                        into_new = new_cols[pr]
                        res['capture'][si, pi, k, j] = into_new[base_q].mean()
                        res['old_to_new'][si, pi, k, j] = into_new[old_q].mean()
                    if (k, j) == primary and pol in ('S1', 'H'):
                        extras['predmat_' + pol].append(
                            np.array([[np.mean(sess[cols][pr[qs == a]] == b) for b in range(k + 1)]
                                      for a in range(k + 1)]))
                        if keep_margins:
                            extras['margin_' + pol].append(_margins(Yg, Lk).astype(np.float32))
                if (k, j) == primary and keep_margins:
                    extras['margin_labels'].append(qs.astype(np.int16))        # session of each query
                    extras['margin_classes'].append(Lk.astype(np.int16))       # class of each query
                res['s0_s1_pred_mismatch'][si] += int((preds['S0'] != preds['S1']).sum())
                res['gain_group'][si, k, j, :k + 1] = 1.0 / g_group
                res['gain_group_s3'][si, k, j, :k + 1] = f_once / g_group
                res['gain_group_h'][si, k, j, :k + 1] = 1.0 / _group_factor(r, abs_H, groups, k + 1)
        log(f'  seed {seed}: done (clipped devices: {res["n_clipped"][si]})')
    for key in ('predmat_S1', 'predmat_H'):
        res[key] = np.stack(extras[key])
    if keep_margins:
        for key in ('margin_S1', 'margin_H', 'margin_labels', 'margin_classes'):
            res[key] = np.stack(extras[key])
    return res


def semi_analytic_gain_ratio(model, P, sess, write_times, k, dts):
    """Expected gain of session k's columns divided by the base columns' gain, dt after the k-th write.
    Active device of each weight, conductance-weighted, E[a^-nu] over the nu distribution; no read noise."""
    w_ref = np.abs(P[sess == 0]).max()
    g = np.abs(P) * (model.g_max / w_ref)
    g = np.minimum(g, model.g_max)
    out = []
    for dt in dts:
        t_base = write_times[k] + dt - write_times[0]
        f_base = model.mean_drift_factor(g[sess == 0], t_base)
        f_new = model.mean_drift_factor(g[sess == k], dt)
        gb = (g[sess == 0] * f_base).sum() / g[sess == 0].sum()
        gn = (g[sess == k] * f_new).sum() / g[sess == k].sum()
        out.append(gn / gb)
    return np.array(out)


def summarize(res, seeds, policies=POLICIES):
    """mean and standard error over seeds for every metric."""
    n = len(seeds)
    out = {}
    for m in METRICS:
        v = res[m] * 100
        out[m] = (np.nanmean(v, 0), np.nanstd(v, 0, ddof=1) / np.sqrt(n) if n > 1 else np.zeros_like(v[0]))
    return out
