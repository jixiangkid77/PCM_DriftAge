"""E2 self-test (about 30 s; synthetic data only, no real features needed). Run before E2:
    python run_step.py e2_selftest.py
1. Regression: the E2 engine reproduces the E1 engine (fscil_sim.simulate, unchanged) bit for bit for the E1 policies
   under read model SAME (all metrics, gains, clip counts, no-PCM accuracies, prediction matrices), and the R2 gain
   simulation reproduces the gains of the main run.
2. Invariants of the new code paths (IND, groupings, log clocks, H/S sharing), checked on the engine's own output.
3. Decision logic on constructed arrays: every verdict branch of Q1 (with its reading), Q2, Q3, S3 reversal, R2,
   reallocation, and the E1 regression check (EXACT, FAILED, SKIPPED).
Prints PASS or FAIL per check; exit status 1 if any check fails.
"""
import json
import os
import shutil
import sys
import tempfile
import numpy as np

import e2_sim as es
import e2_rules as er
import fscil_sim as fs
import pcm_model as pm

HERE = os.path.dirname(os.path.abspath(__file__))
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail else ''), flush=True)


def synthetic_task(d=16, n_test=20, seed=7):
    """60 base + 8 x 5 novel classes, unit-norm bipolar class vectors, noisy queries (synthetic, not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = r.normal(0, 1, (C, d))
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    L = np.repeat(np.arange(C), n_test)
    Q = M[L] + r.normal(0, 1.3, (len(L), d))
    Q = Q / np.linalg.norm(Q, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
    return dict(P=P, sess=sess, Q=Q, L=L)


def fake_res(names, K, nJ, value=0.5):
    nS, nR, nP = 10, 2, len(names)
    jit = np.linspace(-0.001, 0.001, nS)[:, None, None, None, None]
    res = {m: np.full((nS, nR, nP, K + 1, nJ), value) + jit for m in es.METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, K + 1, nJ, K + 1), value) + jit[..., None]
    return res


def main():
    cfg = json.load(open(os.path.join(HERE, 'e2_config.json'), encoding='utf-8'))
    ratios, phases = cfg['calibration']['log_clock_ratios'], cfg['calibration']['log_clock_phases']
    wt = [dd * es.DAY for dd in cfg['primary']['write_days']]
    dts = [float(x) for x in cfg['primary']['eval_offsets_s']]
    dt_names = cfg['primary']['eval_offset_names']
    K, nJ = len(wt) - 1, len(dts)
    margin = cfg['rules']['equivalence_margin_pp']
    task = synthetic_task()
    print('1. regression against the E1 engine (synthetic task, 2 seeds, PCMLike and Hermes)', flush=True)
    keep = {}
    for model in (pm.PCMLikeModel(), pm.HermesModel()):
        r1 = fs.simulate(lambda s: task, model, [0, 1], wt, dts, primary=(K, 2), keep_margins=True, log=lambda *a: None)
        r2, POL = es.simulate(lambda s: task, model, [0, 1], wt, dts, ratios, phases, primary=(K, 2), log=lambda *a: None)
        keep[model.name] = (r2, POL)
        names = [p[0] for p in POL]
        rm = es.READ_MODELS.index('SAME')
        bad = [f'{m}/{p}' for m in fs.METRICS for i, p in enumerate(fs.POLICIES)
               if not np.array_equal(r1[m][:, i], r2[m][:, rm, names.index(p)], equal_nan=True)]
        check(f'{model.name}: E1 policies, all metrics identical', not bad, ', '.join(bad[:5]))
        same = all(np.array_equal(r1[key], r2[key], equal_nan=True) for key in ('gain_group', 'gain_group_s3', 'gain_group_h', 'n_clipped', 'acc_nodrift'))
        check(f'{model.name}: gains, clip counts and no-PCM accuracies identical', same)
        check(f'{model.name}: S0/S1 mismatches 0 (E1, IND, SAME)', int(r1['s0_s1_pred_mismatch'].sum()) == 0 and int(r2['s0_s1_pred_mismatch'].sum()) == 0)
        check(f'{model.name}: prediction matrices S1 and H identical',
              all(np.array_equal(r1['predmat_' + p], r2[f'predmat_SAME_{p}']) for p in ('S1', 'H')))
        g = es.gain_ratios(model, task, [0, 1], wt, dts)
        g_main = np.array([[r2['gain_group'][s, k][:, k] / r2['gain_group'][s, k][:, 0] for k in range(1, K + 1)] for s in range(2)])
        check(f'{model.name}: R2 gain simulation reproduces the main run', np.array_equal(g, g_main))
    print('2. invariants of the new code paths', flush=True)
    r2, POL = keep['PCMLikeNoiseModel']
    names = [p[0] for p in POL]
    ix = names.index
    acc_s = r2['acc_sess'][:, 0, ix('S2'), K, 2, :K + 1]
    n_per = np.bincount(task['sess'][task['L']], minlength=K + 1)
    check('per-session accuracies average to the all-class accuracy',
          np.allclose((acc_s * n_per).sum(1) / n_per.sum(), r2['acc_all'][:, 0, ix('S2'), K, 2]))
    check('base-group raw gain identical in S and H', np.array_equal(r2['gain_group'][..., 0], r2['gain_group_h'][..., 0], equal_nan=True))
    k0 = all(np.array_equal(r2[m][:, :, ix(a), 0], r2[m][:, :, ix(b), 0], equal_nan=True)
             for m in ('acc_base', 'acc_all') for a, b in (('S1', 'S2'), ('S1', 'S2n'), ('S2', 'Hs'), ('S2b', 'Hb'), ('S2c', 'Hc')))
    check('before the first new session: S1 = S2 = S2n, S2 = Hs, S2b = Hb, S2c = Hc', k0)
    rmi = all(np.array_equal(r2[m][:, 0, ix(p)], r2[m][:, 1, ix(p)], equal_nan=True) for m in es.METRICS for p in ('S0', 'S1', 'H', 'F'))
    check('S0, S1, H and F identical in both read models (a global factor never changes a prediction)', rmi)
    check('to_younger: 0 <= share <= 1 and defined only after the first new session',
          np.all(np.isnan(r2['to_younger'][:, :, :, 0])) and np.nanmin(r2['to_younger']) >= 0 and np.nanmax(r2['to_younger']) <= 1)
    check('per-query counts at the last session sum to the seed accuracies',
          np.allclose(r2['q_ok'][0, ix('S2'), 2].sum() / (2 * len(r2['q_labels'])), r2['acc_all'][:, 0, ix('S2'), K, 2].mean()))
    quiet = pm.PCMLikeModel(read_noise_scale=0.0)
    rq, _ = es.simulate(lambda s: task, quiet, [0], wt, dts, [10], [0], primary=(K, 2), log=lambda *a: None)
    nq = [p[0] for p in es.make_policies([10], [0])]
    eq = all(np.array_equal(rq[m][:, 0, nq.index('S2r10_p0'), 0, j], rq[m][:, 0, nq.index('S2'), 0, j]) for m in ('acc_base', 'acc_all') for j in (0, 1))
    check('without read noise a log-clock calibration at the evaluation instant equals the evaluation-time calibration', eq)
    check('log clock, phase 0: calibrations at 60 s * r^m', [es.clock_index(60 * 1.5 ** m, 1.5, 0)[1] for m in range(4)] == [60 * 1.5 ** m for m in range(4)])
    check('log clock, phase 0.5: 60 s first, then 60 s * r^(m + 0.5)',
          es.clock_index(80, 2, 0.5) == (0, 60.0) and abs(es.clock_index(90, 2, 0.5)[1] - 60 * 2 ** 0.5) < 1e-9
          and abs(es.clock_index(60 * 2 ** 2.5 * (1 - 1e-7), 2, 0.5)[1] - 60 * 2 ** 1.5) < 1e-9)
    cnt = es.calibration_counts(wt, wt[-1] + dts[-1], ratios, phases)
    check('calibrations of the base group over 63 days: r = 1.5 -> 29, r = 10 -> 5, S3 -> 9 (phase 0)',
          cnt['S2r1.5_p0'][0] == 29 and cnt['S2r10_p0'][0] == 5 and cnt['S3'][0] == 9)
    b = es.block_ids(task['sess'])
    check('blocks: 12 base blocks of 5, one block per later session', list(np.bincount(b)) == [5] * 20 and b[59] == 11 and b[60] == 12)
    print('3. decision logic on constructed arrays', flush=True)
    names = [p[0] for p in es.make_policies(ratios, phases)]
    ix = names.index
    st = er.paired(np.zeros(10) + 0.3 + np.linspace(-0.1, 0.1, 10), cfg)
    check('paired statistics: 90 % interval = mean -+ t(0.95, 9) SE',
          abs(st['hi90'] - st['mean'] - cfg['rules']['t_quantiles_df9']['0.95'] * st['se']) < 1e-12 and er.equivalent(st, margin))
    base = fake_res(names, K, nJ)
    check('Q1 EQUIVALENT when S2 and Hs agree', er.q1(base, names, cfg, K, dt_names, 'IND')['verdict'] == 'EQUIVALENT')
    for metric, delta, reading in (('acc_base', -0.015, 'RESIDUAL RECENCY'), ('to_younger', 0.015, 'RESIDUAL RECENCY'),
                                   ('acc_novel', -0.015, 'OVER-CORRECTION'), ('acc_novel', 0.015, 'YOUTH BENEFIT')):
        f = {m: v.copy() for m, v in base.items()}
        f[metric][:, 0, ix('S2'), K, 3] += delta
        q = er.q1(f, names, cfg, K, dt_names, 'IND')
        check(f'Q1 NOT EQUIVALENT, reading {reading} ({metric} {delta * 100:+.1f} pp)', q['verdict'] == 'NOT EQUIVALENT' and q['reading'] == reading)
    f = {m: v.copy() for m, v in base.items()}
    f['acc_base'][:, 0, ix('S1'), K] -= 0.05
    f['capture'][:, 0, ix('S2n'), K, 0] += 0.02
    check('Q2 g* = session when global and newest fail', er.q2(f, names, cfg, K, dt_names, 'IND')['verdict'] == 'session')
    f['acc_all'][:, 0, ix('S2c'), K, 2] += 0.015
    check('Q2 moves to a finer level when it gains > 1 pp in absolute accuracy (non-inferiority fails)',
          er.q2(f, names, cfg, K, dt_names, 'IND')['verdict'] == 'column')
    f = {m: v.copy() for m, v in base.items()}
    f['acc_base'][:, 0, ix('S2c'), K, 4] -= 0.015
    check('Q2 NONE when the finest level fails', er.q2(f, names, cfg, K, dt_names, 'IND')['verdict'] == 'NONE')
    f = {m: v.copy() for m, v in base.items()}
    f['acc_novel'][:, 0, ix(es.clock_name(sorted(ratios)[3], 0.5)), K, 6] -= 0.02
    q3 = er.q3(f, names, cfg, K, dt_names, 'IND', cnt)
    check('Q3 r* = last ratio before a failure in any phase', q3['verdict'] == sorted(ratios)[2], f"r* = {q3['verdict']}")
    f['capture'][:, 0, ix(es.clock_name(sorted(ratios)[0], 0.25)), K, 1] += 0.02
    check('Q3 NONE when the smallest ratio fails', er.q3(f, names, cfg, K, dt_names, 'IND', cnt)['verdict'] == 'NONE')
    j7 = dt_names.index('7 days')
    for delta, want in ((-0.02, 'REPLICATED'), (-0.005, 'NOT REPLICATED'), (0.0, 'NOT REPLICATED')):
        f = {m: v.copy() for m, v in base.items()}
        f['acc_novel'][:, 0, ix('S3'), K, j7] += delta
        check(f'S3 reversal {want} at {delta * 100:+.1f} pp (needs <= -1 pp and CI below 0)',
              er.s3_reversal(f, names, cfg, K, dt_names, 'IND')['verdict'] == want)
    f = {m: v.copy() for m, v in base.items()}
    for s in range(K + 1):
        f['acc_sess'][:, 1, ix('S1'), K, 2, s] += (s - 5) * 0.01 + np.linspace(-0.001, 0.001, 10)
    ra = er.reallocation(f, names, cfg, K, 2)
    check('reallocation: newest gains, older lose on average, trend with recency',
          ra['newest_verdict'] == 'SUPPORTED' and ra['older_verdict'] == 'SUPPORTED' and ra['trend_verdict'] == 'SUPPORTED')
    model = pm.PCMLikeModel()
    X = np.array([np.log((wt[k] + np.array(dts) - wt[0] + model.t_0) / (np.array(dts) + model.t_0)) for k in range(1, K + 1)])
    noise = 1 + 0.0005 * np.random.default_rng(1).standard_normal((20, K, nJ))
    cfg10 = json.loads(json.dumps(cfg))
    pure = er.r2(np.exp(0.05 * X)[None] * noise, cfg10, model, task, wt, dts, dt_names)
    bent = er.r2(np.exp(0.05 * X + 0.004 * X ** 2)[None] * noise, cfg10, model, task, wt, dts, dt_names)
    check('R2 PASS for a power law, FAIL for a strongly curved law',
          pure['verdict'] == 'PASS' and abs(pure['mu_eff'] - 0.05) < 1e-3 and bent['verdict'] == 'FAIL',
          f"pure {pure['max_abs_resid'] * 100:.2f} %, curved {bent['max_abs_resid'] * 100:.2f} %")
    import e2_simulation as sim
    tmp = tempfile.mkdtemp()
    try:
        r2p, POLp = keep['PCMLikeNoiseModel']
        np_ = [p[0] for p in POLp]
        os.makedirs(os.path.join(tmp, 'results'))
        path = os.path.join(tmp, 'results', 'e1_2_x_summary.csv')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('session,offset,policy,metric,mean_pct,se_pct,n_seeds\n')
            for m in fs.METRICS:
                for p in fs.POLICIES:
                    for k in range(K + 1):
                        for j, dn in enumerate(dt_names):
                            v = r2p[m][:, 1, np_.index(p), k, j] * 100
                            if not np.all(np.isnan(v)):
                                fh.write(f'{k},{dn},{p},{m},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(len(v)):.4f},{len(v)}\n')
        tol = cfg['rules']['validity']['e1_regression_tolerance']
        ok1 = sim.e1_regression(r2p, np_, K, dt_names, tmp, 'x', 'x', None, tol)['status'] == 'EXACT'
        lines = open(path, encoding='utf-8').read().splitlines()
        parts = lines[1].split(','); parts[4] = f'{float(parts[4]) + 0.2:.4f}'; lines[1] = ','.join(parts)
        open(path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
        ok2 = sim.e1_regression(r2p, np_, K, dt_names, tmp, 'x', 'x', None, tol)['status'] == 'FAILED'
        os.remove(path)
        ok3 = sim.e1_regression(r2p, np_, K, dt_names, tmp, 'x', 'x', None, tol)['status'] == 'SKIPPED'
        check('E1 regression check: EXACT, FAILED after a 0.2 pp change, SKIPPED without the file', ok1 and ok2 and ok3)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n_fail = results.count(False)
    print(f'\nself-test: {len(results) - n_fail} of {len(results)} checks passed' + (' -> OK' if n_fail == 0 else ' -> FAILED'), flush=True)
    sys.exit(1 if n_fail else 0)


if __name__ == '__main__':
    main()
