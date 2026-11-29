"""Self-tests of the E6.1 engine (synthetic arrays only; no features needed).

  1  History.temp and History.relax equal e6_sim.temp_at and e6_sim.relax exactly (random histories, both forms)
  2  e61_sim.weights equals e6_sim.weights bit for bit; the direct readout equals the read path of E6 (relative 1e-12)
     and is NaN for a column not yet written
  3  histories: the sine stays within T0 +- amp, its steps are at most 2 pi amp * piece / day, a phase of 90 degrees
     is a shift of 6 hours, no change within 60 s after a write; the ramp has equal steps of at most 0.02 K and ends at T0 + dT
  4  the rule against an independent event-by-event simulation (every read listed explicitly): the triggers, the
     calibration in use at random instants, the number of reads in a window (also a window that starts at a trigger)
     and the list of reads itself (enumerate_reads); with and without restart, several theta, ratios and first delays
  5  hand cases: no trigger at a constant temperature; one trigger at a step above theta, none below; a difference
     equal to theta does not trigger (steps of 0.5 K, theta = 2 K: the fifth step triggers, not the fourth); a new
     trigger re-arms the restart clock; the first delay of the restart clock
  6  simulate_gains on a small task: at a constant temperature a rule equals the joint clock and both equal their
     placebo; the placebo of the joint clock under a step equals the joint clock at constant temperature at the same
     instants; the direct readout and the read path give the same errors (1e-9 %); an error is 0 at an evaluation that
     is itself a read; the reads counted for the joint clock do not depend on the temperature
  7  simulate_cells at given instants equals simulate_gains (e from its float64 gains, 1e-9 %; its placebo, stored in
     float32, 1e-5 %); its baseline is the joint clock at constant temperature; sums and largest values over the
     devices; reads and triggers as count_reads
  8  the instants of a mode: 0.1 s before every read of the mode after the base, none at a read, the restriction
     (reads up to a time, a smallest gap), the common instants kept; at a constant temperature the rule is the joint
     clock (excess 0)
  9  the largest excess over the instants of the plan is not below the largest over a fine grid (ratio 1.01 from
     every anchor after a step, a ramp and an excursion; every 60 s under a daily sine, where the modes with a restart
     clock have the instants before a read and the 15-min grid for 48 h only and an hourly grid later) by more than
     0.01 %, for every mode and clock phase (it can be above: the fine grid does not sit just before the reads)
"""
import sys
import numpy as np
import e61_sim as s61
import e6_sim as s6
import e2_sim as es
import pcm_model as pm

ok_all = True


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}")


rng = np.random.default_rng(1)
DAY = 86400.0


def random_history(n, t_max):
    ts = np.sort(rng.uniform(100.0, t_max, n))
    return s6.merged([(float(t), float(s6.T0 + rng.uniform(-30, 40))) for t in ts])


# 1
same_T, same_u = True, True
for trial in range(20):
    P = random_history(int(rng.integers(1, 40)), 30 * DAY)
    H = s61.History(P)
    for _ in range(20):
        tw = float(rng.uniform(0, 20 * DAY))
        te = tw + float(np.exp(rng.uniform(np.log(60.0), np.log(10 * DAY))))
        same_T &= H.temp(te) == s6.temp_at(P, te) and H.temp(tw) == s6.temp_at(P, tw)
        for kind in ('lg2018', 'kim'):
            for t0 in (20.0, 300.0):
                a, b = H.relax(tw, te, t0, kind), s6.relax(P, tw, te, t0, kind)
                same_u &= (a[0] == b[0]) and (a[1] == b[1])
P = s6.merged([(1000.0, 310.0), (2000.0, 320.0)])
H = s61.History(P)
edge = all(H.temp(t) == s6.temp_at(P, t) for t in (999.9, 1000.0, 1000.1, 2000.0)) and H.relax(1000.0, 2000.0, 20.0, 'lg2018') == s6.relax(P, 1000.0, 2000.0, 20.0, 'lg2018')
check('1 History.temp and History.relax equal e6_sim exactly (also at the changes)', same_T and same_u and edge)

# 2
for mname, model in (('PCMLike', pm.PCMLikeModel()), ('Hermes', pm.HermesModel())):
    C, d = 12, 16
    W = rng.standard_normal((C, d)) * 0.3
    arr = pm.DifferentialArray(model, C, d, np.abs(W).max(), rng.standard_normal((2, C, d)), rng.standard_normal((2, C, d)))
    arr.program_columns(np.arange(C), W)
    tw = np.repeat(np.arange(4) * 7 * DAY, 3)
    P = random_history(30, 40 * DAY)
    H = s61.History(P)
    z = rng.standard_normal((2, C, d))
    sel = tw < 15 * DAY
    good, worst, nan_ok = True, 0.0, True
    for spec in (('flat', 0.21), ('ramp', 0.30, 0.04)):
        ea0 = s6.ea0_of(model, arr.g_target, spec)
        for kind in ('lg2018', 'kim'):
            for t in (21 * DAY + 3600.0, 35 * DAY):
                good &= np.array_equal(s61.weights(arr, ea0, H, tw, t, z, kind=kind), s6.weights(arr, ea0, P, tw, t, z, kind=kind))
                good &= np.array_equal(s61.weights(arr, ea0, H, tw, t, z, sel=sel, kind=kind), s6.weights(arr, ea0, P, tw, t, z, sel=sel, kind=kind), equal_nan=True)
                a, b = s61.readout(arr, ea0, H, tw, t, kind), s61.readout_exact(arr, ea0, H, tw, t, kind)
                worst = max(worst, float(np.abs(a / b - 1).max()))
            a = s61.readout(arr, ea0, H, tw, 10 * DAY, kind)
            nan_ok &= bool(np.all(np.isnan(a[tw >= 10 * DAY])) and not np.any(np.isnan(a[tw < 10 * DAY])))
            nan_ok &= bool(np.array_equal(np.isnan(a), np.isnan(s61.readout_exact(arr, ea0, H, tw, 10 * DAY, kind))))
    check(f'2 {mname}: weights equal e6_sim.weights bit for bit; direct readout equals the read path', good and worst < 1e-12 and nan_ok, f'largest relative difference {worst:.1e}')

# 3
h0, h90 = s61.sine_history(10.0, 0.0, 3 * DAY), s61.sine_history(10.0, 90.0, 3 * DAY)
Ts = np.array([x for _, x in h0])
step = np.abs(np.diff(Ts)).max()
shift = int(round(6 * 3600.0 / s61.SINE_PIECE_S))
shifted = np.allclose([x for _, x in h90][:len(h0) - shift], Ts[shift:], rtol=0, atol=1e-9)
try:
    s6.check_reference_window(s6.merged(s61.sine_history(10.0, 45.0, 64 * DAY)), [k * 7 * DAY for k in range(9)])
    ref_ok = True
except AssertionError:
    ref_ok = False
ramps_ok = True
for dT, dur in ((20.0, 600.0), (40.0, 7200.0), (-20.0, 7200.0), (10.0, 21600.0)):
    rp = s61.ramp_history(5000.0, dT, dur)
    tt, TT = np.array([x for x, _ in rp]), np.array([x for _, x in rp])
    ramps_ok &= bool(rp[0][0] == 5000.0 and abs(TT[-1] - (s6.T0 + dT)) < 1e-12 and np.abs(np.diff(np.r_[s6.T0, TT])).max() <= 0.02 + 1e-9
                     and np.allclose(np.diff(tt), dur / len(rp)) and tt[-1] < 5000.0 + dur and len(rp) == int(round(abs(dT) / 0.02)))
check('3 sine and ramp histories', np.all(np.abs(Ts - s6.T0) <= 10.0) and step <= 2 * np.pi * 10.0 * s61.SINE_PIECE_S / DAY * 1.0001 and shifted and ref_ok and ramps_ok
      and s61.SINE_PIECE_S == 72.0 and s61.RAMP_STEP_K == 0.02, f'largest sine step {step:.3f} K (10 K, pieces of {s61.SINE_PIECE_S:g} s)')


# 4 an independent simulation: every read listed explicitly
def events(r, p, upto, d0=60.0):
    out = {d0} if upto >= d0 else set()
    m = 0
    while d0 * r ** (m + p) <= upto:
        out.add(d0 * r ** (m + p))
        m += 1
    return sorted(out)


def brute(P, t_ws, q, theta, r_r, restart, d0, t_end, probes, win):
    p = s6.CLOCK_PHASES[q]
    J = sorted(tw + e for tw in t_ws for e in events(1.2, p, t_end - tw))
    changes = [s for s, _ in P[1:] if s <= t_end]
    trig = []

    def latest(t):
        xs = [x for x in J if x <= t]
        g = [x for x in trig if x <= t]
        if g:
            xs.append(g[-1])
            if restart:
                xs += [g[-1] + e for e in events(r_r, p, t - g[-1], d0)]
        return max(xs) if xs else None
    for c in changes:
        last = latest(c)
        if last is not None and abs(s6.temp_at(P, c) - s6.temp_at(P, last)) > theta + 1e-9:
            trig.append(c)
    reads = list(J) + list(trig)
    if restart:
        for g, nxt in zip(trig, trig[1:] + [np.inf]):
            reads += [g + e for e in events(r_r, p, min(nxt, t_end) - g, d0)]
    n = len([x for x in reads if win[0] <= x <= win[1]])
    return trig, [latest(t) for t in probes], n, sorted(set(reads))


agree_t, agree_l, agree_n, agree_e, n_trig, n_start = True, True, True, True, 0, 0
t_ws = [k * 7 * DAY for k in range(4)]
t_end = 30 * DAY
for trial in range(12):
    if trial % 3 == 0:
        P = s6.merged([(float(t), float(s6.T0 + rng.uniform(-8, 8))) for t in np.sort(rng.uniform(200.0, t_end, 60))])
    elif trial % 3 == 1:
        P = s6.merged([(x, T) for x, T in s61.sine_history(6.0, 30.0 * trial, t_end) if 20 * DAY < x])
    else:
        P = s6.merged(s61.ramp_history(21 * DAY + 3600.0, 25.0, 7200.0))
    H = s61.History(P)
    probes = [float(x) for x in np.sort(rng.uniform(21 * DAY + 61.0, t_end, 25))]
    win = (21 * DAY + 3600.0, 28 * DAY)
    for q in (0, 2):
        for theta, r_r, restart, d0 in ((0.5, 1.2, True, 60.0), (2.0, 1.2, True, 60.0), (2.0, 1.05, True, 60.0), (1.0, 1.2, True, 600.0), (3.0, 1.2, False, 60.0)):
            tr = s61.triggers(H, t_ws, q, theta, r_r, restart, d0, t_end)
            jl = [s61.joint_latest(t_ws, float(c), q) for c in H.starts]
            agree_t &= tr == s61.triggers(H, t_ws, q, theta, r_r, restart, d0, t_end, jl)
            bt, bl, bn, br = brute(P, t_ws, q, theta, r_r, restart, d0, t_end, probes, win)
            n_trig += len(tr)
            agree_t &= tr == bt
            for t, b in zip(probes, bl):
                got = s61.rule_times(t_ws, t, q, tr, r_r, restart, d0)
                agree_l &= all(abs(got[tw] - b) < 1e-6 for tw in t_ws)
            agree_n &= s61.count_reads(t_ws, win[0], win[1], q, tr, r_r, restart, d0) == bn
            for lo in (win[0], 21 * DAY + 60.0):             # the list of reads itself
                want = np.array([x for x in br if lo <= x <= win[1]])
                got = s61.enumerate_reads(t_ws, q, tr, r_r, restart, d0, lo, win[1])
                agree_e &= len(got) == len(want) and bool(np.all(np.abs(got - want) < 1e-6))
            agree_e &= len(s61.enumerate_reads(t_ws, q, tr, r_r, restart, d0, win[0], win[1])) == bn
            after = [g for g in tr if win[0] < g < win[1]]
            if after:                                        # a window that starts at a trigger
                g = after[len(after) // 2]
                bn2 = len([x for x in br if g <= x <= win[1]])
                agree_n &= s61.count_reads(t_ws, g, win[1], q, tr, r_r, restart, d0) == bn2
                agree_e &= len(s61.enumerate_reads(t_ws, q, tr, r_r, restart, d0, g, win[1])) == bn2
                n_start += 1
check('4 the rule equals an event-by-event simulation (triggers, calibration in use, reads in a window, list of reads)',
      agree_t and agree_l and agree_n and agree_e and n_trig > 100 and n_start > 20,
      f'{n_trig} triggers compared; triggers {agree_t}, latest read {agree_l}, reads {agree_n}, list of reads {agree_e}; {n_start} windows starting at a trigger')

# 5 hand cases
t_ws = [0.0]
none = s61.triggers(s61.History(s6.merged([])), t_ws, 0, 2.0, 1.2, True, 60.0, 10 * DAY)
big = s61.triggers(s61.History(s6.merged([(5 * DAY, s6.T0 + 10)])), t_ws, 0, 2.0, 1.2, True, 60.0, 10 * DAY)
small = s61.triggers(s61.History(s6.merged([(5 * DAY, s6.T0 + 1.9)])), t_ws, 0, 2.0, 1.2, True, 60.0, 10 * DAY)
# steps of 0.5 K every 10 s (no clock read in between: the session is 5 days old, its clock events are hours apart)
P = s6.merged([(5 * DAY + 10.0 * k, s6.T0 + 0.5 * (k + 1)) for k in range(10)])
st = s61.triggers(s61.History(P), t_ws, 0, 2.0, 1.2, False, 60.0, 10 * DAY)
key, last = es.clock_index(5 * DAY, 1.2, 0.0)
quiet = last < 5 * DAY and 60.0 * 1.2 ** key > 5 * DAY + 200.0
two = s61.triggers(s61.History(s6.merged([(5 * DAY, s6.T0 + 10), (5 * DAY + 3000.0, s6.T0)])), t_ws, 0, 2.0, 1.2, True, 60.0, 10 * DAY)
t_probe = 5 * DAY + 3000.0 + 500.0
got = s61.rule_times(t_ws, t_probe, 0, two, 1.2, True, 60.0)[0.0]
want = 5 * DAY + 3000.0 + es.clock_index(500.0, 1.2, 0.0)[1]
d600 = [s61.rule_times(t_ws, 5 * DAY + x, 0, big, 1.2, True, 600.0)[0.0] - 5 * DAY for x in (300.0, 599.0, 600.0, 719.0, 720.0)]
check('5 hand cases', none == [] and big == [5 * DAY] and small == [] and quiet and st == [5 * DAY + 40.0, 5 * DAY + 90.0]
      and two == [5 * DAY, 5 * DAY + 3000.0] and got == want and np.allclose(d600, [0.0, 0.0, 600.0, 600.0, 720.0]),
      f'steps of 0.5 K, theta 2 K: triggers {[x - 5 * DAY for x in st]} s after the first change; first delay 600 s: reads in use at {d600}')

# 6 simulate_gains on a small task
C, d, K = 20, 24, 3
sess = np.repeat(np.arange(K + 1), 5)
Pm = rng.standard_normal((C, d))
Pm /= np.linalg.norm(Pm, axis=1, keepdims=True)
task = dict(P=Pm, sess=sess, Q=Pm.copy(), L=np.arange(C))
wt = [k * 7 * DAY for k in range(K + 1)]
t_on = wt[K] + 3600.0
J, RU = ('joint',), ('rule', 2.0, 1.2, True, 60.0)
inst = [t_on + 30.0 * 1.15 ** n for n in range(0, 60, 3)] + [t_on + 60.0]
inst = sorted(inst)
sc = [dict(label='T0', pieces=s6.merged([]), instants=inst, ea0=('flat', 0.21), relax='lg2018', modes=[('joint', J), ('th2', RU)], window=(t_on, t_on + 7 * DAY)),
      dict(label='step', pieces=s6.merged([(t_on, s6.T0 + 20.0)]), instants=inst, ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=[('joint', J), ('th2', RU)], window=(t_on, t_on + 7 * DAY))]
model = pm.PCMLikeModel()
r = s61.simulate_gains(task, model, [900, 901], wt, sc)
rx = s61.simulate_gains(task, model, [900, 901], wt, sc, exact=True)
a = r['T0']
const = np.array_equal(a['e'][:, 0], a['e'][:, 1]) and np.array_equal(a['e'], a['p'])
b = r['step']
plc = np.array_equal(b['p'][:, 0], a['e'][:, 0])
fx = max(float(np.abs(r[k]['e'] - rx[k]['e']).max()) for k in ('T0', 'step'))
j60 = inst.index(t_on + 60.0)
zero = float(np.abs(b['e'][:, 1, :, j60]).max())                 # the first read of the restart clock
moved = float(np.abs(b['e'][:, 1]).max()) > 0.05 and float(np.abs(b['e'][:, 0]).max()) > float(np.abs(b['e'][:, 1]).max())
reads = np.array_equal(a['reads'][0], b['reads'][0]) and np.all(b['reads'][1] > b['reads'][0]) and np.all(b['triggers'][1] == 1) and np.all(a['triggers'] == 0)
check('6 simulate_gains: constant temperature, placebo, direct readout, an evaluation at a read, reads', const and plc and fx < 1e-9 and zero < 1e-9 and moved and reads and r['checks']['ok'],
      f"direct against read path {fx:.1e} %; error at the first restart read {zero:.1e} %; largest |e| after the step: joint {np.abs(b['e'][:, 0]).max():.2f} %, rule {np.abs(b['e'][:, 1]).max():.2f} %")

# 7 simulate_cells at given instants against simulate_gains
seeds = [900, 901, 902]
t_hi = t_on + 7 * DAY
MODES = [('joint', J), ('th2', RU), ('th0.5_single', ('rule', 0.5, 1.2, False, 60.0)), ('th1_d600', ('rule', 1.0, 1.2, True, 600.0))]
ramp = s6.merged(s61.ramp_history(t_on, 20.0, 7200.0))
given = [t_on + 30.0 * 1.15 ** n + 0.123 for n in range(0, 71, 2)]
old_sc = [dict(label='ramp', pieces=ramp, instants=given, ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=MODES, window=(t_on, t_hi)),
          dict(label='T0', pieces=s6.merged([]), instants=given, ea0=('flat', 0.21), relax='lg2018', modes=MODES, window=(t_on, t_hi))]
ro = s61.simulate_gains(task, model, seeds, wt, old_sc, keep_gains=True)


def err64(x):
    """e of simulate_gains from its gains in float64 (its own e and p are stored in float32)."""
    g, gt = x['g'], x['g_trig'][:, None, None]
    return ((g[..., 1:] / g[..., :1]) / (gt[..., 1:] / gt[..., :1]) - 1.0) * 100.0


e_old, e_T0 = err64(ro['ramp']), err64(ro['T0'])
new_sc = [dict(label='ramp', pieces=ramp, ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=MODES, t_base=t_on, t_hi=t_hi,
               instants={(mi, q): given for mi in range(len(MODES)) for q in range(s61.NQ)})]
(_, rn), = list(s61.simulate_cells(task, model, seeds, wt, new_sc, keep=True))
de = max(float(np.abs(rn['cells'][(mi, q)]['e'] - e_old[:, mi, q]).max()) for mi in range(len(MODES)) for q in range(s61.NQ))
dp = max(float(np.abs(rn['cells'][(mi, q)]['p'] - ro['ramp']['p'][:, mi, q]).max()) for mi in range(len(MODES)) for q in range(s61.NQ))
db = max(float(np.abs(rn['cells'][(mi, q)]['b'] - e_T0[:, 0, q]).max()) for mi in range(len(MODES)) for q in range(s61.NQ))
c = rn['cells'][(1, 2)]
sums = (np.allclose(c['sum_e'], np.abs(c['e']).sum(0), rtol=1e-12, atol=0) and np.allclose(c['sum_b'], np.abs(c['b']).sum(0), rtol=1e-12, atol=0)
        and np.allclose(c['sum_p'], np.abs(c['p']).sum(0), rtol=1e-12, atol=0) and np.array_equal(c['max_e'], np.abs(c['e']).max(0)))
cnt = np.array_equal(rn['reads'], ro['ramp']['reads']) and np.array_equal(rn['triggers'], ro['ramp']['triggers']) and rn['triggers'][1].min() >= 2 and rn['triggers'][2].min() >= 30
check('7 simulate_cells equals simulate_gains at given instants (e, own placebo, baseline, sums, reads, triggers)',
      de < 1e-9 and dp < 1e-5 and db < 1e-9 and sums and cnt and rn['checks']['ok'] and rn['checks']['n_bridged'] > 0,
      f"largest differences: e {de:.1e} %, baseline {db:.1e} % (gains in float64), own placebo {dp:.1e} % (stored in float32 by simulate_gains); "
      f"against the path of E6 inside simulate_cells {rn['checks']['cells_vs_e6_path_pct']:.1e} % ({rn['checks']['n_bridged']} evaluations)")

# 8 the instants of a mode
t_ws4 = [float(x) for x in wt]
Hr = s61.History(ramp)
t_min = wt[K] + 60.0
common = np.array(sorted([t_on + 30.0 * 1.15 ** n for n in range(71)] + [t_on + 7200.0 + 30.0 * 1.15 ** n for n in range(60)]))
inst_ok, n_pre = True, 0
for q in range(s61.NQ):
    for theta, r_r, restart, d0 in ((0.5, 1.2, True, 60.0), (2.0, 1.05, True, 60.0), (1.0, 1.2, False, 60.0)):
        tr = s61.triggers(Hr, t_ws4, q, theta, r_r, restart, d0, t_hi)
        R = s61.enumerate_reads(t_ws4, q, tr, r_r, restart, d0, t_min, t_hi)
        inst, n_out = s61.mode_instants(common, R, t_min, t_on, t_hi)
        pre = R[(R > t_on) & (R <= t_hi)] - s61.PRE_READ_S
        dist = np.abs(inst[:, None] - R[None, :]).min(1)
        has = lambda xs: all(np.abs(inst - x).min() < 1e-9 for x in xs)
        kept = [x for x in pre if np.abs(R - x).min() >= s61.NEAR_S]
        inst_ok &= bool(dist.min() >= s61.NEAR_S and has(kept) and has([x for x in common if np.abs(R - x).min() >= s61.NEAR_S])
                        and len(inst) + n_out == len(np.unique(np.r_[common, pre])) and np.all(np.diff(inst) > 0) and inst.min() > t_min and inst.max() <= t_hi)
        n_pre += len(kept)
        until, gap = t_on + 3600.0, 100.0
        inst2, _ = s61.mode_instants(common, R, t_min, t_on, t_hi, (until, gap))
        want = [x - s61.PRE_READ_S for i, x in enumerate(R) if t_on < x <= until and (i == 0 or x - R[i - 1] >= gap) and np.abs(R - (x - s61.PRE_READ_S)).min() >= s61.NEAR_S]
        extra = [x for x in inst2 if np.abs(common - x).min() > 1e-9]
        inst_ok &= bool(len(extra) == len(want) and all(np.abs(inst2 - x).min() < 1e-9 for x in want) and len(want) < len(kept))
# an instant at a read is left out
R0 = np.array([t_on - 100.0, t_on + 50.0, t_on + 500.0])
i0, n0 = s61.mode_instants([t_on + 50.0, t_on + 45.0, t_on + 60.0], R0, t_min, t_on, t_hi)
inst_ok &= bool(n0 == 1 and np.allclose(i0, [t_on + 45.0, t_on + 50.0 - s61.PRE_READ_S, t_on + 60.0, t_on + 500.0 - s61.PRE_READ_S]) and s61.PRE_READ_S == 0.1)
const_sc = [dict(label='T0', pieces=s6.merged([]), ea0=('flat', 0.21), relax='lg2018', modes=MODES, t_base=t_on, t_hi=t_hi, common=common, pre=None)]
(_, rc), = list(s61.simulate_cells(task, model, seeds, wt, const_sc))
flat = max(float(np.abs(c['sum_e'] - c['sum_b']).max()) for c in rc['cells'].values())
same_inst = all(np.array_equal(rc['cells'][(mi, q)]['inst'], rc['cells'][(0, q)]['inst']) for mi in range(len(MODES)) for q in range(s61.NQ))
check('8 instants of a mode: before every read, none at a read, restriction; constant temperature: the rule is the joint clock',
      inst_ok and n_pre > 500 and flat == 0.0 and same_inst and rc['triggers'].max() == 0, f'{n_pre} instants before a read checked')


# 9 the instants of the plan against a fine grid
def largest(sc_list, n_dev):
    out = {}
    for sc, r in s61.simulate_cells(task, model, seeds[:n_dev], wt, sc_list, n_bridge=0):
        out[sc['label']] = np.array([[float((c['sum_e'] - c['sum_b']).max()) / n_dev for q in range(s61.NQ) for c in [r['cells'][(mi, q)]]] for mi in range(len(sc['modes']))])
    return out


M9 = [('joint', J), ('th0.5', ('rule', 0.5, 1.2, True, 60.0)), ('th2', RU), ('th2_r1.05', ('rule', 2.0, 1.05, True, 60.0)), ('th2_d600', ('rule', 2.0, 1.2, True, 600.0)),
      ('th1_single', ('rule', 1.0, 1.2, False, 60.0))]
t_ret = t_on + DAY
cases = [('step +20', s6.merged([(t_on, s6.T0 + 20.0)]), [t_on], [t_on + 1.0], 'lg2018', ('flat', 0.21)),
         ('step -20', s6.merged([(t_on, s6.T0 - 20.0)]), [t_on], [t_on + 1.0], 'lg2018', ('ramp', 0.30, 0.04)),
         ('ramp +20 in 2 h', ramp, [t_on, t_on + 7200.0], [], 'lg2018', ('flat', 0.21)),
         ('ramp +20 in 10 min', s6.merged(s61.ramp_history(t_on, 20.0, 600.0)), [t_on, t_on + 600.0], [], 'kim', ('flat', 0.21)),
         ('excursion -20 1 day', s6.merged([(t_on, s6.T0 - 20.0), (t_ret, s6.T0)]), [t_on, t_ret], [t_on + 1.0, t_ret + 1.0], 'lg2018', ('flat', 0.21))]
plan, fine = [], []
for name, pieces, anchors, other, kind, ea0 in cases:
    com = np.array(sorted({a + 30.0 * 1.15 ** n for a in anchors for n in range(71)} | {t_hi} | set(other)))
    com = com[(com > t_min) & (com <= t_hi)]
    dense = np.array(sorted({a + 1.01 ** n for a in anchors for n in range(1339)}))
    dense = dense[(dense > t_min) & (dense <= t_hi)]
    plan.append(dict(label=name, pieces=pieces, ea0=ea0, relax=kind, modes=M9, t_base=t_on, t_hi=t_hi, common=com, pre=None))
    fine.append(dict(label=name, pieces=pieces, ea0=ea0, relax=kind, modes=M9, t_base=t_on, t_hi=t_hi, instants={(mi, q): dense for mi in range(len(M9)) for q in range(s61.NQ)}))
a, b = largest(plan, 2), largest(fine, 2)
d9 = {k: a[k] - b[k] for k in a}
low, high = min(float(v.min()) for v in d9.values()), max(float(v.max()) for v in d9.values())
big = max(float(v.max()) for v in a.values())
top = max(d9, key=lambda k: float(d9[k].max()))
check('9a largest excess over the instants of the plan against a grid of ratio 1.01 (steps, ramps, an excursion)', low > -0.01 and big > 1.0,
      f'plan minus fine grid: {low:+.4f} to {high:+.4f} % (largest excess {big:.2f} %; the plan is highest above the fine grid in {top}, mode {M9[int(np.argmax(d9[top].max(1)))][0]})')
M9g = [M9[0], M9[1], M9[2], M9[4], M9[5]]
sine = s6.merged(s61.sine_history(10.0, 45.0, wt[K] + 8 * DAY))
t_hg = wt[K] + 7 * DAY
com = np.array(sorted({wt[K] + 30.0 * 1.15 ** n for n in range(71)} | {t_hg} | {wt[K] + 900.0 * (n + 1) for n in range(672)}))
com = com[(com > t_min) & (com <= t_hg)]
dense = wt[K] + 60.0 * np.arange(2, 10081) + 7.0
com_r = np.array(sorted({wt[K] + 30.0 * 1.15 ** n for n in range(71)} | {t_hg} | {wt[K] + 900.0 * (n + 1) for n in range(192)} | {wt[K] + 2 * DAY + 3600.0 * (n + 1) for n in range(120)}))
com_r = com_r[(com_r > t_min) & (com_r <= t_hg)]
gp = [dict(label='sine', pieces=sine, ea0=('flat', 0.21), relax='lg2018', modes=M9g, t_base=wt[K], t_hi=t_hg, common=com, common_restart=com_r, pre=(wt[K] + 2 * DAY, 120.0))]
gf = [dict(label='sine', pieces=sine, ea0=('flat', 0.21), relax='lg2018', modes=M9g, t_base=wt[K], t_hi=t_hg, instants={(mi, q): dense for mi in range(len(M9g)) for q in range(s61.NQ)})]
a, b = largest(gp, 1)['sine'], largest(gf, 1)['sine']
check('9b the same under a daily sine of 10 K against an evaluation every 60 s', float((a - b).min()) > -0.01 and float(a.max()) > 0.3,
      f'plan minus fine grid: {(a - b).min():+.4f} to {(a - b).max():+.4f} % (largest excess {a.max():.2f} %); per mode {np.round((a - b).min(1), 4).tolist()}')

print('\nall self-tests passed' if ok_all else '\nSOME SELF-TESTS FAILED')
sys.exit(0 if ok_all else 1)
