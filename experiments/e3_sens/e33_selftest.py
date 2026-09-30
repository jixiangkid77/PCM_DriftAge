"""E3.3 self-test (synthetic data only; no real features needed; about 6 minutes). Run before E3.3:
    python run_step.py e33_selftest.py
1. Engine: simulate_last33 equals e32_sim.simulate_last32 bit for bit for the 15 E3.2 policies (PCMLike and Hermes, the
   60/5 split and the CUB-200 split 100/10), policy order and subsets do not change any number, S0/S1 mismatches 0.
2. CNs / HCNs: independent recomputation from explicit reads; idealized identities CNs = S2, HCNs = Hs (one drift exponent,
   no noise, unit-norm class vectors); a hand-computed per-session gain.
3. build_task_general: bit-identical to e1_2_g0_simulation.build_task for 60/5; the CUB-200 split (class counts, order,
   class vectors = normalized class means, independent loop); structure checks detect errors.
4. CUB-200 input checks: a synthetic feature file built to reproduce CEC Table 2 passes; every failure mode is detected.
5. Decision logic on constructed arrays: every outcome of CA1, CA2, CB1, CB2, N1-N3, M1-M2, R1-R5 (R6 = E3.2 t_point),
   decision D (all outcomes and pending), the three-benchmark statements and the combination with the recorded outcomes.
6. E3.2 regression check: EXACT, WITHIN TOLERANCE, FAILED (value, configuration, features, TEEN vectors), SKIPPED.
7. Configuration: SHA-256 of the frozen E1-E3.2 configurations, keys that must equal E3.2, the CUB-200 split lists and
   Table 2, TEEN CUB-200 hyperparameters (and, with TEEN_REPO set, parsed from the official scripts), recorded outcomes.
8. End to end on synthetic features of all three layouts with synthetic E3.2 result files: valid runs with the
   three-benchmark statements and decision D; invalid runs (missing E3.2 file, failed CUB-200 input check, code test)
   print no rule outcome.
Prints PASS or FAIL per check; exit status 1 if any check fails. The numbers produced here have no meaning for results.
quick_checks() (parts of 1-3 on a small task) is also run by e33_simulation.py before every real run.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e33_sim as e33s
import e33_rules as r33
import e32_rules as r32
import e2_sim as es
import fscil_sim as fs
import pcm_model as pm
import e32_selftest as st32

HERE = os.path.dirname(os.path.abspath(__file__))
P15 = list(e33s.E32_POLICIES)
P17 = list(e33s.E33_POLICIES)
ARRAY_KEYS = list(es.METRICS) + ['acc_sess']
ALL_KEYS = ['gain_group', 's0_s1_pred_mismatch', 'n_clipped', 'acc_nodrift', 'min_target', 'max_target_mu_dev', 'wa_gamma']
OUTCOME_WORDS = ('SUPERIOR', 'INFERIOR', 'NO CLEAR DIFFERENCE', 'NON-INFERIOR', 'NON-INFERIORITY NOT SHOWN', 'AGE EFFECT REMOVED',
                 'RESIDUAL RECENCY', 'OTHER RESIDUAL', 'NEWEST-SESSION RESIDUAL', 'NO NEWEST-SESSION', 'EQUIVALENT', 'PRESENT', 'BELOW THE',
                 'HOLDS', 'DOES NOT', 'REVERSES', 'LOWERS', 'RAISES', 'NO CLEAR CHANGE', 'PERSISTS', 'REDUCED BELOW', 'AGE-DEPENDENT PART',
                 'CLAIM', 'DECISION D', 'RECOMMENDED', 'ALTERNATIVE', 'S2 KEPT', 'every offset: yes', 'every offset: no', 'OVER-CORRECTION',
                 'MOSTLY STATIC', 'MOSTLY AGE-DEPENDENT', 'NOT DETERMINED', 'NOT EVALUATED', 'DIRECTION UNCLEAR', 'bias present: yes',
                 'bias present: no', 'present yes', 'present no', 'not worse than S2: yes', 'not worse than S2: no')
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail else ''), flush=True)


def same_arrays(ra, na, rb, nb, pols, keys=ARRAY_KEYS):
    return [f'{m}/{p}' for m in keys for p in pols if not np.array_equal(ra[m][:, :, na.index(p)], rb[m][:, :, nb.index(p)], equal_nan=True)]


def synthetic_task_split(n_base, way, n_sess, d=16, n_test=10, seed=7):
    """Unit-norm class vectors for any split, noisy queries (synthetic, not real data)."""
    r = np.random.default_rng(seed)
    C = n_base + way * n_sess
    M = r.normal(0, 1, (C, d))
    P = M / np.linalg.norm(M, axis=1, keepdims=True)
    L = np.repeat(np.arange(C), n_test)
    Q = P[L] * np.sqrt(d) + r.normal(0, 1.3, (len(L), d))
    Q = Q / np.linalg.norm(Q, axis=1, keepdims=True)
    sess = np.array([0] * n_base + [k for k in range(1, n_sess + 1) for _ in range(way)])
    return dict(P=P, sess=sess, Q=Q, L=L)


def quick_checks(wt, dts, cfg):
    """Engine identity checks on a small synthetic task (run by e33_simulation.py before every real run)."""
    out = []
    K = len(wt) - 1
    task = synthetic_task_split(60, 5, K, d=16, n_test=10)
    model = pm.PCMLikeModel()
    ra = e32s.simulate_last32(task, model, [0], wt, dts, P15)
    rb = e33s.simulate_last33(task, model, [0], wt, dts, P17)
    bad = same_arrays(rb, P17, ra, P15, P15) + [k for k in ALL_KEYS if not np.array_equal(ra[k], rb[k], equal_nan=True)]
    out.append(('simulate_last33 = e32_sim.simulate_last32 for the 15 E3.2 policies (every array)', not bad, ', '.join(bad[:4])))
    ideal = e3s.make_model('PCMLike', cfg['common']['device_params']['PCMLike'], mu=0.0573, sig=0.0, read_noise_scale=0.0,
                           prog_noise_scale=0.0)
    ri = e33s.simulate_last33(synthetic_task_split(60, 5, K, d=16, n_test=10, seed=11), ideal, [0], wt, dts, P17)
    bad = [f'{a}/{b}' for a, b in (('CNs', 'S2'), ('HCNs', 'Hs'))
           if any(not np.array_equal(ri[m][:, :, P17.index(a)], ri[m][:, :, P17.index(b)], equal_nan=True) for m in ARRAY_KEYS)]
    out.append(('idealized identities CNs = S2, HCNs = Hs (one exponent, no noise, unit-norm class vectors)', not bad, ', '.join(bad)))
    import e1_2_g0_simulation as e12
    feat = st32.synthetic_features(16, n_train=6, n_test=4)
    bad = [f'{rep}/{k}' for rep in ('CL2N', 'L2') for k in ('P', 'sess', 'Q', 'L')
           if not np.array_equal(e33s.build_task_general(feat, rep, 60, 5)[k], e12.build_task(feat, rep)[k])]
    out.append(('build_task_general(60, 5) = e1_2_g0_simulation.build_task (synthetic features, both representations)', not bad, ', '.join(bad)))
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


def add(res, pol, metric, delta, j=None, rm=None, sess=None):
    """Add delta (fraction) to a policy's metric (all seeds; offset j or all; read model rm or both)."""
    i = P17.index(pol)
    js = slice(None) if j is None else j
    rms = slice(None) if rm is None else rm
    if metric == 'newest':
        res['acc_sess'][:, rms, i, js, -1] += delta
    else:
        res[metric][:, rms, i, js] += delta


# ---------------------------------------------------------------- synthetic CUB-200 feature file reproducing CEC Table 2
def cec_style(ok, n_cls_of_session, labels):
    out = []
    for n_cls in n_cls_of_session:
        o = ok[labels < n_cls]
        out.append(float(np.mean([o[i:i + 100].mean() for i in range(0, len(o), 100)]) * 100))
    return out


def synthetic_cub_features(table, seed=5, d=512):
    """Synthetic CUB-200-layout features (3000 base training images, 10 x 50 session images, 5,794 test images, ckpt_fc
    200 x 512) whose class-mean cosine accuracy per session (CEC style) is within 0.5 pp of `table`. A test image is either
    near its own class centre (always correct) or at a base-class centre (always wrong). Not real data."""
    r = np.random.default_rng(seed)
    Mc = np.abs(r.normal(0, 1, (200, d))) + 0.1
    per = np.array([29] * 194 + [28] * 6)
    labels = np.repeat(np.arange(200), per)
    n_cls = [100 + 10 * s for s in range(11)]
    ok = np.ones(len(labels), bool)
    for s in range(11):                       # greedy: images of the classes added in session s
        lo_c, hi_c = (0, 100) if s == 0 else (n_cls[s - 1], n_cls[s])
        idx = np.where((labels >= lo_c) & (labels < hi_c))[0]
        order = r.permutation(idx)
        pos = 0
        for _ in range(4000):
            acc = cec_style(ok, [n_cls[s]], labels)[0]
            if acc - table[s] > 0.25 and pos < len(order):
                ok[order[pos]] = False
                pos += 1
            elif table[s] - acc > 0.25 and pos > 0:
                pos -= 1
                ok[order[pos]] = True
            else:
                break
    wrong_to = np.where(labels < 100, (labels + 1) % 100, labels % 100)
    centre = np.where(ok, labels, wrong_to)
    noise = lambda n: 0.02 * r.normal(0, 1, (n, d))   # noqa: E731
    tb_lab = np.repeat(np.arange(100), 30)
    feat = dict(train_base_feats=np.abs(Mc[tb_lab] + noise(3000)).astype(np.float32), train_base_labels=tb_lab.astype(np.int64),
                train_base_index=np.arange(3000, dtype=np.int64),
                session_feats=np.stack([np.abs(Mc[np.repeat(np.arange(100 + 10 * k, 110 + 10 * k), 5)] + noise(50)) for k in range(10)]).astype(np.float32),
                session_labels=np.stack([np.repeat(np.arange(100 + 10 * k, 110 + 10 * k), 5) for k in range(10)]).astype(np.int64),
                session_index=np.arange(500, dtype=np.int64).reshape(10, 50),
                test_feats=np.abs(Mc[centre] + noise(len(labels))).astype(np.float32), test_labels=labels.astype(np.int64),
                ckpt_fc=r.normal(0, 1, (200, d)).astype(np.float32))
    return feat


def write_cub(folder, feat, cfg, mutate=None, software_from=None):
    """Feature file + manifest in the layout of e1_1_extract_features_cub200.py (synthetic). software_from: take the
    software accuracies from these arrays instead of the written ones (for deliberately malformed files)."""
    import e1_1_extract_features_cub200 as xc
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'features_cub200_cec.npz')
    np.savez(path, **feat)
    z = np.load(path)
    fh = hashlib.sha256()
    for key in sorted(z.files):
        fh.update(np.ascontiguousarray(z[key]).tobytes())
    checks = dict(base_set_equals_session_1_list=True, session_shape=[10, 50], session_classes_as_expected=True,
                  ckpt_fc_shape=list(feat['ckpt_fc'].shape), ckpt_fc_shape_as_cec_cub200=True,
                  counts={'n_images': 11788, 'n_train': 5994, 'n_test': 5794, 'n_classes': 200}, counts_as_official_cub_200_2011=True)
    src = z if software_from is None else software_from
    checks.update(xc.software_checks(src['train_base_feats'], src['train_base_labels'], src['session_feats'], src['session_labels'],
                                     src['test_feats'], src['test_labels'], src['ckpt_fc']))
    man = dict(note='SYNTHETIC SELF-TEST FEATURES (not real data)', dataset='cub200', ckpt='synthetic', ckpt_sha256='synthetic',
               index_list_sha256=dict(cfg['datasets']['cub200']['index_list_sha256']), sanity_checks=checks,
               features_sha256_of_arrays=fh.hexdigest())
    if mutate:
        mutate(man)
    with open(os.path.join(folder, 'e1_1_manifest_cub200.json'), 'w', encoding='utf-8') as f:
        json.dump(man, f)
    return path, fh.hexdigest()


def write_fake_e32(folder, dataset, feat_path, cfg, wt, dts):
    """Synthetic E3.2 result file (the 12 runs with seeds 0-9) in the layout of e32_simulation.py."""
    feat = np.load(feat_path)
    fh = hashlib.sha256()
    for key in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[key]).tobytes())
    arrays = {}
    for rep in ('CL2N', 'L2'):
        task = e33s.build_task_general(feat, rep, 60, 5)
        for mname in ('PCMLike', 'Hermes'):
            model = e3s.make_model(mname, cfg['common']['device_params'][mname])
            for var in ('plain', 'teen_code', 'teen_paper'):
                tv, Wsm = e32s.make_variant(task, var, cfg['teen']['hyperparameters'][dataset].get(var))
                res = e32s.simulate_last32(tv, model, list(range(10)), wt, dts, P15)
                for m in ARRAY_KEYS + ['gain_group', 'wa_gamma', 'acc_nodrift', 'n_clipped', 's0_s1_pred_mismatch']:
                    arrays[f'{rep}_{mname}_{var}_{m}'] = res[m]
                if var != 'plain':
                    arrays[f'{rep}_{var}_P'] = tv['P']
                    arrays[f'{rep}_{var}_softmax_weights'] = Wsm
    meta = dict(dataset=dataset, policies=P15, seeds=list(range(10)), config_sha256=cfg['depends_on']['e32_config_sha256'],
                features_sha256=fh.hexdigest())
    os.makedirs(folder, exist_ok=True)
    np.savez_compressed(os.path.join(folder, f'e32_{dataset}_T.npz'), meta_json=json.dumps(meta), **arrays)


def run_main(sim, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            out = sim.main(argv)
        except SystemExit as e:
            out = dict(allowed=False, validity=dict(summary=f'SystemExit: {e}'), text='')
    return out, buf.getvalue()


def outcome_words_in(text):
    return [w for w in OUTCOME_WORDS if w in text]


# ---------------------------------------------------------------- main
def main():
    import e33_simulation as sim
    import e1_2_g0_simulation as e12
    import e1_1_extract_features_cub200 as xc
    import e3_simulation as e3sim
    cfg = json.load(open(os.path.join(HERE, 'e33_config.json'), encoding='utf-8'))
    cfg32 = json.load(open(os.path.join(HERE, 'e32_config.json'), encoding='utf-8'))
    C = cfg['common']
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    nJ, j_dec = len(dts), dts.index(float(C['decision_offset_s']))
    wt9 = [dd * es.DAY for dd in cfg['datasets']['cifar100']['write_days']]
    wt11 = [dd * es.DAY for dd in cfg['datasets']['cub200']['write_days']]

    print('1. engine: identity with the E3.2 engine (synthetic tasks, 2 seeds)', flush=True)
    for label, task, wt in (('60/5 split', synthetic_task_split(60, 5, 8), wt9), ('CUB-200 split 100/10', synthetic_task_split(100, 10, 10, d=24, n_test=6), wt11)):
        for model in (pm.PCMLikeModel(), pm.HermesModel()):
            ra = e32s.simulate_last32(task, model, [0, 1], wt, dts, P15)
            rb = e33s.simulate_last33(task, model, [0, 1], wt, dts, P15)
            bad = same_arrays(rb, P15, ra, P15, P15) + [k for k in ALL_KEYS if not np.array_equal(ra[k], rb[k], equal_nan=True)]
            check(f'{label}, {model.name}: simulate_last33 = simulate_last32 for the 15 E3.2 policies (every array)', not bad, ', '.join(bad[:5]))
            rf = e33s.simulate_last33(task, model, [0, 1], wt, dts, P17)
            bad = same_arrays(rf, P17, ra, P15, P15) + [k for k in ALL_KEYS if not np.array_equal(ra[k], rf[k], equal_nan=True)]
            check(f'{label}, {model.name}: with all 17 policies the 15 E3.2 policies are unchanged', not bad, ', '.join(bad[:5]))
            check(f'{label}, {model.name}: S0/S1 prediction mismatches 0', int(rf['s0_s1_pred_mismatch'].sum()) == 0)
            if label == '60/5 split':
                perm = P17[::-1]
                rp = e33s.simulate_last33(task, model, [0, 1], wt, dts, perm)
                check(f'{model.name}: reversed policy order gives the same numbers', not same_arrays(rp, perm, rf, P17, P17))
                sub = ['CNs', 'S1', 'HCNs', 'CNd']
                rs = e33s.simulate_last33(task, model, [0, 1], wt, dts, sub)
                check(f'{model.name}: a subset (CNs, S1, HCNs, CNd) gives the same numbers', not same_arrays(rs, sub, rf, P17, sub))
    cub_task = synthetic_task_split(100, 10, 10, d=24, n_test=6)
    rc = e33s.simulate_last33(cub_task, pm.PCMLikeModel(), [3], wt11, dts, P17)
    check('CUB-200 split: acc_sess has 11 sessions and the newest (session 10) is the last entry',
          rc['acc_sess'].shape[-1] == 11 and np.all(np.isfinite(rc['acc_sess'][..., 10])))
    try:
        e33s.simulate_last33(cub_task, pm.PCMLikeModel(), [3], wt9, dts, P17)
        check('write times that do not match the sessions are refused', False)
    except AssertionError:
        check('write times that do not match the sessions are refused', True)
    qc = quick_checks(wt9, dts, cfg)
    check('quick_checks (run before every real run) all pass', all(ok for _, ok, _ in qc), '; '.join(n for n, ok, _ in qc if not ok))

    print('2. CNs / HCNs: independent recomputation and idealized identities', flush=True)
    task = synthetic_task_split(60, 5, 8)
    K = 8
    for model in (pm.PCMLikeModel(), pm.HermesModel()):
        rf = e33s.simulate_last33(task, model, [0], wt9, dts, P17)
        arr, _ = e3s.program(model, task, 0)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        Cn, d = P.shape
        cols = np.arange(Cn)
        tw = np.asarray(wt9)[sess]
        nb = sess > 0
        ok_all = True
        for j in (0, 2, 6):
            te = wt9[K] + dts[j]
            z = fs.rng_for(0, es.STREAM_READ, K, j).standard_normal((2, Cn, d))
            zc = fs.rng_for(0, es.STREAM_CALREAD, K, j).standard_normal((2, Cn, d))
            Wi = arr.weights_at(cols, te - tw, z)
            Wc = arr.weights_at(cols, te - tw, zc)
            WH = arr.weights_at(cols, np.full(Cn, te - wt9[0]), z)
            WcHn = arr.weights_at(cols[nb], np.full(int(nb.sum()), te - wt9[0]), zc[:, nb])
            Y = Q @ Wi.T
            YH = Y.copy()
            YH[:, nb] = Q @ WH[nb].T
            lS_ind = np.linalg.norm(Wc, axis=1)
            lH_ind = lS_ind.copy()
            lH_ind[nb] = np.linalg.norm(WcHn, axis=1)
            for ri, (lS, lH) in enumerate(((lS_ind, lH_ind), (np.linalg.norm(Wi, axis=1), np.linalg.norm(WH, axis=1)))):
                for pol, Ym, l2 in (('CNs', Y, lS), ('HCNs', YH, lH)):
                    g = np.empty(Cn)
                    for s in range(K + 1):
                        g[sess == s] = 1.0 / float(np.mean(l2[sess == s]))
                    acc = float(((Ym * g).argmax(1) == L).mean())
                    newest = float(((Ym * g).argmax(1) == L)[sess[L] == K].mean())
                    ok_all &= acc == rf['acc_all'][0, ri, P17.index(pol), j] and newest == rf['acc_sess'][0, ri, P17.index(pol), j, K]
        check(f'{model.name}: CNs and HCNs recomputed from explicit reads (both read models, 3 offsets) give the same accuracy', ok_all)
    for name in ('PCMLike', 'Hermes'):
        ideal = e3s.make_model(name, cfg['common']['device_params'][name], mu=0.06, sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
        ri = e33s.simulate_last33(synthetic_task_split(60, 5, 8, seed=11), ideal, [0, 1], wt9, dts, P17)
        for a, b in (('CNs', 'S2'), ('HCNs', 'Hs'), ('CNd', 'S2c'), ('HCNd', 'Hc')):
            check(f'{name} idealized (one exponent, no noise, unit norms): {a} = {b} in every metric, both read models',
                  all(np.array_equal(ri[m][:, :, P17.index(a)], ri[m][:, :, P17.index(b)], equal_nan=True) for m in ARRAY_KEYS))
    g = e33s.cos_session_gain(np.array([2.0, 4.0, 1.0, 3.0, 5.0]), np.array([0, 0, 1, 1, 1]), 2)
    check('cos_session_gain: 1 / session mean of the L2 norms (hand example)', np.allclose(g, [1 / 3, 1 / 3, 1 / 3, 1 / 3, 1 / 3]) and
          np.allclose(e33s.cos_session_gain(np.array([1.0, 3.0, 2.0]), np.array([0, 0, 1]), 2), [0.5, 0.5, 0.5]))
    ri = e33s.simulate_last33(synthetic_task_split(60, 5, 8, seed=11), pm.PCMLikeModel(), [0], wt9, dts, P17)
    differ = any(not np.array_equal(ri[m][:, :, P17.index('CNs')], ri[m][:, :, P17.index('S2')], equal_nan=True) for m in ARRAY_KEYS)
    check('with the full PCMLike model (noise, exponent spread) CNs and S2 are different policies', differ)

    print('3. build_task_general', flush=True)
    for d in (16, 64):
        feat = st32.synthetic_features(d, n_train=8, n_test=5)
        bad = [f'{rep}/{k}' for rep in ('CL2N', 'L2') for k in ('P', 'sess', 'Q', 'L')
               if not np.array_equal(e33s.build_task_general(feat, rep, 60, 5)[k], e12.build_task(feat, rep)[k])]
        check(f'{d}-d synthetic features: build_task_general(60, 5) = e12.build_task bit for bit (both representations)', not bad, ', '.join(bad))
    cubf = synthetic_cub_features(cfg['datasets']['cub200']['cec_table2_decoupled_cosine'])
    for rep in ('CL2N', 'L2'):
        t = e33s.build_task_general(cubf, rep, 100, 10)
        stc = e33s.check_task_structure(t, 100, 10, 10, 200)
        Fb = cubf['train_base_feats'].astype(np.float64)
        mu = Fb.mean(0)
        ref = []
        for c in range(200):
            F = Fb[cubf['train_base_labels'] == c] if c < 100 else cubf['session_feats'][(c - 100) // 10].astype(np.float64)[cubf['session_labels'][(c - 100) // 10] == c]
            if rep == 'CL2N':
                F = (F - mu) / (np.linalg.norm(F - mu, axis=1, keepdims=True) + 1e-12)
            v = F.mean(0)
            ref.append(v / (np.linalg.norm(v) + 1e-12))
        check(f'CUB-200 split ({rep}): 100 + 10 x 10 classes, ordered, unit norm, all 200 test classes; class vectors = normalized class means (independent loop, 1e-12)',
              stc['ok'] and stc['class_counts_per_session'] == [100] + [10] * 10 and np.abs(t['P'] - np.array(ref)).max() <= 1e-12, str(stc))
    bad_lab = copy.deepcopy(dict(cubf))
    bad_lab['session_labels'] = bad_lab['session_labels'].copy()
    bad_lab['session_labels'][3, 0] = 999
    try:
        e33s.build_task_general(bad_lab, 'L2', 100, 10)
        check('build_task_general refuses session labels outside the expected classes', False)
    except AssertionError:
        check('build_task_general refuses session labels outside the expected classes', True)
    t = e33s.build_task_general(cubf, 'L2', 100, 10)
    check('check_task_structure detects a wrong split (60/5 expected for a 100/10 task)', not e33s.check_task_structure(t, 60, 5, 8, 100)['ok'])
    t2 = dict(t, L=t['L'][t['L'] != 150])
    check('check_task_structure detects a class missing from the test labels', not e33s.check_task_structure(t2, 100, 10, 10, 200)['ok'])

    print('4. CUB-200 input checks', flush=True)
    ccfg = cfg['datasets']['cub200']
    tmp = tempfile.mkdtemp(prefix='e33_cub_')
    try:
        path, fh = write_cub(os.path.join(tmp, 'ok'), cubf, cfg)
        ok, info, det = e33s.check_inputs_cub200(path, fh, ccfg)
        diff = det['recomputed']['minus_table2_of_e33_config_pp'] if det.get('recomputed') else None
        check('synthetic CUB-200 file built to reproduce CEC Table 2 passes every input check', ok, info[-160:])
        check('the recomputed differences to Table 2 are within 1 pp in sessions 2-11 (constructed to be within 0.5)',
              diff is not None and all(abs(x) <= 0.5 for x in diff[1:]), str(diff))
        cases = [('missing manifest', lambda m: None, 'nomanifest'),
                 ('features hash differs from the manifest', lambda m: m.update(features_sha256_of_arrays='0' * 64), None),
                 ('a required check is false', lambda m: m['sanity_checks'].update(counts_as_official_cub_200_2011=False), None),
                 ('Table 2 flag of the manifest false', lambda m: m['sanity_checks'].update(matches_cec_table2_sessions_2_to_11_within_1pp=False), None),
                 ('split list hash differs', lambda m: m['index_list_sha256'].update({'session_5.txt': 'x'}), None),
                 ('manifest accuracies differ from the recomputed ones by 0.2 pp',
                  lambda m: m['sanity_checks'].update(software_acc_cec_style_batch100_per_session=[a + 0.2 for a in m['sanity_checks']['software_acc_cec_style_batch100_per_session']]), None)]
        for label, mut, special in cases:
            sub = os.path.join(tmp, re.sub(r'\W+', '_', label))
            p2, fh2 = write_cub(sub, cubf, cfg, mutate=mut)
            if special == 'nomanifest':
                os.remove(os.path.join(sub, 'e1_1_manifest_cub200.json'))
            ok2, info2, _ = e33s.check_inputs_cub200(p2, fh2, ccfg)
            check(f'CUB-200 input check fails when: {label}', not ok2, info2[-120:])
        tiny = dict(cubf)
        tiny['ckpt_fc'] = cubf['ckpt_fc'][:100]
        p3, fh3 = write_cub(os.path.join(tmp, 'shape'), tiny, cfg)
        check('CUB-200 input check fails when an array has another shape (ckpt_fc 100 x 512)', not e33s.check_inputs_cub200(p3, fh3, ccfg)[0])
        shifted = dict(ccfg, cec_table2_decoupled_cosine=[x + (1.5 if i == 4 else 0.0) for i, x in enumerate(ccfg['cec_table2_decoupled_cosine'])])
        ok4, info4, _ = e33s.check_inputs_cub200(path, fh, shifted)
        check('CUB-200 input check fails when one session (5) differs from Table 2 by more than 1 pp', not ok4, info4[-120:])
        shifted1 = dict(ccfg, cec_table2_decoupled_cosine=[x + (3.0 if i == 0 else 0.0) for i, x in enumerate(ccfg['cec_table2_decoupled_cosine'])])
        check('session 1 is not compared with Table 2 (a 3 pp difference there passes)', e33s.check_inputs_cub200(path, fh, shifted1)[0])
        near = dict(ccfg, recompute_tolerance_pp=0.1)
        p5, fh5 = write_cub(os.path.join(tmp, 'near'), cubf, cfg, mutate=lambda m: m['sanity_checks'].update(
            software_acc_class_mean_cosine_per_session=[a + 0.05 for a in m['sanity_checks']['software_acc_class_mean_cosine_per_session']]))
        check('a difference of 0.05 pp between manifest and recomputed accuracies (BLAS rounding) is accepted', e33s.check_inputs_cub200(p5, fh5, near)[0])
        p6, fh6 = write_cub(os.path.join(tmp, 'edge'), cubf, cfg, mutate=lambda m: m['sanity_checks'].update(
            software_acc_cec_style_batch100_per_session=[round(a + 0.1, 2) for a in m['sanity_checks']['software_acc_cec_style_batch100_per_session']]))
        check('a difference of exactly 0.10 pp (2-decimal values) is accepted at every session (rounded before the comparison)',
              e33s.check_inputs_cub200(p6, fh6, ccfg)[0])
        uns = dict(cubf)
        order = np.arange(len(cubf['test_labels']))
        order[[0, -1]] = order[[-1, 0]]
        uns['test_labels'] = cubf['test_labels'][order]
        uns['test_feats'] = cubf['test_feats'][order]
        p7, fh7 = write_cub(os.path.join(tmp, 'unsorted'), uns, cfg, software_from=cubf)
        ok7, info7, _ = e33s.check_inputs_cub200(p7, fh7, ccfg)
        check('test labels not in class-major order: reported as a failed input check (no crash)', not ok7 and 'class-major' in info7, info7[-100:])
        short = dict(cubf)
        short['train_base_labels'] = cubf['train_base_labels'][:2999]
        p8, fh8 = write_cub(os.path.join(tmp, 'labels'), short, cfg, software_from=cubf)
        ok8, info8, _ = e33s.check_inputs_cub200(p8, fh8, ccfg)
        check('train_base_labels of the wrong length: failed input check (no crash)', not ok8 and 'train_base_labels' in info8, info8[-100:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('5. decision logic on constructed arrays', flush=True)
    nobias = fake_res(P17)
    base = fake_res(P17)
    add(base, 'H', 'acc_base', 0.05, j=j_dec)                   # G0-type effect +5 pp: the precondition of CB1, CB2, N1, N2 holds

    def cp(mod, rm='IND', start=None):
        v = copy.deepcopy(base if start is None else start)
        mod(v)
        return r33.c_point(v, P17, cfg, dn, j_dec)[rm]
    c = cp(lambda v: None)
    check('no differences (bias present): CA1 NO CLEAR DIFFERENCE, CA2 NON-INFERIOR, CB1 AGE EFFECT REMOVED, CB2 NO NEWEST-SESSION RESIDUAL, '
          'age and newest not worse than S2',
          c['CA1']['outcome'] == 'NO CLEAR DIFFERENCE' and c['CA2']['outcome'] == 'NON-INFERIOR' and c['CB1']['outcome'] == 'AGE EFFECT REMOVED'
          and c['CB2']['outcome'] == 'NO NEWEST-SESSION RESIDUAL' and c['age_not_worse_than_S2'] and c['newest_not_worse_than_S2'])
    cn = r33.c_point(copy.deepcopy(nobias), P17, cfg, dn, j_dec)
    check('no drift-age bias in the run: CB1 and CB2 NOT EVALUATED, age / newest criteria false, CA1 and CA2 still evaluated',
          not cn['bias_present'] and cn['IND']['CB1']['outcome'].startswith('NOT EVALUATED') and cn['IND']['CB2']['outcome'].startswith('NOT EVALUATED')
          and not cn['IND']['age_not_worse_than_S2'] and not cn['IND']['newest_not_worse_than_S2'] and cn['IND']['CA2']['outcome'] == 'NON-INFERIOR')
    nn = r33.n_point(copy.deepcopy(nobias), P17, cfg, dn, j_dec)['IND']
    check('no drift-age bias: N1 NOT EVALUATED; N2 (two staggered policies) and N3 evaluated', nn['N1']['outcome'].startswith('NOT EVALUATED')
          and nn['N2']['outcome'] == 'EQUIVALENT' and nn['N3']['outcome'] == 'NO CLEAR DIFFERENCE')
    c = cp(lambda v: add(v, 'CNd', 'acc_all', 0.01))
    check('CNd all-class accuracy +1 pp at every offset: CA1 SUPERIOR, superior at every offset',
          c['CA1']['outcome'] == 'SUPERIOR' and c['CA1']['superior_at_every_offset'] and abs(c['CA1']['at_decision']['mean'] - 1.0) < 1e-9)
    c = cp(lambda v: add(v, 'CNd', 'acc_all', 0.01, j=j_dec))
    check('+1 pp at 1 h only: CA1 SUPERIOR, not at every offset', c['CA1']['outcome'] == 'SUPERIOR' and not c['CA1']['superior_at_every_offset'])
    c = cp(lambda v: add(v, 'S2', 'acc_all', 0.01))
    check('S2 higher: CA1 INFERIOR', c['CA1']['outcome'] == 'INFERIOR')
    noisy = np.linspace(-0.02, 0.02, 10)

    def noisy_all(v):
        v['acc_all'][:, :, P17.index('CNd'), :] += 0.002 + noisy[:, None, None]
    c = cp(noisy_all)
    check('small mean with large seed spread: CA1 NO CLEAR DIFFERENCE', c['CA1']['outcome'] == 'NO CLEAR DIFFERENCE')
    c = cp(lambda v: add(v, 'CNd', 'acc_base', -0.012, j=0))
    check('CNd base accuracy -1.2 pp at 1 min only: CA2 NON-INFERIORITY NOT SHOWN, failing offset 1 min, non-inferior at 1 h',
          c['CA2']['outcome'] == 'NON-INFERIORITY NOT SHOWN' and c['CA2']['failing_offsets'] == ['1 min'] and c['CA2']['noninferior_at_decision'])
    c = cp(lambda v: add(v, 'CNd', 'acc_base', -0.0095))
    check('CNd base accuracy -0.95 pp everywhere (tiny spread): NON-INFERIOR (lower end just above -1)', c['CA2']['outcome'] == 'NON-INFERIOR',
          f"{c['CA2']['worst']['lo90']:.4f}")
    c = cp(lambda v: add(v, 'CNd', 'acc_base', -0.02, j=j_dec))
    check('-2 pp at 1 h: CA2 fails, also at 1 h', c['CA2']['outcome'] == 'NON-INFERIORITY NOT SHOWN' and not c['CA2']['noninferior_at_decision'])
    c = cp(lambda v: (add(v, 'CNd', 'acc_base', -0.02, j=0), add(v, 'CNd', 'capture', 0.02, j=0)))
    check('CNd base -2 pp and capture +2 pp at 1 min against HCNd: CB1 RESIDUAL RECENCY; S2 - Hs equivalent -> age worse than S2',
          c['CB1']['outcome'] == 'RESIDUAL RECENCY' and not c['age_not_worse_than_S2'])
    c = cp(lambda v: (add(v, 'CNd', 'acc_base', -0.02, j=0), add(v, 'CNd', 'capture', 0.02, j=0), add(v, 'S2', 'capture', -0.03, j=1)))
    check('CB1 residual r_max 2 but S2 - Hs residual r_max 3: age not worse than S2', c['CB1']['outcome'] == 'RESIDUAL RECENCY' and c['age_not_worse_than_S2']
          and c['S2_Hs']['outcome'] == 'NOT EQUIVALENT (OVER-CORRECTION)')
    c = cp(lambda v: add(v, 'CNd', 'acc_novel', -0.02, j=1))
    check('CNd novel -2 pp at 10 min: CB1 OTHER RESIDUAL (OVER-CORRECTION)', c['CB1']['outcome'] == 'OTHER RESIDUAL (OVER-CORRECTION)')
    c = cp(lambda v: add(v, 'CNd', 'acc_base', 0.02, j=3))
    check('CNd base +2 pp at 6 h: CB1 OTHER RESIDUAL (YOUTH BENEFIT), which passes the age criterion (E2: bias removed)',
          c['CB1']['outcome'] == 'OTHER RESIDUAL (YOUTH BENEFIT)' and c['age_not_worse_than_S2'])
    c = cp(lambda v: add(v, 'CNd', 'newest', 0.02, j=0))
    check('CNd newest +2 pp at 1 min: CB2 NEWEST-SESSION RESIDUAL (HIGHER), r_new 2 at 1 min; S2 none -> newest worse than S2',
          c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (HIGHER)' and abs(c['CB2']['r_new'] - 2.0) < 1e-9 and c['CB2']['r_new_offset'] == '1 min'
          and c['CB2']['failing_offsets'] == ['1 min'] and not c['newest_not_worse_than_S2'])
    c = cp(lambda v: (add(v, 'CNd', 'newest', 0.02, j=0), add(v, 'S2', 'newest', -0.03, j=1)))
    check('CNd newest +2, S2 newest -3: S2 comparator LOWER with r_new 3; newest not worse than S2',
          c['S2_newest']['outcome'] == 'NEWEST-SESSION RESIDUAL (LOWER)' and abs(c['S2_newest']['r_new'] - 3.0) < 1e-9 and c['newest_not_worse_than_S2'])
    c = cp(lambda v: (add(v, 'CNd', 'newest', 0.006, j=0), add(v, 'S2', 'newest', 0.005, j=0)))
    check('CNd within +-1 pp (r_new 0.6) and S2 r_new 0.5: NO NEWEST-SESSION RESIDUAL, so newest not worse than S2',
          c['CB2']['outcome'] == 'NO NEWEST-SESSION RESIDUAL' and c['newest_not_worse_than_S2'])
    c = cp(lambda v: (add(v, 'CNd', 'newest', 0.03, j=0), add(v, 'CNd', 'newest', -0.02, j=6)))
    check('CNd newest +3 at 1 min and -2 at 7 days: CB2 HIGHER (largest failing mean), 7 days reported as opposite offset',
          c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (HIGHER)' and c['CB2']['opposite_offsets'] == ['7 days'])

    def wide_zero(v, lead=True):
        v['acc_sess'][:, :, P17.index('CNd'), 2, -1] += np.linspace(-0.05, 0.05, 10)[:, None]
        if lead:
            add(v, 'CNd', 'newest', 0.02, j=0)
    c = cp(wide_zero)
    check('an imprecise failing offset with mean 0 (wide CI) neither sets the direction nor counts as opposite',
          c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (HIGHER)' and c['CB2']['failing_offsets'] == ['1 min', '1 h'] and c['CB2']['opposite_offsets'] == [])
    c = cp(lambda v: wide_zero(v, lead=False))
    check('only an imprecise failing offset: NEWEST-SESSION RESIDUAL (DIRECTION UNCLEAR)', c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (DIRECTION UNCLEAR)')
    c = cp(lambda v: add(v, 'CNd', 'newest', -0.02, j=3))
    check('CNd newest -2 at 6 h only: CB2 NEWEST-SESSION RESIDUAL (LOWER)', c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (LOWER)')
    c = cp(lambda v: add(v, 'CNd', 'newest', 0.02, j=0), rm='SAME')
    check('read model SAME is evaluated separately (same construction applied to both)', c['CB2']['outcome'] == 'NEWEST-SESSION RESIDUAL (HIGHER)')
    v = copy.deepcopy(base)
    add(v, 'CNd', 'acc_all', 0.01, rm=1)
    cc = r33.c_point(v, P17, cfg, dn, j_dec)
    check('a difference in SAME only does not change the IND outcome', cc['IND']['CA1']['outcome'] == 'NO CLEAR DIFFERENCE' and cc['SAME']['CA1']['outcome'] == 'SUPERIOR')

    def npt(mod):
        v = copy.deepcopy(base)
        mod(v)
        return r33.n_point(v, P17, cfg, dn, j_dec)['IND']
    n = npt(lambda v: None)
    check('N: no differences -> N1 AGE EFFECT REMOVED, N2 EQUIVALENT, N3 NO CLEAR DIFFERENCE',
          n['N1']['outcome'] == 'AGE EFFECT REMOVED' and n['N2']['outcome'] == 'EQUIVALENT' and n['N3']['outcome'] == 'NO CLEAR DIFFERENCE')
    n = npt(lambda v: (add(v, 'CNs', 'capture', 0.02, j=0), add(v, 'CNs', 'acc_base', -0.02, j=0)))
    check('CNs base -2, capture +2 at 1 min: N1 RESIDUAL RECENCY and N2 NOT EQUIVALENT (RESIDUAL RECENCY)',
          n['N1']['outcome'] == 'RESIDUAL RECENCY' and n['N2']['outcome'] == 'NOT EQUIVALENT (RESIDUAL RECENCY)')
    n = npt(lambda v: add(v, 'CNd', 'acc_all', 0.01))
    check('CNd +1 pp all-class accuracy over CNs: N3 SUPERIOR', n['N3']['outcome'] == 'SUPERIOR')
    n = npt(lambda v: add(v, 'S2', 'acc_novel', -0.02, j=0))
    check('S2 novel -2 at 1 min: N2 CNs - S2 NOT EQUIVALENT (YOUTH BENEFIT)', n['N2']['outcome'] == 'NOT EQUIVALENT (YOUTH BENEFIT)', n['N2']['outcome'])

    def mpt(mod):
        v = copy.deepcopy(base)
        mod(v)
        return r33.m_point(v, P17, cfg, dn, j_dec)
    m = mpt(lambda v: (add(v, 'CNd', 'acc_all', 0.01), add(v, 'HCNd', 'acc_all', 0.01)))
    check('CNd and HCNd both +1 pp: M1 PRESENT WITHOUT AGE DIFFERENCES, M2 MOSTLY STATIC (share 100 %)',
          m['M1']['outcome'] == 'PRESENT WITHOUT AGE DIFFERENCES' and m['M2']['outcome'] == 'MOSTLY STATIC' and abs(m['M2']['static_share_1h'] - 1) < 1e-9)
    m = mpt(lambda v: add(v, 'CNd', 'acc_all', 0.015))
    check('CNd +1.5 pp, HCNd +0: M1 NOT SHOWN, M2 MOSTLY AGE-DEPENDENT',
          m['M1']['outcome'] == 'NOT SHOWN WITHOUT AGE DIFFERENCES' and m['M2']['outcome'] == 'MOSTLY AGE-DEPENDENT')

    def half(v):
        add(v, 'CNd', 'acc_all', 0.01)
        v['acc_all'][:, :, P17.index('HCNd'), :] += 0.005 + np.linspace(-0.01, 0.01, 10)[:, None, None]
    m = mpt(half)
    check('share about one half with seed spread: M2 NOT DETERMINED', m['M2']['outcome'] == 'NOT DETERMINED')
    m = mpt(lambda v: (add(v, 'CNd', 'acc_all', -0.005), add(v, 'HCNd', 'acc_all', 0.005)))
    check('CNd below S2 (-0.5 pp) with HCNd above Hs: M2 NOT EVALUATED (no advantage to split), M1 still PRESENT',
          m['M2']['outcome'].startswith('NOT EVALUATED') and m['M1']['outcome'] == 'PRESENT WITHOUT AGE DIFFERENCES')
    m = mpt(lambda v: (add(v, 'CNd', 'acc_all', -0.01), add(v, 'HCNd', 'acc_all', -0.01)))
    check('CNd and HCNd both -1 pp: M2 NOT EVALUATED (not MOSTLY AGE-DEPENDENT)', m['M2']['outcome'].startswith('NOT EVALUATED'))

    def rpt(mod):
        v = copy.deepcopy(nobias)
        mod(v)
        return r33.r_point(v, P17, cfg, dn, j_dec)
    rr = rpt(lambda v: (add(v, 'H', 'acc_base', 0.05, j=j_dec), add(v, 'S1', 'capture', 0.2, j=0), add(v, 'S2', 'capture', -0.005, j=0),
                        add(v, 'S3', 'acc_novel', -0.02, j=nJ - 1), add(v, 'S1', 'acc_all', -0.02), add(v, 'S1', 'acc_novel', 0.1),
                        add(v, 'WAd', 'capture', 0.03, j=2)))
    check('R: bias +5 pp, removal 97.5 %, S3 -2 pp, S1 all-class -2 pp, HM up, WAd capture +3 -> PRESENT, HOLDS, REVERSES, LOWERS, RAISES, RESIDUAL RECENCY',
          rr['R1']['outcome'] == 'PRESENT' and rr['R2']['outcome'] == 'HOLDS' and rr['R3']['outcome'] == 'REVERSES' and rr['R4']['acc_all']['outcome'] == 'LOWERS'
          and rr['R4']['HM']['outcome'] == 'RAISES' and rr['R5']['outcome'] == 'RESIDUAL RECENCY',
          f"{rr['R1']['outcome']} {rr['R2']['outcome']} {rr['R2']['removal']:.3f} {rr['R3']['outcome']} {rr['R4']['acc_all']['outcome']} {rr['R4']['HM']['outcome']} {rr['R5']['outcome']}")
    rr = rpt(lambda v: (add(v, 'H', 'acc_base', 0.015, j=j_dec), add(v, 'S1', 'capture', 0.2, j=0)))
    check('bias +1.5 pp: R1 BELOW THE THRESHOLD and R2 NOT EVALUATED', rr['R1']['outcome'] == 'BELOW THE THRESHOLD' and rr['R2']['outcome'].startswith('NOT EVALUATED'))
    rr = rpt(lambda v: (add(v, 'H', 'acc_base', 0.05, j=j_dec), add(v, 'S1', 'capture', 0.2, j=0), add(v, 'S2', 'capture', -0.03, j=0),
                        add(v, 'S3', 'acc_novel', -0.005, j=nJ - 1)))
    check('removal 85 %: R2 DOES NOT HOLD; S3 -0.5 pp: R3 DOES NOT REVERSE', rr['R2']['outcome'] == 'DOES NOT HOLD' and rr['R3']['outcome'] == 'DOES NOT REVERSE')
    vt = copy.deepcopy(nobias)
    add(vt, 'H', 'acc_base', 0.05, j=j_dec)
    tp = r33.r6_point(vt, nobias, P17, cfg, dn, j_dec)
    tp_ref = r32.t_point(vt, nobias, P17, dict(cfg32), dn, j_dec)
    check('R6 = e32_rules.t_point with the E3.2 configuration (same outcomes and numbers)',
          json.dumps(e3sim.jsonable(tp), sort_keys=True) == json.dumps(e3sim.jsonable(tp_ref), sort_keys=True))

    def row(ds, role, variant='plain', **kw):
        rep, mname = {'primary': ('CL2N', 'PCMLike'), 'native': ('L2', 'PCMLike'), 'secondary': ('CL2N', 'Hermes')}[role]
        r = dict(dataset=ds, representation=rep, device_model=mname, role=role, variant=variant, bias_present=True, CA1='SUPERIOR',
                 CA1_every=True, CA2='NON-INFERIOR', CA2_1h=True, CB1='AGE EFFECT REMOVED', CB1_r_max=0.5, S2_Hs_r_max=0.7,
                 CB2='NEWEST-SESSION RESIDUAL (HIGHER)', r_new_CNd=1.0, r_new_S2=2.0, age_ok=True, newest_ok=True, N1='AGE EFFECT REMOVED',
                 N2='EQUIVALENT', N3='SUPERIOR', M1='PRESENT WITHOUT AGE DIFFERENCES', M2='MOSTLY STATIC', CB1_pass=True, M1_with_CA1=True,
                 M_both=True)
        r.update(kw)
        return r

    def rows_all(mod=None):
        out = []
        for ds in ('cifar100', 'mini_imagenet', 'cub200'):
            for role, rep, mname in (('primary', 'CL2N', 'PCMLike'), ('native', 'L2', 'PCMLike'), ('secondary', 'CL2N', 'Hermes'), ('secondary', 'L2', 'Hermes')):
                for var in ('plain', 'teen_code', 'teen_paper'):
                    r = row(ds, role, var)
                    r.update(representation=rep, device_model=mname)
                    if mod:
                        mod(r)
                    out.append(r)
        return out

    def prim(ds):
        return lambda r: r['dataset'] == ds and r['role'] == 'primary' and r['variant'] == 'plain'
    d = r33.decision_D(rows_all())
    check('D: all four criteria on the three primary settings -> CNd RECOMMENDED', d['outcome'] == 'CNd RECOMMENDED' and d['failed'] == [])
    d = r33.decision_D(rows_all(lambda r: r.update(newest_ok=False) if prim('mini_imagenet')(r) else None))
    check('D: newest criterion fails on miniImageNet primary -> CNd AS AN ALTERNATIVE, failed criterion named',
          d['outcome'] == 'CNd AS AN ALTERNATIVE' and d['failed'] == ['mini_imagenet: newest'])
    d = r33.decision_D(rows_all(lambda r: r.update(CA2='NON-INFERIORITY NOT SHOWN') if prim('cub200')(r) else None))
    check('D: CA2 fails on CUB-200 primary -> CNd AS AN ALTERNATIVE', d['outcome'] == 'CNd AS AN ALTERNATIVE' and d['failed'] == ['cub200: CA2'])
    d = r33.decision_D(rows_all(lambda r: r.update(CA1='NO CLEAR DIFFERENCE') if prim('cub200')(r) else None))
    check('D: CA1 fails on CUB-200 primary -> S2 KEPT', d['outcome'] == 'S2 KEPT')
    d = r33.decision_D(rows_all(lambda r: r.update(age_ok=False, CB1='RESIDUAL RECENCY') if prim('cifar100')(r) else None))
    check('D: age criterion fails on CIFAR-100 primary -> S2 KEPT', d['outcome'] == 'S2 KEPT' and 'cifar100: age' in d['failed'])
    d = r33.decision_D(rows_all(lambda r: r.update(bias_present=False, age_ok=False, newest_ok=False, CB1='NOT EVALUATED (no drift-age bias)')
                                if prim('cub200')(r) else None))
    check('D: no drift-age bias on CUB-200 (CB1 NOT EVALUATED) -> S2 KEPT', d['outcome'] == 'S2 KEPT' and d['bias_present']['cub200'] is False)
    d = r33.decision_D(rows_all(lambda r: r.update(CA2='NON-INFERIORITY NOT SHOWN', age_ok=False, newest_ok=False) if r['role'] != 'primary' else None))
    check('D: failures in native and Hermes settings do not change D (CNd RECOMMENDED)', d['outcome'] == 'CNd RECOMMENDED')
    d = r33.decision_D(rows_all(lambda r: r.update(CA1='INFERIOR', age_ok=False) if r['variant'] == 'teen_code' else None))
    check('D uses plain class vectors only (teen_code failures do not change it)', d['outcome'] == 'CNd RECOMMENDED')
    d = r33.decision_D([r for r in rows_all() if r['dataset'] != 'cub200'])
    check('D is pending when a benchmark is missing', d['outcome'] is None and 'pending' in d['note'])
    cl = r33.claims_C(rows_all(lambda r: r.update(CA2='NON-INFERIORITY NOT SHOWN') if r['device_model'] == 'Hermes' and r['variant'] == 'plain' else None))
    check('claims: CA2 holds on the three primary settings but not in all 12 (Hermes exceptions named, 6 of them)',
          cl['CA2']['three_benchmarks_primary'] is True and cl['CA2']['all_settings'] is False and len(cl['CA2']['exceptions']) == 6)
    cl = r33.claims_C(rows_all(lambda r: r.update(CB1='RESIDUAL RECENCY') if r['variant'] == 'teen_code' and r['dataset'] == 'mini_imagenet' and r['role'] == 'native' else None))
    check('claims: TEEN statement fails when teen_code CB1 has a residual in one native setting; plain statements unaffected',
          cl['teen_code_CB1']['primary_and_native'] is False and cl['CB1']['three_benchmarks_primary'] is True)
    cl = r33.claims_C(rows_all(lambda r: r.update(CB1='OTHER RESIDUAL (YOUTH BENEFIT)') if prim('cub200')(r) else None))
    check('claims: YOUTH BENEFIT on CUB-200 primary -> "removes the age effect" NO, "removed or youth benefit" flag YES',
          cl['CB1']['three_benchmarks_primary'] is False and cl['CB1_pass']['three_benchmarks_primary'] is True)
    rv = [dict(r) for r in rows_all()]
    for r in rv:
        if prim('mini_imagenet')(r):
            r.update(M_both=False, M2='NOT DETERMINED')
    cl = r33.claims_C(rv)
    check('claims: M sentence 2 needs M_both on all three primary settings (NO when miniImageNet is NOT DETERMINED)',
          cl['M_both']['three_benchmarks_primary'] is False and cl['M1_with_CA1']['three_benchmarks_primary'] is True)
    cl = r33.claims_C([r for r in rows_all() if r['dataset'] != 'mini_imagenet'])
    check('claims: pending (None) when a benchmark is missing', cl['CA1']['three_benchmarks_primary'] is None and cl['D']['outcome'] is None)
    rec = cfg['parts']['R']['recorded_outcomes']

    def cub_rows(mod=None):
        out = []
        for role, rep, mname in (('primary', 'CL2N', 'PCMLike'), ('native', 'L2', 'PCMLike'), ('secondary', 'CL2N', 'Hermes'), ('secondary', 'L2', 'Hermes')):
            r = dict(dataset='cub200', representation=rep, device_model=mname, role=role, variant='plain', R1='PRESENT', R2='HOLDS', R3='REVERSES',
                     R4_acc_all='LOWERS', R4_HM='RAISES', R5='RESIDUAL RECENCY', teen_code_T1='PERSISTS', teen_code_T2='HOLDS', teen_code_T3='REVERSES')
            if mod:
                mod(r)
            out.append(r)
        return out
    cr = r33.claims_R(cub_rows(), rec)
    check('claims R: CUB-200 agrees everywhere -> R1 all three primary YES; R2 all 12 NO (recorded CIFAR-100 CL2N + Hermes DOES NOT HOLD)',
          cr['R1']['three_benchmarks_primary'] and cr['R1']['all_settings'] and cr['R2']['three_benchmarks_primary'] and not cr['R2']['all_settings']
          and any('cifar100 CL2N Hermes' in e for e in cr['R2']['exceptions']))
    cr = r33.claims_R(cub_rows(lambda r: r.update(R3='DOES NOT REVERSE') if r['role'] == 'primary' else None), rec)
    check('claims R: CUB-200 primary does not reverse -> R3 three benchmarks NO, exception named',
          cr['R3']['three_benchmarks_primary'] is False and any(e.startswith('cub200 CL2N PCMLike') for e in cr['R3']['exceptions']))
    cr = r33.claims_R(cub_rows(lambda r: r.update(teen_code_T1='REDUCED BELOW THE THRESHOLD') if r['role'] == 'native' else None), rec)
    check('claims R: TEEN T1 fails in CUB-200 native only -> primary YES, native NO',
          cr['T1']['three_benchmarks_primary'] is True and cr['T1']['native'] is False)
    cr = r33.claims_R(cub_rows(lambda r: r.pop('teen_code_T2')), rec)
    check('claims R: a statement without CUB-200 outcome is pending', cr['T2']['three_benchmarks_primary'] is None)

    print('6. E3.2 regression check', flush=True)
    tmp = tempfile.mkdtemp(prefix='e33_reg_')
    try:
        feat = st32.synthetic_features(16, n_train=6, n_test=4)
        fpath = st32.write_features(os.path.join(tmp, 'f'), 'cifar100', feat)
        write_fake_e32(os.path.join(tmp, 'r'), 'cifar100', fpath, cfg, wt9, dts)
        z = np.load(fpath)
        fhash = sim.arrays_sha256(z)
        runs0, tvecs = {}, {}
        for rep in ('CL2N', 'L2'):
            task = e33s.build_task_general(z, rep, 60, 5)
            for mname in ('PCMLike', 'Hermes'):
                model = e3s.make_model(mname, cfg['common']['device_params'][mname])
                for var in ('plain', 'teen_code', 'teen_paper'):
                    tv, Wsm = e32s.make_variant(task, var, cfg['teen']['hyperparameters']['cifar100'].get(var))
                    runs0[(rep, mname, var)] = e33s.simulate_last33(tv, model, list(range(10)), wt9, dts, P15)
                    if var != 'plain':
                        tvecs[(rep, var)] = (tv['P'], Wsm)
        tol = cfg['validity']['tolerances']
        p32 = os.path.join(tmp, 'r', 'e32_cifar100_T.npz')
        h32 = cfg['depends_on']['e32_config_sha256']
        S10 = list(range(10))

        def reg_status(r0=None, tv=None, path=p32, h=h32, fh=fhash):
            return sim.e32_regression(runs0 if r0 is None else r0, tvecs if tv is None else tv, path, h, fh, S10, tol)['status']
        rg = sim.e32_regression(runs0, tvecs, p32, h32, fhash, S10, tol)
        check('regression: recomputation of the synthetic E3.2 file is EXACT (12 runs)', rg['status'] == 'EXACT' and rg['runs'] == 12, str(rg))
        r2 = copy.deepcopy(runs0)
        r2[('L2', 'Hermes', 'teen_paper')]['acc_all'][3, 0, 5, 2] += 0.01
        check('regression: one value changed by 1 pp -> FAILED', reg_status(r2) == 'FAILED')
        r3 = copy.deepcopy(runs0)
        r3[('CL2N', 'PCMLike', 'plain')]['acc_base'][0, 0, 0, 0] += 1e-6
        check('regression: a difference of 1e-4 pp -> WITHIN TOLERANCE', reg_status(r3) == 'WITHIN TOLERANCE')
        r3b = copy.deepcopy(runs0)
        a = r3b[('CL2N', 'PCMLike', 'plain')]['acc_novel']
        a[:, 0, 3, 2] = a[::-1, 0, 3, 2]
        check('regression: seeds permuted within one cell (means and SEs unchanged) -> FAILED by the single-seed bound',
              np.ptp(a[:, 0, 3, 2]) * 100 > 1.0 and reg_status(r3b) == 'FAILED', f'spread {np.ptp(a[:, 0, 3, 2]) * 100:.2f} pp')
        r4 = copy.deepcopy(runs0)
        r4[('CL2N', 'PCMLike', 'plain')]['n_clipped'][0] += 1
        check('regression: an integer array differs -> FAILED', reg_status(r4) == 'FAILED')
        r5 = copy.deepcopy(runs0)
        r5[('L2', 'PCMLike', 'plain')]['gain_group'] *= (1 + 1e-12)
        check('regression: gain_group differs by a relative 1e-12 -> WITHIN TOLERANCE', reg_status(r5) == 'WITHIN TOLERANCE')
        r6 = copy.deepcopy(runs0)
        r6[('L2', 'PCMLike', 'plain')]['gain_group'] *= (1 + 1e-6)
        check('regression: gain_group differs by a relative 1e-6 -> FAILED', reg_status(r6) == 'FAILED')
        tv1 = copy.deepcopy(tvecs)
        tv1[('L2', 'teen_code')] = (tv1[('L2', 'teen_code')][0] + 1e-13, tv1[('L2', 'teen_code')][1])
        check('regression: TEEN vectors differ by 1e-13 -> WITHIN TOLERANCE', reg_status(tv=tv1) == 'WITHIN TOLERANCE')
        tv2 = copy.deepcopy(tvecs)
        tv2[('L2', 'teen_code')] = (tv2[('L2', 'teen_code')][0] + 1e-9, tv2[('L2', 'teen_code')][1])
        check('regression: TEEN vectors differ by 1e-9 -> FAILED', reg_status(tv=tv2) == 'FAILED')
        check('regression: E3.2 file of another configuration -> FAILED', reg_status(h='0' * 64) == 'FAILED')
        check('regression: E3.2 file made from other features -> FAILED', reg_status(fh='1' * 64) == 'FAILED')
        check('regression: missing file -> SKIPPED', reg_status(path=p32 + '.no') == 'SKIPPED')
        zz = dict(np.load(p32))
        meta = json.loads(str(zz['meta_json']))
        for label, mod in (('seeds 1-10 in the meta', lambda mt, ar: mt.update(seeds=list(range(1, 11)))),
                           ('a key missing', lambda mt, ar: ar.pop('CL2N_PCMLike_plain_acc_base')),
                           ('an array of another shape', lambda mt, ar: ar.update(CL2N_PCMLike_plain_acc_all=ar['CL2N_PCMLike_plain_acc_all'][:9]))):
            mt, ar = copy.deepcopy(meta), {k: v for k, v in zz.items() if k != 'meta_json'}
            mod(mt, ar)
            pp_ = os.path.join(tmp, 'r', 'bad.npz')
            np.savez_compressed(pp_, meta_json=json.dumps(mt), **ar)
            check(f'regression: E3.2 file with {label} -> FAILED', reg_status(path=pp_) == 'FAILED')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('7. configuration', flush=True)
    hs = {n: e3sim.canonical_sha256(json.load(open(p, encoding='utf-8'))) for n, p in
          (('e1', os.path.join(e3s.E1_DIR, 'e1_config.json')), ('e2', os.path.join(e3s.E2_DIR, 'e2_config.json')),
           ('e3', os.path.join(HERE, 'e3_config.json')), ('e32', os.path.join(HERE, 'e32_config.json')))}
    dep = cfg['depends_on']
    check('SHA-256 of e1/e2/e3/e32_config.json equal depends_on', (hs['e1'], hs['e2'], hs['e3'], hs['e32']) ==
          (dep['e1_config_sha256'], dep['e2_config_sha256'], dep['e3_config_sha256'], dep['e32_config_sha256']))
    mism = [k for k, v in C['must_equal_e32_config'].items() if e3sim.dotted(cfg, k) != e3sim.dotted(cfg32, v)]
    check('keys of common.must_equal_e32_config equal e32_config.json', not mism, str(mism))
    check('the 12 E1-E3.2 code files have the pins of e32_config.json', all(dep['code_sha256_lf'][k] == v for k, v in cfg32['depends_on']['code_sha256_lf'].items()))
    check('policies run = the 15 E3.2 policies + CNs, HCNs', cfg['policies']['policies_run'] == P17 and P15 == cfg32['parts']['T']['policies'])
    check('seeds: confirmation 10-19, regression 0-9 (= E3.2)', C['seeds_confirmation'] == list(range(10, 20)) and C['seeds_regression'] == cfg32['common']['seeds'])
    check('write days: CIFAR-100 / miniImageNet as E3.2; CUB-200 weekly, 11 writes', cfg['datasets']['cub200']['write_days'] == [7 * s for s in range(11)])
    lists = {}
    for k in range(1, 12):
        lists[f'session_{k}.txt'] = hashlib.sha256('\n'.join(xc.read_list(f'session_{k}.txt')).encode()).hexdigest()
    check('CUB-200 split-list hashes in the configuration = the bundled lists (hashed as the extraction script does)', lists == cfg['datasets']['cub200']['index_list_sha256'])
    check('CEC Table 2 row and tolerance in the configuration = the extraction script', xc.CEC_TABLE2_DECOUPLED_COSINE == cfg['datasets']['cub200']['cec_table2_decoupled_cosine']
          and xc.TABLE2_TOL_PP == cfg['datasets']['cub200']['table2_tolerance_pp'] and tuple(cfg['datasets']['cub200']['array_shapes']['ckpt_fc']) == xc.FC_SHAPE)
    keys_out = set(xc.software_checks(cubf['train_base_feats'], cubf['train_base_labels'], cubf['session_feats'], cubf['session_labels'],
                                      cubf['test_feats'], cubf['test_labels'], cubf['ckpt_fc']))
    need = set(cfg['datasets']['cub200']['manifest_checks_true']) - {'base_set_equals_session_1_list', 'session_classes_as_expected',
                                                                      'counts_as_official_cub_200_2011', 'ckpt_fc_shape_as_cec_cub200'}
    src = open(xc.__file__, encoding='utf-8').read()
    check('every manifest check required by the configuration is written by the extraction script',
          need <= keys_out and all(f"'{k}'" in src for k in cfg['datasets']['cub200']['manifest_checks_true']))
    hp = cfg['teen']['hyperparameters']['cub200']
    check('TEEN CUB-200: code weight 0.5 (shift_weight), paper alpha 0.5, softmax_t 16',
          hp['teen_code'] == dict(formula='code', weight=0.5, softmax_t=16.0) and hp['teen_paper'] == dict(formula='paper', weight=0.5, softmax_t=16.0))
    repo = os.environ.get('TEEN_REPO')
    if repo and os.path.exists(os.path.join(repo, 'scripts', 'cub.sh')):
        txt = open(os.path.join(repo, 'scripts', 'cub.sh'), encoding='utf-8').read()
        sw = re.search(r'-shift_weight\s+([0-9.]+)', txt)
        stt = re.search(r'-softmax_t\s+([0-9.]+)', txt)
        check('TEEN_REPO: scripts/cub.sh passes -softmax_t 16 -shift_weight 0.5', sw and stt and float(sw.group(1)) == 0.5 and float(stt.group(1)) == 16.0)
    rec_ok, n_rec = True, 0
    for ds in ('cifar100', 'mini_imagenet'):
        p = os.path.join(HERE, 'results', f'E32_decision_{ds}.json')
        if not os.path.exists(p):
            continue
        J = json.load(open(p, encoding='utf-8'))
        for r in J['verdict_summary']['T']:
            if r['variant'] == 'teen_code':
                s_ = f"{r['representation']} {r['device_model']}"
                rec_ok &= all(rec[k][ds][s_] == r[k] for k in ('T1', 'T2', 'T3'))
                n_rec += 3
        for r in J['verdict_summary']['W']:
            rec_ok &= rec['R5'][ds][f"{r['representation']} {r['device_model']}"] == r['W1']
            n_rec += 1
        for rr_ in J['results']['T']:
            s_ = f"{rr_['representation']} {rr_['device_model']}"
            pl = rr_['variants']['plain']['plain']
            s3 = pl['S3_minus_S2_novel_7d']
            exp = dict(R1='PRESENT' if pl['g0']['effect_present'] else 'BELOW THE THRESHOLD',
                       R2=('HOLDS' if pl['removal'] >= cfg['parts']['R']['removal_threshold'] else 'DOES NOT HOLD'),
                       R3='REVERSES' if (s3['mean'] <= -1.0 and s3['hi95'] < 0) else 'DOES NOT REVERSE',
                       R4_acc_all=r32.direction(pl['S1_minus_H_1h']['acc_all']), R4_HM=r32.direction(pl['S1_minus_H_1h']['HM']))
            rec_ok &= all(rec[k][ds][s_] == v for k, v in exp.items())
            n_rec += 5
    check(f'recorded outcomes R1-R5 and T1-T3 equal the E3.2 decision files ({n_rec} entries compared when present)', rec_ok)

    print('8. end to end on synthetic features (three layouts)', flush=True)
    tmp = tempfile.mkdtemp(prefix='e33_e2e_')
    try:
        res_dir = os.path.join(tmp, 'results')
        e32_dir = os.path.join(tmp, 'e32')
        paths = {}
        for ds, dd in (('cifar100', 24), ('mini_imagenet', 32)):
            feat = st32.synthetic_features(dd, n_train=6, n_test=4, seed=3 if ds == 'cifar100' else 4)
            paths[ds] = st32.write_features(os.path.join(tmp, ds), ds, feat)
            write_fake_e32(e32_dir, ds, paths[ds], cfg, wt9, dts)
        paths['cub200'], _ = write_cub(os.path.join(tmp, 'cub200'), cubf, cfg)
        texts = {}
        for ds in ('cifar100', 'mini_imagenet', 'cub200'):
            out, log = run_main(sim, ['--dataset', ds, '--features', paths[ds], '--results_dir', res_dir, '--e32_results_dir', e32_dir])
            texts[ds] = out.get('text', '')
            check(f'{ds}: valid full run', out.get('allowed') is True, out.get('validity', {}).get('summary', '')[:200] + ' | ' + log[-300:].replace('\n', ' '))
            if ds != 'cub200':
                check(f'{ds}: E3.2 regression EXACT in the decision text', 'E3.2 regression: EXACT' in texts[ds])
        txt = texts['cub200']
        check('the last run prints the three-benchmark claims and decision D (not pending)',
              'DECISION D (contribution 3): CNd' in txt or 'DECISION D (contribution 3): S2 KEPT' in txt, txt[-400:])
        check('the CUB-200 run prints part R with R1-R6 and the part-R claims', 'PART R' in txt and 'CLAIM R R1' in txt and 'T0 ' in txt)
        check('the first run (CIFAR-100) prints D as pending', 'pending' in texts['cifar100'])
        J = json.load(open(os.path.join(res_dir, 'E33_decision_cub200.json'), encoding='utf-8'))
        check('decision json: 12 C rows (4 settings x 3 variants) and 4 R rows for CUB-200; D present',
              len(J['verdict_summary']['C']) == 12 and len(J['verdict_summary']['R']) == 4 and J['verdict_summary']['claims']['C']['D']['outcome'] is not None)
        z = np.load(os.path.join(res_dir, 'e33_cub200_runs.npz'))
        meta = json.loads(str(z['meta_json']))
        check('runs npz: seeds 10-19, 17 policies, CUB-200 write days, TEEN vectors stored',
              meta['seeds'] == list(range(10, 20)) and meta['policies'] == P17 and meta['write_days'] == cfg['datasets']['cub200']['write_days']
              and 'CL2N_teen_code_P' in z.files and z['CL2N_PCMLike_plain_acc_sess'].shape[-1] == 11)
        csv_txt = open(os.path.join(res_dir, 'e33_cub200_summary.csv'), encoding='utf-8').read()
        check('summary csv has HM and newest-session rows', ',HM,' in csv_txt and 'newest_session' in csv_txt)
        # combination: other_files excludes files of another configuration / code / without verdicts
        code_lf = sim.code_hashes_lf()
        ch = e3sim.canonical_sha256(cfg)
        good = json.load(open(os.path.join(res_dir, 'E33_decision_cifar100.json'), encoding='utf-8'))
        cdir = os.path.join(tmp, 'comb')
        os.makedirs(cdir)
        for ds, mod in (('cifar100', lambda j: j.update(config_sha256='0' * 64)),
                        ('mini_imagenet', lambda j: j['code_sha256_lf'].update({'e3_sens/e33_rules.py': 'x'})),
                        ('cub200', lambda j: j.update(verdict_summary=None))):
            jj = copy.deepcopy(good)
            mod(jj)
            json.dump(jj, open(os.path.join(cdir, f'E33_decision_{ds}.json'), 'w', encoding='utf-8'))
        oth, notes = sim.other_files(cdir, 'none', ch, code_lf)
        check('combination: files of another configuration, other code or without verdicts are excluded (3 notes)',
              oth == {} and len(notes) == 3 and 'another configuration' in notes[0] and 'other code' in notes[1] and 'no valid verdicts' in notes[2], str(notes))
        # invalid runs stop before the seed 10-19 simulations and never overwrite a valid decision file
        valid_before = open(os.path.join(res_dir, 'E33_decision_cifar100.json'), encoding='utf-8').read()
        out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--results_dir', res_dir, '--e32_results_dir', os.path.join(tmp, 'none')])
        words = outcome_words_in(out.get('text', ''))
        Jx = json.load(open(os.path.join(res_dir, 'E33_decision_cifar100_invalid.json'), encoding='utf-8'))
        check('missing E3.2 file: INVALID, regression SKIPPED, stopped before the seed 10-19 runs, no outcome and no confirmation numbers',
              out.get('allowed') is False and 'SKIPPED' in out.get('text', '') and not words and Jx['validity']['stopped_before_confirmation_runs']
              and Jx['numbers_without_verdict'] is None and Jx['results'] is None and 'no seed 10-19 simulation was run' in log, str(words))
        check('the invalid run wrote *_invalid files and left the valid decision file unchanged',
              open(os.path.join(res_dir, 'E33_decision_cifar100.json'), encoding='utf-8').read() == valid_before)
        res2 = os.path.join(tmp, 'results_invalid')
        badc = os.path.join(tmp, 'cub_bad')
        pb, _ = write_cub(badc, cubf, cfg, mutate=lambda m: m['sanity_checks'].update(ckpt_fc_shape_as_cec_cub200=False))
        out, log = run_main(sim, ['--dataset', 'cub200', '--features', pb, '--results_dir', res2, '--e32_results_dir', e32_dir])
        words = outcome_words_in(out.get('text', ''))
        check('CUB-200 with a failed input check: INVALID-INPUT, stopped early, no rule outcome, no runs npz',
              out.get('allowed') is False and 'INVALID-INPUT' in out.get('text', '') and not words
              and not os.path.exists(os.path.join(res2, 'e33_cub200_runs_invalid.npz')) and not os.path.exists(os.path.join(res2, 'e33_cub200_runs.npz')), str(words))
        orig_q, orig_s, orig_t, orig_sim = e33_quick_ref(), e33s.check_task_structure, e32s.teen_checks, e33s.simulate_last33
        try:
            sys.modules['e33_selftest'].quick_checks = lambda *a: [('forced failure', False, 'test')]
            out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--results_dir', res2, '--e32_results_dir', e32_dir])
            check('engine identity failure: INVALID, stopped before any simulation', out.get('allowed') is False and 'engine identity check failed' in out['validity']['summary']
                  and not outcome_words_in(out.get('text', '')))
            sys.modules['e33_selftest'].quick_checks = orig_q
            e33s.check_task_structure = lambda *a: dict(ok=False)
            out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--results_dir', res2, '--e32_results_dir', e32_dir])
            check('task structure failure: INVALID, stopped early', out.get('allowed') is False and 'task structure' in out['validity']['summary'])
            e33s.check_task_structure = orig_s
            e32s.teen_checks = lambda *a: dict(orig_t(*a), ok=False)
            out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--results_dir', res2, '--e32_results_dir', e32_dir])
            check('TEEN check failure: INVALID, stopped early', out.get('allowed') is False and 'TEEN check failed' in out['validity']['summary'])
            e32s.teen_checks = orig_t

            def mism(task, model, seeds, *a, **k):
                r = orig_sim(task, model, seeds, *a, **k)
                if list(seeds) == list(range(10, 20)):
                    r['s0_s1_pred_mismatch'][0, 0] = 1
                return r
            e33s.simulate_last33 = mism
            out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--results_dir', res2, '--e32_results_dir', e32_dir])
            Jm = json.load(open(os.path.join(res2, 'E33_decision_cifar100_invalid.json'), encoding='utf-8'))
            dump = json.dumps(Jm['numbers_without_verdict'])
            check('S0/S1 mismatch after the runs: INVALID, outcomes withheld in text and json (numbers kept), *_invalid files',
                  out.get('allowed') is False and 'S0/S1 mismatch' in out['validity']['summary'] and not outcome_words_in(out.get('text', ''))
                  and Jm['results'] is None and Jm['verdict_summary'] is None and '"outcome": "withheld"' in dump
                  and not any(w in dump for w in ('SUPERIOR', 'AGE EFFECT REMOVED', 'NON-INFERIOR"', 'NEWEST-SESSION RESIDUAL', 'NOT EVALUATED'))
                  and os.path.exists(os.path.join(res2, 'e33_cifar100_runs_invalid.npz')))
        finally:
            sys.modules['e33_selftest'].quick_checks = orig_q
            e33s.check_task_structure, e32s.teen_checks, e33s.simulate_last33 = orig_s, orig_t, orig_sim
        out, log = run_main(sim, ['--dataset', 'mini_imagenet', '--features', paths['mini_imagenet'], '--results_dir', res_dir, '--e32_results_dir', e32_dir,
                                  '--parts', 'C,N'])
        words = outcome_words_in(out.get('text', ''))
        zs = np.load(os.path.join(res_dir, 'e33_mini_imagenet_runs_subset.npz'))
        check('code test (--parts C,N): no rule outcome, *_subset files with the variants run (plain), the full decision files untouched',
              out.get('allowed') is False and not words and json.loads(str(zs['meta_json']))['variants'] == ['plain']
              and json.load(open(os.path.join(res_dir, 'E33_decision_mini_imagenet.json'), encoding='utf-8'))['verdict_summary'] is not None, str(words))
        fake_default = os.path.join(tmp, 'fake_real', 'features_cifar100_cec.npz')
        os.makedirs(os.path.dirname(fake_default))
        shutil.copy(paths['cifar100'], fake_default)
        shutil.copy(os.path.join(os.path.dirname(paths['cifar100']), 'e1_1_manifest_cifar100.json'), os.path.dirname(fake_default))
        fh_syn = sim.arrays_sha256(np.load(paths['cifar100']))
        link = os.path.join(tmp, 'link.npz')
        os.symlink(fake_default, link)
        other = st32.synthetic_features(24, n_train=6, n_test=4, seed=9)
        p_other = st32.write_features(os.path.join(tmp, 'other'), 'cifar100', other)
        check('code-test guard: refuses the real file, a link to it and a copy with the same arrays; accepts other features',
              sim.real_features_refused(fake_default, fake_default, None, 'cifar100') and sim.real_features_refused(link, fake_default, None, 'cifar100')
              and sim.real_features_refused(paths['cifar100'], fake_default, fh_syn, 'cifar100')
              and not sim.real_features_refused(p_other, fake_default, sim.arrays_sha256(np.load(p_other)), 'cifar100'))
        out, log = run_main(sim, ['--dataset', 'cifar100', '--features', paths['cifar100'], '--parts', 'C,N', '--results_dir', res2,
                                  '--e32_results_dir', os.path.join(tmp, 'none')])
        check('a code test that fails a pre-run check writes *_subset_invalid files',
              out.get('allowed') is False and os.path.exists(os.path.join(res2, 'E33_decision_cifar100_subset_invalid.json')))
        cfg_bad = copy.deepcopy(cfg)
        cfg_bad['depends_on']['code_sha256_lf']['e3_sens/e33_rules.py'] = '0' * 64
        pin = sim.code_pin_mismatch(cfg_bad, sim.code_hashes_lf())
        check('a code file that differs from its pin is detected', pin == ['e3_sens/e33_rules.py'])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    n_pass = sum(results)
    print(f'\nE3.3 self-test: {n_pass} of {len(results)} checks passed', flush=True)
    return 0 if n_pass == len(results) else 1


def e33_quick_ref():
    return sys.modules['e33_selftest'].quick_checks


if __name__ == '__main__':
    sys.exit(main())
