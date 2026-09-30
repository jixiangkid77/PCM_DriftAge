"""E2 simulation engine (NumPy only): compensation policies, calibration granularity, calibration schedules and
two calibration-read models on one staggered-programming PCM explicit memory.

It re-implements fscil_sim.simulate of E1 (imported from ../e1_fscil, unchanged) and extends it. For the E1 policies
under the E1 read model ('SAME') it reproduces fscil_sim.simulate bit for bit; e2_selftest.py checks this on synthetic
data and e2_simulation.py checks it on the real features against the E1 result files.

Scenarios (same devices and random draws; only the write times differ)
  S  staggered      column c written at write_times[sess[c]]
  H  simultaneous   every column written at write_times[0] (day 0)
  F  full rewrite   every present column rewritten at write_times[k]
Grouping of the compensation factors (granularity ladder, coarse to fine)
  global   one factor for the whole array
  newest   two factors: the newest session, and all older columns together
  session  one factor per write session
  block5   one factor per block of at most 5 columns (the 60 base columns in 12 blocks of 5; every later session is
           one block)
  column   one factor per column
Timing of the factors
  eval     measured at the evaluation time
  s3       measured once 60 s after the newest write, held until the next write (E1 policy S3)
  log r,p  session j measured at age 60 s and at ages 60 s * r**(m + p), m = 0, 1, 2, ... (clock phase p in [0, 1));
           each factor held until the next measurement. The phases move the calibration instants relative to the
           fixed evaluation instants, so the evaluations also sample late points of the calibration cycle.
Calibration-read models
  IND   (E2 primary) every calibration is a separate read with its own read-noise draw, and the reference of each
        column is a separate read 60 s after the column was written (independent reads: largest calibration noise)
  SAME  (E1 convention, as in aihwkit) the reference is the programmed weights, and a calibration made at the
        evaluation time uses the evaluation read itself (its read noise is cancelled group by group); calibrations at
        other times are separate reads
Readout of a group = mean |w| over its weights; factor = reference readout / current readout (as in E1).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E1_DIR = os.path.normpath(os.path.join(HERE, '..', 'e1_fscil'))
if E1_DIR not in sys.path:
    sys.path.insert(0, E1_DIR)
import fscil_sim as fs                      # noqa: E402  E1 engine: random streams, group factor, task check
from pcm_model import DifferentialArray     # noqa: E402

DAY = fs.DAY
CAL_DELAY = fs.CAL_DELAY                    # 60 s: reference read (IND), first log-clock calibration, S3
STREAM_PROG, STREAM_NU, STREAM_READ, STREAM_CAL = fs.STREAM_PROG, fs.STREAM_NU, fs.STREAM_READ, fs.STREAM_CAL
STREAM_REF, STREAM_CALREAD, STREAM_LOG0 = 5, 6, 10     # new in E2; the E1 streams (1-4) are untouched
READ_MODELS = ('IND', 'SAME')
METRICS = list(fs.METRICS) + ['to_younger']  # E1 metrics + share of older-session queries predicted into a younger session
E1_POLICIES = list(fs.POLICIES)             # S0, S1, S2, S2c, S3, H, Hc, F
LADDER = [('global', 'S1', 'H'), ('newest', 'S2n', 'H2n'), ('session', 'S2', 'Hs'),
          ('block5', 'S2b', 'Hb'), ('column', 'S2c', 'Hc')]
PREDMAT_POLICIES = ('S1', 'H', 'S2', 'Hs', 'S2c', 'Hc', 'S3')


def clock_name(r, p):
    return f'S2r{r:g}_p{p:g}'


def make_policies(ratios, phases):
    """(name, scenario, grouping, timing); timing is 'eval', 's3' or ('log', ratio index, phase index)."""
    pol = [('S0', 'S', None, None), ('S1', 'S', 'global', 'eval'), ('S2n', 'S', 'newest', 'eval'),
           ('S2', 'S', 'session', 'eval'), ('S2b', 'S', 'block5', 'eval'), ('S2c', 'S', 'column', 'eval'),
           ('S3', 'S', 'session', 's3')]
    pol += [(clock_name(r, p), 'S', 'session', ('log', i, q)) for i, r in enumerate(ratios) for q, p in enumerate(phases)]
    pol += [('H', 'H', 'global', 'eval'), ('H2n', 'H', 'newest', 'eval'), ('Hs', 'H', 'session', 'eval'),
            ('Hb', 'H', 'block5', 'eval'), ('Hc', 'H', 'column', 'eval'), ('F', 'F', 'global', 'eval')]
    return pol


def clock_index(age, r, p):
    """Latest log-clock calibration at or before `age`: returns (key, calibration age).
    Calibrations at CAL_DELAY (key 0) and at CAL_DELAY * r**(m + p), m >= 0 (key m + 1; for p = 0, m = 0 is CAL_DELAY)."""
    assert age >= CAL_DELAY * (1 - 1e-12), f'age {age} s is before the first calibration'
    x = np.log(age / CAL_DELAY) / np.log(r) - p
    m = int(np.floor(x + 1e-9))
    if m < 0:
        return 0, CAL_DELAY
    return m + 1, CAL_DELAY * r ** (m + p)


def calibration_counts(write_times, t_end, ratios, phases):
    """Calibrations of every session group from its write until t_end: each log clock (all phases) and S3."""
    out = {}
    for r in ratios:
        for p in phases:
            out[clock_name(r, p)] = [clock_index(t_end - w, r, p)[0] + (1 if p > 0 else 0) for w in write_times]
    out['S3'] = [len(write_times) - j for j in range(len(write_times))]
    return out


def block_ids(sess, block=5):
    """Block of each column: base columns in consecutive blocks of `block`; every later session is one block."""
    C = len(sess)
    n_base = int((sess == 0).sum())
    nb_blocks = -(-n_base // block)
    return np.where(sess == 0, np.arange(C) // block, nb_blocks + sess - 1)


def groupings(sess_cols, k, blocks_cols):
    newest = (sess_cols == k).astype(np.int64)
    _, inv = np.unique(blocks_cols, return_inverse=True)
    return {'newest': (newest, 2), 'session': (sess_cols, k + 1), 'block5': (inv.reshape(-1), int(inv.max()) + 1)}


def gain_of(kind, ref, ro, GR):
    """Compensation gain per column (or one scalar) from reference and current group readouts."""
    if kind == 'global':
        return ref.mean() / ro.mean()                     # E1 expression (S1, H, F)
    if kind == 'column':
        return ref / ro                                   # E1 expression (S2c, Hc)
    groups, n = GR[kind]
    return fs._group_factor(ref, ro, groups, n)[groups]  # E1 expression for 'session' (S2, S3)


def program(model, task, seed):
    P, sess = task['P'], task['sess']
    C, d = P.shape
    w_ref = np.abs(P[sess == 0]).max()                    # scale fixed at the base write (E1)
    arr = DifferentialArray(model, C, d, w_ref, fs.rng_for(seed, STREAM_PROG).standard_normal((2, C, d)),
                            fs.rng_for(seed, STREAM_NU).standard_normal((2, C, d)))
    n_clipped = arr.program_columns(np.arange(C), P)
    return arr, n_clipped


def simulate(task_for_seed, model, seeds, write_times, dts, ratios, phases, primary=None, log=print):
    """Run all seeds. task_for_seed(seed) -> dict(P, sess, Q, L). Returns (res, policies)."""
    K = len(write_times) - 1
    POL = make_policies(ratios, phases)
    nS, nR, nP, nJ = len(seeds), len(READ_MODELS), len(POL), len(dts)
    if primary is None:
        primary = (K, 0)
    res = {m: np.full((nS, nR, nP, K + 1, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, K + 1, nJ, K + 1), np.nan)
    res['gain_group'] = np.full((nS, K + 1, nJ, K + 1), np.nan)       # E1 definitions (SAME readout)
    res['gain_group_s3'] = np.full((nS, K + 1, nJ, K + 1), np.nan)
    res['gain_group_h'] = np.full((nS, K + 1, nJ, K + 1), np.nan)
    res['s0_s1_pred_mismatch'] = np.zeros((nS, nR), dtype=np.int64)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['acc_nodrift'] = np.full((nS, K + 1, 3), np.nan)
    pm_store = {(rm, p): [] for rm in READ_MODELS for p in PREDMAT_POLICIES}
    q_store = None                                                     # per-query counts over seeds, last session
    for si, seed in enumerate(seeds):
        task = task_for_seed(seed)
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        C, d = P.shape
        arr, res['n_clipped'][si] = program(model, task, seed)
        t_write = np.asarray(write_times, dtype=float)[sess]
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)   # E1 reference
        W_ref = arr.weights_at(np.arange(C), np.full(C, CAL_DELAY),
                               fs.rng_for(seed, STREAM_REF).standard_normal((2, C, d)))
        REF = {'IND': np.abs(W_ref).mean(1), 'SAME': ref_same}           # IND: read 60 s after each column's write
        blocks = block_ids(sess)
        log_cache = {}
        qsess = sess[L]
        for k in range(K + 1):
            cols = np.where(sess <= k)[0]
            Ck = len(cols)
            qm = qsess <= k
            Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
            base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
            n_q_sess = np.bincount(qs, minlength=k + 1).astype(float)
            sc = sess[cols]
            new_cols = sc == k
            GR = groupings(sc, k, blocks[cols])
            sess_idx = [np.where(sc == jj)[0] for jj in range(k + 1)]
            if k == K and q_store is None:
                q_store = {key: np.zeros((nR, nP, nJ, len(Lk)), dtype=np.uint8) for key in ('ok', 'newest', 'younger')}
                res['q_labels'] = Lk.astype(np.int16)
                res['q_sessions'] = qs.astype(np.int16)
            Yfp = Qk @ P[cols].T
            pred = Yfp.argmax(1)
            res['acc_nodrift'][si, k] = [(pred == Lk)[base_q].mean(),
                                         (pred == Lk)[novel_q].mean() if novel_q.any() else np.nan,
                                         (pred == Lk).mean()]
            t_cal = write_times[k] + CAL_DELAY                              # S3 (E1 stream)
            W_cal = arr.weights_at(cols, t_cal - t_write[cols],
                                   fs.rng_for(seed, STREAM_CAL, k).standard_normal((2, Ck, d)))
            abs_cal = np.abs(W_cal).mean(1)
            nb = sc > 0                                                     # base columns are identical in S and H
            for j, dt in enumerate(dts):
                t_eval = write_times[k] + dt
                z = fs.rng_for(seed, STREAM_READ, k, j).standard_normal((2, Ck, d))
                W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                W_F = arr.weights_at(cols, np.full(Ck, float(dt)), z)
                Y_S = Qk @ W_S.T
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                Y_F = Qk @ W_F.T
                abs_S, abs_H, abs_F = np.abs(W_S).mean(1), np.abs(W_H).mean(1), np.abs(W_F).mean(1)
                # IND: a separate calibration read at the evaluation time (one draw, shared by the scenarios)
                zc = fs.rng_for(seed, STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
                absc_S = np.abs(arr.weights_at(cols, t_eval - t_write[cols], zc)).mean(1)
                absc_H = absc_S.copy()
                if nb.any():
                    absc_H[nb] = np.abs(arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]),
                                                       zc[:, nb])).mean(1)
                absc_F = np.abs(arr.weights_at(cols, np.full(Ck, float(dt)), zc)).mean(1)
                # log clocks: session jj uses its latest calibration (a separate read, cached: it happens once)
                abs_log = {}
                for ri, r in enumerate(ratios):
                    for qi, ph in enumerate(phases):
                        a = np.empty(Ck)
                        for jj in range(k + 1):
                            key_m, age_cal = clock_index(t_eval - write_times[jj], r, ph)
                            key = (ri, qi, jj, key_m)
                            if key not in log_cache:
                                cj = cols[sess_idx[jj]]
                                zl = fs.rng_for(seed, STREAM_LOG0 + 10 * ri + qi, jj, key_m).standard_normal((2, len(cj), d))
                                log_cache[key] = np.abs(arr.weights_at(cj, np.full(len(cj), age_cal), zl)).mean(1)
                            a[sess_idx[jj]] = log_cache[key]
                        abs_log[(ri, qi)] = a
                for ri_m, rm in enumerate(READ_MODELS):
                    ref = REF[rm][cols]
                    ro_eval = ({'S': abs_S, 'H': abs_H, 'F': abs_F} if rm == 'SAME' else
                               {'S': absc_S, 'H': absc_H, 'F': absc_F})
                    preds = {}
                    for pi, (pname, scen, kind, tim) in enumerate(POL):
                        Y = Y_S if scen == 'S' else (Y_H if scen == 'H' else Y_F)
                        if kind is None:
                            g = None
                        elif tim == 'eval':
                            g = gain_of(kind, ref, ro_eval[scen], GR)
                        elif tim == 's3':
                            g = gain_of('session', ref, abs_cal, GR)
                        else:
                            g = gain_of('session', ref, abs_log[(tim[1], tim[2])], GR)
                        Yg = Y if g is None else Y * g
                        pr = Yg.argmax(1)
                        preds[pname] = pr
                        ok = pr == Lk
                        sp = sc[pr]                                           # session of the predicted class
                        res['acc_base'][si, ri_m, pi, k, j] = ok[base_q].mean()
                        res['acc_all'][si, ri_m, pi, k, j] = ok.mean()
                        res['acc_sess'][si, ri_m, pi, k, j, :k + 1] = np.bincount(qs, weights=ok, minlength=k + 1) / n_q_sess
                        if k >= 1:
                            res['acc_novel'][si, ri_m, pi, k, j] = ok[novel_q].mean()
                            into_new = new_cols[pr]
                            res['capture'][si, ri_m, pi, k, j] = into_new[base_q].mean()
                            res['old_to_new'][si, ri_m, pi, k, j] = into_new[old_q].mean()
                            res['to_younger'][si, ri_m, pi, k, j] = (sp > qs)[old_q].mean()
                        if k == K:
                            q_store['ok'][ri_m, pi, j] += ok
                            q_store['newest'][ri_m, pi, j] += new_cols[pr]
                            q_store['younger'][ri_m, pi, j] += sp > qs
                        if (k, j) == primary and pname in PREDMAT_POLICIES:
                            cnt = np.bincount(qs * (k + 1) + sp, minlength=(k + 1) ** 2).reshape(k + 1, k + 1)
                            pm_store[(rm, pname)].append(cnt / n_q_sess[:, None])
                    res['s0_s1_pred_mismatch'][si, ri_m] += int((preds['S0'] != preds['S1']).sum())
                g_group = fs._group_factor(ref_same[cols], abs_S, sc, k + 1)
                f_once = fs._group_factor(ref_same[cols], abs_cal, sc, k + 1)
                res['gain_group'][si, k, j, :k + 1] = 1.0 / g_group
                res['gain_group_s3'][si, k, j, :k + 1] = f_once / g_group
                res['gain_group_h'][si, k, j, :k + 1] = 1.0 / fs._group_factor(ref_same[cols], abs_H, sc, k + 1)
        log(f'  seed {seed}: done')
    for (rm, p), lst in pm_store.items():
        res[f'predmat_{rm}_{p}'] = np.stack(lst)
    for key, v in q_store.items():
        res[f'q_{key}'] = v
    return res, POL


def gain_ratios(model, task, seeds, write_times, dts, log=None):
    """Gain of each session's columns divided by the gain of the base columns (E1 definition: current / programmed
    mean |w|, evaluation read, staggered array) for sessions 1..K and every offset, per seed. Uses exactly the draws
    of simulate(), so seeds 0-9 reproduce res['gain_group'] of the main run; more seeds make the mean precise (R2)."""
    P, sess = task['P'], task['sess']
    K = len(write_times) - 1
    C, d = P.shape
    t_write = np.asarray(write_times, dtype=float)[sess]
    out = np.full((len(seeds), K, len(dts)), np.nan)
    for si, seed in enumerate(seeds):
        arr, _ = program(model, task, seed)
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)
        for k in range(1, K + 1):
            cols = np.where(sess <= k)[0]
            sc = sess[cols]
            for j, dt in enumerate(dts):
                z = fs.rng_for(seed, STREAM_READ, k, j).standard_normal((2, len(cols), d))
                W_S = arr.weights_at(cols, write_times[k] + dt - t_write[cols], z)
                g = 1.0 / fs._group_factor(ref_same[cols], np.abs(W_S).mean(1), sc, k + 1)
                out[si, k - 1, j] = g[k] / g[0]
        if log is not None and (si + 1) % 50 == 0:
            log(f'  R2 gain ratios: {si + 1} of {len(seeds)} device seeds')
    return out


def summarize(res, n_seeds):
    """mean and standard error over seeds (percent) for every metric."""
    out = {}
    for m in METRICS + ['acc_sess']:
        v = res[m] * 100
        out[m] = (np.nanmean(v, 0), np.nanstd(v, 0, ddof=1) / np.sqrt(n_seeds))
    return out
