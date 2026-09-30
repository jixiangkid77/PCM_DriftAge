"""E3 self-test (synthetic data only, no real features needed; about 30 s). Run before E3:
    python run_step.py e3_selftest.py
1. Regression: the E3 engine (evaluation after the last write) reproduces the E2 engine (e2_sim.simulate, unchanged)
   bit for bit for the policies shared with E2 (both read models, all metrics, per-session accuracies, gains); the
   device-model variants with nothing replaced equal the models as is; the E2.1 variant definition is reproduced; the
   R2 gain simulation reproduces the main run.
2. Invariants of the new code paths: pure power law (one exponent, no read noise) -> S2 = Hs exactly and the open-loop
   policies equal the measured ones; OL2 = OL2t without mismatch; OL2 against the semi-analytic curve of E1-C; floor
   mapping (targets, flat exponent, exact weights without programming noise); regrouped sessions; weighted exponent.
3. Decision logic on constructed arrays: every verdict branch of parts M, S, O and F; the E2 and E2.1 regression checks.
4. Configuration: SHA-256 of the frozen E2 configuration, keys that must equal E2, thresholds present.
Prints PASS or FAIL per check; exit status 1 if any check fails. The numbers produced here have no meaning for results.
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import numpy as np

import e3_sim as e3s
import e3_rules as r3
import e2_sim as es
import e2_rules as er
import fscil_sim as fs
import pcm_model as pm

HERE = os.path.dirname(os.path.abspath(__file__))
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail else ''), flush=True)


def synthetic_task(d=16, n_test=20, seed=7, nonneg=False):
    """60 base + 8 x 5 novel classes, unit-norm class vectors, noisy queries (synthetic, not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = r.normal(0, 1, (C, d))
    if nonneg:
        M = np.abs(M)
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    L = np.repeat(np.arange(C), n_test)
    Q = M[L] + r.normal(0, 1.3, (len(L), d))
    if nonneg:
        Q = np.abs(Q)
    Q = Q / np.linalg.norm(Q, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
    return dict(P=P, sess=sess, Q=Q, L=L)


def fake_res(pols, nJ=7, value=0.5):
    nS, nR, nP = 10, 2, len(pols)
    jit = np.linspace(-0.001, 0.001, nS)[:, None, None, None]
    res = {m: np.full((nS, nR, nP, nJ), value) + jit for m in es.METRICS}
    return res


class E21Variant(pm.PCMLikeModel):
    """The variant class of e21_mechanism.py (E2.1), copied verbatim for the comparison."""
    def __init__(self, mu=None, sig=None, **kw):
        super().__init__(**kw)
        self.mu_c, self.sig_c = mu, sig

    def nu_params(self, g_target):
        mu, sig = super().nu_params(g_target)
        if self.mu_c is not None:
            mu = np.full_like(mu, self.mu_c)
        if self.sig_c is not None:
            sig = np.full_like(sig, self.sig_c)
        return mu, sig


def main():
    cfg = json.load(open(os.path.join(HERE, 'e3_config.json'), encoding='utf-8'))
    cfg2 = json.load(open(os.path.join(e3s.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    C = cfg['common']
    wt = [dd * es.DAY for dd in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    K, nJ = len(wt) - 1, len(dts)
    task = synthetic_task()
    shared = list(e3s.E2_SHARED)
    print('1. regression against the E2 engine (synthetic task, 2 seeds)', flush=True)
    for model in (pm.PCMLikeModel(), pm.HermesModel()):
        r2, POL = es.simulate(lambda s: task, model, [0, 1], wt, dts, [1.2], [0], primary=(K, 2), log=lambda *a: None)
        names2 = [p[0] for p in POL]
        r3_ = e3s.simulate_last(task, model, [0, 1], wt, dts, shared)
        bad = []
        for m in list(es.METRICS) + ['acc_sess']:
            for p in shared:
                a = r3_[m][:, :, shared.index(p)]
                b = r2[m][:, :, names2.index(p), K]
                if m == 'acc_sess':
                    b = b[..., :K + 1]
                if not np.array_equal(a, b, equal_nan=True):
                    bad.append(f'{m}/{p}')
        check(f'{model.name}: shared policies, both read models, all metrics identical to E2', not bad, ', '.join(bad[:5]))
        check(f'{model.name}: gains after the last write identical to E2',
              np.array_equal(r3_['gain_group'], r2['gain_group'][:, K], equal_nan=True))
        check(f'{model.name}: clip counts, no-PCM accuracies, S0/S1 mismatches',
              np.array_equal(r3_['n_clipped'], r2['n_clipped']) and np.array_equal(r3_['acc_nodrift'], r2['acc_nodrift'][:, K])
              and int(r3_['s0_s1_pred_mismatch'].sum()) == 0)
        sub = ['S0', 'S1', 'S2', 'Hs', 'H']
        r3s = e3s.simulate_last(task, model, [0, 1], wt, dts, sub)
        check(f'{model.name}: a policy subset gives the same numbers (part M policies)',
              all(np.array_equal(r3s[m][:, :, sub.index(p)], r3_[m][:, :, shared.index(p)], equal_nan=True) for m in es.METRICS for p in sub))
        g = es.gain_ratios(model, task, [0, 1], wt, dts)
        check(f'{model.name}: R2 gain simulation reproduces the main run (session 8)',
              np.array_equal(g[:, K - 1, :], e3s.gain_ratios_last(r3_)[:, :, K - 1]))
    for label, tsk, wtx, model in (('10 classes per session (4 sessions)', e3s.regroup_sessions(task, 10), e3s.write_times_for(4, 7), pm.PCMLikeModel()),
                                   ('interval 30 days', task, e3s.write_times_for(8, 30), pm.PCMLikeModel()),
                                   ('drift_scale 2', task, wt, pm.PCMLikeModel(drift_scale=2.0))):
        Kx = len(wtx) - 1
        r2x, POLx = es.simulate(lambda s: tsk, model, [0, 1], wtx, dts, [1.2], [0], primary=(Kx, 2), log=lambda *a: None)
        nx = [p[0] for p in POLx]
        r3x = e3s.simulate_last(tsk, model, [0, 1], wtx, dts, shared)
        same = all(np.array_equal(r3x[m][:, :, shared.index(p)], r2x[m][:, :, nx.index(p), Kx], equal_nan=True) for m in es.METRICS for p in shared)
        check(f'part S setting {label}: shared policies identical to the E2 engine', same)
    for name, base in (('PCMLike', pm.PCMLikeModel()), ('Hermes', pm.HermesModel())):
        v = e3s.make_model(name, cfg['common']['device_params'][name])
        ra = e3s.simulate_last(task, v, [3], wt, dts, ['S0', 'S2', 'Hs'])
        rb = e3s.simulate_last(task, base, [3], wt, dts, ['S0', 'S2', 'Hs'])
        check(f'{name}: variant with nothing replaced = model as is (describe and numbers)',
              v.describe() == base.describe() and all(np.array_equal(ra[m], rb[m], equal_nan=True) for m in es.METRICS))
    g = np.linspace(0, 25, 1001)
    for kw in (dict(mu=0.0573), dict(sig=0.0), dict(mu=0.0573, sig=0.0)):
        a = E21Variant(**kw).nu_params(g)
        b = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], **kw).nu_params(g)
        check(f'E2.1 variant definition reproduced ({kw})', all(np.array_equal(x, y) for x, y in zip(a, b)))
    a = E21Variant(mu=0.0573, sig=0.0, read_noise_scale=0.0)
    b = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], mu=0.0573, sig=0.0, read_noise_scale=0.0)
    ra = e3s.simulate_last(task, a, [1], wt, dts, ['S2', 'Hs'])
    rb = e3s.simulate_last(task, b, [1], wt, dts, ['S2', 'Hs'])
    check('E2.1 variant 6 and the E3 variant 6 give identical simulations', all(np.array_equal(ra[m], rb[m], equal_nan=True) for m in es.METRICS))

    print('2. invariants of the new code paths', flush=True)
    for name in ('PCMLike', 'Hermes'):
        base = e3s.make_model(name, cfg['common']['device_params'][name])
        mu_c = round(e3s.weighted_mean_mu(base, task), 4)
        check(f'{name}: weighted mean exponent = e2_rules.weighted_mean_nu', abs(e3s.weighted_mean_mu(base, task) - er.weighted_mean_nu(base, task)) < 1e-15,
              f'{mu_c}')
        pure = e3s.make_model(name, cfg['common']['device_params'][name], mu=mu_c, sig=0.0, read_noise_scale=0.0)
        ol = e3s.open_loop_tables(pure, pure, task, wt, dts, mu_c)
        pols = ['S0', 'S1', 'S2', 'Hs', 'H', 'OL1', 'OL2', 'OL2t']
        rp = e3s.simulate_last(task, pure, list(range(10)), wt, dts, pols, ol=ol)
        blk = r3.q1_block(rp, pols, cfg, 'S2', 'Hs', dn)
        check(f'{name}: pure power law -> S2 - Hs exactly 0 (variant 6 identity)', blk['r_max'] == 0.0)
        same = all(np.array_equal(rp[m][:, 1, pols.index(p)], rp[m][:, 1, pols.index('S2')]) for m in es.METRICS for p in ('OL1', 'OL2', 'OL2t'))
        check(f'{name}: pure power law -> OL1 = OL2 = OL2t = S2 (read model SAME)', same)
        check(f'{name}: open-loop policies identical in both read models',
              all(np.array_equal(rp[m][:, 0, pols.index(p)], rp[m][:, 1, pols.index(p)]) for m in es.METRICS for p in ('OL1', 'OL2')))
    model = pm.PCMLikeModel()
    nominal = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'])
    ol = e3s.open_loop_tables(nominal, nominal, task, wt, dts, 0.0573)
    check('OL2 = OL2t when the devices follow the nominal model', np.array_equal(ol['OL2'], ol['OL2t']))
    semi = fs.semi_analytic_gain_ratio(model, task['P'], task['sess'], wt, K, dts)
    check('OL2 against the semi-analytic curve of E1-C: OL2(session 8) / OL2(base) = 1 / semi-analytic ratio',
          np.allclose(ol['OL2'][:, K] / ol['OL2'][:, 0], 1.0 / semi, rtol=1e-12, atol=0))
    true2 = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], drift_scale=2.0)
    ol2 = e3s.open_loop_tables(nominal, true2, task, wt, dts, 0.0573)
    check('with a mismatch OL2t differs from OL2 and OL1/OL2 still use the nominal model',
          not np.allclose(ol2['OL2'], ol2['OL2t']) and np.array_equal(ol2['OL2'], ol['OL2']) and np.array_equal(ol2['OL1'], ol['OL1']))
    check('OL1 is the single-exponent law ((a + t_0) / t_0)^mu_nom',
          abs(ol['OL1'][2, 0] - ((wt[K] + dts[2] + 20.0) / 20.0) ** 0.0573) < 1e-12)
    fr = cfg['parts']['F']['floor_rel']
    check('floor level lies in the flat range of the PCMLike mean exponent',
          fr >= np.exp((0.0244 - 0.049) / 0.0155) and float(pm.PCMLikeModel().nu_params(np.array([fr * 25.0]))[0][0]) == 0.049)
    rf = e3s.simulate_last(task, model, [0, 1], wt, dts, ['S0', 'S1', 'S2', 'Hs'], floor_rel=fr)
    check('floor mapping: every target >= g_b and every target mean exponent = 0.049',
          np.nanmin(rf['min_target']) >= fr * 25.0 * (1 - 1e-12) and np.nanmax(rf['max_target_mu_dev']) <= 1e-12)
    quiet = pm.PCMLikeModel(prog_noise_scale=0.0)
    arr, ncl = e3s.program(quiet, task, 0, floor_rel=fr)
    arr0, ncl0 = e3s.program(quiet, task, 0)
    check('floor mapping: without programming noise the programmed weights equal the class vectors; same clip count',
          np.allclose(arr.programmed_weights(np.arange(100)), task['P'], rtol=0, atol=1e-12) and ncl == ncl0,
          f'max |error| {np.abs(arr.programmed_weights(np.arange(100)) - task["P"]).max():.1e}')
    check('floor mapping: S0/S1 mismatches 0', int(rf['s0_s1_pred_mismatch'].sum()) == 0)
    t5 = e3s.regroup_sessions(task, 5)
    t1 = e3s.regroup_sessions(task, 1)
    t10 = e3s.regroup_sessions(task, 10)
    check('regrouped sessions: 5 per session = standard split; 1 -> 40 sessions; 10 -> 4 sessions',
          np.array_equal(t5['sess'], task['sess']) and t1['sess'].max() == 40 and list(np.bincount(t10['sess'])) == [60, 10, 10, 10, 10])
    wt1 = e3s.write_times_for(40, 7)
    r40 = e3s.simulate_last(t1, model, [0], wt1, dts, ['S0', 'S1', 'S2', 'Hs', 'H'])
    check('40-session setting runs (array shapes, last write day 280)', r40['capture'].shape == (1, 2, 5, nJ) and
          np.all(r40['acc_sess'].shape == np.array([1, 2, 5, nJ, 41])) and wt1[-1] == 280 * es.DAY)
    check('interval setting: write times 0, 30, ..., 240 days', e3s.write_times_for(8, 30)[-1] == 240 * es.DAY)

    print('3. decision logic on constructed arrays', flush=True)
    pols = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']
    base = fake_res(pols)
    q = r3.q1_block(base, pols, cfg, 'S2', 'Hs', dn)
    check('Q1 form EQUIVALENT when S2 and Hs agree; r_max 0', q['verdict'] == 'EQUIVALENT' and q['r_max'] == 0.0)
    for metric, delta, reading in (('acc_base', -0.015, 'RESIDUAL RECENCY'), ('capture', -0.015, 'OVER-CORRECTION'),
                                   ('acc_novel', 0.015, 'YOUTH BENEFIT')):
        f = copy.deepcopy(base)
        f[metric][:, 0, pols.index('S2'), 3] += delta
        q = r3.q1_block(f, pols, cfg, 'S2', 'Hs', dn)
        check(f'Q1 form NOT EQUIVALENT, reading {reading}; r_max = 1.5', q['verdict'] == 'NOT EQUIVALENT' and q['reading'] == reading
              and abs(q['r_max'] - 1.5) < 1e-9)

    def mstats(r, eq4=True, r2e=(0.029, 0.01, 0.03, 0.003, 0.03, 0.0), g0=True, ci=True):
        st = {}
        for i, v in enumerate(['1', '2', '3', '4', '5', '6']):
            st[v] = dict(q1=dict(r_max=r[i], verdict='EQUIVALENT' if (v != '4' or eq4) else 'NOT EQUIVALENT', r_max_ci_excludes_0=ci),
                         r2=dict(max_abs_resid=r2e[i]), g0=dict(effect_present=g0))
        return st
    cases = [((0.7, 0.2, 0.67, 0.06, 0.66, 0.0), {}, 'CONFIRMED'),
             ((0.7, 0.4, 0.67, 0.06, 0.66, 0.0), {}, 'PARTIALLY CONFIRMED'),
             ((0.7, 0.2, 0.67, 0.30, 0.66, 0.0), {}, 'NOT CONFIRMED'),
             ((0.7, 0.2, 0.67, 0.06, 0.66, 0.0), {'eq4': False}, 'NOT CONFIRMED'),
             ((0.4, 0.1, 0.4, 0.03, 0.4, 0.0), {}, 'NOT EVALUATED'),
             ((0.7, 0.2, 0.67, 0.06, 0.66, 0.0), {'g0': False}, 'NOT EVALUATED'),
             ((0.7, 0.2, 0.67, 0.06, 0.66, 0.0), {'ci': False}, 'NOT EVALUATED')]
    for r, kw, want in cases:
        out = r3.mechanism_setting(mstats(r, **kw), cfg, 'confirmation')
        check(f'part M verdict {want} ({r}, {kw})', out['verdict'] == want, out['verdict'])
    out = r3.mechanism_setting(mstats((0.7, 0.2, 0.2, 0.06, 0.3, 0.0), r2e=(0.009, 0.01, 0.01, 0.001, 0.01, 0.0)), cfg, 'confirmation')
    check('part M secondary predictions: P3/P4 DOES NOT HOLD; P5 NOT EVALUATED when the default R2 error < 1 %',
          out['predictions']['P3'] == 'DOES NOT HOLD' and out['predictions']['P4'] == 'DOES NOT HOLD' and out['predictions']['P5'] == 'NOT EVALUATED')
    out = r3.mechanism_setting(mstats((0.7, 0.2, 0.67, 0.06, 0.66, 0.02)), cfg, 'confirmation')
    check('part M identity check fails when variant 6 is not exactly 0 (> 0.01 pp)', not out['identity_variant6_ok'])
    f = copy.deepcopy(base)
    f['acc_base'][:, :, pols.index('S1'), 2] -= 0.05
    f['capture'][:, :, pols.index('S1'), 0] += 0.20
    f['capture'][:, :, pols.index('S2'), 0] -= 0.005
    sp = r3.sensitivity_point(f, pols, cfg, dn, 2)
    check('part S: G0-type effect present, removal = 1 - 0.5 / 20 (SE2 holds)', sp['SE1'] and abs(sp['removal'] - 0.975) < 1e-9 and sp['SE2'])
    f['capture'][:, :, pols.index('S2'), 0] -= 0.025
    sp = r3.sensitivity_point(f, pols, cfg, dn, 2)
    check('part S: removal 85 % -> SE2 does not hold', abs(sp['removal'] - 0.85) < 1e-9 and not sp['SE2'])
    for s, metric, delta, want in ((1.25, 'capture', 0.02, 'MISMATCH-SENSITIVE'), (2.0, 'acc_base', -0.02, 'MISMATCH-SENSITIVE'),
                                   (0.8, 'acc_novel', -0.02, 'MISMATCH-SENSITIVE'), (0.5, 'capture', -0.02, 'MISMATCH-SENSITIVE'),
                                   (0.8, 'acc_base', 0.02, 'MISMATCH-SENSITIVE'), (0.8, 'capture', 0.02, 'UNEXPECTED DIRECTION'),
                                   (1.25, 'acc_novel', 0.02, 'UNEXPECTED DIRECTION'), (2.0, 'capture', 0.0, 'NOT SENSITIVE')):
        f = copy.deepcopy(base)
        f[metric][:, 0, pols.index('OL2'), 1] += delta
        o = r3.open_loop_point(f, pols, cfg, dn, s)
        check(f'part O2 (OL2 - OL2t) at drift_scale {s}: {metric} {delta * 100:+.0f} pp -> {want}', o['rule'] == 'O2' and o['outcome'] == want, o['outcome'])
    f = copy.deepcopy(base)
    f['capture'][:, 0, pols.index('OL2'), 1] += 0.02
    f['capture'][:, 0, pols.index('OL2t'), 1] += 0.02
    o = r3.open_loop_point(f, pols, cfg, dn, 1.25)
    check('part O2 uses OL2 - OL2t: a shift shared by OL2 and OL2t (model simplification) -> NOT SENSITIVE', o['outcome'] == 'NOT SENSITIVE')
    f = copy.deepcopy(base)
    o = r3.open_loop_point(f, pols, cfg, dn, 1.0)
    check('part O1 EQUIVALENT without differences; O3 holds', o['rule'] == 'O1' and o['outcome'] == 'EQUIVALENT' and o['O3_outcome'] == 'HOLDS')
    f['acc_all'][:, 0, pols.index('OL2'), :] -= 0.02
    f['acc_base'][:, 0, pols.index('OL2'), :] -= 0.02
    f['acc_all'][:, 0, pols.index('OL2t'), 4] += 0.02
    o = r3.open_loop_point(f, pols, cfg, dn, 1.0)
    check('part O1 NOT EQUIVALENT (OL2 worse); O3 fails when the oracle open loop is 2 pp better',
          o['outcome'] == 'NOT EQUIVALENT (OL2 worse)' and o['O3_outcome'] == 'DOES NOT HOLD')
    fp = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F']
    d0 = fake_res(fp)
    d0['capture'][:, 0, fp.index('S2'), 0] -= 0.008
    for cap, acc, want in ((-0.002, 0.0, 'SUPPORTED'), (-0.002, -0.02, 'RESIDUAL REDUCED, ACCURACY COST'), (-0.006, 0.0, 'NOT SUPPORTED')):
        fl = fake_res(fp)
        fl['capture'][:, 0, fp.index('S2'), 0] += cap
        fl['acc_all'][:, 0, fp.index('S2'), 3] += acc
        out = r3.floor_setting(d0, fl, fp, cfg, dn, 2)
        check(f'part F verdict {want}', out['verdict'] == want, out['verdict'])
    d_small = fake_res(fp)
    d_small['capture'][:, 0, fp.index('S2'), 0] -= 0.003
    out = r3.floor_setting(d_small, fake_res(fp), fp, cfg, dn, 2)
    check('part F NOT EVALUATED when the default residual is below 0.5 pp (precondition)', out['verdict'] == 'NOT EVALUATED')
    import e3_simulation as sim
    qb = r3.q1_block(base, pols, cfg, 'S2', 'Hs', dn)
    mrec = dict(representation='CL2N', device_model='PCMLike', mu_const=0.0573,
                variants={'1': {'e2_regression': {'status': 'EXACT'}}, '4': {'q1': qb}},
                **r3.mechanism_setting(mstats((0.7, 0.2, 0.67, 0.06, 0.66, 0.0)), cfg, 'confirmation'))
    fs_ = copy.deepcopy(base)
    fs_['acc_base'][:, :, pols.index('S1'), 2] -= 0.05
    fs_['capture'][:, :, pols.index('S1'), 0] += 0.20
    sp = dict(r3.sensitivity_point(fs_, pols, cfg, dn, 2), id='ref', label='test')
    ops = []
    for sc_ in (1.0, 1.25):
        o = dict(r3.open_loop_point(base, pols, cfg, dn, sc_), id='x', open_loop_model_error={'OL2': 0.01, 'OL2t': 0.01})
        ops.append(o)
    fl = fake_res(fp)
    fl['capture'][:, 0, fp.index('S2'), 0] -= 0.002
    frec = dict(r3.floor_setting(d0, fl, fp, cfg, dn, 2), representation='CL2N', device_model='PCMLike', role='primary',
                accuracy_1h={k: {p: 50.0 for p in ('S0', 'S2', 'H', 'Hs')} for k in ('default', 'floor')})
    Dt = dict(M=[mrec], S=[sp], O=ops, F=[frec])
    words = ('CONFIRMED', 'HOLDS', 'SUPPORTED', 'MISMATCH-SENSITIVE', 'NOT SENSITIVE', 'EQUIVALENT', 'SE1 yes', 'SE2 yes', 'statements', 'holds', 'CLAIMS')
    t_inv = sim.decision_text(Dt, cfg, 'x', 'cifar100', dict(summary='INVALID: test', verdicts_allowed=False, problems=['test']), None)
    t_ok = sim.decision_text(Dt, cfg, 'x', 'cifar100', dict(summary='valid', verdicts_allowed=True, problems=[]),
                             dict(independent=None, all_confirmed=True, n_confirmed=1, n_evaluated=1, n_not_evaluated=0, datasets=['cifar100'], note=''))
    leaked = [w for w in words if w in t_inv]
    check('an invalid run prints no rule outcome (every outcome withheld); a valid run prints them', not leaked and 'CONFIRMED' in t_ok
          and 'SUPPORTED' in t_ok and 'statements' in t_ok, f'leaked: {leaked}')
    tmp = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(tmp, 'results'))
        model = pm.PCMLikeModel()
        r2, POL = es.simulate(lambda s: task, model, list(range(10)), wt, dts, [1.2], [0], primary=(K, 2), log=lambda *a: None)
        names2 = [p[0] for p in POL]
        meta = dict(policies=names2)
        base_path = os.path.join(tmp, 'results', 'e2_x_CL2N_PCMLike')
        np.savez_compressed(base_path + '.npz', meta_json=json.dumps(meta), **{m: r2[m] for m in list(es.METRICS) + ['acc_sess']})
        mine = e3s.simulate_last(task, model, list(range(10)), wt, dts, ['S0', 'S1', 'S2', 'Hs', 'H'])
        mp = ['S0', 'S1', 'S2', 'Hs', 'H']
        ok1 = sim.e2_regression(mine, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'EXACT'
        bad = copy.deepcopy(mine)
        bad['acc_base'][:, 0, 2, 3] += 0.01
        ok2 = sim.e2_regression(bad, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'FAILED'
        os.remove(base_path + '.npz')
        import e2_simulation as sim2
        sim2.save_summary_csv(r2, names2, K, dn, base_path + '_summary.csv')
        ok3 = sim.e2_regression(mine, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'EXACT'
        os.remove(base_path + '_summary.csv')
        ok4 = sim.e2_regression(mine, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'SKIPPED'
        check('E2 regression check: EXACT (npz), FAILED after a 1 pp change, EXACT (csv), SKIPPED without files', ok1 and ok2 and ok3 and ok4)
        sim2.save_summary_csv(r2, names2, K, dn, base_path + '_summary.csv')
        bad = copy.deepcopy(mine)
        bad['acc_sess'][:, 0, 2, 3, K] += 0.3
        ok5 = sim.e2_regression(bad, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'FAILED'
        os.remove(base_path + '_summary.csv')
        np.savez_compressed(base_path + '.npz', meta_json=json.dumps(meta), **{m: r2[m] for m in list(es.METRICS) + ['acc_sess']})
        bad = copy.deepcopy(mine)
        bad['acc_base'][0, 0, 2, 3] += 0.1
        bad['acc_base'][1, 0, 2, 3] -= 0.1
        ok6 = sim.e2_regression(bad, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'FAILED'
        short = {m: v[:9] for m, v in mine.items() if m in list(es.METRICS) + ['acc_sess']}
        ok7 = sim.e2_regression(short, mp, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)['status'] == 'FAILED'
        os.remove(base_path + '.npz')
        check('E2 regression check: FAILED for a changed per-session accuracy (csv), for per-seed changes that cancel in the mean (npz) '
              'and for arrays of another shape', ok5 and ok6 and ok7)
        stats = {}
        for v in ('1', '2'):
            q1 = r3.q1_block(mine, mp, cfg, 'S2', 'Hs', dn, 'IND')
            q1s = r3.q1_block(mine, mp, cfg, 'S2', 'Hs', dn, 'SAME')
            s8 = {dn[j]: er.paired((mine['acc_sess'][:, 0, 2, j, K] - mine['acc_sess'][:, 0, 3, j, K]) * 100, cfg) for j in (0, 2, 6)}
            stats[v] = dict(q1=q1, q1_same=q1s, session8_IND=s8, r2=dict(max_abs_resid=0.029, mu_eff=0.0557))
        J = dict(mu_const=0.0573, seeds=list(range(10)), features_sha256='f' * 64, variants=[])
        for v in ('1', '2'):
            tests = {}
            for rm, key in (('IND', 'q1'), ('SAME', 'q1_same')):
                for t in stats[v][key]['tests']:
                    tests[f"{rm}|{t['metric']}|{t['offset']}"] = {q: t[q] for q in ('mean', 'se', 'lo90', 'hi90')}
            J['variants'].append(dict(id=v, tests=tests, session8_IND={k: {'mean': x['mean']} for k, x in stats[v]['session8_IND'].items()},
                                      R2=dict(max_abs_resid=0.029, mu_eff=0.0557)))
        json.dump(J, open(os.path.join(tmp, 'results', 'e21_mechanism_results.json'), 'w'))
        tol = cfg['validity']['tolerances']
        S10, FH = list(range(10)), 'f' * 64
        jp = os.path.join(tmp, 'results', 'e21_mechanism_results.json')
        a = sim.e21_regression(stats, tmp, 0.0573, tol, S10, FH)['status'] == 'EXACT'
        e = sim.e21_regression(stats, tmp, 0.0573, tol, S10, 'e' * 64)['status'] == 'FAILED'
        g_ = sim.e21_regression(stats, tmp, 0.0573, tol, list(range(1, 11)), FH)['status'] == 'FAILED'
        J2 = dict(J, variants=J['variants'][:1])
        json.dump(J2, open(jp, 'w'))
        h_ = sim.e21_regression(stats, tmp, 0.0573, tol, S10, FH)['status'] == 'FAILED'
        J['variants'][1]['R2']['max_abs_resid'] = 0.035
        json.dump(J, open(jp, 'w'))
        b = sim.e21_regression(stats, tmp, 0.0573, tol, S10, FH)['status'] == 'FAILED'
        c = sim.e21_regression(stats, tmp, 0.0574, tol, S10, FH)['status'] == 'FAILED'
        os.remove(jp)
        d = sim.e21_regression(stats, tmp, 0.0573, tol, S10, FH)['status'] == 'SKIPPED'
        check('E2.1 regression check: EXACT; FAILED for other features, other seeds, a missing variant, a changed R2 error, another mu_const; '
              'SKIPPED without the file', a and e and g_ and h_ and b and c and d)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('4. configuration', flush=True)
    h2 = sim.canonical_sha256(cfg2)
    check('e2_config.json is the frozen E2 pre-registration named in e3_config.json', h2 == cfg['depends_on']['e2_config_sha256'], h2[:16] + '...')
    mism = [k for k, v in cfg['common']['must_equal_e2_config'].items() if sim.dotted(cfg, k) != sim.dotted(cfg2, v)]
    check('common settings equal E2 (write days, offsets, seeds, PCMLike parameters, decision offset, margin, t quantiles, delay)', not mism, str(mism))
    T = cfg['parts']['M']['thresholds']
    check('part M thresholds present (precondition 0.5 pp, 1/3, 1/2, 1/2, 1/2, 1/3, 1 %, identity 0.01 pp)',
          [T[k] for k in ('precondition_min_pp', 'p2_ratio', 'p3_ratio', 'p4_ratio', 'p5_min_default_error', 'identity_tolerance_pp')] ==
          [0.5, 0.5, 0.5, 0.5, 0.01, 0.01] and abs(T['p1_ratio'] - 1 / 3) < 1e-15 and abs(T['p5_ratio'] - 1 / 3) < 1e-15)
    grid = [g[0] for g in cfg['parts']['S']['grid']]
    check('part S grid and part O points', grid == ['ref', 'd0.5', 'd0.8', 'd1.25', 'd2', 'i1', 'i30', 'c1', 'c10']
          and all(p in grid for p in cfg['parts']['O']['grid_points']))
    print(f'  e3_config.json SHA-256 (canonical): {sim.canonical_sha256(cfg)}', flush=True)
    n_fail = results.count(False)
    print(f'\nself-test: {len(results) - n_fail} of {len(results)} checks passed' + (' -> OK' if n_fail == 0 else ' -> FAILED'), flush=True)
    sys.exit(1 if n_fail else 0)


if __name__ == '__main__':
    main()
