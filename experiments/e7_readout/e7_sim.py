"""E7 engine (NumPy only): the calibration read as an estimator of the drift that the scores see.

Session-wise recalibration (S2) multiplies the scores of every write session by reference read-out / current
read-out, and the read-out is the mean |w| of the session. The true-class score is a sum of x * w with x close to
the direction of w, so it decays like a w**2-weighted mean of the device drift factors, while the mean |w| is a
|w|-weighted mean. Small conductances drift faster in the device models, so the two means differ and S2 leaves a
small error that depends on the age of a session. This engine evaluates other read-outs, class vectors with one
conductance level, and other weight-to-conductance mappings on the same arrays and random streams as E3.6.

Estimators (one gain per write session unless noted; reference = separate read 60 s after the write, current =
separate calibration read at the evaluation, read model IND)
  abs      mean |w|                                   (S2 / Hs; with one gain for the array: S1 / H / F)
  rms      root mean square of w (a w**2-weighted mean of the squared drift factor: it also responds to the spread of
           the exponents and to read noise, so it is not a test of the weighting alone)
  proj     sum(w_ref * w_ref) / sum(w_ref * w_now); needs the reference read of every weight to be stored
  col      mean |w| of every column                   (S2c / Hc, one gain per column)
  cns      1 / (mean L2 norm of the columns of the session), no reference   (CNs / HCNs of E3.3)
  cnd      1 / (L2 norm of every column), no reference                      (CNd / HCNd, one gain per column)
  ref50    one reference column per session, written with the session, every device at 0.5 g_max
  refmean  the same with every device at the mean active target conductance of the session (the exponent at the
           mean conductance is not the mean exponent, and at a low level the reset-device read noise is large)
  split2   two gains per session (conductance-dependent grouping): the devices at or above the median written |w| of
           the session and those below it, each group with its own mean |w| gain; two columns per class in hardware.
           Its reported gain is the gain on the projection onto the reference read. On a converter each of the two
           columns is converted on its own (output-noise variance doubled, two roundings); an analog weighted sum
           before one conversion is not simulated
  abs_ol   abs times a second correction term computed open loop from the targets and the nominal device model (the
           ratio of the w**2-weighted to the |w|-weighted mean drift factor, analytic_gains); no constant is fitted
  score    not realizable: mean true-class score of the test queries of the session at the reference read divided by
           the same mean at the calibration read (the separate read of every estimator). It is the gain that the
           true-class scores ask for, up to the read noise of that read
Variants of what is written
  mapping  'max' (largest |w| of the base class vectors -> g_max, E1-E9) or a percentile of the |w| of the base
           class vectors -> g_max (larger weights are clipped at g_max)
  binary   class vectors replaced by their signs (unit norm), every active device at one level (fraction of g_max)
Score paths: 'ideal', or the converters 'A' / 'B' of e8_sim (same noise streams as E8).

With mapping 'max', plain class vectors and the ideal score path the predictions of abs, col, cns, cnd and of the
one-gain policies are those of e36_sim.simulate_last36 (checked against the E3.6 / E3.5 result files).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E3_DIR = os.path.normpath(os.path.join(HERE, '..', 'e3_sens'))
E8_DIR = os.path.normpath(os.path.join(HERE, '..', 'e8_periph'))
for p in (E3_DIR, E8_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)
import e3_sim as e3s                # noqa: E402  first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es                 # noqa: E402
import fscil_sim as fs              # noqa: E402
import e32_sim as e32s              # noqa: E402
import e33_sim as e33s              # noqa: E402
import e8_sim as e8s                # noqa: E402
from pcm_model import DifferentialArray   # noqa: E402

CAL_DELAY = e3s.CAL_DELAY
STREAM_RC = 80                      # reference columns: 80 + 4 * level index + (0 programming, 1 exponent, 2 reference read, 3 current read)
STREAM_SPLIT = 90                   # converter noise of the second column of split2 (part P)
ESTIMATORS = ('global', 'abs', 'rms', 'proj', 'col', 'cns', 'cnd', 'ref50', 'refmean', 'split2', 'abs_ol', 'score')
SCENARIOS = ('S', 'H')
METRICS = ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger', 'old_novel', 'newest')
REF_LEVELS = ('ref50', 'refmean')


def prepare(task, variant):
    """Class vectors and weight scale of a variant: returns (task to be written, w_ref).
    variant: dict(mapping='max' or a percentile such as 99.9, binary=None or the level as a fraction of g_max)."""
    P, sess = task['P'], task['sess']
    if variant.get('binary') is not None:
        S = np.sign(P)
        Pb = S / np.linalg.norm(S, axis=1, keepdims=True)
        assert variant.get('mapping', 'max') == 'max', 'binary class vectors use one level, no percentile mapping'
        # every non-zero entry of a base class vector has the size 1 / sqrt(number of non-zero entries); I map the
        # largest of them to the level, so that vectors with fewer zeros sit slightly below it
        w_ref = float(np.abs(Pb[sess == 0]).max()) / float(variant['binary'])
        a = np.abs(Pb[Pb != 0])
        assert np.allclose(a, a.max(), rtol=1e-12, atol=0.0), 'binary class vectors must put every active device at one level'
        return dict(task, P=Pb), w_ref
    base = np.abs(P[sess == 0])
    m = variant.get('mapping', 'max')
    w_ref = float(base.max()) if m == 'max' else float(np.percentile(base, float(m)))
    return task, w_ref


def program(model, task, seed, w_ref):
    """e2_sim.program with a given weight scale (same streams)."""
    P = task['P']
    C, d = P.shape
    arr = DifferentialArray(model, C, d, w_ref, fs.rng_for(seed, es.STREAM_PROG).standard_normal((2, C, d)),
                            fs.rng_for(seed, es.STREAM_NU).standard_normal((2, C, d)))
    n_clipped = arr.program_columns(np.arange(C), P)
    return arr, n_clipped


def target_stats(model, task, w_ref):
    """Active-device target conductance relative to g_max: per-session mean, and summary numbers of the array."""
    P, sess = task['P'], task['sess']
    g = np.minimum(np.abs(P) / w_ref, 1.0)
    K = int(sess.max())
    mean_sess = np.array([g[sess == s].mean() for s in range(K + 1)])
    edges = np.linspace(0.0, 1.0, 21)
    return dict(mean_session=mean_sess, mean=float(g.mean()), median=float(np.median(g)),
                share_below_0p2045=float((g < 0.2045).mean()), share_clipped=float((np.abs(P) / w_ref > 1.0 + 1e-9).mean()),
                share_zero=float((g == 0).mean()), histogram_edges=edges,
                histogram_base=np.histogram(g[sess == 0], bins=edges)[0] / g[sess == 0].size,
                histogram_novel=np.histogram(g[sess > 0], bins=edges)[0] / g[sess > 0].size)


def reference_columns(model, seed, levels, d):
    """One array of K + 1 reference columns per level; levels[name] = level of every session as a fraction of g_max."""
    out = {}
    for li, name in enumerate(REF_LEVELS):
        lv = np.asarray(levels[name], dtype=float)
        n = len(lv)
        a = DifferentialArray(model, n, d, 1.0, fs.rng_for(seed, STREAM_RC + 4 * li).standard_normal((2, n, d)),
                              fs.rng_for(seed, STREAM_RC + 4 * li + 1).standard_normal((2, n, d)))
        a.program_columns(np.arange(n), lv[:, None] * np.ones((n, d)))
        out[name] = a
    return out


def session_sum(v, sess, n):
    return np.bincount(sess, weights=v, minlength=n)


def metrics_of(Y, L, qs, sess, K):
    pr = Y.argmax(1)
    ok = pr == L
    sp = sess[pr]
    base_q, old_q = qs == 0, qs < K
    return (ok[base_q].mean(), ok[qs >= 1].mean(), ok.mean(), (sp == K)[base_q].mean(), (sp > qs)[old_q].mean(),
            ok[(qs >= 1) & (qs < K)].mean(), ok[qs == K].mean())


def simulate(task, model, seeds, write_times, dts, variant=None, path='ideal', n_streams=1, in_range=1.0, log=None):
    """Returns res with
      res[metric][seed, scenario, estimator, offset]            fractions; scenario 0 staggered, 1 simultaneous
      res['F'][seed, metric, offset]                            full rewrite, one gain
      res['acc_sess'][seed, scenario, estimator, offset, session]
      res['gain'][seed, scenario, estimator, offset, session]   mean gain of the columns of the session
      res['software'][metric]                                   the written class vectors, no device (after clipping)
      res['n_clipped'][seed], res['targets'] (target_stats)
    With a converter on the score path the accuracies are means over n_streams converter-noise streams."""
    variant = variant or {}
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    task_w, w_ref = prepare(task, variant)
    fs.check_task(task_w)
    P, sess, Q, L = task_w['P'], task_w['sess'], task_w['Q'], task_w['L']
    C, d = P.shape
    assert int(sess.max()) == K, 'one write time per session is needed'
    qs = sess[L]
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    n_sess_q = np.bincount(qs, minlength=K + 1).astype(float)
    nS, nE, nJ = len(seeds), len(ESTIMATORS), len(dts)
    res = {m: np.full((nS, 2, nE, nJ), np.nan) for m in METRICS}
    res['F'] = np.full((nS, len(METRICS), nJ), np.nan)
    res['acc_sess'] = np.full((nS, 2, nE, nJ, K + 1), np.nan)
    res['gain'] = np.full((nS, 2, nE, nJ, K + 1), np.nan)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['split_gains'] = np.full((nS, 2, nJ, 2, K + 1), np.nan)     # [seed, scenario, offset, (lower, upper), session]
    assert path == 'ideal' or path in e8s.CONV, 'score path: ideal or a converter of e8_sim (A, B, Braw)'
    tg = target_stats(model, task_w, w_ref)
    res['targets'] = tg
    res['software'] = dict(zip(METRICS, metrics_of(Q @ np.clip(P, -w_ref, w_ref).T, L, qs, sess, K)))
    levels = {'ref50': np.full(K + 1, 0.5), 'refmean': tg['mean_session']}
    # split2: within every session the devices whose written |w| is at or above the session median form the upper
    # group, the others the lower group (all devices in the upper group when every |w| is equal); in hardware the two
    # groups are two columns per class whose outputs are scaled by their own gains before they are added
    hi = np.zeros((C, d), dtype=bool)
    for s_ in range(K + 1):
        A = np.abs(P[sess == s_])
        hi[sess == s_] = A >= np.median(A)
    lo = ~hi
    # abs_ol: the gain of abs times the ratio of the w**2-weighted to the |w|-weighted gain of the nominal device model
    # (the model that is simulated), from the targets alone: the second correction term computed open loop
    an = analytic_gains(task, model, write_times, dts, variant)
    ol = an['sq'] / an['abs']                                # [scenario, offset, session]
    conv = path in e8s.CONV
    n_st = n_streams if conv else 1
    norm = w_ref if conv else 1.0                       # the converters work on weights in units of the full scale
    y_max0 = None
    for si, seed in enumerate(seeds):
        arr, res['n_clipped'][si] = program(model, task_w, seed, w_ref)
        rc = reference_columns(model, seed, levels, d)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_abs = np.abs(Wref).mean(1)
        ref_sq = session_sum((Wref * Wref).sum(1), sess, K + 1)
        ref_true = session_sum((Q * Wref[L]).sum(1), qs, K + 1)
        rc_ref = {n: np.abs(a.weights_at(np.arange(K + 1), np.full(K + 1, CAL_DELAY),
                                         fs.rng_for(seed, STREAM_RC + 4 * li + 2).standard_normal((2, K + 1, d)))).mean(1)
                  for li, (n, a) in enumerate(rc.items())}
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            age_rc = {'S': t_eval - wt, 'H': np.full(K + 1, t_eval - wt[0])}
            W = {s: arr.weights_at(cols, age[s], z) for s in age}
            Wc = {s: arr.weights_at(cols, age[s], zc) for s in age}
            G, GM = {}, {}
            for s in SCENARIOS:
                cur_abs, l2 = np.abs(Wc[s]).mean(1), np.linalg.norm(Wc[s], axis=1)
                g = {'global': np.full(C, es.gain_of('global', ref_abs, cur_abs, GR)),
                     'abs': es.gain_of('session', ref_abs, cur_abs, GR),
                     'rms': np.sqrt(ref_sq / session_sum((Wc[s] * Wc[s]).sum(1), sess, K + 1))[sess],
                     'proj': (ref_sq / session_sum((Wref * Wc[s]).sum(1), sess, K + 1))[sess],
                     'col': es.gain_of('column', ref_abs, cur_abs, GR),
                     'cns': e33s.cos_session_gain(l2, *GR['session']),
                     'cnd': e32s.cos_gain(l2),
                     # the separate calibration read, as for every other estimator
                     'score': (ref_true / session_sum((Q * Wc[s][L]).sum(1), qs, K + 1))[sess]}
                g['abs_ol'] = g['abs'] * ol[SCENARIOS.index(s), j][sess]
                Ar, Ac = np.abs(Wref), np.abs(Wc[s])
                ghi = session_sum((Ar * hi).sum(1), sess, K + 1) / np.maximum(session_sum((Ac * hi).sum(1), sess, K + 1), 1e-300)
                glo_num, glo_den = session_sum((Ar * lo).sum(1), sess, K + 1), session_sum((Ac * lo).sum(1), sess, K + 1)
                glo = np.where(glo_den > 0, glo_num / np.maximum(glo_den, 1e-300), ghi)
                GM[s] = (glo[sess], ghi[sess])
                # reported gain of split2 (one number per session): the gain seen by the projection on the reference
                # read, sum(w_ref * G * w_now) / sum(w_ref * w_now). A mean-|w| summary would return the gain of abs
                # by construction, whatever the two groups do
                Gw = np.where(hi, ghi[sess][:, None], glo[sess][:, None])
                RC = Wref * Wc[s]
                g['split2'] = (session_sum((RC * Gw).sum(1), sess, K + 1) / session_sum(RC.sum(1), sess, K + 1))[sess]
                res['split_gains'][si, SCENARIOS.index(s), j] = np.stack([glo, ghi])
                for li, (n, a) in enumerate(rc.items()):
                    zr = fs.rng_for(seed, STREAM_RC + 4 * li + 3, K, j).standard_normal((2, K + 1, d))
                    g[n] = (rc_ref[n] / np.abs(a.weights_at(np.arange(K + 1), age_rc[s], zr)).mean(1))[sess]
                G[s] = g
                for ei, e in enumerate(ESTIMATORS):
                    res['gain'][si, SCENARIOS.index(s), ei, j] = session_sum(g[e], sess, K + 1) / np.bincount(sess, minlength=K + 1)
            gF = es.gain_of('global', ref_abs, np.abs(Wc['F']).mean(1), GR)
            acc = np.zeros((2, nE, len(METRICS)))
            acc_s = np.zeros((2, nE, K + 1))
            accF = np.zeros(len(METRICS))
            for st in range(n_st):
                if conv:
                    zy = fs.rng_for(seed, e8s.STREAM_ADC, j, st).standard_normal((len(Q), C))
                    zy2 = fs.rng_for(seed, STREAM_SPLIT, j, st).standard_normal((len(Q), C))
                    Y = {s: e8s.score_path(path, Q, W[s] / norm, zy, y_max0, in_range) for s in age}
                    Ysp = {s: (e8s.score_path(path, Q, W[s] * lo / norm, zy, y_max0, in_range),
                               e8s.score_path(path, Q, W[s] * hi / norm, zy2, y_max0, in_range)) for s in SCENARIOS}
                else:
                    Y = {s: Q @ W[s].T for s in age}
                    Ysp = {s: (Q @ (W[s] * lo).T, Q @ (W[s] * hi).T) for s in SCENARIOS}
                for sci, s in enumerate(SCENARIOS):
                    for ei, e in enumerate(ESTIMATORS):
                        if e == 'split2':
                            Yg = Ysp[s][0] * GM[s][0] + Ysp[s][1] * GM[s][1]
                        else:
                            Yg = Y[s] * G[s][e]
                        acc[sci, ei] += metrics_of(Yg, L, qs, sess, K)
                        acc_s[sci, ei] += np.bincount(qs, weights=(Yg.argmax(1) == L), minlength=K + 1) / n_sess_q
                accF += metrics_of(Y['F'] * gF, L, qs, sess, K)
            for mi, m in enumerate(METRICS):
                res[m][si, :, :, j] = acc[:, :, mi] / n_st
            res['acc_sess'][si, :, :, j] = acc_s / n_st
            res['F'][si, :, j] = accF / n_st
        if log is not None:
            log(f'  seed {seed}: done')
    return res


def analytic_gains(task, model, write_times, dts, variant=None):
    """No random numbers: the gain that each weighting asks for, from the target conductances and the mean drift
    factor of the device model (programming noise, read noise and the residual conductance of the reset device are
    ignored). Returns gains[weighting][scenario, offset, session] for the weightings 'abs' (|w|-weighted mean drift
    factor), 'rms' (root of the w**2-weighted mean of the squared drift factor) and 'sq' (w**2-weighted mean drift
    factor). 'sq' is approximately the expectation of proj (whose exact weights are w**2 times the drift factor at
    60 s) and, for a query along the class vector, of the true-class score. Ignoring the reset device and the noise
    moves the newest/base gain of 'abs' by about 1 % against a simulation (random arrays, 1 h)."""
    variant = variant or {}
    task_w, w_ref = prepare(task, variant)
    P, sess = task_w['P'], task_w['sess']
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    g = np.minimum(np.abs(P) / w_ref, 1.0) * model.g_max
    out = {k: np.full((2, len(dts), K + 1), np.nan) for k in ('abs', 'rms', 'sq')}

    def means(gs, t):
        f = model.mean_drift_factor(gs, np.full(gs.shape, float(t)))
        # the mean of the squared drift factor is the mean drift factor at the time where log((t + t0) / t0) is doubled
        t2 = model.t_0 * ((t + model.t_0) / model.t_0) ** 2 - model.t_0
        f2 = model.mean_drift_factor(gs, np.full(gs.shape, float(t2)))
        return (gs * f).sum() / gs.sum(), np.sqrt((gs * gs * f2).sum() / (gs * gs).sum()), (gs * gs * f).sum() / (gs * gs).sum()

    for s in range(K + 1):
        gs = g[sess == s].ravel()
        gs = gs[gs > 0]
        ref = means(gs, CAL_DELAY)
        for j, dt in enumerate(dts):
            for sci, age in enumerate((wt[K] + dt - wt[s], wt[K] + dt - wt[0])):
                cur = means(gs, age)
                for k, a, b in zip(('abs', 'rms', 'sq'), ref, cur):
                    out[k][sci, j, s] = a / b
    return out
