"""E3.2 self-test (synthetic data only; no real features needed; about 4 minutes). Run before E3.2:
    python run_step.py e32_selftest.py
1. Engine: simulate_last32 equals e3_sim.simulate_last bit for bit for the E3 policies (PCMLike and Hermes) and
   e2_sim.simulate for S2n and H2n; policy order and subsets do not change any number.
2. New policies: an independent recomputation of WAd, HWAd, CNd and HCNd from explicit reads; idealized identities (one
   drift exponent, no read or programming noise, class vectors of equal L1 norm): CNd = S2c, HCNd = Hc, WAd = S2n,
   HWAd = H2n.
3. TEEN transcription: limits (weight 0 or 1, large temperature), a hand-computed 2-D example, base rows unchanged, unit
   norm, softmax sums, session independence, code versus paper formula, float32 versus float64.
4. Decision logic on constructed arrays: every outcome of T0-T4, W1/C1, the claims for both benchmarks, and the
   withholding of every rule outcome in an invalid run.
5. E2 regression check (EXACT, FAILED, missing policy, csv, SKIPPED).
6. Configuration: SHA-256 of the frozen E1/E2/E3 configurations, keys that must equal E2/E3, the TEEN hyperparameters
   of the official scripts, the E3 part O rules copied verbatim.
7. End to end on synthetic features in both dataset formats (64-d CIFAR-100 format, 512-d miniImageNet format) with
   synthetic E2 result files: valid runs with statements for both benchmarks; invalid runs (missing E2 file, missing
   manifest) print no rule outcome.
Prints PASS or FAIL per check; exit status 1 if any check fails. The numbers produced here have no meaning for results.
quick_checks() (parts of 1 and 2 on a small task) is also run by e32_simulation.py before every real run.
"""
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e32_rules as r32
import e2_sim as es
import fscil_sim as fs
import pcm_model as pm

HERE = os.path.dirname(os.path.abspath(__file__))
E3_POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F']
POL_T = ['S0', 'S1', 'S2n', 'S2', 'S2c', 'S3', 'H', 'H2n', 'Hs', 'Hc', 'F', 'WAd', 'HWAd', 'CNd', 'HCNd']
ARRAY_KEYS = list(es.METRICS) + ['acc_sess']
ALL_KEYS = ARRAY_KEYS + ['gain_group', 's0_s1_pred_mismatch', 'n_clipped', 'acc_nodrift', 'min_target', 'max_target_mu_dev']
OUTCOME_WORDS = ('PERSISTS', 'REDUCED BELOW', 'HOLDS', 'REVERSES', 'LOWERS', 'RAISES', 'NO CLEAR CHANGE', 'NO MEANINGFUL', 'RESIDUAL RECENCY',
                 'AGE EFFECT REMOVED', 'OTHER RESIDUAL', 'MISMATCH-SENSITIVE', 'NOT SENSITIVE', 'UNEXPECTED DIRECTION', 'CLAIM', 'DOES NOT',
                 'NOT EVALUATED', 'EQUIVALENT', 'OVER-CORRECTION', 'YOUTH BENEFIT', 'mixed:')
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail else ''), flush=True)


def synthetic_task(d=16, n_test=20, seed=7, nonneg=False, equal_l1=False):
    """60 base + 8 x 5 novel classes, unit-norm class vectors, noisy queries (synthetic, not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = r.normal(0, 1, (C, d))
    if equal_l1:
        M = np.sign(M) / np.sqrt(d)
    if nonneg:
        M = np.abs(M)
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    L = np.repeat(np.arange(C), n_test)
    Q = P[L] * np.sqrt(d) + r.normal(0, 1.3, (len(L), d))
    if nonneg:
        Q = np.abs(Q)
    Q = Q / np.linalg.norm(Q, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
    return dict(P=P, sess=sess, Q=Q, L=L)


def same_arrays(ra, na, rb, nb, pols, keys=ARRAY_KEYS):
    bad = []
    for m in keys:
        for p in pols:
            if not np.array_equal(ra[m][:, :, na.index(p)], rb[m][:, :, nb.index(p)], equal_nan=True):
                bad.append(f'{m}/{p}')
    return bad


def e2_slice(r2, names2, p, m, K):
    b = r2[m][:, :, names2.index(p), K]
    return b[..., :K + 1] if m == 'acc_sess' else b


def quick_checks(wt, dts, cfg):
    """Engine identity checks on a small synthetic task (run by e32_simulation.py before every real run)."""
    out = []
    K = len(wt) - 1
    task = synthetic_task(d=16, n_test=10)
    model = pm.PCMLikeModel()
    ra = e3s.simulate_last(task, model, [0], wt, dts, E3_POLICIES)
    rb = e32s.simulate_last32(task, model, [0], wt, dts, E3_POLICIES)
    bad = [k for k in ALL_KEYS if not np.array_equal(ra[k], rb[k], equal_nan=True)]
    out.append(('simulate_last32 = e3_sim.simulate_last (E3 policies, all arrays)', not bad, ', '.join(bad[:4])))
    rf = e32s.simulate_last32(task, model, [0], wt, dts, POL_T)
    bad = same_arrays(rf, POL_T, ra, E3_POLICIES, E3_POLICIES)
    out.append(('full policy list: E3 policies unchanged', not bad, ', '.join(bad[:4])))
    r2, POL = es.simulate(lambda s: task, model, [0], wt, dts, [1.2], [0], primary=(K, 2), log=lambda *a: None)
    names2 = [p[0] for p in POL]
    bad = [f'{m}/{p}' for m in ARRAY_KEYS for p in ('S2n', 'H2n')
           if not np.array_equal(rf[m][:, :, POL_T.index(p)], e2_slice(r2, names2, p, m, K), equal_nan=True)]
    out.append(('S2n and H2n = e2_sim.simulate (session 8)', not bad, ', '.join(bad[:4])))
    teq = synthetic_task(d=16, n_test=10, seed=11, equal_l1=True)
    ideal = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], mu=0.0573, sig=0.0, read_noise_scale=0.0,
                           prog_noise_scale=0.0)
    ri = e32s.simulate_last32(teq, ideal, [0], wt, dts, POL_T)
    pairs = (('CNd', 'S2c'), ('HCNd', 'Hc'), ('WAd', 'S2n'), ('HWAd', 'H2n'))
    bad = [f'{a}/{b}' for a, b in pairs
           if any(not np.array_equal(ri[m][:, :, POL_T.index(a)], ri[m][:, :, POL_T.index(b)], equal_nan=True) for m in ARRAY_KEYS)]
    out.append(('idealized identities CNd = S2c, HCNd = Hc, WAd = S2n, HWAd = H2n (one exponent, no noise, equal L1 norms)', not bad,
                ', '.join(bad)))
    return out


# ---------------------------------------------------------------- constructed arrays for the decision logic
def fake_res(pols, nJ=7, K=8, value=0.5, jitter=True):
    nS, nR, nP = 10, 2, len(pols)
    jit = (np.linspace(-0.001, 0.001, nS) if jitter else np.zeros(nS))[:, None, None, None]
    res = {m: np.full((nS, nR, nP, nJ), value) + jit for m in es.METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), value) + jit[..., None]
    res['acc_nodrift'] = np.tile(np.array([0.68, 0.16, 0.47]), (nS, 1))
    res['wa_gamma'] = np.full((nS, nR, 2, nJ), 1.1)
    return res


def teen_reference_2d(theta, t, s, formula):
    """Hand computation for base = e1, e2 and one novel vector (cos theta, sin theta)."""
    c = (math.cos(theta), math.sin(theta))
    e0, e1 = math.exp(t * c[0]), math.exp(t * c[1])
    w = (e0 / (e0 + e1), e1 / (e0 + e1))
    if formula == 'code':
        nm = math.hypot(*w)
        v = ((1 - s) * c[0] + s * w[0] / nm, (1 - s) * c[1] + s * w[1] / nm)
    else:
        v = (s * c[0] + (1 - s) * w[0], s * c[1] + (1 - s) * w[1])
    n = math.hypot(*v)
    return np.array([v[0] / n, v[1] / n]), np.array(w)


def synthetic_features(d, n_train=20, n_test=10, seed=3):
    """Synthetic feature file in the E1.1 layout (non-negative like ReLU features; not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = np.abs(r.normal(0, 1, (C, d))) + 0.2 * r.random((C, d))
    def draw(c, n):
        return np.abs(M[c] + r.normal(0, 0.9, (n, d)))
    tb = np.concatenate([draw(c, n_train) for c in range(60)])
    yb = np.repeat(np.arange(60), n_train)
    sf = np.stack([np.concatenate([draw(c, 5) for c in range(60 + 5 * k, 65 + 5 * k)]) for k in range(8)])
    sl = np.stack([np.repeat(np.arange(60 + 5 * k, 65 + 5 * k), 5) for k in range(8)])
    tf = np.concatenate([draw(c, n_test) for c in range(C)])
    tl = np.repeat(np.arange(C), n_test)
    return dict(train_base_feats=tb.astype(np.float32), train_base_labels=yb, session_feats=sf.astype(np.float32),
                session_labels=sl, test_feats=tf.astype(np.float32), test_labels=tl)


def write_features(folder, dataset, feat):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'features_{dataset}_cec.npz')
    np.savez(path, **feat)
    z = np.load(path)
    fh = hashlib.sha256()
    for key in sorted(z.files):
        fh.update(np.ascontiguousarray(z[key]).tobytes())
    man = dict(note='SYNTHETIC SELF-TEST FEATURES (not real data)', ckpt='synthetic', ckpt_sha256='synthetic',
               features_sha256_of_arrays=fh.hexdigest(), data_md5_matches_official=True,
               sanity_checks=dict(base_set_equals_session_1_list=True, session_classes_as_expected=True,
                                  software_acc_class_mean_cosine_per_session=[70.0] * 9), base_test_acc_with_ckpt_fc=None)
    with open(os.path.join(folder, f'e1_1_manifest_{dataset}.json'), 'w', encoding='utf-8') as f:
        json.dump(man, f)
    return path


def write_fake_e2(folder, dataset, feat_path, cfg, wt, dts):
    import e1_2_g0_simulation as e12
    feat = np.load(feat_path)
    K = len(wt) - 1
    for rep in ('CL2N', 'L2'):
        task = e12.build_task(feat, rep)
        for mname in ('PCMLike', 'Hermes'):
            model = e3s.make_model(mname, cfg['common']['device_params'][mname])
            r2, POL = es.simulate(lambda s: task, model, list(cfg['common']['seeds']), wt, dts, [1.2], [0], primary=(K, 2),
                                  log=lambda *a: None)
            np.savez_compressed(os.path.join(folder, f'e2_{dataset}_{rep}_{mname}.npz'), meta_json=json.dumps(dict(policies=[p[0] for p in POL])),
                                **{m: r2[m] for m in ARRAY_KEYS})


def run_main(sim, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            out = sim.main(argv)
        except SystemExit as e:
            out = dict(allowed=False, validity=dict(summary=f'SystemExit: {e}'), text='')
    return out, buf.getvalue()


# ---------------------------------------------------------------- main
def main():
    import e32_simulation as sim
    cfg = json.load(open(os.path.join(HERE, 'e32_config.json'), encoding='utf-8'))
    cfg3 = json.load(open(os.path.join(HERE, 'e3_config.json'), encoding='utf-8'))
    cfg2 = json.load(open(os.path.join(e3s.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    cfg1 = json.load(open(os.path.join(e3s.E1_DIR, 'e1_config.json'), encoding='utf-8'))
    C = cfg['common']
    wt = [dd * es.DAY for dd in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    K, nJ, j_dec = len(wt) - 1, len(dts), dts.index(float(C['decision_offset_s']))
    task = synthetic_task()

    print('1. engine: identity with the E3 and E2 engines (synthetic task, 2 seeds)', flush=True)
    for model in (pm.PCMLikeModel(), pm.HermesModel()):
        ra = e3s.simulate_last(task, model, [0, 1], wt, dts, E3_POLICIES)
        rb = e32s.simulate_last32(task, model, [0, 1], wt, dts, E3_POLICIES)
        bad = [k for k in ALL_KEYS if not np.array_equal(ra[k], rb[k], equal_nan=True)]
        check(f'{model.name}: simulate_last32 = e3_sim.simulate_last for the E3 policies (every array)', not bad, ', '.join(bad[:5]))
        check(f'{model.name}: no WA factor recorded when WAd/HWAd are not requested', bool(np.all(np.isnan(rb['wa_gamma']))))
        rf = e32s.simulate_last32(task, model, [0, 1], wt, dts, POL_T)
        bad = same_arrays(rf, POL_T, ra, E3_POLICIES, E3_POLICIES)
        check(f'{model.name}: with all 15 policies the E3 policies are unchanged', not bad, ', '.join(bad[:5]))
        perm = POL_T[::-1]
        rp = e32s.simulate_last32(task, model, [0, 1], wt, dts, perm)
        check(f'{model.name}: reversed policy order gives the same numbers', not same_arrays(rp, perm, rf, POL_T, POL_T))
        sub = ['WAd', 'S1', 'CNd']
        rs = e32s.simulate_last32(task, model, [0, 1], wt, dts, sub)
        check(f'{model.name}: a subset (WAd, S1, CNd) gives the same numbers', not same_arrays(rs, sub, rf, POL_T, sub))
        r2, POL = es.simulate(lambda s: task, model, [0, 1], wt, dts, [1.2], [0], primary=(K, 2), log=lambda *a: None)
        names2 = [p[0] for p in POL]
        bad = [f'{m}/{p}' for m in ARRAY_KEYS for p in e32s.E2_POLICIES
               if not np.array_equal(rf[m][:, :, POL_T.index(p)], e2_slice(r2, names2, p, m, K), equal_nan=True)]
        check(f'{model.name}: the 11 policies E2 simulated (incl. S2n, H2n) = e2_sim.simulate at session 8', not bad, ', '.join(bad[:5]))
        check(f'{model.name}: S0/S1 prediction mismatches 0', int(rf['s0_s1_pred_mismatch'].sum()) == 0)
    for label, tsk in (('non-negative (L2-like) task', synthetic_task(nonneg=True)), ('64-d task', synthetic_task(d=64, n_test=8))):
        ra = e3s.simulate_last(tsk, pm.PCMLikeModel(), [2], wt, dts, E3_POLICIES)
        rb = e32s.simulate_last32(tsk, pm.PCMLikeModel(), [2], wt, dts, POL_T)
        check(f'{label}: E3 policies identical to e3_sim.simulate_last', not same_arrays(rb, POL_T, ra, E3_POLICIES, E3_POLICIES))
    qc = quick_checks(wt, dts, cfg)
    check('quick_checks (run before every real run) all pass', all(ok for _, ok, _ in qc), '; '.join(n for n, ok, _ in qc if not ok))

    print('2. new policies: independent recomputation and idealized identities', flush=True)
    for model in (pm.PCMLikeModel(), pm.HermesModel()):
        rf = e32s.simulate_last32(task, model, [0], wt, dts, POL_T)
        arr, _ = e3s.program(model, task, 0)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        Cn, d = P.shape
        cols = np.arange(Cn)
        tw = np.asarray(wt)[sess]
        new, nb = sess == K, sess > 0
        ok_all, gam_ok = True, True
        for j in (0, 2, 6):
            te = wt[K] + dts[j]
            z = fs.rng_for(0, es.STREAM_READ, K, j).standard_normal((2, Cn, d))
            zc = fs.rng_for(0, es.STREAM_CALREAD, K, j).standard_normal((2, Cn, d))
            Wi = arr.weights_at(cols, te - tw, z)
            Wc = arr.weights_at(cols, te - tw, zc)
            WH = arr.weights_at(cols, np.full(Cn, te - wt[0]), z)
            WcHn = arr.weights_at(cols[nb], np.full(int(nb.sum()), te - wt[0]), zc[:, nb])
            Y = Q @ Wi.T
            YH = Y.copy()
            YH[:, nb] = Q @ WH[nb].T
            for ri, (lS, lH) in enumerate(((np.linalg.norm(Wc, axis=1), None), (np.linalg.norm(Wi, axis=1), np.linalg.norm(WH, axis=1)))):
                if ri == 0:
                    lH = lS.copy()
                    lH[nb] = np.linalg.norm(WcHn, axis=1)
                for pol, Ym, l2 in (('WAd', Y, lS), ('HWAd', YH, lH)):
                    g = np.ones(Cn)
                    gam = l2[~new].mean() / l2[new].mean()
                    g[new] = gam
                    acc = float(((Ym * g).argmax(1) == L).mean())
                    ok_all &= acc == rf['acc_all'][0, ri, POL_T.index(pol), j]
                    gam_ok &= abs(gam - rf['wa_gamma'][0, ri, 0 if pol == 'WAd' else 1, j]) == 0.0
                for pol, Ym, l2 in (('CNd', Y, lS), ('HCNd', YH, lH)):
                    acc = float(((Ym * (1.0 / l2)).argmax(1) == L).mean())
                    ok_all &= acc == rf['acc_all'][0, ri, POL_T.index(pol), j]
        check(f'{model.name}: WAd, HWAd, CNd, HCNd recomputed from explicit reads (both read models, 3 offsets) give the same accuracy', ok_all)
        check(f'{model.name}: recorded dynamic WA factors equal the recomputed ones', gam_ok)
    teq = synthetic_task(d=16, n_test=20, seed=11, equal_l1=True)
    for name in ('PCMLike', 'Hermes'):
        ideal = e3s.make_model(name, cfg['common']['device_params'][name], mu=0.06, sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
        ri = e32s.simulate_last32(teq, ideal, [0, 1], wt, dts, POL_T)
        for a, b in (('CNd', 'S2c'), ('HCNd', 'Hc'), ('WAd', 'S2n'), ('HWAd', 'H2n')):
            check(f'{name} idealized (one exponent, no noise, equal L1 norms): {a} = {b} in every metric, both read models',
                  all(np.array_equal(ri[m][:, :, POL_T.index(a)], ri[m][:, :, POL_T.index(b)], equal_nan=True) for m in ARRAY_KEYS))
    ideal = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], mu=0.06, sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
    ri = e32s.simulate_last32(task, ideal, [0], wt, dts, POL_T)
    cn_eq = all(np.array_equal(ri[m][:, :, POL_T.index('CNd')], ri[m][:, :, POL_T.index('S2c')], equal_nan=True) for m in ARRAY_KEYS)
    wa_eq = all(np.array_equal(ri[m][:, :, POL_T.index('WAd')], ri[m][:, :, POL_T.index('S2n')], equal_nan=True) for m in ARRAY_KEYS)
    check('idealized, unequal L1 norms (no clipping): CNd = S2c still (per column); WAd and S2n may differ (unweighted vs L1-weighted mean)',
          cn_eq and int(ri['n_clipped'][0]) == 0, f"clipped {int(ri['n_clipped'][0])}; WAd = S2n here: {wa_eq}")
    g = ri['wa_gamma'][0, 1, 0]
    ages = wt[K] + np.asarray(dts) - np.asarray(wt)[:, None]
    f = ((ages + ideal.t_0) / ideal.t_0) ** -0.06
    old_mean = np.array([(f[task['sess'][task['sess'] < K], j]).mean() for j in range(nJ)])
    check('idealized (no clipping): dynamic WA factor = mean drift factor of the older columns / drift factor of the newest',
          np.allclose(g, old_mean / f[K], rtol=1e-12, atol=0) and int(ri['n_clipped'][0]) == 0,
          f'max rel. dev {np.max(np.abs(g / (old_mean / f[K]) - 1)):.1e}')

    print('3. TEEN transcription', flush=True)
    rng = np.random.default_rng(5)
    Pn, Wsm = e32s.teen_calibrate(task['P'], task['sess'], 'code', 0.1, 16.0)
    s = task['sess']
    check('base rows returned bit-identical', np.array_equal(Pn[s == 0], task['P'][s == 0]))
    check('calibrated rows have unit norm (1e-12) and softmax rows sum to 1 (1e-12)',
          np.abs(np.linalg.norm(Pn, axis=1) - 1).max() <= 1e-12 and np.abs(Wsm.sum(1) - 1).max() <= 1e-12 and Wsm.shape == (40, 60))
    P0, _ = e32s.teen_calibrate(task['P'], s, 'code', 0.0, 16.0)
    P1, _ = e32s.teen_calibrate(task['P'], s, 'paper', 1.0, 16.0)
    check('code weight 0 and paper alpha 1 leave the vectors unchanged (1e-15)',
          np.abs(P0 - task['P']).max() <= 1e-15 and np.abs(P1 - task['P']).max() <= 1e-15)
    Pc1, W1 = e32s.teen_calibrate(task['P'], s, 'code', 1.0, 16.0)
    base = task['P'][s == 0]
    ref = []
    for c in task['P'][s > 0]:
        e = np.array([math.exp(16.0 * float(np.dot(c, b))) for b in base])
        w = e / e.sum()
        v = (w[:, None] * base).sum(0)
        ref.append(v / math.sqrt(float(np.dot(v, v))))
    check('code weight 1 = normalized softmax-weighted mean of the base vectors (independent loop, 1e-13)',
          np.abs(Pc1[s > 0] - np.array(ref)).max() <= 1e-13)
    Pt, _ = e32s.teen_calibrate(task['P'], s, 'code', 1.0, 1e4)
    nearest = base[(task['P'][s > 0] @ base.T).argmax(1)]
    srt = np.sort(task['P'][s > 0] @ base.T, axis=1)
    clear = (srt[:, -1] - srt[:, -2]) >= 0.01
    check('very large temperature: code weight 1 gives the most similar base vector (novel classes with a clear nearest base class)',
          clear.sum() >= 30 and np.abs(Pt[s > 0][clear] - nearest[clear]).max() <= 1e-9, f'{int(clear.sum())} of 40 classes with a gap >= 0.01')
    P2 = np.array([[1.0, 0.0], [0.0, 1.0], [math.cos(0.3), math.sin(0.3)]])
    s2 = np.array([0, 0, 1])
    ok2 = True
    for formula, wgt in (('code', 0.1), ('code', 0.5), ('paper', 0.1), ('paper', 0.5)):
        out, Wx = e32s.teen_calibrate(P2, s2, formula, wgt, 16.0)
        exp_v, exp_w = teen_reference_2d(0.3, 16.0, wgt, formula)
        ok2 &= np.abs(out[2] - exp_v).max() <= 1e-15 and np.abs(Wx[0] - exp_w).max() <= 1e-15
    check('hand-computed 2-D example (code and paper formula, weight 0.1 and 0.5)', ok2)
    Pm = task['P'].copy()
    Pm[s == 2] = rng.normal(size=(5, task['P'].shape[1]))
    Pm[s == 2] /= np.linalg.norm(Pm[s == 2], axis=1, keepdims=True)
    Pa, _ = e32s.teen_calibrate(Pm, s, 'code', 0.5, 16.0)
    Pb, _ = e32s.teen_calibrate(task['P'], s, 'code', 0.5, 16.0)
    check('sessions are calibrated independently (changing session 2 leaves session 1 bit-identical)', np.array_equal(Pa[s == 1], Pb[s == 1]))
    Pp, _ = e32s.teen_calibrate(task['P'], s, 'paper', 0.5, 16.0)
    check('code and paper formula differ at an equal mix (the paper does not normalize the base mixture)', np.abs(Pp - Pb).max() > 1e-3,
          f'max difference {np.abs(Pp - Pb).max():.3f}')
    b32 = task['P'][s == 0].astype(np.float32)
    b32 = b32 / np.linalg.norm(b32, axis=1, keepdims=True)
    mx = 0.0
    for k in range(1, 9):
        c32 = task['P'][s == k].astype(np.float32)
        c32 = c32 / np.linalg.norm(c32, axis=1, keepdims=True)
        z = c32 @ b32.T * np.float32(16)
        e = np.exp(z - z.max(1, keepdims=True))
        w = e / e.sum(1, keepdims=True)
        dl = w @ b32
        dl = dl / np.linalg.norm(dl, axis=1, keepdims=True)
        up = np.float32(0.9) * c32 + np.float32(0.1) * dl
        up = up / np.linalg.norm(up, axis=1, keepdims=True)
        mx = max(mx, float(np.abs(up.astype(np.float64) - Pn[s == k]).max()))
    check('float32 (as the official code) and float64 agree within 1e-6', mx <= 1e-6, f'max difference {mx:.1e}')
    tv, Wv = e32s.make_variant(task, 'teen_code', dict(formula='code', weight=0.1, softmax_t=16.0))
    ch = e32s.teen_checks(task, tv, Wv, 1e-12, 1e-12)
    check('make_variant and teen_checks: plain returns the task; TEEN variant passes the validity checks',
          e32s.make_variant(task, 'plain')[0] is task and ch['ok'] and ch['base_unchanged'])
    bad = copy.deepcopy(tv)
    bad['P'] = bad['P'].copy()
    bad['P'][0, 0] += 1e-9
    check('teen_checks fails when a base row changes', not e32s.teen_checks(task, bad, Wv, 1e-12, 1e-12)['ok'])
    Pc = np.zeros((100, 4))
    Pc[:60] = [0.5, 0.5, np.sqrt(0.5), 0.0]
    Pc[:60:2, 0] = -0.5
    Pc[60:] = [0.8, 0.6, 0.0, 0.0]
    cl = e32s.clip_loss(Pc, s)
    check('clip_loss: base maximum 0.707; novel (0.8, 0.6) -> 1 weight beyond, clipped to (0.707, 0.6), relative norm loss 1 - 0.9274',
          cl['n_weights_beyond_base_max'] == 40 and abs(cl['max_rel_norm_loss'] - (1 - np.hypot(np.sqrt(0.5), 0.6))) < 1e-12
          and abs(cl['mean_rel_norm_loss'] - cl['max_rel_norm_loss']) < 1e-15, str(cl))
    cz = e32s.clip_loss(task['P'], s)
    check('clip_loss of the synthetic plain task: no weight beyond the base maximum, zero loss',
          cz['n_weights_beyond_base_max'] == 0 and cz['max_rel_norm_loss'] == 0.0)
    si = e32s.static_identities(tv['P'], tv['sess'])
    check('W0: static WA factor of every write = 1 and every norm = 1 (1e-12) on TEEN vectors',
          si['max_norm_dev'] <= 1e-12 and si['max_static_wa_gamma_dev'] <= 1e-12)
    Pbad = tv['P'].copy()
    Pbad[s == 8] *= 1.01
    check('W0 detects a non-unit norm', e32s.static_identities(Pbad, s)['max_static_wa_gamma_dev'] > 1e-3)

    print('4. decision logic on constructed arrays', flush=True)
    pl = fake_res(POL_T)
    pl['acc_base'][:, :, POL_T.index('H'), j_dec] += 0.05
    pl['capture'][:, :, POL_T.index('S1'), 0] += 0.20
    pl['capture'][:, :, POL_T.index('S2'), 0] -= 0.005
    pl['acc_novel'][:, :, POL_T.index('S3'), nJ - 1] -= 0.02
    ix = lambda p: POL_T.index(p)   # noqa: E731

    def tp(mod):
        v = copy.deepcopy(pl)
        mod(v)
        return r32.t_point(v, pl, POL_T, cfg, dn, j_dec)
    t = tp(lambda v: None)
    check('T1 PERSISTS (+5 pp), T2 HOLDS (removal 97.5 %), T3 REVERSES (-2 pp); T4 acc_all NO CLEAR CHANGE, HM LOWERS (H base +5 pp)',
          t['T1']['outcome'] == 'PERSISTS' and t['T2']['outcome'] == 'HOLDS' and abs(t['T2']['removal'] - 0.975) < 1e-9
          and t['T3']['outcome'] == 'REVERSES' and t['T4']['acc_all']['outcome'] == 'NO CLEAR CHANGE' and t['T4']['HM']['outcome'] == 'LOWERS',
          f"{t['T1']['outcome']}, {t['T2']['outcome']}, {t['T3']['outcome']}, {t['T4']['acc_all']['outcome']}, {t['T4']['HM']['outcome']}")

    def m1(v):
        v['acc_base'][:, :, ix('H'), j_dec] -= 0.035
    t = tp(m1)
    check('T1 REDUCED BELOW THE THRESHOLD at +1.5 pp; change against plain -3.5 pp; T2 then NOT EVALUATED (removal still reported)',
          t['T1']['outcome'] == 'REDUCED BELOW THE THRESHOLD' and abs(t['T1']['change_vs_plain']['mean'] + 3.5) < 1e-9
          and t['T2']['outcome'].startswith('NOT EVALUATED') and abs(t['T2']['removal'] - 0.975) < 1e-9)

    def m2(v):
        v['capture'][:, :, ix('S2'), 0] -= 0.025
    t = tp(m2)
    check('T2 DOES NOT HOLD at removal 85 %', t['T2']['outcome'] == 'DOES NOT HOLD' and abs(t['T2']['removal'] - 0.85) < 1e-9)

    def m3(v):
        v['acc_novel'][:, :, ix('S3'), nJ - 1] += 0.012
    t = tp(m3)
    check('T3 DOES NOT REVERSE at -0.8 pp', t['T3']['outcome'] == 'DOES NOT REVERSE' and abs(t['T3']['mean'] + 0.8) < 1e-9)

    def m3b(v):
        v['acc_novel'][:, :, ix('S3'), nJ - 1] += np.array([0.1, -0.1] * 5)[:, None] * 0.6
    t = tp(m3b)
    check('T3 DOES NOT REVERSE when the 95 % CI includes 0 (mean -2 pp, large seed spread)', t['T3']['outcome'] == 'DOES NOT REVERSE'
          and t['T3']['hi95'] >= 0)

    def m4(v):
        v['acc_all'][:, :, ix('S1'), j_dec] -= 0.03
        v['acc_novel'][:, :, ix('S1'), j_dec] += 0.10
    t = tp(m4)
    check('T4: acc_all LOWERS (-3 pp), HM RAISES (novel +10 pp)', t['T4']['acc_all']['outcome'] == 'LOWERS' and t['T4']['HM']['outcome'] == 'RAISES',
          f"{t['T4']['acc_all']['outcome']}, {t['T4']['HM']['outcome']}")

    def m4b(v):
        v['acc_base'][:, :, ix('S1'), j_dec] += 0.05
    t = tp(m4b)
    check('T4: HM NO CLEAR CHANGE when S1 and H have the same base and novel accuracy', t['T4']['HM']['outcome'] == 'NO CLEAR CHANGE')

    def m0(v):
        v['acc_nodrift'] = np.tile(np.array([0.67, 0.20, 0.48]), (10, 1))
    t = tp(m0)
    check('T0 TEEN RAISES HM (novel +4 pp, base -1 pp)', t['T0']['outcome'] == 'TEEN RAISES HM' and t['T0']['delta']['HM'] > 0)

    def m0b(v):
        v['acc_nodrift'] = np.tile(np.array([0.60, 0.16, 0.44]), (10, 1))
    t = tp(m0b)
    check('T0 NO MEANINGFUL HM CHANGE (base -8 pp: HM -0.64 pp, inside +-1 pp)', t['T0']['outcome'] == 'NO MEANINGFUL HM CHANGE'
          and abs(t['T0']['delta']['HM'] - (2 * 60 * 16 / 76 - 2 * 68 * 16 / 84)) < 1e-9)

    def m0c(v):
        v['acc_nodrift'] = np.tile(np.array([0.68, 0.11, 0.45]), (10, 1))
    t = tp(m0c)
    check('T0 TEEN LOWERS HM (novel -5 pp)', t['T0']['outcome'] == 'TEEN LOWERS HM')

    def m0d(v):
        v['acc_nodrift'] = np.tile(np.array([0.68, 0.165, 0.47]), (10, 1))
    t = tp(m0d)
    check('T0 NO MEANINGFUL HM CHANGE for a small rise (novel +0.5 pp: HM +0.66 pp < 1 pp)', t['T0']['outcome'] == 'NO MEANINGFUL HM CHANGE'
          and 0 < t['T0']['delta']['HM'] < 1.0)
    v = copy.deepcopy(pl)
    v['acc_nodrift'][3, 1] += 0.01
    try:
        r32.software(v)
        raised = False
    except AssertionError:
        raised = True
    check('software accuracies must not depend on the seed (assertion)', raised)
    IND_, SAME_ = e3s.READ_MODELS.index('IND'), e3s.READ_MODELS.index('SAME')
    dd = fake_res(POL_T)
    dd['acc_base'][:, SAME_, ix('H'), j_dec] += 0.05
    dd['capture'][:, :, ix('S1'), 0] += 0.20
    dd['capture'][:, IND_, ix('S2'), 0] -= 0.005
    dd['capture'][:, SAME_, ix('S2'), 0] -= 0.05
    dd['acc_novel'][:, IND_, ix('S3'), nJ - 1] -= 0.02
    dd['acc_all'][:, IND_, ix('S1'), j_dec] -= 0.03
    dd['acc_all'][:, SAME_, ix('S1'), j_dec] += 0.03
    dd['acc_sess'][:, IND_, ix('S2'), j_dec, K] -= 0.02
    dd['acc_sess'][:, SAME_, ix('S2'), j_dec, 0] -= 0.05
    dd['to_younger'][:, IND_, ix('WAd'), 3] += 0.03
    dd['capture'][:, SAME_, ix('CNd'), 0] -= 0.02
    t = r32.t_point(dd, copy.deepcopy(dd), POL_T, cfg, dn, j_dec)
    wq = r32.w_point(dd, POL_T, cfg, dn)
    check('read models: T1 from SAME, T2/T3/T4/newest session/W1/C1 from IND (IND and SAME arrays differ)',
          t['T1']['outcome'] == 'PERSISTS' and t['T2']['outcome'] == 'HOLDS' and abs(t['T2']['removal'] - 0.975) < 1e-9
          and t['T3']['outcome'] == 'REVERSES' and t['T4']['acc_all']['outcome'] == 'LOWERS'
          and abs(t['T2']['newest_S2_minus_Hs_1h']['mean'] + 2.0) < 1e-9 and wq['W1']['outcome'] == 'RESIDUAL RECENCY'
          and wq['C1']['outcome'] == 'AGE EFFECT REMOVED' and wq['C1']['outcome_SAME'] == 'OTHER RESIDUAL (OVER-CORRECTION)',
          f"{t['T1']['outcome']}, {t['T2']['outcome']}, {t['T3']['outcome']}, {t['T4']['acc_all']['outcome']}, newest {t['T2']['newest_S2_minus_Hs_1h']['mean']:+.2f}, "
          f"{wq['W1']['outcome']}, {wq['C1']['outcome']}")
    alt = np.array([1.0, -1.0] * 5)
    d2 = fake_res(POL_T, jitter=False)
    d2['acc_all'][:, :, ix('S1'), j_dec] += (0.02 + 0.03 * alt)[:, None]
    st2 = r32.t_point(d2, copy.deepcopy(d2), POL_T, cfg, dn, j_dec)['T4']['acc_all']['at_decision']
    check('T4 uses the 95 % CI: mean +2 pp, SE 1 pp -> 90 % CI above 0 but 95 % CI includes 0 -> NO CLEAR CHANGE',
          st2['category'] == 'NO CLEAR CHANGE' and st2['lo90'] > 0 > st2['lo95'] and abs(st2['se'] - 1.0) < 1e-9, f"{st2['category']}")
    d3 = fake_res(POL_T, jitter=False)
    d3['acc_base'][:, :, ix('H'), j_dec] += (0.025 + 0.045 * alt)[:, None]
    t3_ = r32.t_point(d3, copy.deepcopy(d3), POL_T, cfg, dn, j_dec)
    check('T1 needs > 2 SE as well: +2.5 pp with SE 1.5 pp -> REDUCED BELOW THE THRESHOLD', t3_['T1']['outcome'] == 'REDUCED BELOW THE THRESHOLD'
          and abs(t3_['T1']['g0']['mean'] - 2.5) < 1e-9 and abs(t3_['T1']['g0']['se'] - 1.5) < 1e-9)
    d4 = fake_res(POL_T, jitter=False)
    d4['acc_base'][:] = 0.6
    d4['acc_novel'][:] = 0.2
    check('HM formula: base 60 %, novel 20 % -> 30 %', np.allclose(r32.hm_pp(d4, POL_T, 'S1', 0, j_dec), 30.0, rtol=0, atol=1e-12))
    wr = fake_res(POL_T)
    wr['capture'][:, :, ix('S1'), 0] += 0.20
    check('W1 AGE EFFECT REMOVED and C1 AGE EFFECT REMOVED without differences',
          r32.w_point(wr, POL_T, cfg, dn)['W1']['outcome'] == 'AGE EFFECT REMOVED' and r32.w_point(wr, POL_T, cfg, dn)['C1']['outcome'] == 'AGE EFFECT REMOVED')
    w2 = copy.deepcopy(wr)
    w2['to_younger'][:, :, ix('WAd'), 3] += 0.03
    w2['capture'][:, :, ix('CNd'), 0] -= 0.02
    wp = r32.w_point(w2, POL_T, cfg, dn)
    check('W1 RESIDUAL RECENCY (to_younger +3 pp; removal 85 %); C1 OTHER RESIDUAL (OVER-CORRECTION)',
          wp['W1']['outcome'] == 'RESIDUAL RECENCY' and abs(wp['W1']['removal'] - 0.85) < 1e-9 and wp['C1']['outcome'] == 'OTHER RESIDUAL (OVER-CORRECTION)',
          f"{wp['W1']['outcome']}, {wp['C1']['outcome']}")
    w3 = copy.deepcopy(wr)
    w3['acc_novel'][:, :, ix('WAd'), 1] += 0.02
    check('W1 OTHER RESIDUAL (YOUTH BENEFIT)', r32.w_point(w3, POL_T, cfg, dn)['W1']['outcome'] == 'OTHER RESIDUAL (YOUTH BENEFIT)')
    w4 = copy.deepcopy(wr)
    w4['to_younger'][:, :, ix('WAd'), 3] += 0.03
    w4['acc_novel'][:, :, ix('WAd'), 2] -= 0.02
    s4 = r32.w_point(w4, POL_T, cfg, dn)['W1']
    check('W1 with recency and over-correction directions: RESIDUAL RECENCY, flagged mixed, both directions listed',
          s4['outcome'] == 'RESIDUAL RECENCY' and s4['signatures']['mixed'] and s4['signatures']['failing'] == ['acc_novel -', 'to_younger +']
          and not wp['W1']['signatures']['mixed'], str(s4['signatures']))

    def rows(t1=None, t2=None, t3=None):
        out = []
        for ds in ('cifar100', 'mini_imagenet'):
            for rep, mn, role in cfg['parts']['T']['settings'][ds]:
                for var in ('teen_code', 'teen_paper'):
                    out.append(dict(dataset=ds, representation=rep, device_model=mn, role=role, variant=var, T1='PERSISTS', T2='HOLDS', T3='REVERSES'))
        for sel, key, val in ((t1, 'T1', 'REDUCED BELOW THE THRESHOLD'), (t2, 'T2', 'DOES NOT HOLD'), (t3, 'T3', 'DOES NOT REVERSE')):
            if sel is not None:
                for r in out:
                    if sel(r):
                        r[key] = val
        return out
    keys4 = ('teen_calibrated_both_benchmarks', 'centred_CL2N_both_benchmarks', 'native_L2_both_benchmarks', 'all_settings_both_variants')
    c = r32.claims_T(rows())
    check('claims T: all 16 evaluations pass -> TEEN-calibrated (CL2N and L2), CL2N, L2 and all settings YES for T1-T3',
          all(c[k][q] is True for k in ('T1', 'T2', 'T3') for q in keys4) and c['n_evaluations'] == 16)
    c = r32.claims_T(rows(t1=lambda r: r['dataset'] == 'mini_imagenet' and r['role'] == 'native' and r['variant'] == 'teen_code'))
    check('claims T: a failure in TEEN\'s own geometry (native, teen_code, one dataset) removes the unqualified sentence; only the '
          'CL2N-qualified one remains and the native outcome is listed',
          not c['T1']['teen_calibrated_both_benchmarks'] and c['T1']['centred_CL2N_both_benchmarks'] and not c['T1']['native_L2_both_benchmarks']
          and not c['T1']['all_settings_both_variants'] and 'mini_imagenet: REDUCED BELOW THE THRESHOLD' in c['T1']['native_outcomes']
          and c['T2']['teen_calibrated_both_benchmarks'])
    c = r32.claims_T(rows(t2=lambda r: r['dataset'] == 'cifar100' and r['role'] == 'primary' and r['variant'] == 'teen_code'))
    check('claims T: a failure in one primary setting leaves only the L2-qualified sentence of that rule; other rules unaffected',
          not c['T2']['teen_calibrated_both_benchmarks'] and not c['T2']['centred_CL2N_both_benchmarks'] and c['T2']['native_L2_both_benchmarks']
          and c['T1']['teen_calibrated_both_benchmarks'] and c['T3']['teen_calibrated_both_benchmarks'])
    c = r32.claims_T(rows(t3=lambda r: r['dataset'] == 'mini_imagenet' and r['role'] == 'secondary' and r['variant'] == 'teen_paper'))
    check('claims T: an exception in a secondary setting / TEEN variant keeps the main sentences, removes "all settings" and is named',
          c['T3']['teen_calibrated_both_benchmarks'] and not c['T3']['all_settings_both_variants'] and len(c['T3']['exceptions']) == 2
          and all('teen_paper' in e for e in c['T3']['exceptions']))
    c = r32.claims_T([r for r in rows() if r['dataset'] == 'cifar100'])
    check('claims T: with one dataset the statements for both benchmarks are pending (None)',
          all(c['T1'][q] is None for q in keys4))
    wrows = [dict(dataset=ds, representation=rep, device_model=mn, role=role, W1='RESIDUAL RECENCY', C1='AGE EFFECT REMOVED')
             for ds in ('cifar100', 'mini_imagenet') for rep, mn, role in cfg['parts']['T']['settings'][ds]]
    cw = r32.claims_W(wrows)
    wrows[5]['W1'] = 'OTHER RESIDUAL (OVER-CORRECTION)'
    cw2 = r32.claims_W(wrows)
    check('claims W: all RESIDUAL RECENCY -> YES; one non-primary exception -> primary YES, all settings NO',
          cw['W1_both_benchmarks_primary'] and cw['W1_all_settings'] and cw2['W1_both_benchmarks_primary'] and not cw2['W1_all_settings']
          and len(cw2['W1_exceptions']) == 1)
    pts = [dict(drift_scale=x, rule='O1' if x == 1.0 else 'O2', outcome=('EQUIVALENT' if x == 1.0 else 'MISMATCH-SENSITIVE'), O3_outcome='HOLDS')
           for x in (0.5, 0.8, 1.0, 1.25, 2.0)]
    pts[1]['outcome'] = 'NOT SENSITIVE'
    e3O = {k: dict(rule='O1' if k == 'ref' else 'O2', outcome=('NOT EQUIVALENT (OL2 worse)' if k == 'ref' else 'MISMATCH-SENSITIVE'), O3='HOLDS')
           for k in ('d0.5', 'd0.8', 'ref', 'd1.25', 'd2')}
    co = r32.claims_O(pts, e3O)
    check('claims O: both benchmarks = intersection (0.5, 1.25, 2); O1 needs both; O3 everywhere on both',
          co['both']['mismatch_sensitive_at'] == [0.5, 1.25, 2.0] and not co['both']['nominal_matches_closed_loop']
          and co['both']['closed_loop_not_worse'] and co['mini']['nominal_matches_closed_loop'])
    check('claims O: without the E3 decision file only miniImageNet statements', r32.claims_O(pts, None)['both'] is None)
    rec = dict(representation='CL2N', device_model='PCMLike', role='primary', variants={})
    rec['variants']['plain'] = dict(plain=r32.plain_point(pl, POL_T, cfg, dn, j_dec), e2_regression=dict(status='EXACT'),
                                    W=r32.w_point(w4, POL_T, cfg, dn), W0_ok=True, n_clipped=0)
    rec['variants']['teen_code'] = dict(T=r32.t_point(pl, pl, POL_T, cfg, dn, j_dec), W=r32.w_point(wr, POL_T, cfg, dn), W0_ok=True, n_clipped=0,
                                        teen_checks=dict(novel_cos_to_plain_min=0.99), clip=dict(n_weights_beyond_base_max=0, max_rel_norm_loss=0.0))
    import e3_rules as r3
    pol_o = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']
    fo = fake_res(pol_o)
    fo['capture'][:, 0, pol_o.index('OL2'), 1] += 0.02
    op = r3.open_loop_point(fo, pol_o, cfg3, dn, 1.25)
    op.update(open_loop_model_error={'OL2': 0.01, 'OL2t': 0.01}, sensitivity=dict(g0=op['static']['S0_minus_H_base_1h'], removal=0.97))
    Dt = dict(T=[rec], W=True, O=[op])
    cl = dict(T=r32.claims_T(rows()), W=cw, O=co, note='')
    t_inv = sim.decision_text(Dt, cfg, 'x', 'mini_imagenet', dict(summary='INVALID: test', verdicts_allowed=False, problems=['test']), cl)
    t_ok = sim.decision_text(Dt, cfg, 'x', 'mini_imagenet', dict(summary='valid', verdicts_allowed=True, problems=[]), cl)
    leaked = [w for w in OUTCOME_WORDS + ('to_younger +', 'acc_novel -', 'outside +-1 pp: 1', 'outside +-1 pp: 2') if w in t_inv]
    check('an invalid run prints no rule outcome, failing direction or failing count; a valid run prints them and the claims',
          not leaked and 'PERSISTS' in t_ok and 'CLAIM T1' in t_ok and 'CLAIM O (both benchmarks)' in t_ok and 'RESIDUAL' not in t_inv
          and 'acc_novel -, to_younger + (mixed: recency and over-correction)' in t_ok and 'only' not in t_ok.split('CLAIM T1')[1].split('\n')[0],
          f'leaked: {leaked}')
    v4 = copy.deepcopy(pl)
    v4['acc_all'][:, :, ix('S1'), j_dec] -= 0.03
    v4['acc_novel'][:, :, ix('S1'), j_dec] += 0.10
    v4['acc_nodrift'] = np.tile(np.array([0.67, 0.20, 0.48]), (10, 1))
    t4v = r32.t_point(v4, pl, POL_T, cfg, dn, j_dec)
    rec2 = dict(rec, variants=dict(rec['variants'], teen_code=dict(rec['variants']['teen_code'], T=t4v)))
    rows_T, rows_W = sim.summary_rows(dict(T=[rec2]), 'cifar100')
    r0, w0 = rows_T[0], rows_W[0]
    check('summary rows map every rule to its own field (T0-T4; W1 with its mixed flag; C1)',
          (r0['T0'], r0['T1'], r0['T2'], r0['T3'], r0['T4_acc_all'], r0['T4_HM']) ==
          ('TEEN RAISES HM', t4v['T1']['outcome'], t4v['T2']['outcome'], t4v['T3']['outcome'], 'LOWERS', 'RAISES')
          and (r0['variant'], r0['role'], r0['dataset']) == ('teen_code', 'primary', 'cifar100') and len(rows_T) == 1 and len(rows_W) == 1
          and w0['W1'] == 'RESIDUAL RECENCY' and w0['W1_mixed'] is True and w0['C1'] == rec['variants']['plain']['W']['C1']['outcome'], str(r0))

    print('5. E2 regression check', flush=True)
    tmp = tempfile.mkdtemp()
    try:
        model = pm.PCMLikeModel()
        seeds = list(range(10))
        r2, POL = es.simulate(lambda s: task, model, seeds, wt, dts, [1.2], [0], primary=(K, 2), log=lambda *a: None)
        names2 = [p[0] for p in POL]
        base_path = os.path.join(tmp, 'e2_x_CL2N_PCMLike')
        np.savez_compressed(base_path + '.npz', meta_json=json.dumps(dict(policies=names2)), **{m: r2[m] for m in ARRAY_KEYS})
        mine = e32s.simulate_last32(task, model, seeds, wt, dts, POL_T)
        a1 = sim.e2_regression32(mine, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        badr = copy.deepcopy(mine)
        badr['acc_base'][:, 0, POL_T.index('H2n'), 3] += 0.01
        a2 = sim.e2_regression32(badr, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        badr = copy.deepcopy(mine)
        badr['acc_sess'][0, 1, POL_T.index('S2n'), 2, K] += 0.2
        badr['acc_sess'][1, 1, POL_T.index('S2n'), 2, K] -= 0.2
        a3 = sim.e2_regression32(badr, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        check('E2 regression: EXACT with 11 policies incl. S2n/H2n; FAILED after a 1 pp change of H2n and after per-seed changes of S2n that cancel',
              a1['status'] == 'EXACT' and len(a1['policies']) == 11 and a2['status'] == 'FAILED' and a3['status'] == 'FAILED',
              f"{a1['status']} {len(a1.get('policies', []))}, {a2['status']}, {a3['status']}")
        np.savez_compressed(base_path + '.npz', meta_json=json.dumps(dict(policies=[p if p != 'S2n' else 'S2x' for p in names2])),
                            **{m: r2[m] for m in ARRAY_KEYS})
        a4 = sim.e2_regression32(mine, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        os.remove(base_path + '.npz')
        import e2_simulation as sim2
        sim2.save_summary_csv(r2, names2, K, dn, base_path + '_summary.csv')
        a5 = sim.e2_regression32(mine, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        os.remove(base_path + '_summary.csv')
        a6 = sim.e2_regression32(mine, POL_T, tmp, 'x', 'CL2N', 'PCMLike', K, dn, 0.05)
        check('E2 regression: FAILED when a policy is missing in the E2 file; EXACT from the csv; SKIPPED without files',
              a4['status'] == 'FAILED' and a5['status'] == 'EXACT' and a6['status'] == 'SKIPPED', f"{a4['status']}, {a5['status']}, {a6['status']}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('6. configuration', flush=True)
    dep = cfg['depends_on']
    check('e1/e2/e3_config.json are the frozen pre-registrations named in e32_config.json',
          (sim.canonical_sha256(cfg1), sim.canonical_sha256(cfg2), sim.canonical_sha256(cfg3)) ==
          (dep['e1_config_sha256'], dep['e2_config_sha256'], dep['e3_config_sha256']))
    mism = [k for k, v in C['must_equal_e2_config'].items() if sim.dotted(cfg, k) != sim.dotted(cfg2, v)]
    mism += [k for k, v in C['must_equal_e3_config'].items() if sim.dotted(cfg, k) != sim.dotted(cfg3, v)]
    check('keys that must equal E2 and E3 are equal (common settings, rules, removal threshold, part O grid, rules and statements)', not mism, str(mism))
    hp = cfg['teen']['hyperparameters']
    check('TEEN hyperparameters of the official scripts: CIFAR-100 shift_weight 0.1, miniImageNet 0.5, softmax_t 16; paper alpha 0.1 / 0.5',
          hp['cifar100']['teen_code'] == dict(formula='code', weight=0.1, softmax_t=16.0) and hp['mini_imagenet']['teen_code'] == dict(formula='code', weight=0.5, softmax_t=16.0)
          and hp['cifar100']['teen_paper'] == dict(formula='paper', weight=0.1, softmax_t=16.0) and hp['mini_imagenet']['teen_paper'] == dict(formula='paper', weight=0.5, softmax_t=16.0))
    T = cfg['parts']['T']
    check('part T: 4 settings per dataset with roles primary / native / secondary / secondary; variants; 15 policies',
          all([s[2] for s in T['settings'][ds]] == ['primary', 'native', 'secondary', 'secondary'] for ds in ('cifar100', 'mini_imagenet'))
          and T['variants'] == ['plain', 'teen_code', 'teen_paper'] and T['policies'] == POL_T and T['removal_threshold'] == 0.9)
    check('part O: E3 grid, drift scales, 12 policies of E3 part S, rules copied verbatim',
          cfg['parts']['O']['grid_points'] == cfg3['parts']['O']['grid_points'] and cfg['parts']['O']['rules'] == cfg3['parts']['O']['rules']
          and cfg['parts']['O']['policies'] == ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t'])
    check('datasets: CIFAR-100 parts T, W; miniImageNet parts T, W, O', cfg['datasets']['cifar100']['parts'] == ['T', 'W']
          and cfg['datasets']['mini_imagenet']['parts'] == ['T', 'W', 'O'])
    lf = sim.code_hashes_lf()
    bad_cfg = copy.deepcopy(cfg)
    k0 = sorted(bad_cfg['depends_on']['code_sha256_lf'])[0]
    bad_cfg['depends_on']['code_sha256_lf'][k0] = '0' * 64
    check('code pin: every code file used matches the LF-normalized SHA-256 in e32_config.json; a changed hash is detected',
          sim.code_pin_mismatch(cfg, lf) == [] and sim.code_pin_mismatch(bad_cfg, lf) == [k0] and len(lf) == 12,
          f'{len(lf)} files; mismatches {sim.code_pin_mismatch(cfg, lf)}')
    tmpd = tempfile.mkdtemp()
    try:
        with open(os.path.join(tmpd, 'a.py'), 'wb') as f:
            f.write(b'x = 1\r\ny = 2\r\n')
        with open(os.path.join(tmpd, 'b.py'), 'wb') as f:
            f.write(b'x = 1\ny = 2\n')
        crlf_ok = sim.sha256_lf(os.path.join(tmpd, 'a.py')) == sim.sha256_lf(os.path.join(tmpd, 'b.py'))
        good = dict(config_sha256=sim.canonical_sha256(cfg), code_sha256_lf=lf, verdict_summary=dict(T=[], W=[]))
        json.dump(good, open(os.path.join(tmpd, 'E32_decision_mini_imagenet.json'), 'w'))
        a_ok = sim.other_dataset(tmpd, 'cifar100', sim.canonical_sha256(cfg), lf)[0] is not None
        json.dump(dict(good, code_sha256_lf=dict(lf, **{k0: '1' * 64})), open(os.path.join(tmpd, 'E32_decision_mini_imagenet.json'), 'w'))
        b_ok = sim.other_dataset(tmpd, 'cifar100', sim.canonical_sha256(cfg), lf)[0] is None
        e3ok = dict(config_sha256=dep['e3_config_sha256'], validity=dict(verdicts_allowed=True), verdict_summary=dict(O={'ref': 1}))
        json.dump(e3ok, open(os.path.join(tmpd, 'E3_decision_cifar100.json'), 'w'))
        c_ok = sim.e3_part_O(tmpd, dep['e3_config_sha256']) == {'ref': 1}
        json.dump(dict(e3ok, config_sha256='f' * 64), open(os.path.join(tmpd, 'E3_decision_cifar100.json'), 'w'))
        d_ok = sim.e3_part_O(tmpd, dep['e3_config_sha256']) is None
        json.dump(dict(e3ok, validity=dict(verdicts_allowed=False)), open(os.path.join(tmpd, 'E3_decision_cifar100.json'), 'w'))
        e_ok = sim.e3_part_O(tmpd, dep['e3_config_sha256']) is None
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    check('CRLF and LF files have the same pinned hash; the other dataset is combined only with the same config and code; the E3 '
          'CIFAR-100 decision file only if it is valid and belongs to the frozen e3_config.json', crlf_ok and a_ok and b_ok and c_ok and d_ok and e_ok)
    repo = os.environ.get('TEEN_REPO')
    if repo and os.path.isdir(repo):
        import re
        cif = open(os.path.join(repo, 'scripts', 'cifar.sh'), encoding='utf-8').read()
        mini = open(os.path.join(repo, 'scripts', 'mini_imagenet.sh'), encoding='utf-8').read()
        trn = open(os.path.join(repo, 'train.py'), encoding='utf-8').read()
        net = open(os.path.join(repo, 'models', 'teen', 'Network.py'), encoding='utf-8').read()
        d_t = float(re.search(r"'-softmax_t', type=float, default=([0-9.]+)", trn).group(1))
        d_s = float(re.search(r"'-shift_weight', type=float, default=([0-9.]+)", trn).group(1))
        c_t = float(re.search(r'-softmax_t ([0-9.]+)', cif).group(1))
        c_s = float(re.search(r'-shift_weight ([0-9.]+)', cif).group(1))
        check('TEEN hyperparameters parsed from the official repository (TEEN_REPO): CIFAR-100 script and miniImageNet train.py defaults '
              '= teen_code; the code formula is (1 - shift_weight) cur + shift_weight delta',
              (c_s, c_t) == (hp['cifar100']['teen_code']['weight'], hp['cifar100']['teen_code']['softmax_t'])
              and '-shift_weight' not in mini and '-softmax_t' not in mini
              and (d_s, d_t) == (hp['mini_imagenet']['teen_code']['weight'], hp['mini_imagenet']['teen_code']['softmax_t'])
              and 'updated_protos = (1-args.shift_weight) * cur_protos + args.shift_weight * delta_protos' in net,
              f'CIFAR {c_s}/{c_t}, defaults {d_s}/{d_t}')
    else:
        print('  SKIP  TEEN hyperparameters from the official repository (set TEEN_REPO to a clone of github.com/wangkiw/TEEN)', flush=True)
    print(f'  e32_config.json SHA-256 (canonical): {sim.canonical_sha256(cfg)}', flush=True)

    print('7. end to end on synthetic features (both dataset formats)', flush=True)
    tmp = tempfile.mkdtemp()
    try:
        fdir, e2d, e3d, rdir = (os.path.join(tmp, x) for x in ('features', 'e2results', 'e3results', 'results'))
        for x in (e2d, e3d, rdir):
            os.makedirs(x)
        with open(os.path.join(e3d, 'E3_decision_cifar100.json'), 'w', encoding='utf-8') as f:
            json.dump(dict(verdict_summary=dict(O=e3O), config_sha256=dep['e3_config_sha256'], validity=dict(verdicts_allowed=True),
                           note='SYNTHETIC SELF-TEST FILE'), f)
        paths = {}
        for ds, d, ntr, nte in (('cifar100', 64, 20, 10), ('mini_imagenet', 512, 12, 8)):
            paths[ds] = write_features(fdir, ds, synthetic_features(d, ntr, nte, seed=3 if ds == 'cifar100' else 4))
            write_fake_e2(e2d, ds, paths[ds], cfg, wt, dts)

        def argv(ds):
            return ['--dataset', ds, '--features', paths[ds], '--results_dir', rdir, '--e2_results_dir', e2d, '--e3_results_dir', e3d]
        out_c, log_c = run_main(sim, argv('cifar100'))
        Jc = json.load(open(os.path.join(rdir, 'E32_decision_cifar100.json'), encoding='utf-8'))
        ok = (out_c['allowed'] and bool(Jc['verdict_summary']) and len(Jc['verdict_summary']['T']) == 8 and len(Jc['verdict_summary']['W']) == 4
              and all(os.path.exists(os.path.join(rdir, f)) for f in ('E32_decision_cifar100.txt', 'e32_cifar100_T.npz', 'e32_cifar100_summary.csv'))
              and [r['variants']['plain']['e2_regression']['status'] for r in Jc['results']['T']] == ['EXACT'] * 4)
        check('CIFAR-100 format (64-d): valid run, 8 TEEN evaluations, 4 plain W rows, files written, E2 regression EXACT in 4 settings', ok,
              out_c['validity']['summary'])
        if not ok:
            print(log_c[-3000:])
        check('CIFAR-100 format: statements for both benchmarks pending (miniImageNet not yet run)',
              bool(Jc['verdict_summary']) and Jc['verdict_summary']['claims']['T']['T1']['teen_calibrated_both_benchmarks'] is None)
        with np.load(os.path.join(rdir, 'e32_cifar100_T.npz')) as z:   # noqa: SIM117
            ok_npz = ('CL2N_PCMLike_teen_code_acc_base' in z.files and z['CL2N_teen_code_P'].shape == (100, 64)
                      and z['CL2N_teen_code_softmax_weights'].shape == (40, 60) and z['CL2N_PCMLike_plain_wa_gamma'].shape == (10, 2, 2, 7))
        check('CIFAR-100 format: npz holds per-variant arrays, calibrated class vectors and softmax weights', ok_npz)
        out_s, _ = run_main(sim, argv('cifar100') + ['--parts', 'T'])
        Jc2 = json.load(open(os.path.join(rdir, 'E32_decision_cifar100.json'), encoding='utf-8'))
        check('a subset of parts is a code test (no rule outcome) written to *_subset files; the full decision file is kept',
              not out_s['allowed'] and 'CODE TEST' in out_s['validity']['summary'] and os.path.exists(os.path.join(rdir, 'E32_decision_cifar100_subset.json'))
              and bool(Jc2['verdict_summary']) and Jc2['config_sha256'] == Jc['config_sha256'])
        out_m, log_m = run_main(sim, argv('mini_imagenet'))
        Jm = json.load(open(os.path.join(rdir, 'E32_decision_mini_imagenet.json'), encoding='utf-8'))
        cl = Jm['verdict_summary']['claims'] if Jm['verdict_summary'] else {}
        ok = (out_m['allowed'] and bool(Jm['verdict_summary']) and len(Jm['verdict_summary']['T']) == 8 and 'O' in Jm['verdict_summary']
              and cl['T']['T1']['teen_calibrated_both_benchmarks'] is not None and cl['T']['n_evaluations'] == 16
              and cl['O']['both'] is not None and os.path.exists(os.path.join(rdir, 'e32_mini_imagenet_O.npz'))
              and [r['variants']['plain']['e2_regression']['status'] for r in Jm['results']['T']] == ['EXACT'] * 4
              and [p['e2_regression']['status'] for p in Jm['results']['O'] if p['id'] == 'ref'] == ['EXACT'])
        check('miniImageNet format (512-d): valid run with part O; statements for both benchmarks computed from the CIFAR-100 file (16 evaluations)',
              ok, out_m['validity']['summary'])
        if not ok:
            print(log_m[-3000:])
        check('miniImageNet format: decision text lists CLAIM T1-T3, W1 and O for both benchmarks',
              all(x in out_m['text'] for x in ('CLAIM T1', 'CLAIM T2', 'CLAIM T3', 'CLAIM W1', 'CLAIM O (both benchmarks)')))
        orig = sim.code_hashes_lf
        try:
            sim.code_hashes_lf = lambda: dict(orig(), **{'e3_sens/e32_rules.py': '0' * 64})
            out_p, _ = run_main(sim, argv('mini_imagenet'))
        finally:
            sim.code_hashes_lf = orig
        check('main() stops when a code file differs from the version pinned in e32_config.json',
              not out_p['allowed'] and 'code files differ' in out_p['validity']['summary'] and 'e3_sens/e32_rules.py' in out_p['validity']['summary'])
        os.rename(os.path.join(e2d, 'e2_mini_imagenet_L2_Hermes.npz'), os.path.join(e2d, 'moved.npz'))
        out_x, log_x = run_main(sim, argv('mini_imagenet'))
        leaked = [w for w in OUTCOME_WORDS if w in out_x['text']]
        jtxt = open(os.path.join(rdir, 'E32_decision_mini_imagenet.json'), encoding='utf-8').read()
        leaked_j = [w for w in OUTCOME_WORDS if w in jtxt]
        check('missing E2 file -> INVALID, every rule outcome withheld in the text and anywhere in the json', not out_x['allowed']
              and 'INVALID' in out_x['validity']['summary'] and not leaked and not leaked_j and json.loads(jtxt)['verdict_summary'] is None
              and 'withheld' in jtxt, f'leaked: {leaked} / json: {leaked_j}')
        os.rename(os.path.join(e2d, 'moved.npz'), os.path.join(e2d, 'e2_mini_imagenet_L2_Hermes.npz'))
        os.rename(os.path.join(fdir, 'e1_1_manifest_cifar100.json'), os.path.join(fdir, 'moved.json'))
        out_y, _ = run_main(sim, argv('cifar100'))
        check('missing E1.1 manifest -> INVALID-INPUT, outcomes withheld', not out_y['allowed'] and out_y['validity']['summary'].startswith('INVALID-INPUT')
              and not [w for w in OUTCOME_WORDS if w in out_y['text']])
        os.rename(os.path.join(fdir, 'moved.json'), os.path.join(fdir, 'e1_1_manifest_cifar100.json'))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n_fail = results.count(False)
    print(f'\nself-test: {len(results) - n_fail} of {len(results)} checks passed' + (' -> OK' if n_fail == 0 else ' -> FAILED'), flush=True)
    sys.exit(1 if n_fail else 0)


if __name__ == '__main__':
    main()
