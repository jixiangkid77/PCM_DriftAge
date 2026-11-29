"""E6 engine (NumPy only): a first-order temperature model on top of the device models of E1-E8, evaluation after the
last write as in E8.3 (ideal score path, exact calibration reads, read model IND).

The temperature model (every relation has a published source; the numbers it needs are published fit values or are
scanned over published ranges, not fitted to these devices)
  Relaxation. Collective structural relaxation (Le Gallo et al., Adv. Electron. Mater. 4, 1700627, 2018, Eqs. (4)-(6)):
  the relaxation barrier E_b = E_s (1 - Sigma) moves as dE_b/dt = E_s nu0 dSigma exp(-E_b / k_B T(t)), so that at a
  constant T, exp(E_b / k_B T) grows linearly in time with the time constant tau(T) = k_B T / (E_s nu0 dSigma)
  (E_s = 2.3 eV, nu0 dSigma = 1e13 1/s, their fit values); a piece of duration dt at T moves u = E_b / k_B to
      u <- T ln(exp(u / T) + dt / tau(T))            ('lg2018')
  which holds for any temperature history (time-temperature superposition, verified there over 160-420 K). The
  activation energy of conduction grows with the barrier, dE_a = nu dE_b (nu_R = alpha / E_s), so the read conductance
  falls as exp(-nu du / T_R). Variant 'kim': the same rule with tau = the device model's t_0, the effective-time rule of
  Kim et al. (IEEE TED 58, 584, 2011; nu proportional to the annealing temperature), a much weaker acceleration.
  At the write the front sits where a constant temperature would put it at the device model's t_0.
  Read. The conductance read at T_R is G = G_prog exp(-(E_a0 / k_B)(1/T_R - 1/T_P)) exp(-nu du / T_R), where T_P is the
  temperature of the program-and-verify step (G_prog is the verified value at T_P). At a constant temperature T
  (relaxation, verify and read all at T) du = T ln((a + t_0) / t_0) in both forms and G = G_prog ((a + t_0) / t_0)^-nu, the device
  model as it is, at every T: the isothermal exponent does not depend on temperature (Le Gallo et al., Adv. Electron.
  Mater. 4, 1700627, 2018, 160-420 K). Read at T_R after relaxing at a constant T_A the apparent exponent is nu T_A / T_R
  (Karpov; Kim 2011; E_D proportional to the annealing temperature, Le Gallo and Sebastian, J. Phys. D 53, 213002, 2020).
  E_a0 per device from its target conductance (assumption, scanned): none (0), flat, or linear in ln(G) between a
  value at G <= 0.01 g_max (amorphous-like) and a value at g_max (crystalline-like); the literature ranges are
  0.20-0.30 eV (amorphous) and 0.04-0.12 eV (crystalline) (Syed et al., Chem. Rev. 125, 5163, 2025; doped GST
  mushroom cells 0.21 and 0.08 eV, Ghazi Sarwat et al., Adv. Funct. Mater. 31, 2106547, 2021).
  Not in the model: temperature dependence of the programming noise, of the read noise and of the exponent spread,
  crystallization (retention), thermal disturb, and the periphery.
The read noise keeps the device model's form in real time; the drift factor is written as ((a + t_0)/t_0)^(-nu s)
with s = (du / T_R) / ln((a + t_0)/t_0), so that with s = 1 and E_a0 = 0 (any constant temperature) the expression is
the device model's, bit for bit.

Temperature history: piecewise constant, a list of (t_start, T) in absolute time (seconds from the base write);
T0 before the first piece. Cells (dict keys)
  hist        the history (default: T0 everywhere)
  relax       'lg2018' (default) or 'kim'
  daily_amp   instead of hist: a daily ambient history, T0 + amp * U(-1, 1) per day, drawn per device seed (part C)
  t_base      evaluations at t_base + offset (default: the last write)
  read_dT     the score read and the 'trig' calibration read are taken at T(t) + read_dT (an instantaneous step at the
              evaluation, no relaxation at the new temperature; part B)
  ea0         ('none',) | ('flat', E) | ('ramp', E_low_G, E_g_max), eV
  cal         'trig'       calibration read at the evaluation, as the score read (recalibrated)
              'hold'       calibration read at the same instant at T(t) (without read_dT): the gain held through the step
              'clock', q   log clock of E2 (ratio CLOCK_R, phase CLOCK_PHASES[q]): session k calibrated at ages
                           60 s * r^(m + p); the last calibration before the evaluation, read at its own time and temperature
              'clocktrig', q   the same, plus one calibration of all columns at t_trig (cell key): the later of the two is used
              'joint', q   every clock event of any session reads all columns; each session uses the latest one
              'restart', q the per-session clock, plus at every change of temperature (cell key 'changes') a read of
                           all columns and a log clock restarted from the change; the latest calibration is used
              'jointrestart', q   both
Policies and metrics as E8.3 (S1, H, S2, Hs, CNd, HCNd, F); the controls H and F use the same calibration mode as
their policy; a cell may list a subset of policies ('policies'; the others stay NaN). Random streams 1-10 as E2-E8.3 (the per-session clock of scenario S uses E2's streams of ratio 1.2,
so phase 0 reproduces S2r1.2_p0 of E3.6); new streams 76 (daily ambient), 81, 82 (clock events of H, F), 83 (reads of
all columns at an instant).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E8_DIR = os.path.normpath(os.path.join(HERE, '..', 'e8_periph'))
if E8_DIR not in sys.path:
    sys.path.insert(0, E8_DIR)
import e81_sim as s81               # noqa: E402  first: it sets up the import paths
import e8_sim as e8s                # noqa: E402
import e3_sim as e3s                # noqa: E402
import e2_sim as es                 # noqa: E402
import fscil_sim as fs              # noqa: E402

KB = 8.617333262e-5                 # Boltzmann constant, eV/K (CODATA 2018)
T0 = 298.15                         # reference temperature, K
POLICIES, METRICS = s81.POLICIES, s81.METRICS
CLOCK_R = 1.2
CLOCK_PHASES = (0.0, 0.25, 0.5, 0.75)
STREAM_AMBIENT, STREAM_CLOCK_H, STREAM_CLOCK_F, STREAM_ALL = 76, 81, 82, 83
CLOCK_MODES = ('clock', 'clocktrig', 'joint', 'restart', 'jointrestart')
LG_ES, LG_RATE = 2.3, 1e13          # Le Gallo et al. 2018: E_s (eV) and nu0 * dSigma (1/s), the values of their fits


# ---------------------------------------------------------------- temperature history
def merged(hist):
    """Pieces sorted by start, adjacent pieces of equal temperature merged; T0 before the first."""
    out = [(-np.inf, T0)]
    for t, T in sorted(hist):
        if t <= out[-1][0]:
            raise ValueError('two pieces start at the same time')
        if T != out[-1][1]:
            out.append((float(t), float(T)))
    return out


def temp_at(H, t):
    """Temperature at time t (a piece starting at t applies at t)."""
    T = H[0][1]
    for s, x in H:
        if s <= t:
            T = x
    return T


def tau_of(kind, T, t_0):
    """Time constant of the relaxation front at temperature T: 'lg2018' k_B T / (E_s nu0 dSigma) (Le Gallo et al. 2018,
    Eqs. (5)-(6), E_s = 2.3 eV, nu0 dSigma = 1e13 1/s); 'kim' the device model's t_0 (Kim et al. 2011)."""
    if kind == 'lg2018':
        return KB * T / (LG_ES * LG_RATE)
    if kind == 'kim':
        return t_0
    raise ValueError(kind)


def relax(H, t_w, t_e, t_0, kind='lg2018'):
    """(du, T_iso): du = u(t_e) - u(write) of a device written at t_w (u = E_b / k_B, the barrier front in kelvin), and
    T_iso the temperature if [t_w, t_e] lies in one piece. At the write the front sits where a constant temperature
    T_P would put it at the device model's t_0: u = T_P ln(t_0 / tau(T_P)); a piece of duration dt at T moves it to
    T ln(exp(u / T) + dt / tau(T)) (the exact solution of Eq. (5) of Le Gallo et al. 2018 at constant T; with tau = t_0
    the effective-time rule of Kim et al. 2011). At a constant temperature du = T ln((a + t_0) / t_0)."""
    edges = [s for s, _ in H[1:] if t_w < s < t_e]
    pts = [t_w] + edges + [t_e]
    T_P = temp_at(H, t_w)
    u0 = T_P * np.log(t_0 / tau_of(kind, T_P, t_0))
    u = u0
    for a, b in zip(pts[:-1], pts[1:]):
        T = temp_at(H, a)
        u = T * np.logaddexp(u / T, np.log((b - a) / tau_of(kind, T, t_0)))
    return u - u0, (T_P if not edges else None)


def ea0_of(model, g_target, spec):
    """E_a0 (eV) of every device from its target conductance."""
    if spec[0] == 'none':
        return np.zeros_like(g_target)
    if spec[0] == 'flat':
        return np.full_like(g_target, float(spec[1]))
    if spec[0] == 'ramp':
        x = np.clip(np.log(np.maximum(g_target, 1e-12) / model.g_max) / np.log(0.01), 0.0, 1.0)   # 0 at g_max, 1 at <= 0.01 g_max
        return float(spec[2]) + (float(spec[1]) - float(spec[2])) * x
    raise ValueError(spec)


def thermal_read(model, g_prog, nu, ea0, age, s, f_exp, z):
    """The device model's drift_and_read with the exponent nu * s and the factor exp(f_exp * ea0)
    (f_exp = -(1/T_R - 1/T_P) / k_B per column; s per column; both broadcast as [1, C, 1])."""
    t = age + model.t_0
    g_drift = np.where(t > model.t_0, g_prog * (t / model.t_0) ** (-(nu * s)), g_prog) * np.exp(f_exp * ea0)
    sig_noise = model.read_q(g_prog) * np.sqrt(np.log((t + model.t_read) / (2 * model.t_read)))
    g_final = g_drift + np.abs(g_drift) * model.read_noise_scale * sig_noise * z
    return np.maximum(g_final, 0.0)


def weights(arr, ea0, H, t_write, t, z, read_dT=0.0, sel=None, kind='lg2018'):
    """Weights of the columns `sel` (boolean mask; default all) read at time t (column c written at t_write[c]) under
    history H, read at T(t) + read_dT. Columns outside sel are NaN."""
    model = arr.model
    C = arr.n_cols
    sel = np.ones(C, dtype=bool) if sel is None else sel
    T_R = temp_at(H, t) + read_dT
    age = np.ones(C)
    s = np.ones(C)
    fe = np.zeros(C)
    for tw in np.unique(t_write[sel]):
        c = (t_write == tw) & sel
        a = t - tw
        assert a > 0, 'read before the write'
        u, T_iso = relax(H, tw, t, model.t_0, kind)
        age[c] = a
        s[c] = 1.0 if T_iso == T_R else (u / T_R) / np.log((a + model.t_0) / model.t_0)
        T_P = temp_at(H, tw)
        fe[c] = -(1.0 / T_R - 1.0 / T_P) / KB
    g = thermal_read(model, arr.g_prog[:, sel], arr.nu[:, sel], ea0[:, sel], age[sel][None, :, None], s[sel][None, :, None],
                     fe[sel][None, :, None], z[:, sel])
    out = np.full((C, arr.d), np.nan)
    out[sel] = (g[0] - g[1]) / arr.scale[sel]
    return out


def daily_history(seed, amp, t_end):
    """Ambient temperature constant over each day (days from 06:00 to 06:00, so that no change falls on a write),
    T0 + amp * x_d with x_d ~ U(-1, 1) drawn per device seed (stream 76) and the same for every amplitude: the history
    of the chip that carries that device seed, scaled."""
    n = int(np.ceil(t_end / fs.DAY)) + 2
    x = fs.rng_for(seed, STREAM_AMBIENT, 0, 0).uniform(-1.0, 1.0, n)
    return [((d - 1) * fs.DAY + 6 * 3600.0, T0 + amp * x[d]) for d in range(n)]


def history_of(cell, seed, t_end):
    if 'daily_amp' in cell:
        assert 'hist' not in cell
        return merged(daily_history(seed, float(cell['daily_amp']), t_end))
    return merged(cell.get('hist', []))


def check_reference_window(H, write_times):
    """The 60-s reference read must lie in the piece of its write (then it is the device model's reference read)."""
    for tw in write_times:
        assert not any(tw < s <= tw + e8s.CAL_DELAY for s, _ in H[1:]), 'a temperature change within 60 s of a write'


# ---------------------------------------------------------------- simulation
def simulate_temp(task, model, seeds, write_times, dts, cells, log=None):
    """res[metric][seed, cell, policy, offset] as E8.3; res['gain'][seed, cell, offset, session]: the S2 gain of every
    session; res['gain_nf']: the same gain from reads without read noise (reference and calibration reads; the
    systematic part, for the gain labels); res['checks']: identity checks on the first read. Cells with the same (hist, t_base, read_dT, ea0) share
    the score read."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    qs = sess[L]
    sc = sess
    cols = np.arange(C)
    GR = es.groupings(sc, K, es.block_ids(sess))
    res = {m: np.full((len(seeds), len(cells), len(POLICIES), len(dts)), np.nan) for m in METRICS}
    res['gain'] = np.full((len(seeds), len(cells), len(dts), K + 1), np.nan)
    res['gain_nf'] = np.full((len(seeds), len(cells), len(dts), K + 1), np.nan)
    res['checks'] = None
    t_end = max(float(c.get('t_base', wt[K])) for c in cells) + max(dts)
    tw = {'S': wt[sess], 'H': np.full(C, wt[0]), 'F': np.full(C, wt[K])}
    for si, seed in enumerate(seeds):
        Hs = [history_of(c, seed, t_end) for c in cells]
        for H in Hs:
            check_reference_window(H, wt)
        groups = {}
        for ci, c in enumerate(cells):
            key = (tuple(Hs[ci]), float(c.get('t_base', wt[K])), float(c.get('read_dT', 0.0)), tuple(c.get('ea0', ('none',))), c.get('relax', 'lg2018'))
            groups.setdefault(key, []).append(ci)
        arr, _ = e3s.program(model, task, seed, None)
        Wref = arr.weights_at(cols, np.full(C, e8s.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_abs, _ = e8s.cal_read('exact', Wref, None)
        ref_nf, _ = e8s.cal_read('exact', arr.weights_at(cols, np.full(C, e8s.CAL_DELAY), np.zeros((2, C, d))), None)
        ea0_cache = {}
        for key, cis in groups.items():
            Hh, t_base, read_dT, spec, kind = list(key[0]), key[1], key[2], key[3], key[4]
            if spec not in ea0_cache:
                ea0_cache[spec] = ea0_of(model, arr.g_target, spec)
            ea0 = ea0_cache[spec]
            for j, dt in enumerate(dts):
                t_e = t_base + dt
                z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
                zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
                W = {s: weights(arr, ea0, Hh, tw[s], t_e, z, read_dT, kind=kind) for s in tw}
                if res['checks'] is None:
                    res['checks'] = identity_checks(arr, cols, wt, sess, t_e, z, model)
                    assert res['checks']['ok'], f"identity checks failed: {res['checks']}"
                Y = {s: Q @ W[s].T for s in tw}
                cache = {}
                for ci in cis:
                    cal = cells[ci].get('cal', 'trig')
                    cur = current_reads(arr, ea0, Hh, tw, sess, wt, K, t_e, j, seed, cal, read_dT, zc, cells[ci], cache, kind)
                    g = {'S1': es.gain_of('global', ref_abs, cur['S'][0], GR), 'H': es.gain_of('global', ref_abs, cur['H'][0], GR),
                         'S2': es.gain_of('session', ref_abs, cur['S'][0], GR), 'Hs': es.gain_of('session', ref_abs, cur['H'][0], GR),
                         'CNd': 1.0 / cur['S'][1], 'HCNd': 1.0 / cur['H'][1], 'F': es.gain_of('global', ref_abs, cur['F'][0], GR)}
                    for pi, p in enumerate(POLICIES):
                        if p not in cells[ci].get('policies', POLICIES):
                            continue
                        s = 'S' if p in ('S1', 'S2', 'CNd') else ('F' if p == 'F' else 'H')
                        mv = s81.metrics_of(Y[s] * g[p], L, qs, sc, K)
                        for mi, m in enumerate(METRICS):
                            res[m][si, ci, pi, j] = mv[mi]
                    res['gain'][si, ci, j] = np.array([g['S2'][sc == k][0] for k in range(K + 1)])
                    cn = current_reads(arr, ea0, Hh, tw, sess, wt, K, t_e, j, seed, cal, read_dT, zc, cells[ci], cache, kind, nf=True)
                    gn = es.gain_of('session', ref_nf, cn['S'][0], GR)
                    res['gain_nf'][si, ci, j] = np.array([gn[sc == k][0] for k in range(K + 1)])
        if log is not None:
            log(f'  seed {seed}: done')
    return res


def last_event(age_now, q):
    """Latest log-clock event of a group of age age_now: (key, age at the event)."""
    return es.clock_index(age_now, CLOCK_R, CLOCK_PHASES[q])


def calibration_times(mode, q, t_ws, t_e, changes, t_trig):
    """For every write time in t_ws (the groups of one scenario): (time of the calibration in use at t_e, source),
    source = ('own', key) for the group's own clock event, ('all', None) for a read of all columns at that instant."""
    own = {tw: (tw + last_event(t_e - tw, q)[1], ('own', last_event(t_e - tw, q)[0])) for tw in t_ws}
    out = {}
    for tw in t_ws:
        t, src = own[tw]
        if mode in ('joint', 'jointrestart'):                     # every clock event of any group reads all columns
            tj = max(own[x][0] for x in t_ws)
            if tj > t:
                t, src = tj, ('all', None)
        if mode == 'clocktrig' and t_trig is not None and t < t_trig <= t_e:
            t, src = t_trig, ('all', None)
        if mode in ('restart', 'jointrestart'):                   # at every change: all columns, then a log clock from the change
            for tc in changes:
                if tc > t_e or tc < tw + e8s.CAL_DELAY:
                    continue
                tr = tc + (last_event(t_e - tc, q)[1] if t_e - tc >= e8s.CAL_DELAY else 0.0)
                if tr > t:
                    t, src = tr, ('all', None)
        out[tw] = (t, src)
    return out


def current_reads(arr, ea0, H, tw, sess, wt, K, t_e, j, seed, cal, read_dT, zc, cell, cache, kind='lg2018', nf=False):
    """Calibration readouts (mean |w|, L2 per column) of the scenarios S, H, F for one calibration mode.
    Noise of the reads: trig and hold the evaluation's calibration read (stream 6, as E8.3); a group's own log-clock
    event the stream of E2 / E3.6 for ratio 1.2 and phase q (STREAM_LOG0 + q, keyed by session and event, scenario S)
    or streams 81 (H) / 82 (F); a read of all columns at an instant (joint events, restarts, triggers) stream 83 keyed by
    the scenario and the instant in ms."""
    C, d = arr.n_cols, arr.d
    if nf:
        zc = np.zeros((2, C, d))
    if cal == 'trig':
        if ('trig', nf) not in cache:
            cache[('trig', nf)] = {s: e8s.cal_read('exact', weights(arr, ea0, H, tw[s], t_e, zc, read_dT, kind=kind), None) for s in tw}
        return cache[('trig', nf)]
    if cal == 'hold':
        if ('hold', nf) not in cache:
            cache[('hold', nf)] = {s: e8s.cal_read('exact', weights(arr, ea0, H, tw[s], t_e, zc, 0.0, kind=kind), None) for s in tw}
        return cache[('hold', nf)]
    mode, q = cal
    assert mode in CLOCK_MODES, mode
    t_trig = float(cell['t_trig']) if mode == 'clocktrig' else None
    changes = [float(x) for x in cell.get('changes', [])]
    out = {}
    for si_, s in enumerate(('S', 'H', 'F')):
        ab, l2 = np.zeros(C), np.zeros(C)
        times = calibration_times(mode, q, list(np.unique(tw[s])), t_e, changes, t_trig)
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
                        zz = fs.rng_for(seed, STREAM_CLOCK_H if s == 'H' else STREAM_CLOCK_F, q, src[1]).standard_normal((2, C, d))
                    cache[ck] = e8s.cal_read('exact', weights(arr, ea0, H, tw[s], t_c, zz, 0.0, sel=c, kind=kind), None)
                r = cache[ck]
            else:
                ck = ('all', s, round(t_c * 1000.0), nf)
                if ck not in cache:
                    zz = np.zeros((2, C, d)) if nf else fs.rng_for(seed, STREAM_ALL, si_, int(round(t_c * 1000.0))).standard_normal((2, C, d))
                    present = tw[s] < t_c
                    cache[ck] = e8s.cal_read('exact', weights(arr, ea0, H, tw[s], t_c, zz, 0.0, sel=present, kind=kind), None)
                r = cache[ck]
            ab[c], l2[c] = r[0][c], r[1][c]
        out[s] = (ab, l2)
    return out


def identity_checks(arr, cols, wt, sess, t_e, z, model):
    """(1) under T0 the thermal read is the device model's read, bit for bit; (2) at any constant temperature, with
    every E_a0 variant, the weights equal those under T0 (relative 1e-12); (3) for both relaxation forms two pieces at
    one temperature give T ln((a + t_0) / t_0) (relative 1e-12); (4) through relax() at a constant temperature
    (du / T) / ln((a + t_0) / t_0) = 1 within 1e-12 for both forms (the read uses s = 1 there by a shortcut)."""
    tws = wt[sess]
    W0 = weights(arr, np.zeros_like(arr.g_target), merged([]), tws, t_e, z)
    Wm = arr.weights_at(cols, t_e - tws, z)
    c1 = bool(np.array_equal(W0, Wm))
    c2 = 0.0
    for T in (233.15, 273.15, 358.15):
        for spec in (('flat', 0.21), ('ramp', 0.30, 0.04)):
            ea0 = ea0_of(model, arr.g_target, spec)
            WT = weights(arr, ea0, merged([(-1e12, T)]), tws, t_e, z)
            c2 = max(c2, float(np.abs(WT - Wm).max() / np.abs(Wm).max()))
    c3, c4 = 0.0, 0.0
    for kind in ('lg2018', 'kim'):
        for T in (233.15, 340.0):
            for a in (60.0, 3600.0, 5e6):
                du, _ = relax(merged([(-1e12, T)]), 0.0, a, model.t_0, kind)
                c4 = max(c4, abs((du / T) / np.log((a + model.t_0) / model.t_0) - 1.0))
        for T in (260.0, 330.0):
            u1, _ = relax([(-np.inf, T0), (-1e12, T), (400.0, T)], 0.0, 1000.0, model.t_0, kind)     # two pieces at one temperature
            c3 = max(c3, abs(u1 - T * np.log((1000.0 + model.t_0) / model.t_0)) / u1)
    ok = bool(c1 and c2 < 1e-12 and c3 < 1e-12 and c4 < 1e-12)
    return dict(ok=ok, model_read_bit_identical=c1, constant_temperature=c2, composition=float(c3), relax_constant_temperature=float(c4))
