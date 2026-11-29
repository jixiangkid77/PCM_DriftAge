"""E6.1 engine (NumPy only): the temperature rule as a whole, evaluated on the session gains without read noise at
dense instants, on the temperature model and device models of E6 (e6_sim.py, unchanged; its functions are used here).

The rule, as one unit would run it:
  1  all sessions are calibrated together: every log-clock event of any session (60 s * 1.2^(m + p) after its write,
     the clock of the paper) reads all sessions, and every session uses the latest read (mode 'joint' of E6);
  2  a temperature trigger: at a change of the temperature, if it differs by more than theta from the temperature at
     the latest read of all sessions, all sessions are read at once (ideal sensor; |dT| > theta + 1e-9 K, so that a
     difference equal to theta in exact arithmetic does not trigger);
  3  after a trigger one restart clock runs from the trigger (reads at d0 and at d0 * r_r^(m + p) after it, d0 = 60 s
     unless stated); a new trigger re-arms it (the earlier restart clock stops). Without restart only the triggered read.
Unlike 'jointrestart' of E6 (a restart at every listed change, every earlier restarted clock kept), the rule triggers
only above theta and keeps one restart clock, as a unit with one extra time stamp would; after one step larger than
theta the two are the same schedule.

What is computed (no score read, no accuracy: E6 labels its cells by the gain error, and so does E6.1):
  for every device, scenario (a temperature history), mode and clock phase, at the evaluation instants of that mode and
  phase, the session gains of S2 (reference readout over calibration readout, mean |w| per session, both without read
  noise) with the calibration reads of the mode, relative to the base session and to recalibration at the evaluation
  instant: e[k] = (g_k / g_0) / (g_k / g_0 recalibrated) - 1. The same at the same instants for the joint clock at
  the constant temperature T0 (the baseline, b) and for the mode's own read instants replayed at T0 (p: what the
  schedule alone does). Over the devices the sums of |e|, |b|, |p| and the largest |e| are kept per instant and session.

Evaluation instants of a mode and phase (simulate_cells): the common instants of the scenario (a log grid from every
anchor and other listed instants; a scenario can give the modes with a restart clock another list) and an instant
PRE_READ_S before every read of that mode and phase, where its calibration is oldest; an instant closer than NEAR_S to a read of the mode is left out (the error there is 0 by
construction). From 60 s after the last write every session uses the same read (the latest read of all sessions), so
the calibration in use is the latest instant of the list of reads (enumerate_reads); this is asserted against
rule_times, the definition of the rule session by session, at every instant.

The readout without read noise is computed directly, mean_d |G+ - G-| / scale with G = G_prog exp(-nu du / T_R +
E_a0 f); it equals e8_sim.cal_read('exact', e61_sim.weights(..., z = 0)) to rounding and e61_sim.weights equals
e6_sim.weights bit for bit (History.relax repeats e6_sim.relax from cached front positions). simulate_gains is the
path through the functions of E6 (rule_times, the read path, e2_sim.gain_of): it reproduces gains of E6 bit for bit
(regression), and on the first device simulate_cells is compared with it in every scenario, mode and phase.

Temperature histories are piecewise constant in absolute time: steps and excursions, a linear ramp in steps of at most
0.02 K, a sine with a period of one day in pieces of 72 s with a given phase; none depends on the device seed.
"""
import bisect
import numpy as np

import e6_sim as s6                 # first: it sets up the import paths
import e8_sim as e8s
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs

T0, CAL, KB = s6.T0, e8s.CAL_DELAY, s6.KB
NQ = len(s6.CLOCK_PHASES)
TIE_K = 1e-9
SINE_PIECE_S, RAMP_STEP_K = 72.0, 0.02
PRE_READ_S = 0.1                    # an evaluation this long before every read of a mode
NEAR_S = 1e-6                       # an evaluation closer than this to a read of its own mode is left out


# ---------------------------------------------------------------- histories
class History:
    """A merged history (e6_sim.merged) with fast lookup and cached relaxation."""

    def __init__(self, pieces):
        self.pieces = pieces
        self.starts = np.array([s for s, _ in pieces[1:]], dtype=float)
        self.temps = np.array([T for _, T in pieces], dtype=float)
        self.constant = len(pieces) == 1
        self._traj = {}

    def temp(self, t):
        return float(self.temps[np.searchsorted(self.starts, t, side='right')])

    def relax(self, t_w, t_e, t_0, kind):
        """e6_sim.relax(self.pieces, t_w, t_e, t_0, kind), with the front positions at the changes after t_w cached."""
        key = (float(t_w), float(t_0), kind)
        if key not in self._traj:
            i0 = int(np.searchsorted(self.starts, t_w, side='right'))
            T_P = float(self.temps[i0])
            u0 = T_P * np.log(t_0 / s6.tau_of(kind, T_P, t_0))
            E = self.starts[i0:]
            ub = np.empty(len(E))
            u, a = u0, float(t_w)
            for n in range(len(E)):
                T, b = float(self.temps[i0 + n]), float(E[n])
                u = T * np.logaddexp(u / T, np.log((b - a) / s6.tau_of(kind, T, t_0)))
                ub[n], a = u, b
            self._traj[key] = (i0, u0, T_P, E, ub)
        i0, u0, T_P, E, ub = self._traj[key]
        n = int(np.searchsorted(E, t_e, side='left'))
        if n == 0:
            u, a, T = u0, float(t_w), T_P
        else:
            u, a, T = float(ub[n - 1]), float(E[n - 1]), float(self.temps[i0 + n])
        u = T * np.logaddexp(u / T, np.log((t_e - a) / s6.tau_of(kind, T, t_0)))
        return u - u0, (T_P if n == 0 else None)


def sine_history(amp, phase_deg, t_end):
    """T0 + amp sin(2 pi t / day + phase) at the middle of every piece of SINE_PIECE_S, from t = 0."""
    n = int(np.ceil(t_end / SINE_PIECE_S)) + 1
    ph = np.deg2rad(phase_deg)
    return [(k * SINE_PIECE_S, T0 + amp * np.sin(2.0 * np.pi * (k + 0.5) * SINE_PIECE_S / fs.DAY + ph)) for k in range(n)]


def ramp_history(t_on, dT, duration):
    """Linear from T0 to T0 + dT over `duration` from t_on, in equal steps of at most RAMP_STEP_K, then constant."""
    n = int(np.ceil(abs(dT) / RAMP_STEP_K - 1e-9))
    return [(t_on + i * duration / n, T0 + dT * (i + 1) / n) for i in range(n)]


def weights(arr, ea0, H, t_write, t, z, sel=None, kind='lg2018'):
    """e6_sim.weights (read at the temperature of the instant) with the cached relaxation of a History."""
    model = arr.model
    C = arr.n_cols
    sel = np.ones(C, dtype=bool) if sel is None else sel
    T_R = H.temp(t)
    age = np.ones(C)
    s = np.ones(C)
    fe = np.zeros(C)
    for tw in np.unique(t_write[sel]):
        c = (t_write == tw) & sel
        a = t - tw
        assert a > 0, 'read before the write'
        u, T_iso = H.relax(tw, t, model.t_0, kind)
        age[c] = a
        s[c] = 1.0 if T_iso == T_R else (u / T_R) / np.log((a + model.t_0) / model.t_0)
        T_P = H.temp(tw)
        fe[c] = -(1.0 / T_R - 1.0 / T_P) / KB
    g = s6.thermal_read(model, arr.g_prog[:, sel], arr.nu[:, sel], ea0[:, sel], age[sel][None, :, None], s[sel][None, :, None],
                        fe[sel][None, :, None], z[:, sel])
    out = np.full((C, arr.d), np.nan)
    out[sel] = (g[0] - g[1]) / arr.scale[sel]
    return out


def readout(arr, ea0, H, t_write, t, kind):
    """Mean |w| per column without read noise at time t (NaN for a column not yet written)."""
    model = arr.model
    C = arr.n_cols
    T_R = H.temp(t)
    a = np.full(C, np.nan)
    fe = np.zeros(C)
    for tw in np.unique(t_write):
        if t - tw <= 0:
            continue
        c = t_write == tw
        u, T_iso = H.relax(tw, t, model.t_0, kind)
        a[c] = np.log((t - tw + model.t_0) / model.t_0) if T_iso == T_R else u / T_R
        fe[c] = -(1.0 / T_R - 1.0 / H.temp(tw)) / KB
    ok = ~np.isnan(a)
    g = arr.g_prog[:, ok] * np.exp(-arr.nu[:, ok] * a[ok][None, :, None] + ea0[:, ok] * fe[ok][None, :, None])
    out = np.full(C, np.nan)
    out[ok] = np.abs(g[0] - g[1]).mean(1) / arr.scale[ok, 0]
    return out


def readout_exact(arr, ea0, H, t_write, t, kind):
    """The same through the read path of E6: e8_sim.cal_read('exact') of the weights read with zero noise."""
    sel = t_write < t
    W = weights(arr, ea0, H, t_write, t, np.zeros((2, arr.n_cols, arr.d)), sel=sel, kind=kind)
    out = np.full(arr.n_cols, np.nan)
    out[sel] = e8s.cal_read('exact', W[sel], None)[0]
    return out


# ---------------------------------------------------------------- the rule
def delay_event(elapsed, r, q, d0):
    """Latest event of a log clock with first delay d0 at or before `elapsed` (>= d0): (number of events so far, delay)."""
    p = s6.CLOCK_PHASES[q]
    key, age = es.clock_index(elapsed * (CAL / d0), r, p)
    return key + (1 if p > 0 else 0), age * (d0 / CAL)


def joint_latest(t_ws, t, q):
    """Latest joint clock event at or before t (None before the first calibration of the first session)."""
    xs = [tw + s6.last_event(t - tw, q)[1] for tw in t_ws if t - tw >= CAL]
    return max(xs) if xs else None


def restart_latest(trigs, t, q, r_r, restart, d0=CAL):
    """Latest read caused by the temperature trigger at or before t: the last trigger, or the last event of its
    restart clock (None without a trigger before t)."""
    i = bisect.bisect_right(trigs, t)
    if i == 0:
        return None
    g = trigs[i - 1]
    if restart and t - g >= d0:
        return g + delay_event(t - g, r_r, q, d0)[1]
    return g


def triggers(H, t_ws, q, theta, r_r, restart, d0, t_end, joint_at_changes=None):
    """Instants at which the rule reads all sessions because the temperature differs by more than theta from the
    temperature at the latest read of all sessions (checked at every change of the temperature up to t_end).
    joint_at_changes: joint_latest at every change (it does not depend on the variant), if already computed."""
    out = []
    for n, c in enumerate(H.starts):
        c = float(c)
        if c > t_end:
            break
        jl = joint_latest(t_ws, c, q) if joint_at_changes is None else joint_at_changes[n]
        cand = [x for x in (jl, restart_latest(out, c, q, r_r, restart, d0)) if x is not None]
        if cand and abs(H.temp(c) - H.temp(max(cand))) > theta + TIE_K:
            out.append(c)
    return out


def rule_times(t_ws, t_e, q, trigs, r_r, restart, d0=CAL):
    """For every write time: the instant of the calibration in use at t_e (the joint clock, or a later triggered read)."""
    base = s6.calibration_times('joint', q, t_ws, t_e, [], None)
    out = {tw: base[tw][0] for tw in t_ws}
    t_r = restart_latest(trigs, t_e, q, r_r, restart, d0)
    if t_r is not None:
        for tw in t_ws:
            if t_r > out[tw] and t_r >= tw + CAL:
                out[tw] = t_r
    return out


def count_reads(t_ws, t1, t2, q, trigs, r_r, restart, d0=CAL):
    """Reads of all sessions in [t1, t2]: clock events of every session, triggers, events of the restart clock."""
    p = s6.CLOCK_PHASES[q]

    def n_clock(t):
        return sum(es.clock_index(t - tw, s6.CLOCK_R, p)[0] + (1 if p > 0 else 0) for tw in t_ws if t - tw >= CAL)

    def n_restart(elapsed):
        return delay_event(elapsed, r_r, q, d0)[0] if elapsed >= d0 else 0
    n = n_clock(t2) - n_clock(t1)
    tr = [g for g in trigs if g <= t2]
    n += len([g for g in tr if g >= t1])
    if restart:
        for g, nxt in zip(tr, tr[1:] + [np.inf]):
            hi = min(nxt, t2) - g
            lo = t1 - g
            n += n_restart(hi) - (n_restart(lo) if lo > 0 else 0) if hi > max(lo, 0) else 0
    return n


def clock_events(t_start, r, q, d0, t_hi):
    """Every event up to t_hi of a log clock started at t_start: t_start + d0 and t_start + d0 r^(m + p), m >= 0 (with
    the expressions of delay_event and e2_sim.clock_index, so that an event listed here is the event found there)."""
    p = s6.CLOCK_PHASES[q]
    out = [t_start + CAL * (d0 / CAL)] if t_start + CAL * (d0 / CAL) <= t_hi else []
    m = 0
    while True:
        t = t_start + (CAL * r ** (m + p)) * (d0 / CAL)
        if t > t_hi:
            return out
        out.append(t)
        m += 1


def enumerate_reads(t_ws, q, trigs, r_r, restart, d0, t_lo, t_hi):
    """Sorted instants in [t_lo, t_hi] at which a mode reads all sessions: the clock events of every session (ratio
    1.2), the triggers, and the events of the restart clock of every trigger up to the next trigger."""
    out = set()
    for tw in t_ws:
        out.update(clock_events(tw, s6.CLOCK_R, q, CAL, t_hi))
    tr = [g for g in trigs[max(bisect.bisect_right(trigs, t_lo) - 1, 0):] if g <= t_hi]
    out.update(tr)
    if restart:
        for g, nxt in zip(tr, tr[1:] + [np.inf]):
            out.update(clock_events(g, r_r, q, d0, min(nxt, t_hi)))
    return np.array(sorted(x for x in out if t_lo <= x <= t_hi))


def mode_instants(common, reads, t_min, t_base, t_hi, pre=None):
    """Evaluation instants of one mode and phase: the common instants and PRE_READ_S before every read R of the mode
    with t_base < R <= t_hi (pre = (until, min_gap): only the reads up to `until` that come at least min_gap after the
    previous read of the mode); later than t_min, at most t_hi; an instant closer than NEAR_S to a read of the mode
    is left out. Returns (instants, number left out)."""
    R = np.asarray(reads, dtype=float)
    sel = (R > t_base) & (R <= t_hi)
    if pre is not None:
        sel &= (R <= pre[0]) & (np.diff(R, prepend=-np.inf) >= pre[1])
    cand = np.unique(np.concatenate([np.asarray(common, dtype=float), R[sel] - PRE_READ_S]))
    cand = cand[(cand > t_min) & (cand <= t_hi)]
    i = np.searchsorted(R, cand)
    near = (np.abs(R[np.minimum(i, len(R) - 1)] - cand) < NEAR_S) | (np.abs(cand - R[np.maximum(i - 1, 0)]) < NEAR_S)
    return cand[~near], int(near.sum())


# ---------------------------------------------------------------- simulation
def session_gains(ref, ab_by_tw, t_ws, tw_cols, GR, K):
    """S2 gains per session from the reference readout and, for every write time, the readout in use."""
    cur = np.empty_like(ref)
    for tw in t_ws:
        c = tw_cols == tw
        cur[c] = ab_by_tw[tw][c]
    g = es.gain_of('session', ref, cur, GR)
    return g


def simulate_gains(task, model, seeds, write_times, scenarios, exact=False, keep_gains=False, log=None):
    """scenarios: dicts with 'label', 'pieces' (a merged history), 'instants' (absolute, sorted), 'ea0', 'relax',
    'modes': [(name, cal)], cal = ('joint',) or ('rule', theta, r_r, restart, d0), and 'window' (t1, t2) for the reads.
    Returns per scenario label a dict of arrays:
      e[seed, mode, q, instant, session 1..K]   gain error of the mode against trig, in %
      p[seed, mode, q, instant, session 1..K]   the same with the read instants replayed at constant temperature
      reads[mode, q]                            reads of all sessions in the window
      triggers[mode, q]                         triggers in the window
    (with keep_gains also g[seed, mode, q, instant, session 0..K] and g_trig[seed, instant, session], the gains themselves;
    with exact every readout goes through the read path of E6, for the regression against the arrays of E6)
    and 'checks': the largest relative difference between the direct readout and the read path of E6 (one read per
    device and scenario), and whether the weights equal e6_sim.weights bit for bit (first device, every history)."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess = task['P'], task['sess']
    fs.check_task(task)
    C, d = P.shape
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    first = np.array([np.flatnonzero(sess == k)[0] for k in range(K + 1)])
    tw_cols = wt[sess]
    t_ws = [float(x) for x in np.unique(tw_cols)]
    Hconst = History(s6.merged([]))
    hist, trig_cache, jl_cache = {}, {}, {}
    for sc in scenarios:
        key = id(sc['pieces'])
        if key not in hist:
            s6.check_reference_window(sc['pieces'], wt)
            hist[key] = History(sc['pieces'])

    def trig_of(sc, q, cal):
        t_end = sc['instants'][-1]
        k = (id(sc['pieces']), q, cal, t_end, sc['window'][1])
        if k not in trig_cache:
            H = hist[id(sc['pieces'])]
            jk = (id(sc['pieces']), q)
            if jk not in jl_cache:
                jl_cache[jk] = [joint_latest(t_ws, float(c), q) for c in H.starts]
            trig_cache[k] = triggers(H, t_ws, q, cal[1], cal[2], cal[3], cal[4], max(t_end, sc['window'][1]), jl_cache[jk])
        return trig_cache[k]

    res = {sc['label']: dict(e=np.full((len(seeds), len(sc['modes']), NQ, len(sc['instants']), K), np.nan, dtype=np.float32),
                             p=np.full((len(seeds), len(sc['modes']), NQ, len(sc['instants']), K), np.nan, dtype=np.float32),
                             reads=np.zeros((len(sc['modes']), NQ)), triggers=np.zeros((len(sc['modes']), NQ))) for sc in scenarios}
    if keep_gains:
        for sc in scenarios:
            res[sc['label']]['g'] = np.full((len(seeds), len(sc['modes']), NQ, len(sc['instants']), K + 1), np.nan)
            res[sc['label']]['g_trig'] = np.full((len(seeds), len(sc['instants']), K + 1), np.nan)
    for sc in scenarios:
        for mi, (name, cal) in enumerate(sc['modes']):
            for q in range(NQ):
                tr = trig_of(sc, q, cal) if cal[0] == 'rule' else []
                t1, t2 = sc['window']
                res[sc['label']]['reads'][mi, q] = count_reads(t_ws, t1, t2, q, tr, cal[2] if cal[0] == 'rule' else s6.CLOCK_R,
                                                              cal[0] == 'rule' and cal[3], cal[4] if cal[0] == 'rule' else CAL)
                res[sc['label']]['triggers'][mi, q] = len([g for g in tr if t1 <= g <= t2])
    worst_fast, weights_equal = 0.0, True
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        ref = e8s.cal_read('exact', arr.weights_at(cols, np.full(C, CAL), np.zeros((2, C, d))), None)[0]
        ea0_cache, const_cache = {}, {}

        def read_const(t):
            if t not in const_cache:
                const_cache[t] = (readout_exact if exact else readout)(arr, ea0_cache[('none',)], Hconst, tw_cols, t, 'lg2018')
            return const_cache[t]

        ea0_cache[('none',)] = s6.ea0_of(model, arr.g_target, ('none',))
        for sc in scenarios:
            H, kind, spec = hist[id(sc['pieces'])], sc['relax'], tuple(sc['ea0'])
            if spec not in ea0_cache:
                ea0_cache[spec] = s6.ea0_of(model, arr.g_target, spec)
            ea0 = ea0_cache[spec]
            cache = {}

            def read(t):
                if t not in cache:
                    cache[t] = (readout_exact if exact else readout)(arr, ea0, H, tw_cols, t, kind)
                return cache[t]

            t_chk = sc['instants'][len(sc['instants']) // 2]
            a, b = readout(arr, ea0, H, tw_cols, t_chk, kind), readout_exact(arr, ea0, H, tw_cols, t_chk, kind)
            worst_fast = max(worst_fast, float(np.nanmax(np.abs(a - b) / b)))
            if si == 0:
                z = fs.rng_for(seed, es.STREAM_READ, K, 0).standard_normal((2, C, d))
                if len(H.starts) <= 500:
                    weights_equal &= bool(np.array_equal(weights(arr, ea0, H, tw_cols, t_chk, z, kind=kind), s6.weights(arr, ea0, H.pieces, tw_cols, t_chk, z, kind=kind)))
                else:                                        # a long history: the newest session only (e6_sim.relax is slow)
                    sel = tw_cols == wt[K]
                    weights_equal &= bool(np.array_equal(weights(arr, ea0, H, tw_cols, t_chk, z, sel=sel, kind=kind),
                                                         s6.weights(arr, ea0, H.pieces, tw_cols, t_chk, z, sel=sel, kind=kind), equal_nan=True))
            out = res[sc['label']]
            for j, t_e in enumerate(sc['instants']):
                g_trig = session_gains(ref, {tw: read(t_e) for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                g_trig0 = session_gains(ref, {tw: read_const(t_e) for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                if keep_gains:
                    out['g_trig'][si, j] = g_trig
                for mi, (name, cal) in enumerate(sc['modes']):
                    for q in range(NQ):
                        if cal[0] == 'joint':
                            tc = {tw: x[0] for tw, x in s6.calibration_times('joint', q, t_ws, t_e, [], None).items()}
                        else:
                            tc = rule_times(t_ws, t_e, q, trig_of(sc, q, cal), cal[2], cal[3], cal[4])
                        g = session_gains(ref, {tw: read(tc[tw]) for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                        g0 = session_gains(ref, {tw: read_const(tc[tw]) for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                        if keep_gains:
                            out['g'][si, mi, q, j] = g
                        out['e'][si, mi, q, j] = ((g[1:] / g[0]) / (g_trig[1:] / g_trig[0]) - 1.0) * 100.0
                        out['p'][si, mi, q, j] = ((g0[1:] / g0[0]) / (g_trig0[1:] / g_trig0[0]) - 1.0) * 100.0
        if log is not None:
            log(f'  seed {seed}: done')
    res['checks'] = dict(ok=bool(worst_fast < 1e-10 and weights_equal), direct_readout_vs_read_path=worst_fast, weights_equal_e6=bool(weights_equal))
    return res


# ---------------------------------------------------------------- simulation at the instants of every mode
def session_sums(dev, ea0, H, t, kind):
    """Sum over the columns of every session of the mean |w| without read noise at time t (every column written):
    the direct readout of `readout`, with the same operations in the buffers of the device."""
    arr, sess, wt = dev['arr'], dev['sess'], dev['wt']
    model = arr.model
    T_R = H.temp(t)
    a = np.empty(len(wt))
    fe = np.zeros(len(wt))
    for k, tw in enumerate(wt):
        assert t - tw > 0, 'a column is not yet written'
        u, T_iso = H.relax(tw, t, model.t_0, kind)
        a[k] = np.log((t - tw + model.t_0) / model.t_0) if T_iso == T_R else u / T_R
        fe[k] = -(1.0 / T_R - 1.0 / H.temp(tw)) / KB
    x, y = dev['buf']
    np.multiply(dev['neg_nu'], a[sess][None, :, None], out=x)
    if ea0 is not None:
        np.multiply(ea0, fe[sess][None, :, None], out=y)
        x += y
    np.exp(x, out=x)
    x *= arr.g_prog
    w = np.subtract(x[0], x[1], out=y[0])
    np.abs(w, out=w)
    return np.bincount(sess, weights=w.mean(1) / arr.scale[:, 0], minlength=len(wt))


def schedule(H, t_ws, t_min, sc):
    """Device-independent part of one scenario: per mode and clock phase the reads, the evaluation instants, the
    calibration in use at every instant (the mode's and the joint clock's), and the instants at which a readout is needed."""
    t_base, t_hi = sc['t_base'], sc['t_hi']
    t_lo = min(t_base, t_min)
    out = dict(cells={}, reads=np.zeros((len(sc['modes']), NQ)), triggers=np.zeros((len(sc['modes']), NQ)), left_out=np.zeros((len(sc['modes']), NQ)))
    n_checked = 0
    for q in range(NQ):
        Rj = enumerate_reads(t_ws, q, [], s6.CLOCK_R, False, CAL, t_lo, t_hi)
        jl = None
        for mi, (name, cal) in enumerate(sc['modes']):
            if cal[0] == 'joint':
                trig, R, par = [], Rj, (s6.CLOCK_R, False, CAL)
            else:
                if jl is None:
                    jl = [joint_latest(t_ws, float(c), q) for c in H.starts if c <= t_hi]
                par = (cal[2], cal[3], cal[4])
                trig = triggers(H, t_ws, q, cal[1], cal[2], cal[3], cal[4], t_hi, jl)
                R = enumerate_reads(t_ws, q, trig, cal[2], cal[3], cal[4], t_lo, t_hi)
            if 'instants' in sc:                             # given instants (tests): used as they are
                inst, n_out = np.asarray(sc['instants'][(mi, q)], dtype=float), 0
            else:
                with_restart = cal[0] == 'rule' and cal[3]
                inst, n_out = mode_instants(sc['common_restart'] if with_restart and 'common_restart' in sc else sc['common'], R, t_min, t_base, t_hi,
                                            sc.get('pre') if with_restart else None)
            i = np.searchsorted(R, inst, side='right') - 1
            i0 = np.searchsorted(Rj, inst, side='right') - 1
            assert len(inst) and i.min() >= 0 and i0.min() >= 0 and inst.min() >= t_min, 'an evaluation before the first calibration of the newest session'
            tc, tc0 = R[i], Rj[i0]
            if 'instants' not in sc:
                assert np.all(inst - tc >= NEAR_S) and np.all(inst - tc0 >= NEAR_S), 'an evaluation at a read'
                nxt = R[np.minimum(i + 1, len(R) - 1)]
                assert np.all((i + 1 == len(R)) | (nxt - inst >= NEAR_S)), 'an evaluation at a read'
            for t, c in zip(inst, tc):                       # the rule session by session gives the same calibration
                got = rule_times(t_ws, float(t), q, trig, *par)
                assert all(abs(got[tw] - c) < NEAR_S for tw in t_ws), f'{name}, phase {q}: the list of reads and rule_times differ at {t}'
            n_checked += len(inst)
            out['cells'][(mi, q)] = dict(inst=inst, tc=tc, tc0=tc0, trig=trig, par=par)
            out['reads'][mi, q] = int(((R >= t_base) & (R <= t_hi)).sum())
            out['triggers'][mi, q] = len([g for g in trig if t_base <= g <= t_hi])
            out['left_out'][mi, q] = n_out
    C = out['cells'].values()
    out['UH'] = np.unique(np.concatenate([np.r_[c['inst'], c['tc']] for c in C]))
    out['U0'] = np.unique(np.concatenate([np.r_[c['inst'], c['tc'], c['tc0']] for c in C]))
    for c in C:
        c['ie'], c['ic'] = np.searchsorted(out['UH'], c['inst']), np.searchsorted(out['UH'], c['tc'])
        c['je'], c['jc'], c['jb'] = np.searchsorted(out['U0'], c['inst']), np.searchsorted(out['U0'], c['tc']), np.searchsorted(out['U0'], c['tc0'])
    out['n_checked'] = n_checked
    return out


def simulate_cells(task, model, seeds, write_times, scenarios, log=None, keep=False, n_bridge=2):
    """Generator over the scenarios (scenarios with the same history must follow each other): yields (scenario, out).
    scenarios: dicts with 'label', 'pieces' (a merged history), 'ea0', 'relax', 'modes': [(name, cal)], cal = ('joint',) or
    ('rule', theta, r_r, restart, d0), 't_base', 't_hi', 'common' (instants), and for the modes with a restart clock
    'common_restart' (instants that replace 'common', if given) and 'pre' (None or (until, min_gap), the restriction
    of mode_instants); 'instants':
    {(mode index, phase): instants} replaces the instants of mode_instants (tests).
    out:  cells[(mode index, phase)] = dict(inst, tc, sum_e, sum_b, sum_p, max_e): instants, the read in use at each, and [instant, session 1..K] the
          sums over the devices of |e| (the mode), |b| (the joint clock at constant temperature at the same instants)
          and |p| (the reads of the mode replayed at constant temperature), in %, and the largest |e| over the devices
          (with keep also e, b, p: [device, instant, session]);
          reads, triggers [mode, phase] in [t_base, t_hi]; left_out [mode, phase]: instants left out next to a read;
          checks: the direct readout against the read path of E6 (largest relative difference, one read per device),
          the weights against e6_sim.weights (first device), and simulate_cells against the path through the
          functions of E6 (first device, every mode and phase, n_bridge instants: the largest difference of e in %)."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess = task['P'], task['sess']
    fs.check_task(task)
    C, d = P.shape
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    first = np.array([np.flatnonzero(sess == k)[0] for k in range(K + 1)])
    tw_cols = wt[sess]
    t_ws = [float(x) for x in np.unique(tw_cols)]
    assert len(t_ws) == K + 1, 'one write time per session'
    t_min = float(wt[K]) + CAL
    Hconst = History(s6.merged([]))
    devs = []
    for seed in seeds:
        arr, _ = e3s.program(model, task, seed, None)
        ref = e8s.cal_read('exact', arr.weights_at(cols, np.full(C, CAL), np.zeros((2, C, d))), None)[0]
        devs.append(dict(seed=seed, arr=arr, sess=sess, wt=wt, neg_nu=-arr.nu, ref=ref, refsum=np.bincount(sess, weights=ref, minlength=K + 1), ea0={}, M0=None,
                         buf=(np.empty((2, C, d)), np.empty((2, C, d)))))
    cur_id, H, sch = None, None, None
    for n_sc, sc in enumerate(scenarios):
        if id(sc['pieces']) != cur_id:
            cur_id = id(sc['pieces'])
            s6.check_reference_window(sc['pieces'], wt)
            H = History(sc['pieces'])
            sch = None
            for dev in devs:
                dev['M0'] = None
        if sch is None or sch['key'] != (tuple(sc['modes']), sc['t_base'], sc['t_hi'], id(sc.get('common')), id(sc.get('common_restart')), id(sc.get('instants')), sc.get('pre')):
            sch = schedule(H, t_ws, t_min, sc)
            sch['key'] = (tuple(sc['modes']), sc['t_base'], sc['t_hi'], id(sc.get('common')), id(sc.get('common_restart')), id(sc.get('instants')), sc.get('pre'))
            for dev in devs:
                dev['M0'] = None
        kind, spec = sc['relax'], tuple(sc['ea0'])
        UH, U0 = sch['UH'], sch['U0']
        out = dict(cells={k: dict(inst=c['inst'], tc=c['tc'], sum_e=np.zeros((len(c['inst']), K)), sum_b=np.zeros((len(c['inst']), K)), sum_p=np.zeros((len(c['inst']), K)),
                                  max_e=np.zeros((len(c['inst']), K))) for k, c in sch['cells'].items()},
                   reads=sch['reads'], triggers=sch['triggers'], left_out=sch['left_out'])
        if keep:
            for k, c in out['cells'].items():
                for name in ('e', 'b', 'p'):
                    c[name] = np.empty((len(seeds),) + c['sum_e'].shape)
        worst_fast, weights_equal, worst_bridge, n_bridged = 0.0, True, 0.0, 0
        for si, dev in enumerate(devs):
            arr = dev['arr']
            if spec not in dev['ea0']:
                dev['ea0'][spec] = s6.ea0_of(model, arr.g_target, spec)
            ea0 = dev['ea0'][spec]
            ea0_fast = None if spec[0] == 'none' else ea0
            if dev['M0'] is None:
                dev['M0'] = np.array([session_sums(dev, None, Hconst, float(t), 'lg2018') for t in U0])
            MH = np.array([session_sums(dev, ea0_fast, H, float(t), kind) for t in UH])
            GH, G0 = dev['refsum'] / np.maximum(MH, 1e-12), dev['refsum'] / np.maximum(dev['M0'], 1e-12)
            RH, R0 = GH[:, 1:] / GH[:, :1], G0[:, 1:] / G0[:, :1]
            assert np.all(np.isfinite(RH)) and np.all(np.isfinite(R0)), 'a gain is not finite'
            t_chk = float(UH[len(UH) // 2])
            a, b = readout(arr, ea0, H, tw_cols, t_chk, kind), readout_exact(arr, ea0, H, tw_cols, t_chk, kind)
            worst_fast = max(worst_fast, float(np.max(np.abs(a - b) / b)),
                             float(np.max(np.abs(np.bincount(sess, weights=a, minlength=K + 1) / MH[len(UH) // 2] - 1.0))))
            if si == 0:
                z = fs.rng_for(dev['seed'], es.STREAM_READ, K, 0).standard_normal((2, C, d))
                sel = np.ones(C, dtype=bool) if len(H.starts) <= 500 else tw_cols == wt[K]      # a long history: the newest session only
                weights_equal = bool(np.array_equal(weights(arr, ea0, H, tw_cols, t_chk, z, sel=sel, kind=kind),
                                                    s6.weights(arr, ea0, H.pieces, tw_cols, t_chk, z, sel=sel, kind=kind), equal_nan=True))
            for (mi, q), c in sch['cells'].items():
                o = out['cells'][(mi, q)]
                e = (RH[c['ic']] / RH[c['ie']] - 1.0) * 100.0
                p = (R0[c['jc']] / R0[c['je']] - 1.0) * 100.0
                b = (R0[c['jb']] / R0[c['je']] - 1.0) * 100.0
                o['sum_e'] += np.abs(e)
                o['sum_b'] += np.abs(b)
                o['sum_p'] += np.abs(p)
                np.maximum(o['max_e'], np.abs(e), out=o['max_e'])
                if keep:
                    o['e'][si], o['b'][si], o['p'][si] = e, b, p
                if si == 0 and n_bridge:                     # the same through rule_times, the read path of E6 and e2_sim.gain_of
                    J = len(c['inst'])
                    for j in sorted({(J * (m + 1)) // (n_bridge + 1) for m in range(n_bridge)} | ({J - 1} if (mi + n_sc) % NQ == q else set())):
                        t_e = float(c['inst'][j])
                        tcd = rule_times(t_ws, t_e, q, c['trig'], *c['par'])
                        rd = {t: readout_exact(arr, ea0, H, tw_cols, t, kind) for t in set(tcd.values()) | {t_e}}
                        g = session_gains(dev['ref'], {tw: rd[tcd[tw]] for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                        gt = session_gains(dev['ref'], {tw: rd[t_e] for tw in t_ws}, t_ws, tw_cols, GR, K)[first]
                        worst_bridge = max(worst_bridge, float(np.max(np.abs(((g[1:] / g[0]) / (gt[1:] / gt[0]) - 1.0) * 100.0 - e[j]))))
                        n_bridged += 1
        out['checks'] = dict(ok=bool(worst_fast < 1e-10 and weights_equal and worst_bridge < 1e-9), direct_readout_vs_read_path=worst_fast,
                             weights_equal_e6=weights_equal, cells_vs_e6_path_pct=worst_bridge, n_bridged=n_bridged, n_rule_times_checked=sch['n_checked'])
        if log is not None:
            log(f"  {sc['label']}: {sum(len(c['inst']) for c in sch['cells'].values())} evaluations per device, {len(UH)} + {len(U0)} readouts")
        yield sc, out
