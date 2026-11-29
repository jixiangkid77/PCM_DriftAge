"""Self-test of the E7 code paths that no published result file covers (random arrays only, no feature file).

  T1  one drift exponent for every device, no read noise: every estimator that has a reference (abs, rms, proj, col,
      ref50, refmean, split2, abs_ol, score) and the analytic gains equal the closed form ((age + t0) / (60 s + t0))**mu
  T2  exponent from the model but no spread and no noise, class vectors replaced by their signs: abs, rms, proj, col,
      refmean, split2, abs_ol and score give the same gains, and they equal the analytic gains
  T3  prepare(): the sign vectors have unit norm and one level; a vector with exact zeros fails the one-level check
      only if it would break it; the percentile mapping clips the expected number of weights
  T4  split2 in the engine: with one exponent its accuracies are those of abs exactly; with sign vectors it has one
      group; with plain vectors and no noise its gain newest/base lies strictly between those of abs and proj
  T5  b1_eval: every label, every trigger of CONTRADICTED on its own (an overshoot included), every failing
      precondition, and the episodes x devices shape with the two-way interval
Usage: python e7_selftest.py   (exit status 0 when every test passes)
"""
import sys
import numpy as np

import e7_sim as s7
import e3_sim as e3s
import e2_rules as er
import e3_simulation as e3sim
import e7_simulation as d7

DAY = 86400.0
WT = [d * DAY for d in (0, 7, 14, 21, 28, 35, 42, 49, 56)]
DTS = [60.0, 600.0, 3600.0, 21600.0, 86400.0, 259200.0, 604799.0]
PAR = dict(g_max=25.0, t_0=20.0, t_read=2.5e-07, prog_noise_scale=1.0, read_noise_scale=1.0, drift_scale=1.0)
EST = list(s7.ESTIMATORS)
K = 8
failures = []


def check(name, ok, detail=''):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        failures.append(name)


def task(d=64, seed=0):
    r = np.random.default_rng(seed)
    C = 100
    M = np.maximum(r.standard_normal((C, d)) + 0.3, 0) ** 2 - 0.5
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, K + 1) for _ in range(5)])
    L = np.repeat(np.arange(C), 20)
    Q = P[L] + 0.15 * r.standard_normal((len(L), d))
    Q /= np.linalg.norm(Q, axis=1, keepdims=True)
    return dict(P=P, sess=sess, Q=Q, L=L)


def rel(a, b):
    return float(np.max(np.abs(np.asarray(a) / np.asarray(b) - 1.0)))


def params(mod):
    return dict(PAR) if mod == 'PCMLike' else {}


T = task()
print('T1 one exponent, no read noise')
REFD = ('abs', 'rms', 'proj', 'col', 'ref50', 'refmean', 'split2', 'abs_ol', 'score')
for mod in ('PCMLike', 'Hermes'):
    m = e3s.make_model(mod, params(mod), mu=0.06, sig=0.0, read_noise_scale=0.0)
    for var in ({}, dict(mapping=99.0, binary=None), dict(mapping='max', binary=0.5)):
        res = s7.simulate(T, m, [1, 2], WT, DTS, variant=var)
        an = s7.analytic_gains(T, m, WT, DTS, variant=var)
        exp = np.empty((2, len(DTS), K + 1))
        for j, dt in enumerate(DTS):
            for s in range(K + 1):
                exp[0, j, s] = ((WT[K] + dt - WT[s] + m.t_0) / (s7.CAL_DELAY + m.t_0)) ** 0.06
                exp[1, j, s] = ((WT[K] + dt - WT[0] + m.t_0) / (s7.CAL_DELAY + m.t_0)) ** 0.06
        worst = max(rel(res['gain'][:, :, EST.index(e)], exp[None]) for e in REFD)
        worst_an = max(rel(an[k], exp) for k in ('abs', 'rms', 'sq'))
        check(f'{mod} {var or "std"}', worst < 1e-10 and worst_an < 1e-10, f'(largest relative error {worst:.1e}, analytic {worst_an:.1e})')

print('T2 exponent of the model, no spread, no noise, sign vectors')
for mod in ('PCMLike', 'Hermes'):
    m = e3s.make_model(mod, params(mod), sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
    for lv in (1.0, 0.5, 0.12, 0.1):
        var = dict(mapping='max', binary=lv)
        res = s7.simulate(T, m, [1], WT, DTS, variant=var)
        an = s7.analytic_gains(T, m, WT, DTS, variant=var)
        g0 = res['gain'][0, :, EST.index('abs')]
        worst = max(rel(res['gain'][0, :, EST.index(e)], g0) for e in ('rms', 'proj', 'col', 'refmean', 'split2', 'abs_ol', 'score'))
        # the reset device has a target of 0 and does not drift; the analytic gains ignore it, so they agree exactly
        worst_an = max(rel(an[k], g0) for k in ('abs', 'rms', 'sq'))
        check(f'{mod} level {lv}', worst < 1e-10 and worst_an < 1e-10, f'(largest relative difference {worst:.1e}, analytic {worst_an:.1e})')

print('T3 prepare')
tw, w_ref = s7.prepare(T, dict(mapping='max', binary=1.0))
a = np.abs(tw['P'][tw['P'] != 0]) / w_ref
check('sign vectors: unit norm and one level 1.0', bool(np.allclose(np.linalg.norm(tw['P'], axis=1), 1.0) and np.allclose(a, 1.0)))
T0 = dict(T, P=T['P'].copy())
T0['P'][70, :3] = 0.0
T0['P'][70] /= np.linalg.norm(T0['P'][70])
try:
    s7.prepare(T0, dict(mapping='max', binary=1.0))
    check('a novel vector with exact zeros is refused (its other entries would sit above the level)', False)
except AssertionError:
    check('a novel vector with exact zeros is refused (its other entries would sit above the level)', True)
tw, w_ref = s7.prepare(T, dict(mapping=99.0, binary=None))
n_exp = int((np.abs(T['P'][T['sess'] == 0]) > w_ref * (1 + 1e-9)).sum())
st = s7.target_stats(e3s.make_model('PCMLike', PAR), tw, w_ref)
check('percentile 99: clipped share of the base weights about 1 %', abs(n_exp / T['P'][T['sess'] == 0].size - 0.01) < 0.002, f'({n_exp} weights)')
check('target statistics finite', all(np.all(np.isfinite(np.asarray(v, dtype=float))) for v in st.values()))

print('T4 split2 in the engine')
m1 = e3s.make_model('PCMLike', params('PCMLike'), mu=0.06, sig=0.0, read_noise_scale=0.0)
res = s7.simulate(T, m1, [1, 2], WT, DTS)
same = all(np.array_equal(res[mm][:, :, EST.index('split2')], res[mm][:, :, EST.index('abs')]) for mm in s7.METRICS)
check('one exponent, no read noise: split2 accuracies equal those of abs exactly', same)
res = s7.simulate(T, m1, [1], WT, DTS, variant=dict(mapping='max', binary=1.0))
sg = res['split_gains']
check('sign vectors: one group, the lower gain falls back to the upper gain', bool(np.array_equal(sg[:, :, :, 0], sg[:, :, :, 1])))
m0 = e3s.make_model('PCMLike', params('PCMLike'), sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
res = s7.simulate(T, m0, [1], WT, DTS)
rr_ = lambda e: res['gain'][0, 0, EST.index(e), :, K] / res['gain'][0, 0, EST.index(e), :, 0]
a_, s_, p_ = rr_('abs'), rr_('split2'), rr_('proj')
check('plain vectors, exponent of the model, no noise: gain newest/base of split2 strictly between abs and proj at every offset',
      bool(np.all((s_ - a_) * (p_ - s_) > 0)), f'(1 h: abs {a_[2]:.5f}, split2 {s_[2]:.5f}, proj {p_[2]:.5f})')

print('T5 b1_eval labels')
cfg = e3sim.load_json(d7.os.path.join(d7.HERE, 'e7_config.json'))
cfg3 = e3sim.load_json(d7.os.path.join(s7.E3_DIR, 'e3_config.json'))
rule = cfg['statements']['B1']
stat1 = lambda x: er.paired(x, cfg3)
stat2 = lambda x: d7.e9s.two_way(x)
nE, nJ = len(EST), len(DTS)
NAMES = [str(x) for x in DTS]


def fake(newest_S, newest_H, base_S1, base_H, c_pct, newest_S1=0.6, newest_H1=0.2, seed=0, scatter=0.001, lead=(10,)):
    """Arrays shaped like the engine output (leading axes: devices, or episodes x devices) with the given levels."""
    rr = np.random.default_rng(seed)
    sh = lead + (1,)
    R = {m: np.full(lead + (2, nE, nJ), 0.5) for m in s7.METRICS}
    R['newest'][..., 0, EST.index('abs'), :] = newest_S + scatter * rr.standard_normal(sh)
    R['newest'][..., 1, EST.index('abs'), :] = newest_H
    R['newest'][..., 0, EST.index('global'), :] = newest_S1
    R['newest'][..., 1, EST.index('global'), :] = newest_H1
    R['acc_base'][..., 0, EST.index('global'), :] = base_S1 + 0.001 * rr.standard_normal(sh)
    R['acc_base'][..., 1, EST.index('global'), :] = base_H
    R['gain'] = np.ones(lead + (2, nE, nJ, K + 1))
    R['gain'][..., 0, EST.index('abs'), :, K] = 1.0 + c_pct / 100.0 + 1e-4 * rr.standard_normal(sh)
    R['F'] = np.zeros(lead + (len(s7.METRICS), nJ))
    R['acc_sess'] = np.zeros(lead + (2, nE, nJ, K + 1))
    return R


std = fake(0.100, 0.115, 0.55, 0.60, -4.0, seed=10)           # r_std -1.5 pp, c_std -4 %
std_small = fake(0.109, 0.115, 0.55, 0.60, -4.0, seed=11)     # r_std -0.6 pp
cases = [('SUPPORTED', std, fake(0.130, 0.130, 0.55, 0.60, 0.0, seed=1), {}),
         ('CONTRADICTED', std, fake(0.130, 0.130, 0.55, 0.60, -2.0, seed=2), dict(c_bin=True)),
         ('CONTRADICTED', std, fake(0.130, 0.130, 0.55, 0.60, +2.0, seed=3), dict(c_bin=True)),
         ('CONTRADICTED', std, fake(0.122, 0.130, 0.55, 0.60, 0.0, seed=4), dict(r_bin_decision=True)),
         ('CONTRADICTED', std, fake(0.138, 0.130, 0.55, 0.60, 0.0, seed=5), dict(r_bin_decision=True)),   # overshoot
         ('CONTRADICTED', std_small, fake(0.1100, 0.115, 0.55, 0.60, 0.0, seed=6), dict(delta=True)),
         ('INCONCLUSIVE', std, fake(0.127, 0.130, 0.55, 0.60, -0.2, seed=7, scatter=0.01), {}),
         ('NOT EVALUATED (P1', std, fake(0.130, 0.130, 0.59, 0.60, 0.0, seed=8), {}),
         ('NOT EVALUATED (P2', std, fake(0.0, 0.0, 0.30, 0.60, 0.0, seed=9), {}),
         ('NOT EVALUATED (P3', fake(0.113, 0.115, 0.55, 0.60, -4.0, seed=12), fake(0.130, 0.130, 0.55, 0.60, 0.0, seed=13), {})]
for want, Rs, Rb, trig in cases:
    out = d7.b1_eval(Rs, Rb, stat1, NAMES, 2, rule)
    only = all(out['contradicted_parts'][k] == trig.get(k, False) for k in out['contradicted_parts']) if want == 'CONTRADICTED' else True
    check(f'label {want} {sorted(trig) or ""}', out['label'].startswith(want) and only, f"(got {out['label']}, contradicted parts {out['contradicted_parts']})")
lead = (6, 10)
out = d7.b1_eval(fake(0.100, 0.115, 0.55, 0.60, -4.0, seed=20, lead=lead), fake(0.130, 0.130, 0.55, 0.60, 0.0, seed=21, lead=lead), stat2, NAMES, 2, rule)
check('episodes x devices with the two-way interval: SUPPORTED', out['label'] == 'SUPPORTED', f"(got {out['label']})")

print('\nall tests passed' if not failures else f'\n{len(failures)} test(s) FAILED: {failures}')
sys.exit(1 if failures else 0)
