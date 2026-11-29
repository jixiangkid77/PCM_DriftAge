"""E7.1 engine (NumPy only): what is left of the newest-session error of session-wise recalibration when the gain of
every session is the one its true-class scores ask for.

E7 found that on the CEC CIFAR-100 features (d = 64) the not realizable gain 'score' (one gain per session, from the
true-class scores themselves) still leaves the newest session below its simultaneous-write control with the Hermes
model and with L2 + PCMLike, while on miniImageNet and C-FSCIL (d = 512) it does not. One gain per session cannot
correct anything that differs between the columns of one session. This engine adds gains per column and
diagnostics of the scores, and runs device-model variants that switch off one part of the exponent model.

Estimators (reference = separate read 60 s after the write, current = separate calibration read, read model IND)
  abs       mean |w| per session (S2 / Hs)
  proj      sum(w_ref * w_ref) / sum(w_ref * w_now) per session                       (as E7)
  score     mean true-class score of the session, reference read / calibration read  (as E7, not realizable)
  col       mean |w| per column (S2c / Hc)
  colproj   proj per column; needs the reference read of every weight to be stored
  colscore  score per column (mean true-class score of the test queries of that class), not realizable
  rms, cnd  as E7 (root mean square of w per session; 1 / L2 norm per column)
  colrms    rms per column (against the reference read of the column)
  score0, colscore0  score and colscore from reads without read noise (reference and current): the gains the scores
            ask for when the calibration read itself adds no error
Diagnostics, staggered (S) and simultaneous (H), at every offset, with the gains of 'score' and of 'colscore'
  spread    standard deviation over the columns of a session of the per-column score gain divided by its session
            mean: the part of the drift that one gain per session cannot correct
  cosine    mean over the columns of a session of cos(w at the calibration read, w at the reference read)
  margin    mean over the newest-session queries of the true-class score minus the largest other score, in % of the
            mean newest true-class score at the reference read
  impostor  sd of the scores of the newest columns for the queries of other classes, same unit
  spread0   as spread with the noise-free gains score0 / colscore0
  errors    where the wrong newest-session queries go: base, older novel sessions, other newest classes
Device-model variants: 'model' as is; 'mu_const' mean exponent independent of the conductance, spread as is (E3 part
M variant 2); 'g_indep' mean and spread both independent of the conductance; 'sig0' mean as is, spread 0 (E3 part M
variant 3); 'nu_const' one exponent for every device (variant 4); 'rn0' no read noise (variant 5).
With the model as is, abs, proj, score, col, rms and cnd reproduce the E7 engine bit for bit on the same seeds.
"""
import numpy as np

import e7_sim as s7                 # first: it sets up the import paths
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs
import e32_sim as e32s

CAL_DELAY = s7.CAL_DELAY
ESTIMATORS = ('abs', 'proj', 'score', 'col', 'colproj', 'colscore', 'rms', 'cnd', 'colrms', 'score0', 'colscore0')
SCENARIOS = ('S', 'H')
METRICS = s7.METRICS
DIAG_GAINS = ('score', 'colscore', 'score0', 'colscore0')


def weighted_mean_sig(model, task):
    """|w|-weighted mean of the model's exponent spread over the active-device targets (as e3_sim.weighted_mean_mu)."""
    P, sess = task['P'], task['sess']
    w_ref = np.abs(P[sess == 0]).max()
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max).ravel()
    _, sig = model.nu_params(g)
    return float((g * sig).sum() / g.sum())


def model_variant(name, params, kind, task):
    """Device model of a variant; returns (model, constants used). As in E3 part M a constant replaces the value of
    every device, the reset devices (target 0) included."""
    base = e3s.make_model(name, params)
    if kind == 'model':
        return base, {}
    if kind == 'mu_const':
        mu = e3s.weighted_mean_mu(base, task)
        return e3s.make_model(name, params, mu=mu), dict(mu=mu)
    if kind == 'g_indep':                   # mean and spread of the exponent both independent of the conductance
        mu, sig = e3s.weighted_mean_mu(base, task), weighted_mean_sig(base, task)
        return e3s.make_model(name, params, mu=mu, sig=sig), dict(mu=mu, sig=sig)
    if kind == 'sig0':
        return e3s.make_model(name, params, sig=0.0), dict(sig=0.0)
    if kind == 'nu_const':                  # one exponent for every device: the positive control
        mu = e3s.weighted_mean_mu(base, task)
        return e3s.make_model(name, params, mu=mu, sig=0.0), dict(mu=mu, sig=0.0)
    if kind == 'rn0':
        return e3s.make_model(name, params, read_noise_scale=0.0), dict(read_noise_scale=0.0)
    raise ValueError(kind)


def column_exponents(model, task):
    """No random numbers: per column, the w**2-weighted and the |w|-weighted mean of the model's mean drift exponent over
    the active devices. Their spread over the columns of a session is what one gain per session cannot follow."""
    P, sess = task['P'], task['sess']
    w_ref = np.abs(P[sess == 0]).max()
    g = np.minimum(np.abs(P) / w_ref, 1.0) * model.g_max
    mu, _ = model.nu_params(g)
    mu = np.where(g > 0, mu, 0.0)
    return dict(sq=(g * g * mu).sum(1) / (g * g).sum(1), abs=(g * mu).sum(1) / g.sum(1))


def simulate(task, model, seeds, write_times, dts, log=None):
    """Returns res with
      res[metric][seed, scenario, estimator, offset]
      res['acc_sess'][seed, scenario, estimator, offset, session]
      res['spread'|'cosine'][seed, scenario, offset, session]
      res['margin'][seed, scenario, diag gain, offset]; res['errors'][seed, scenario, diag gain, offset, 3]"""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    fs.check_task(task)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    C, d = P.shape
    assert int(sess.max()) == K
    qs = sess[L]
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    n_sess_q = np.bincount(qs, minlength=K + 1).astype(float)
    n_col_q = np.bincount(L, minlength=C).astype(float)
    assert n_col_q.min() > 0, 'every class needs test queries'
    nS, nE, nJ = len(seeds), len(ESTIMATORS), len(dts)
    res = {m: np.full((nS, 2, nE, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, 2, nE, nJ, K + 1), np.nan)
    res['spread'] = np.full((nS, 2, nJ, K + 1), np.nan)
    res['spread0'] = np.full((nS, 2, nJ, K + 1), np.nan)
    res['impostor'] = np.full((nS, 2, nJ), np.nan)
    res['cosine'] = np.full((nS, 2, nJ, K + 1), np.nan)
    res['margin'] = np.full((nS, 2, len(DIAG_GAINS), nJ), np.nan)
    res['errors'] = np.full((nS, 2, len(DIAG_GAINS), nJ, 3), np.nan)
    w_ref = np.abs(P[sess == 0]).max()
    newest_q = qs == K
    for si, seed in enumerate(seeds):
        arr, _ = s7.program(model, task, seed, w_ref)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_abs = np.abs(Wref).mean(1)
        ref_sq_c = (Wref * Wref).sum(1)
        ref_true_c = np.bincount(L, weights=(Q * Wref[L]).sum(1), minlength=C)
        ref_sq = s7.session_sum(ref_sq_c, sess, K + 1)
        ref_true = s7.session_sum((Q * Wref[L]).sum(1), qs, K + 1)       # summed as in e7_sim (bit-identical)
        Z0 = np.zeros((2, C, d))                                           # reads without read noise (score0, colscore0)
        Wref0 = arr.weights_at(cols, np.full(C, CAL_DELAY), Z0)
        rt0 = (Q * Wref0[L]).sum(1)
        ref_true0, ref_true0_c = s7.session_sum(rt0, qs, K + 1), np.bincount(L, weights=rt0, minlength=C)
        newest_cols = sess == K
        true_ref_newest = ref_true[K] / n_sess_q[K]
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0])}
            for sci, s in enumerate(SCENARIOS):
                W = arr.weights_at(cols, age[s], z)
                Wc = arr.weights_at(cols, age[s], zc)
                cur_abs = np.abs(Wc).mean(1)
                cross_c = (Wref * Wc).sum(1)
                tq = (Q * Wc[L]).sum(1)
                true_c = np.bincount(L, weights=tq, minlength=C)
                g = {'abs': es.gain_of('session', ref_abs, cur_abs, GR),
                     'proj': (ref_sq / s7.session_sum((Wref * Wc).sum(1), sess, K + 1))[sess],
                     'score': (ref_true / s7.session_sum(tq, qs, K + 1))[sess],
                     'col': es.gain_of('column', ref_abs, cur_abs, GR),
                     'colproj': ref_sq_c / cross_c,
                     'colscore': ref_true_c / true_c,
                     'rms': np.sqrt(ref_sq / s7.session_sum((Wc * Wc).sum(1), sess, K + 1))[sess],       # E7 definition
                     'cnd': e32s.cos_gain(np.linalg.norm(Wc, axis=1)),                                    # E7 definition
                     'colrms': np.sqrt(ref_sq_c / (Wc * Wc).sum(1))}
                tq0 = (Q * arr.weights_at(cols, age[s], Z0)[L]).sum(1)
                g['score0'] = (ref_true0 / s7.session_sum(tq0, qs, K + 1))[sess]
                g['colscore0'] = ref_true0_c / np.bincount(L, weights=tq0, minlength=C)
                Y = Q @ W.T
                for ei, e in enumerate(ESTIMATORS):
                    Yg = Y * g[e]
                    res_m = s7.metrics_of(Yg, L, qs, sess, K)
                    for mi, m in enumerate(METRICS):
                        res[m][si, sci, ei, j] = res_m[mi]
                    res['acc_sess'][si, sci, ei, j] = np.bincount(qs, weights=(Yg.argmax(1) == L), minlength=K + 1) / n_sess_q
                rel, rel0 = g['colscore'] / g['score'], g['colscore0'] / g['score0']
                for k in range(K + 1):
                    m_ = sess == k
                    res['spread'][si, sci, j, k] = rel[m_].std(ddof=1)
                    res['spread0'][si, sci, j, k] = rel0[m_].std(ddof=1)
                    num = (Wc[m_] * Wref[m_]).sum(1)
                    res['cosine'][si, sci, j, k] = (num / (np.linalg.norm(Wc[m_], axis=1) * np.linalg.norm(Wref[m_], axis=1))).mean()
                # impostor scores of the newest columns: sd over the queries of other classes / mean true-class score
                # at the reference read (score gain applied), in %
                Yn = (Y * g['score'])[:, newest_cols]
                other = L[:, None] != np.where(newest_cols)[0][None, :]
                res['impostor'][si, sci, j] = Yn[other].std() / true_ref_newest * 100.0
                for gi, gname in enumerate(DIAG_GAINS):
                    Yg = (Y * g[gname])[newest_q]
                    Ln = L[newest_q]
                    true = Yg[np.arange(len(Ln)), Ln]
                    Yo = Yg.copy()
                    Yo[np.arange(len(Ln)), Ln] = -np.inf
                    res['margin'][si, sci, gi, j] = (true - Yo.max(1)).mean() / true_ref_newest * 100.0    # % of the reference true score
                    pr = Yg.argmax(1)
                    wrong = pr != Ln
                    sp = sess[pr]
                    res['errors'][si, sci, gi, j] = [(wrong & (sp == 0)).mean(), (wrong & (sp > 0) & (sp < K)).mean(), (wrong & (sp == K)).mean()]
        if log is not None:
            log(f'  seed {seed}: done')
    return res
