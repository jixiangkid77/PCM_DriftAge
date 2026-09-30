"""E3 simulation engine (NumPy only): evaluation after the last write, device-model variants (part M), open-loop
compensation (parts S/O) and the floor mapping (part F).

It reuses the E1/E2 code unchanged (../e1_fscil: pcm_model, fscil_sim; ../e2_comp: e2_sim). simulate_last() is
e2_sim.simulate restricted to the last session K: the same array, the same random streams (keyed by seed, purpose,
session and offset index), the same expressions. For the policies shared with E2 it therefore reproduces E2 exactly;
e3_selftest.py checks this on synthetic data and e3_simulation.py on the real features against the E2 result files.

New in E3
  device-model variants   PCMLikeVariant / HermesVariant: the mean and/or the spread of the drift-exponent
                          distribution replaced by constants (all devices, reset devices included); read noise via
                          read_noise_scale. Same random draws as the model as is.
  open loop               OL1: ((a + t_0) / t_0)^mu_nom per session (one datasheet exponent);
                          OL2: 1 / conductance-weighted expected drift factor of the session (full nominal model);
                          OL2t: as OL2 with the true model. No read of the array.
  floor mapping           FloorArray: both devices of every pair at >= g_b = floor_rel * g_max (part F).
  settings                regroup_sessions (classes per session) and interval write times (part S).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
E1_DIR = os.path.join(ROOT, 'e1_fscil')
E2_DIR = os.path.join(ROOT, 'e2_comp')
for _p in (E1_DIR, E2_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import fscil_sim as fs          # noqa: E402  E1 engine (unchanged): random streams, group factor, task check
import pcm_model as pm          # noqa: E402  E1 device models (unchanged)
import e2_sim as es             # noqa: E402  E2 engine (unchanged): program(), gain_of(), groupings(), gain_ratios()

DAY = fs.DAY
CAL_DELAY = fs.CAL_DELAY
READ_MODELS = es.READ_MODELS                      # ('IND', 'SAME')
METRICS = es.METRICS                              # E1 metrics + to_younger
E2_SHARED = ('S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F')
POLICY_SPECS = {                                  # name: (scenario, grouping, timing)
    'S0': ('S', None, None), 'S1': ('S', 'global', 'eval'), 'S2': ('S', 'session', 'eval'),
    'S2c': ('S', 'column', 'eval'), 'S3': ('S', 'session', 's3'),
    'H': ('H', 'global', 'eval'), 'Hs': ('H', 'session', 'eval'), 'Hc': ('H', 'column', 'eval'),
    'F': ('F', 'global', 'eval'),
    'OL1': ('S', 'session', 'ol1'), 'OL2': ('S', 'session', 'ol2'), 'OL2t': ('S', 'session', 'ol2t')}
OPEN_LOOP = ('OL1', 'OL2', 'OL2t')


# ---------------------------------------------------------------- device-model variants (part M)
class _VariantMixin:
    """Replace the mean (mu_c) and/or the spread (sig_c) of the drift-exponent distribution by constants."""

    def nu_params(self, g_target):
        mu, sig = super().nu_params(g_target)
        if self.mu_c is not None:
            mu = np.full_like(mu, self.mu_c)
        if self.sig_c is not None:
            sig = np.full_like(sig, self.sig_c)
        return mu, sig

    def describe(self):
        base = super().describe()
        if self.mu_c is None and self.sig_c is None:
            return base
        return (base + f' | variant: mean exponent {"as model" if self.mu_c is None else self.mu_c}, '
                f'spread {"as model" if self.sig_c is None else self.sig_c}')


class PCMLikeVariant(_VariantMixin, pm.PCMLikeModel):
    def __init__(self, mu_c=None, sig_c=None, **kw):
        pm.PCMLikeModel.__init__(self, **kw)
        self.mu_c, self.sig_c = mu_c, sig_c


class HermesVariant(_VariantMixin, pm.HermesModel):
    def __init__(self, mu_c=None, sig_c=None, **kw):
        pm.HermesModel.__init__(self, **kw)
        self.mu_c, self.sig_c = mu_c, sig_c


def make_model(name, params, mu=None, sig=None, **overrides):
    """Device model of a setting; mu / sig replace the drift-exponent mean / spread; overrides e.g. drift_scale."""
    kw = dict(params)
    kw.update(overrides)
    cls = {'PCMLike': PCMLikeVariant, 'Hermes': HermesVariant}[name]
    return cls(mu_c=mu, sig_c=sig, **kw)


def weighted_mean_mu(model, task):
    """Conductance-weighted mean of the mean drift exponent over the active-device targets (= e2_rules.weighted_mean_nu)."""
    P, sess = task['P'], task['sess']
    w_ref = np.abs(P[sess == 0]).max()
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max).ravel()
    mu, _ = model.nu_params(g)
    return float((g * mu).sum() / g.sum())


# ---------------------------------------------------------------- floor mapping (part F)
class FloorArray(pm.DifferentialArray):
    """Both devices of every pair programmed at >= g_b: G+ = g_b + s' max(w, 0), G- = g_b + s' max(-w, 0),
    s' = (g_max - g_b) / w_ref, weight = (G+ - G-) / s'. Everything else as DifferentialArray."""

    def __init__(self, model, n_cols, d, w_ref, z_prog, z_nu, floor_rel):
        super().__init__(model, n_cols, d, w_ref, z_prog, z_nu)
        self.floor_rel = float(floor_rel)
        self.g_b = self.floor_rel * model.g_max
        self.span = model.g_max - self.g_b
        self.scale = (self.span / self.w_ref)[:, None]

    def targets(self, cols, W):
        sw = W * self.scale[cols]
        clipped = int((np.abs(sw) > self.span * (1 + 1e-9)).sum())
        return np.stack([self.g_b + np.clip(sw, 0.0, self.span), self.g_b + np.clip(-sw, 0.0, self.span)]), clipped


def program(model, task, seed, floor_rel=None):
    """e2_sim.program (same streams); with floor_rel the floor mapping is used."""
    if floor_rel is None:
        return es.program(model, task, seed)
    P, sess = task['P'], task['sess']
    C, d = P.shape
    w_ref = np.abs(P[sess == 0]).max()
    arr = FloorArray(model, C, d, w_ref, fs.rng_for(seed, es.STREAM_PROG).standard_normal((2, C, d)),
                     fs.rng_for(seed, es.STREAM_NU).standard_normal((2, C, d)), floor_rel)
    n_clipped = arr.program_columns(np.arange(C), P)
    return arr, n_clipped


# ---------------------------------------------------------------- open loop (parts S/O)
def active_targets(model, task):
    """Active-device target conductance of every weight, per session (as fscil_sim.semi_analytic_gain_ratio)."""
    P, sess = task['P'], task['sess']
    w_ref = np.abs(P[sess == 0]).max()
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max)
    return [g[sess == s].ravel() for s in range(int(sess.max()) + 1)]


def open_loop_tables(nominal, true_model, task, write_times, dts, mu_nom):
    """Per-session open-loop gains after the last write: dict name -> array (n_offsets, K + 1)."""
    K = len(write_times) - 1
    g_nom, g_true = active_targets(nominal, task), active_targets(true_model, task)
    out = {n: np.empty((len(dts), K + 1)) for n in OPEN_LOOP}
    for j, dt in enumerate(dts):
        for s in range(K + 1):
            age = write_times[K] + dt - write_times[s]
            out['OL1'][j, s] = ((age + nominal.t_0) / nominal.t_0) ** (mu_nom * nominal.drift_scale)
            f = nominal.mean_drift_factor(g_nom[s], age)
            out['OL2'][j, s] = g_nom[s].sum() / (g_nom[s] * f).sum()
            ft = true_model.mean_drift_factor(g_true[s], age)
            out['OL2t'][j, s] = g_true[s].sum() / (g_true[s] * ft).sum()
    return out


# ---------------------------------------------------------------- settings (part S)
def regroup_sessions(task, classes_per_session):
    """Same class vectors and queries; the 40 novel classes regrouped in their standard order."""
    sess = task['sess']
    novel = np.where(sess > 0)[0]
    assert np.all(np.diff(novel) == 1) and novel[0] == int((sess == 0).sum())
    new = sess.copy()
    new[novel] = 1 + np.arange(len(novel)) // classes_per_session
    return dict(P=task['P'], sess=new, Q=task['Q'], L=task['L'])


def write_times_for(n_sessions, interval_days):
    return [s * interval_days * DAY for s in range(n_sessions + 1)]


# ---------------------------------------------------------------- simulation after the last write
def simulate_last(task, model, seeds, write_times, dts, policies, floor_rel=None, ol=None, log=None):
    """All seeds, evaluation only after the last write (session K). Returns res with arrays
    metric -> (seeds, read models, policies, offsets), acc_sess -> (..., offsets, K + 1), gain_group (seeds, offsets,
    K + 1; E1 definition, SAME readout), s0_s1_pred_mismatch, n_clipped, acc_nodrift, min_target (smallest target conductance),
    max_target_mu_dev (floor mapping: largest |mean exponent of a target - 0.049|)."""
    K = len(write_times) - 1
    specs = [POLICY_SPECS[p] for p in policies]
    if any(t in ('ol1', 'ol2', 'ol2t') for _, _, t in specs):
        assert ol is not None, 'open-loop tables needed'
    need_H = any(s == 'H' for s, _, _ in specs)
    need_F = any(s == 'F' for s, _, _ in specs)
    need_cal = any(t == 's3' for _, _, t in specs)
    nS, nR, nP, nJ = len(seeds), len(READ_MODELS), len(policies), len(dts)
    res = {m: np.full((nS, nR, nP, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), np.nan)
    res['gain_group'] = np.full((nS, nJ, K + 1), np.nan)
    res['s0_s1_pred_mismatch'] = np.zeros((nS, nR), dtype=np.int64)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['acc_nodrift'] = np.full((nS, 3), np.nan)
    res['min_target'] = np.full(nS, np.nan)
    res['max_target_mu_dev'] = np.full(nS, np.nan)
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, res['n_clipped'][si] = program(model, task, seed, floor_rel)
        res['min_target'][si] = float(arr.g_target.min())
        if floor_rel is not None:
            mu_t, _ = model.nu_params(arr.g_target)
            res['max_target_mu_dev'][si] = float(np.abs(mu_t - 0.049).max())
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
            absc_S = np.abs(arr.weights_at(cols, t_eval - t_write[cols], zc)).mean(1)
            Y_H = abs_H = absc_H = Y_F = abs_F = absc_F = None
            if need_H:
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                abs_H = np.abs(W_H).mean(1)
                absc_H = absc_S.copy()
                if nb.any():
                    absc_H[nb] = np.abs(arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]),
                                                       zc[:, nb])).mean(1)
            if need_F:
                W_F = arr.weights_at(cols, np.full(Ck, float(dt)), z)
                Y_F = Qk @ W_F.T
                abs_F = np.abs(W_F).mean(1)
                absc_F = np.abs(arr.weights_at(cols, np.full(Ck, float(dt)), zc)).mean(1)
            for ri_m, rm in enumerate(READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = ({'S': abs_S, 'H': abs_H, 'F': abs_F} if rm == 'SAME' else {'S': absc_S, 'H': absc_H, 'F': absc_F})
                preds = {}
                for pi, (pname, (scen, kind, tim)) in enumerate(zip(policies, specs)):
                    Y = Y_S if scen == 'S' else (Y_H if scen == 'H' else Y_F)
                    if kind is None:
                        g = None
                    elif tim == 'eval':
                        g = es.gain_of(kind, ref, ro_eval[scen], GR)
                    elif tim == 's3':
                        g = es.gain_of('session', ref, abs_cal, GR)
                    else:
                        g = ol[pname][j][sc]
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


def gain_ratios_last(res):
    """gain of each novel session / gain of the base group after the last write, from the main run (seeds, offsets, K)."""
    g = res['gain_group']
    return g[:, :, 1:] / g[:, :, :1]
