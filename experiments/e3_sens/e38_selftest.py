"""E3.8 self-test (synthetic features, device seeds 900-909 only; never the real features).

python run_step.py e38_selftest.py
Checks (each prints PASS or FAIL; the exit code is 0 only if every check passes):
   1. program38 with headroom 1 = e2_sim.program bit for bit (targets, programmed conductances, exponents, scale)
   2. program38 with headroom 1.25 against an independent recomputation: targets clip(+-w g_max / (1.25 w_max)), largest
      base target at 0.8 g_max, programming noise and exponents from the E2 streams, no clipping; a constructed weight
      above 1.25 w_max is clipped and counted
   3. active_targets38, weighted_mean_mu38, open_loop_tables38: headroom 1 = the e3_sim functions bit for bit (also with a
      nominal model that differs from the true one); headroom 1.25 = independent recomputations; the exponent rises
   4. simulate_last38 / run_cell with headroom 1 = the part-S pipeline of e3_sim bit for bit, at drift_scale 1 and 1.5; the
      mapping of e3_sim is restored after a call and after an error; nested use refused; every seed passes program38
   5. simulate_last38 against an independent simulation of S0, S1, H, S2 and Hs (IND, 3 offsets) for the cells h1.25 and
      d1.5: base, novel and newest-session accuracy
   6. cell_record against independent statistics; the thresholds at their boundaries
   6b. paired contrasts against an independent recomputation of every field; the pairing check detects reordered seeds,
      other draws and other programmed conductances
   6c. paired_contrast on constructed per-seed vectors that separate the rules: a 90 % interval that excludes 0 while the
      95 % one does not, an interval inside the margin, |mean| < 1 with an interval crossing +1, and no direction on a
      reported data set
   7. labels against independent numbers; the three cells counted in 'all tested conditions' on CIFAR-100, the paired
      control never a statement, miniImageNet never counted; T4 rounded to 4 decimals
   7b. every sentence equals an independent rebuild from the arrays (T1-T4 of the three cells, both contrasts, the quotes)
   7c. every wording branch exactly (labels, removal near 90 %, quote labels; direction up / down inside and outside the
      margin, not shown inside and outside the margin, the reported form)
   7d. wording(): the whole wording of a run against the independent rebuild, on CIFAR-100 with all tested conditions
      holding and failing at each cell in turn, and on miniImageNet (reported forms only)
   8. identities: every constructed failure is detected, a good run passes, OL2 != OL2t is allowed at drift_scale 1.5
   9. regressions R1, R2, R3 pass on synthetic references of the frozen engines and fail on one changed value, on other
      rows, on a decision file of another plan, on a part-S cell of another drift_scale and on an E2 file of other features
   9b. the quoted cells (ref, d1.25, d2, E2) equal the decision file (else the run stops) and the plan's known numbers
  10. refusals of the driver, and the arguments main() passes to pairing_ok and identities for every cell (a spy): DRAFT (before any feature is read), wrong plan hash, a pinned code file changed, code test
      without references, real (pinned) features in a code test, a plan value that differs from e3_config.json, a contrast
      not against the default cell, a quoted cell that is not a part-S drift cell, a code test outside the seeds 900-909,
      outputs already written, seeds overlapping the code-test seeds, a failed regression (nothing written)
  11. end to end on synthetic features, both data sets: outputs written, the three cells = direct calls, every contrast
      field and the targets of both headrooms = independent recomputations, every line of the text (targets, summary rows,
      contrast blocks, labels, all tested conditions, wording) = an independent rebuild, the wording labelled synthetic,
      no direction on miniImageNet, a second run refused
  12b. the label of the wording, the header and statements_count at the four combinations of code test or real run and
      data set; no real-run label contains SYNTHETIC
  12. the plan: seeds 450-459 in no other *_config.json of the tree and disjoint from the code-test and regression seeds,
      the three cells and two contrasts, the quoted and R3 cells, values shared with e3_config.json, code pins, wording
"""
import contextlib
import copy
import glob
import io
import json
import math
import os
import shutil
import tempfile
import numpy as np

import e38_simulation as m          # I import it first: through e3_sim it puts ../e1_fscil and ../e2_comp on the path
import e3_sim as e3s
import e2_sim as es
import e3_rules as r3
import fscil_sim as fs
import pcm_model as pm
import e1_2_g0_simulation as e12
import e3_simulation as e3sim

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
SEEDS_TEST = list(range(900, 910))
DAY = 86400.0
RESULTS = []
PART_S_CELLS = (('ref', 1.0), ('d1.25', 1.25), ('d2', 2.0))


def check(name, ok, detail=''):
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f' ({detail})' if detail and not ok else ''), flush=True)


def plan():
    return e3sim.load_json(os.path.join(HERE, m.PLAN))


def synthetic_features(d, n_train=20, n_test=10, seed=3, noise=0.9):
    """Synthetic feature file in the E1.1 layout (non-negative like ReLU features; not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = np.abs(r.normal(0, 1, (C, d))) + 0.2 * r.random((C, d))

    def draw(c, n):
        return np.abs(M[c] + r.normal(0, noise, (n, d)))
    tb = np.concatenate([draw(c, n_train) for c in range(60)])
    yb = np.repeat(np.arange(60), n_train)
    sf = np.stack([np.concatenate([draw(c, 5) for c in range(60 + 5 * k, 65 + 5 * k)]) for k in range(8)])
    sl = np.stack([np.repeat(np.arange(60 + 5 * k, 65 + 5 * k), 5) for k in range(8)])
    tf = np.concatenate([draw(c, n_test) for c in range(C)])
    tl = np.repeat(np.arange(C), n_test)
    return dict(train_base_feats=tb.astype(np.float32), train_base_labels=yb, session_feats=sf.astype(np.float32),
                session_labels=sl, test_feats=tf.astype(np.float32), test_labels=tl)


def write_features(folder, dataset, feat):
    """The feature file and an E1.1-style manifest that passes e1_2_g0_simulation.check_inputs (marked synthetic)."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'features_{dataset}_cec.npz')
    np.savez(path, **feat)
    with np.load(path) as z:
        fh = m.arrays_sha256(z)
    man = dict(note='SYNTHETIC SELF-TEST FEATURES (not real data)', ckpt='synthetic', ckpt_sha256='synthetic', features_sha256_of_arrays=fh,
               data_md5_matches_official=True, sanity_checks=dict(base_set_equals_session_1_list=True, session_classes_as_expected=True,
                                                                  software_acc_class_mean_cosine_per_session=[70.0] * 9))
    with open(os.path.join(folder, f'e1_1_manifest_{dataset}.json'), 'w', encoding='utf-8') as f:
        json.dump(man, f)
    return path, fh


def env(cfg):
    C = cfg['common']
    wt = [d * DAY for d in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = list(C['eval_offset_names'])
    return wt, dts, dn, dts.index(float(C['decision_offset_s'])), len(wt) - 1


def model_of(cfg, drift_scale=None):
    p = cfg['common']['device_params']['PCMLike']
    return e3s.make_model('PCMLike', p) if drift_scale is None else e3s.make_model('PCMLike', p, drift_scale=drift_scale)


def frozen_cell(task, cfg, seeds, drift_scale, policies=None):
    """A part-S grid cell exactly as e3_simulation.run_part_S computes it (frozen code only)."""
    wt, dts, _, _, _ = env(cfg)
    nominal = model_of(cfg)
    model = model_of(cfg, drift_scale) if drift_scale != 1.0 else model_of(cfg)
    mu_nom = round(e3s.weighted_mean_mu(nominal, task), 4)
    ol = e3s.open_loop_tables(nominal, model, task, wt, dts, mu_nom)
    return e3s.simulate_last(task, model, seeds, wt, dts, policies or m.POLICIES, ol=ol), ol, mu_nom


# ---------------------------------------------------------------- synthetic reference files of the frozen engines
def write_references(folder, feats, hashes, cfg, cfg3, seeds, e2_names=None):
    """e3_cifar100_S.npz (cells ref, d1.25, d2), E3_decision_cifar100.json and e2_<dataset>_CL2N_PCMLike.npz in the layout of
    the published files, written by the frozen engines (e3_sim.simulate_last, e3_sim.open_loop_tables, e3_rules)."""
    os.makedirs(folder, exist_ok=True)
    wt, dts, dn, j, K = env(cfg)
    model = model_of(cfg)
    dep = cfg['depends_on']['configs']
    task = e12.build_task(feats['cifar100'], 'CL2N')
    arr, pts = {}, []
    for gid, dsc in PART_S_CELLS:
        res, ol, mu_nom = frozen_cell(task, cfg, seeds, dsc)
        arr.update({f'{gid}_{k}': res[k] for k in m.KEYS + ['gain_group']})
        arr.update({f'{gid}_table_{n}': ol[n] for n in m.OPEN_LOOP})
        pt = r3.sensitivity_point(res, m.POLICIES, cfg3, dn, j)
        pt.update(id=gid, mu_nom=mu_nom, n_clipped=int(res['n_clipped'][0]), spec=({} if dsc == 1.0 else {'drift_scale': dsc}))
        pts.append(pt)
    np.savez_compressed(os.path.join(folder, 'e3_cifar100_S.npz'), **arr)
    with open(os.path.join(folder, 'E3_decision_cifar100.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(dict(config_sha256=dep['e3']['canonical_sha256'], features_sha256=hashes['cifar100'],
                                      validity=dict(verdicts_allowed=True), results=dict(S=pts))), f)
    names2 = e2_names or ['S0', 'S1', 'S2n', 'S2', 'S2b', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', ['S2r1.2_p0', 1.2, 0]]
    flat = [p[0] if isinstance(p, list) else p for p in names2]
    for ds, feat in feats.items():
        t = e12.build_task(feat, 'CL2N')
        r = e3s.simulate_last(t, model, seeds, wt, dts, m.E2_POLICIES)
        out = {}
        for k in m.KEYS:
            shp = list(r[k].shape)
            full = np.full(shp[:2] + [len(flat), K + 1] + shp[3:], np.nan)
            for pi, p in enumerate(m.E2_POLICIES):
                full[:, :, flat.index(p), K] = r[k][:, :, pi]
            out[k] = full
        g = np.full((len(seeds), K + 1) + r['gain_group'].shape[1:], np.nan)
        g[:, K] = r['gain_group']
        out['gain_group'] = g
        meta = dict(policies=names2, seeds=list(seeds), config_sha256=dep['e2']['canonical_sha256'], features_sha256=hashes[ds])
        np.savez_compressed(os.path.join(folder, f'e2_{ds}_CL2N_PCMLike.npz'), meta_json=json.dumps(meta), **out)


def small_inputs(tmp, cfg, cfg3, d=12):
    feats, hashes = {}, {}
    syn = os.path.join(tmp, 'syn')
    for ds, seed in (('cifar100', 3), ('mini_imagenet', 5)):
        path, fh = write_features(syn, ds, synthetic_features(d, seed=seed))
        feats[ds] = np.load(path)
        hashes[ds] = fh
    ref = os.path.join(tmp, 'ref')
    write_references(ref, feats, hashes, cfg, cfg3, SEEDS_TEST)
    return syn, ref, feats, hashes


# ---------------------------------------------------------------- independent recomputations
def indep_targets(P, w_max, headroom, g_max):
    sw = P * g_max / (headroom * w_max)
    return np.stack([np.clip(sw, 0.0, g_max), np.clip(-sw, 0.0, g_max)])


def indep_mu(g, g_max):
    return np.clip(-0.0155 * np.log(np.maximum(np.abs(g / g_max), 1e-7)) + 0.0244, 0.049, 0.1)


def indep_sim(task, model, seed, wt, dts, js, headroom):
    """S0, S1, H, S2, Hs (read model IND) after the last write, written from the definitions in e3_config.json."""
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    C, d = P.shape
    K = int(sess.max())
    w_max = np.abs(P[sess == 0]).max()
    arr = pm.DifferentialArray(model, C, d, headroom * w_max, fs.rng_for(seed, 1).standard_normal((2, C, d)),
                               fs.rng_for(seed, 2).standard_normal((2, C, d)))
    arr.program_columns(np.arange(C), P)
    tw = np.asarray(wt)[sess]
    ref = np.abs(arr.weights_at(np.arange(C), np.full(C, 60.0), fs.rng_for(seed, 5).standard_normal((2, C, d)))).mean(1)
    qs = sess[L]
    out = {}
    for j in js:
        te = wt[K] + dts[j]
        z = fs.rng_for(seed, 3, K, j).standard_normal((2, C, d))
        zc = fs.rng_for(seed, 6, K, j).standard_normal((2, C, d))
        WS = arr.weights_at(np.arange(C), te - tw, z)
        WH = arr.weights_at(np.arange(C), np.full(C, te - wt[0]), z)
        roS = np.abs(arr.weights_at(np.arange(C), te - tw, zc)).mean(1)
        roH = np.abs(arr.weights_at(np.arange(C), np.full(C, te - wt[0]), zc)).mean(1)

        def sess_gain(ro):
            g = np.array([ref[sess == s].sum() / ro[sess == s].sum() for s in range(K + 1)])
            return g[sess]
        Y = {'S0': Q @ WS.T, 'H': Q @ WH.T}
        Y['S1'] = Y['S0'] * (ref.mean() / roS.mean())
        Y['H'] = Y['H'] * (ref.mean() / roH.mean())
        Y['S2'] = (Q @ WS.T) * sess_gain(roS)
        Y['Hs'] = (Q @ WH.T) * sess_gain(roH)
        for p, y in Y.items():
            ok = y.argmax(1) == L
            out[(p, j)] = (ok[qs == 0].mean(), ok[qs >= 1].mean(), ok[qs == K].mean())
    return out


def indep_paired(x, tq90):
    x = np.asarray(x, dtype=float)
    mean, se = x.mean(), x.std(ddof=1) / math.sqrt(len(x))
    return mean, se, mean - tq90 * se, mean + tq90 * se


class NoFeatures(Exception):
    pass


def call_main(plan_dir, argv, no_features=False):
    """main() with the plan of plan_dir; returns (result, None) or (None, the SystemExit message). no_features: any attempt to
    load a feature file stops the call, so that a driver that fails to refuse never computes anything on real features."""
    old_here, old_load = m.HERE, m.load_arrays
    m.HERE = plan_dir
    if no_features:
        def refuse_load(path):
            raise NoFeatures(os.path.basename(path))
        m.load_arrays = refuse_load
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return m.main(argv), None
    except SystemExit as e:
        return None, str(e)
    except NoFeatures as e:
        return None, f'NOT REFUSED: the driver went on to load {e}'
    finally:
        m.HERE, m.load_arrays = old_here, old_load


def plan_copy(cfg, folder, **changes):
    """A changed copy of the plan in folder; a key path is written with '|' between the keys."""
    c = copy.deepcopy(cfg)
    for path, v in changes.items():
        d = c
        ks = path.split('|')
        for k in ks[:-1]:
            d = d[k]
        d[ks[-1]] = v
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, m.PLAN), 'w', encoding='utf-8') as f:
        json.dump(c, f, indent=1)
    return c, e3sim.canonical_sha256(c)


def seeds_of_tree(skip):
    used = {}

    def walk(o, path, fname):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, path + '.' + k, fname)
        elif isinstance(o, list):
            if o and all(isinstance(x, int) and not isinstance(x, bool) for x in o):
                if 'seed' in path.lower():
                    for x in o:
                        used.setdefault(x, set()).add(fname)
            else:
                for v in o:
                    walk(v, path, fname)
    for f in sorted(glob.glob(os.path.join(EXP, '*', '*_config.json'))):
        if os.path.basename(f) != skip:
            with open(f, encoding='utf-8') as fh:
                walk(json.load(fh), '', os.path.basename(f))
    return used


def indep_contrast(ra, rb, j_dec, K, tq):
    """cell a - cell b from the definitions: per-seed differences, mean +- t SE."""
    P_ = m.POLICIES

    def g0(r):
        return (r['acc_base'][:, 1, P_.index('H'), j_dec] - r['acc_base'][:, 1, P_.index('S1'), j_dec]) * 100

    def nw(r):
        return (r['acc_sess'][:, 0, P_.index('S2'), :, K] - r['acc_sess'][:, 0, P_.index('Hs'), :, K]) * 100
    out = dict(g0=indep_paired(g0(ra) - g0(rb), tq))
    out['newest'] = [indep_paired((nw(ra) - nw(rb))[:, j], tq) for j in range(nw(ra).shape[1])]
    s2 = (ra['acc_all'][:, 0, P_.index('S2')] - rb['acc_all'][:, 0, P_.index('S2')]) * 100
    out['s2'] = [indep_paired(s2[:, j], tq) for j in range(s2.shape[1])]
    return out


RECENCY = {('acc_base', -1), ('capture', 1), ('to_younger', 1)}
OVERCORR = {('acc_novel', -1), ('capture', -1), ('to_younger', -1)}
Q1 = ('acc_base', 'acc_novel', 'capture', 'to_younger')


def indep_cell(r, dn, j_dec, K, tq, margin=1.0):
    """The numbers of one cell from its arrays, written from the definitions (policies in the part-S order; the first 9
    are those of an E2 cell): g0 (SAME), the 28 tests of S2 - Hs and of S1 - H (IND), r_max with its test, inside, the
    E2 reading, removal, SE1, SE2, the newest-session S2 - Hs, the all-class accuracy of S2 and the newest-session levels."""
    P_ = m.POLICIES
    g = (r['acc_base'][:, 1, P_.index('H'), j_dec] - r['acc_base'][:, 1, P_.index('S1'), j_dec]) * 100
    g0 = indep_paired(g, tq)

    def block(a, b):
        tests = []
        for met in Q1:
            for jj in range(len(dn)):
                x = (r[met][:, 0, P_.index(a), jj] - r[met][:, 0, P_.index(b), jj]) * 100
                tests.append((met, dn[jj]) + indep_paired(x, tq))
        top = tests[0]
        for t in tests[1:]:
            if abs(t[2]) > abs(top[2]):
                top = t
        return tests, top
    t2, top2 = block('S2', 'Hs')
    _, top1 = block('S1', 'H')
    failing = [t for t in t2 if not (t[4] > -margin and t[5] < margin)]
    sig = {(t[0], 1 if t[2] > 0 else -1) for t in failing}
    reading = None if not failing else ('RESIDUAL RECENCY' if sig & RECENCY else ('OVER-CORRECTION' if sig & OVERCORR else 'YOUTH BENEFIT'))
    rem = 1 - abs(top2[2]) / abs(top1[2])
    nw = (r['acc_sess'][:, 0, P_.index('S2'), :, K] - r['acc_sess'][:, 0, P_.index('Hs'), :, K]) * 100
    return dict(j_dec=j_dec, g0=g0, SE1=bool(g0[0] >= 2.0 and g0[0] > 2.0 * g0[1]), rs2=abs(top2[2]), rs2_test=f'{top2[0]} {top2[1]}', rs1=abs(top1[2]),
                inside=28 - len(failing), verdict='EQUIVALENT' if not failing else 'NOT EQUIVALENT', reading=reading, removal=rem,
                SE2=bool(rem >= 0.9), newest=[indep_paired(nw[:, jj], tq) for jj in range(len(dn))],
                s2_all=float(r['acc_all'][:, 0, P_.index('S2'), j_dec].mean() * 100),
                newest_level={p: float(r['acc_sess'][:, 0, P_.index(p), j_dec, K].mean() * 100) for p in ('S2', 'Hs')})


def s3(x, d=3):
    """my signed format: a value that rounds to zero is written 0.000 without a sign"""
    t = f'{x:+.{d}f}'
    return t.lstrip('+-') if float(t) == 0 else t


def c3(t):
    return f'{s3(t[0])} [{s3(t[2])}, {s3(t[3])}]'


def s3d(x):
    """my format for a bound in a direction sentence and on the pre-specified line: an exact zero is 0.000, any other value keeps its sign"""
    return '0.000' if x == 0 else ('+' if x > 0 else '-') + f'{abs(x):.3f}'


def c3d(t):
    return f'{s3(t[0])} [{s3d(t[2])}, {s3d(t[3])}]'


def rem_diff(a_pct, b_pct):
    """the difference of two removal shares from the shares as printed, with the larger number of their decimals"""
    ta, tb = rem_txt(a_pct / 100), rem_txt(b_pct / 100)
    d = max(len(ta) - ta.index('.') - 1, len(tb) - tb.index('.') - 1)
    return s3(float(ta) - float(tb), d)


def rem_txt(x):
    """the plan's rule for the removal share, written again: 3 decimals truncated in [89.995, 90), 2 within 0.05 of 90, else 1"""
    p = x * 100
    if 89.995 <= p < 90.0:
        return f'{int(p * 1000) / 1000:.3f}'
    return f'{p:.2f}' if 89.95 <= p < 90.05 else f'{p:.1f}'


def expect_sentences(cfg, cid, labels, nums, quotes):
    """T1-T4 sentences built from the plan templates with independently computed values. labels: (T1, T2, T3);
    nums: g0 (mean, se, lo, hi), removal, inside, reading, rs2, rs2_test, newest_1h (mean, se, lo, hi); quotes: [(label, mean)]."""
    W = cfg['statements']['wording']
    qtxt = '; '.join(f'{lab} (device seeds 0-9) {s3(val)} pp' for lab, val in quotes) or 'no published cell'
    V = dict(condition=cfg['cells'][cid]['text'], g0=c3(nums['g0']), removal=rem_txt(nums['removal']), inside=nums['inside'],
             reading=nums['reading'] or '', r_max=f"{nums['rs2']:.3f}", r_max_test=nums['rs2_test'], newest=c3(nums['newest_1h']), quoted=qtxt)
    return [W['T1'][labels[0]].format(**V), W['T2'][labels[1]].format(**V), W['T3'][labels[2]].format(**V), W['T4'].format(**V)]


def expect_contrast_sentences(cfg, cid, pre, size, counts, points, statement=True):
    """The contrast sentences from the plan templates: pre = [(quantity name, (mean, se, lo, hi))] for the three pre-specified
    quantities; size = (|a|, |b|); counts = (k_newest, n_newest, k_s2, n_s2, k_tests, n_tests); points = [(name, a, b, unit,
    diff unit)], the removal share in % with unit '%'. statement=False: the reported form without a direction."""
    W = cfg['contrasts']['wording']
    C = cfg['cells'][cid]
    mg = float(cfg['statistics']['margin_pp'])
    out = []
    for name, (mn, se, lo, hi) in pre:
        clause = W['margin_clause'] if (lo > -mg and hi < mg) else ''
        V = dict(change=C['change'], condition=C['text'], quantity=name, abs_mean=f'{abs(mn):.3f}', unit='pp', mean=s3(mn), lo90=s3(lo), hi90=s3(hi),
                 margin_clause=clause, verb='raised' if lo > 0 else 'lowered')
        if not statement:
            out.append(W['reported'].format(**V))
        elif lo > 0 or hi < 0:
            out.append(W['direction'].format(**dict(V, lo90=s3d(lo), hi90=s3d(hi))))
        else:
            out.append(W['not_shown'].format(**V))
    out.append(W['size_value'].format(condition=C['text'], a=f'{size[0]:.3f}', b=f'{size[1]:.3f}', difference=s3(size[0] - size[1])))
    out.append(W['values_only'].format(k_newest=counts[0], n_newest=counts[1], k_s2=counts[2], n_s2=counts[3], k_tests=counts[4], n_tests=counts[5]))
    for name, a, b, unit, du in points:
        if unit == '%':
            out.append(W['point_only'].format(quantity=name, condition=C['text'], a=rem_txt(a / 100), b=rem_txt(b / 100), unit=unit,
                                              difference=rem_diff(a, b), diff_unit=du))
        else:
            out.append(W['point_only'].format(quantity=name, condition=C['text'], a=f'{a:.3f}', b=f'{b:.3f}', unit=unit, difference=s3(a - b), diff_unit=du))
    return out


def indep_target_stats(task, cfg, headroom):
    """target statistics of a mapping from the PCMLike formulas (pcm_model), written again"""
    P, sess = task['P'], task['sess']
    gm_ = float(cfg['common']['device_params']['PCMLike']['g_max'])
    w = headroom * np.abs(P[sess == 0]).max()
    x = np.minimum(np.abs(P) / w, 1.0).ravel()
    xp, xm = np.minimum(np.maximum(P, 0) / w, 1.0).ravel(), np.minimum(np.maximum(-P, 0) / w, 1.0).ravel()
    xa = x[x > 0]
    psig = lambda y: (0.26348 + 1.9650 * y - 1.1731 * y ** 2) * (gm_ / 25.0)               # noqa: E731
    mu = np.clip(-0.0155 * np.log(np.maximum(x, 1e-7)) + 0.0244, 0.049, 0.1)
    sg_ = np.clip(-0.0125 * np.log(np.maximum(xa, 1e-7)) - 0.0059, 0.008, 0.045)
    rq = np.minimum(0.0088 / np.maximum(xa ** 0.65, 1e-3), 0.2)
    return dict(headroom=headroom, mean_target_rel=x.mean(), share_below_flat_boundary=(x < math.exp((0.0244 - 0.049) / 0.0155)).mean(),
                share_clipped=(np.abs(P).ravel() / w > 1 + 1e-9).mean(), weighted_mean_mu=(x * mu).sum() / x.sum(),
                relative_prog_sigma=psig(xa).sum() / (xa * gm_).sum(), relative_prog_sigma_pair=(psig(xp) + psig(xm)).sum() / (x * gm_).sum(),
                relative_read_q=(rq * xa).sum() / xa.sum(), weighted_sigma_nu=(xa * sg_).sum() / xa.sum(),
                flat_boundary_rel=math.exp((0.0244 - 0.049) / 0.0155), max_base_target_rel=x.reshape(P.shape)[sess == 0].max())


def expect_targets_line(tsi):
    return 'Targets (no random numbers): ' + '; '.join(
        f"headroom {t['headroom']:g}: mean {t['mean_target_rel']:.4f} g_max, {t['share_below_flat_boundary'] * 100:.1f} % below "
        f"{t['flat_boundary_rel']:.4f} g_max, clipped {t['share_clipped'] * 100:.2f} %, weighted mean exponent {t['weighted_mean_mu']:.5f}, "
        f"weighted exponent spread {t['weighted_sigma_nu']:.5f}, relative programming noise {t['relative_prog_sigma']:.4f} "
        f"(both devices {t['relative_prog_sigma_pair']:.4f}), relative read-noise coefficient {t['relative_read_q']:.4f}" for t in tsi)


def expect_contrast_lines(a, b, X, method, statement, margin=1.0):
    """the lines of one contrast block from independent numbers (X from indep_contrast_full)"""
    names = ('the H - S1 base accuracy at 1 h', 'newest-session S2 - Hs (signed)', 'the all-class accuracy of S2 at 1 h')
    parts = []
    for name, (_, t) in zip(names, X['pre']):
        d = 'UP' if t[2] > 0 else ('DOWN' if t[3] < 0 else 'NOT SHOWN')
        note = ', within the +-1 pp margin' if (t[2] > -margin and t[3] < margin) else ''
        parts.append(f'{name} {c3d(t)} {d}{note}' if statement else f'{name} {c3(t)}{note}')
    head = '  pre-specified at 1 h (a direction may be stated): ' if statement else '  at 1 h (reported data set: values and intervals only, no direction): '
    dn_ = X['dn']
    k = X['counts']
    return ['', f'Paired contrast {a} - {b} (same devices; {method}):', head + '; '.join(parts),
            f"  |newest-session S2 - Hs| at 1 h (values only): {X['size'][0]:.3f} against {X['size'][1]:.3f} pp, change {s3(X['size'][0] - X['size'][1])}",
            '  values, not a statement: newest-session S2 - Hs by offset ' + ', '.join(f'{o} {c3(t)}' for o, t in zip(dn_, X['ind']['newest'])) +
            f' ({k[0]} of {k[1]} other offsets exclude 0)',
            '  values, not a statement: all-class accuracy of S2 by offset ' + ', '.join(f'{o} {c3(t)}' for o, t in zip(dn_, X['ind']['s2'])) +
            f' ({k[2]} of {k[3]} other offsets exclude 0)',
            f'  values, not a statement: {k[4]} of {k[5]} per-test contrasts of S2 - Hs exclude 0',
            f"  point differences (no interval): r_max S2 - Hs {s3(X['points'][0][1] - X['points'][0][2])} pp, r_max S1 - H {s3(X['rs1'][0] - X['rs1'][1])} pp, "
            f"removal {rem_diff(X['points'][1][1], X['points'][1][2])} percentage points"]


def expect_labels_line(ics, statement_cells, reported, test=False):
    out = []
    for c, ic in ics.items():
        tag = 'reported' if (c not in statement_cells or reported) else ('would be a statement in a real run' if test else 'statement')
        lab = f"{c}: T1 {'PRESENT' if ic['SE1'] else 'NOT PRESENT'}, T2 {'REMOVED' if ic['SE2'] else 'NOT REMOVED'}, T3 {ic['verdict']}"
        lab += (f" ({ic['reading']})" if ic['reading'] else '') + f" {ic['inside']}/28 [{tag}]"
        out.append(lab)
    return 'Labels: ' + '; '.join(out)


def expect_atc_line(ics, counted):
    if not counted:
        return "'in all tested conditions' of part S: not judged (no counted cell on this data set)"
    failing = [c for c in counted if not (ics[c]['SE1'] and ics[c]['SE2'])]
    return f"'in all tested conditions' of part S kept with the cells {', '.join(counted)}: " + ('yes' if not failing else 'no (not at ' + ', '.join(failing) + ')')


def expect_wording(cfg, dataset, ics, cons_x, qind_q, labels_override=None):
    """the whole wording of a run from independent numbers. ics: cid -> indep_cell; cons_x: a -> indep_contrast_full;
    qind_q: cid -> [(label, newest mean at 1 h)]; labels_override: cid -> (SE1, SE2) to construct failing cases."""
    statement = dataset == cfg['statements']['statement_dataset']
    lab = {c: (labels_override or {}).get(c, (ics[c]['SE1'], ics[c]['SE2'])) for c in ics}
    cells_w = {}
    if statement:
        for c, ic in ics.items():
            cells_w[c] = expect_sentences(cfg, c, ('PRESENT' if lab[c][0] else 'NOT PRESENT', 'REMOVED' if lab[c][1] else 'NOT REMOVED', ic['verdict']),
                                          dict(g0=ic['g0'], removal=ic['removal'], inside=ic['inside'], reading=ic['reading'], rs2=ic['rs2'],
                                               rs2_test=ic['rs2_test'], newest_1h=ic['newest'][ic['j_dec']]), qind_q[c])
    cons_w = {a: expect_contrast_sentences(cfg, a, X['pre'], X['size'], X['counts'], X['points'], statement=statement and cfg['cells'][a]['role'] == 'statement')
              for a, X in cons_x.items()}
    failing = [c for c in ics if not (lab[c][0] and lab[c][1])]
    W = cfg['statements']['wording']['all_tested_conditions']
    atc_w = [W['false' if failing else 'true'].format(failing=', '.join(failing))] if statement else []
    return dict(cells=cells_w, contrasts=cons_w, all_tested_conditions=atc_w)


PRE_NAMES = ('the H - S1 base accuracy at 1 h (the recency bias)', 'S2 - Hs on the newest-session accuracy at 1 h (signed; negative = S2 below Hs)',
             'the all-class accuracy of S2 at 1 h')


def indep_contrast_full(ra, rb, ia, ib, dn, j_dec, K, tq):
    """all contrast numbers of a - b from the arrays: pre-specified triples, |newest| at 1 h, the counts and the point values"""
    ind = indep_contrast(ra, rb, j_dec, K, tq)
    P_ = m.POLICIES
    tests = []
    for met in Q1:
        for jj in range(len(dn)):
            da = (ra[met][:, 0, P_.index('S2'), jj] - ra[met][:, 0, P_.index('Hs'), jj]) * 100
            db = (rb[met][:, 0, P_.index('S2'), jj] - rb[met][:, 0, P_.index('Hs'), jj]) * 100
            tests.append(indep_paired(da - db, tq))
    ex = lambda t: t[2] > 0 or t[3] < 0                                    # noqa: E731
    other = [jj for jj in range(len(dn)) if jj != j_dec]
    return dict(pre=list(zip(PRE_NAMES, (ind['g0'], ind['newest'][j_dec], ind['s2'][j_dec]))),
                size=(abs(ia['newest'][j_dec][0]), abs(ib['newest'][j_dec][0])),
                counts=(sum(ex(ind['newest'][jj]) for jj in other), len(other), sum(ex(ind['s2'][jj]) for jj in other), len(other),
                        sum(ex(t) for t in tests), len(tests)),
                points=[('r_max of S2 - Hs', ia['rs2'], ib['rs2'], 'pp', 'pp'), ('The share of the bias removed', ia['removal'] * 100, ib['removal'] * 100, '%', 'percentage points')],
                tests=tests, ind=ind, dn=list(dn), rs1=(ia['rs1'], ib['rs1']))


def expect_rows(cols, j_dec, dn):
    """the summary rows from independent numbers: cols = [(column name, indep_cell numbers, mu_nom text)]"""
    rows = [('H - S1 base 1 h (SAME), pp', lambda n, mu: c3(n['g0'])), ('r_max S1 - H, pp', lambda n, mu: f"{n['rs1']:.3f}"),
            ('r_max S2 - Hs, pp', lambda n, mu: f"{n['rs2']:.3f} ({n['rs2_test']})"), ('share of the bias removed, %', lambda n, mu: rem_txt(n['removal'])),
            ('S2 - Hs tests inside +-1 pp', lambda n, mu: f"{n['inside']}/28 {n['reading'] or ''}".strip()),
            ('newest S2 - Hs 1 h, pp (signed)', lambda n, mu: c3(n['newest'][j_dec])), ('all-class accuracy S2 1 h, %', lambda n, mu: f"{n['s2_all']:.3f}"),
            ('mu_nom (OL1)', lambda n, mu: mu)]
    return [(name, [f(n, mu) for _, n, mu in cols]) for name, f in rows]


# ---------------------------------------------------------------- checks
def checks():
    cfg = plan()
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    wt, dts, dn, j_dec, K = env(cfg)
    model = model_of(cfg)
    CE = cfg['cells']
    H = float(CE['h1.25']['headroom'])
    DS = float(CE['d1.5']['drift_scale'])
    tq = float(cfg['statistics']['t_quantiles_df9']['0.95'])
    tmp = tempfile.mkdtemp(prefix='e38_selftest_')
    try:
        syn, ref, feats, hashes = small_inputs(tmp, cfg, cfg3)
        task = e12.build_task(feats['cifar100'], 'CL2N')
        P, sess = task['P'], task['sess']
        w_max = np.abs(P[sess == 0]).max()

        # 1 I compare program38 at headroom 1 with the frozen e2_sim.program
        ok = True
        for s in SEEDS_TEST[:2]:
            a, na = m.program38(model, task, s, 1.0)
            b, nb = es.program(model, task, s)
            ok = ok and all(np.array_equal(getattr(a, k), getattr(b, k)) for k in ('g_target', 'g_prog', 'nu', 'w_ref', 'scale')) and na == nb
        check('1 program38 with headroom 1 = e2_sim.program bit for bit', ok)

        # 2 I recompute the headroom mapping from its definition
        a, na = m.program38(model, task, 901, H)
        gt = indep_targets(P, w_max, H, model.g_max)
        zp = fs.rng_for(901, 1).standard_normal(gt.shape)
        zn = fs.rng_for(901, 2).standard_normal(gt.shape)
        gp = np.maximum(gt + model.prog_sigma(gt) * zp, 0.0)
        mu = indep_mu(gt, model.g_max)
        sig = np.clip(-0.0125 * np.log(np.maximum(gt / model.g_max, 1e-7)) - 0.0059, 0.008, 0.045)
        nu = np.abs(mu + sig * zn)
        base_max = a.g_target[:, sess == 0].max() / model.g_max
        ok2 = (np.allclose(a.g_target, gt, rtol=1e-13, atol=0) and np.allclose(a.g_prog, gp, rtol=1e-12, atol=1e-15)
               and np.allclose(a.nu, nu, rtol=1e-12, atol=1e-15) and abs(base_max * H - 1.0) <= 1e-12 and na == 0
               and abs(a.w_ref[0] / w_max - H) <= 1e-15 and a.g_target.max() <= model.g_max / H * (1 + 1e-12))
        Pc = P.copy()
        Pc[-1, 0] = 1.3 * w_max                              # I put one novel weight above 1.25 x the base maximum
        _, nc = m.program38(model, dict(task, P=Pc), 901, H)
        check('2 program38 with headroom 1.25 = independent targets, noise and exponents; largest base target at 0.8 g_max; clipping counted',
              ok2 and nc == 1, f'base max {base_max}, clipped {na}/{nc}')

        # 3 I compare the open-loop inputs with e3_sim and with my own formulas
        ok3 = all(np.array_equal(x, y) for x, y in zip(m.active_targets38(model, task, 1.0), e3s.active_targets(model, task)))
        ok3 = ok3 and m.weighted_mean_mu38(model, task, 1.0) == e3s.weighted_mean_mu(model, task)
        mu1 = round(e3s.weighted_mean_mu(model, task), 4)
        md = model_of(cfg, DS)
        for tm_ in (model, md):
            t1, t2 = m.open_loop_tables38(model, tm_, task, wt, dts, mu1, 1.0), e3s.open_loop_tables(model, tm_, task, wt, dts, mu1)
            ok3 = ok3 and all(np.array_equal(t1[n], t2[n]) for n in m.OPEN_LOOP)
        g_ind = np.minimum(np.abs(P) / (H * w_max), 1.0) * model.g_max
        mu_ind = float((g_ind * indep_mu(g_ind, model.g_max)).sum() / g_ind.sum())
        mu_h = m.weighted_mean_mu38(model, task, H)
        ok3b = abs(mu_h - mu_ind) <= 1e-13 and mu_h > e3s.weighted_mean_mu(model, task)
        at = m.active_targets38(model, task, H)
        ok3b = ok3b and all(np.allclose(at[s], g_ind[sess == s].ravel(), rtol=1e-13, atol=0) for s in range(K + 1))
        muh4 = round(mu_h, 4)
        th = m.open_loop_tables38(model, model, task, wt, dts, muh4, H)
        okt = True
        for jj, dt in enumerate(dts):
            for s in range(K + 1):
                age = wt[K] + dt - wt[s]
                gs = g_ind[sess == s].ravel()
                f = model.mean_drift_factor(gs, age)
                okt = okt and abs(th['OL1'][jj, s] / (((age + 20.0) / 20.0) ** muh4) - 1) <= 1e-13
                okt = okt and abs(th['OL2'][jj, s] / (gs.sum() / (gs * f).sum()) - 1) <= 1e-12 and th['OL2t'][jj, s] == th['OL2'][jj, s]
        rc = m.run_cell(task, model, SEEDS_TEST[:1], wt, dts, H, 1.0)
        okt = okt and rc[2] == round(mu_ind, 4) and all(np.array_equal(rc[1][n], th[n]) for n in m.OPEN_LOOP)
        check('3 targets, mean exponent and open-loop tables: headroom 1 = e3_sim bit for bit (nominal = or != true), headroom 1.25 = independent',
              ok3 and ok3b and okt, f'h1 {ok3}, h1.25 {ok3b}, tables {okt}, mu {e3s.weighted_mean_mu(model, task):.5f} -> {mu_h:.5f}')

        # 4 I compare run_cell with the frozen part-S pipeline and test the restoring of e3_sim.program
        ok4 = True
        for dsc in (1.0, DS):
            rA, olA, muA = m.run_cell(task, model, SEEDS_TEST[:3], wt, dts, 1.0, dsc)
            rB, olB, muB = frozen_cell(task, cfg, SEEDS_TEST[:3], dsc)
            ok4 = ok4 and all(np.array_equal(rA[k], rB[k], equal_nan=True) for k in rB) and muA == muB
            ok4 = ok4 and all(np.array_equal(olA[n], olB[n]) for n in m.OPEN_LOOP)
        ok4 = ok4 and e3s.program is m.E3S_PROGRAM and [c['seed'] for c in rA['programmed']] == SEEDS_TEST[:3]
        err = False
        try:
            m.simulate_last38(dict(task, sess=np.minimum(sess, 3)), model, [900], wt, dts, m.POLICIES[:9], H)
        except Exception:
            err = True
        ok4 = ok4 and err and e3s.program is m.E3S_PROGRAM
        nested = False
        try:
            with m.headroom_mapping(H, []):
                with m.headroom_mapping(H, []):
                    pass
        except RuntimeError:
            nested = True
        ok4 = ok4 and nested and e3s.program is m.E3S_PROGRAM
        check('4 run_cell with headroom 1 = the part-S pipeline of e3_sim bit for bit (drift_scale 1 and 1.5); mapping restored; nesting refused', ok4)

        # 5 I simulate S0, S1, H, S2 and Hs myself for the cells h1.25 and d1.5
        seeds5 = [903, 907]
        js = [0, j_dec, len(dts) - 1]
        worst, ok5 = 0.0, True
        for h, dsc in ((H, 1.0), (1.0, DS)):
            mm = model_of(cfg, dsc) if dsc != 1.0 else model
            r5 = m.simulate_last38(task, mm, seeds5, wt, dts, m.POLICIES[:9], h)
            for si, s in enumerate(seeds5):
                for (p, jj), (ab, an, anw) in indep_sim(task, mm, s, wt, dts, js, h).items():
                    pi = m.POLICIES.index(p)
                    got = (r5['acc_base'][si, 0, pi, jj], r5['acc_novel'][si, 0, pi, jj], r5['acc_sess'][si, 0, pi, jj, K])
                    worst = max(worst, max(abs(x - y) for x, y in zip(got, (ab, an, anw))))
            ok5 = ok5 and all(abs(c['w_ref'] / w_max - h) <= 1e-15 for c in r5['programmed'])
        check('5 simulate_last38 = an independent simulation of S0, S1, H, S2, Hs (IND) for h1.25 and d1.5', ok5 and worst <= 1e-12,
              f'largest difference {worst}')

        # 6 I recompute the record of a cell and test the thresholds at their boundaries
        cells = {}
        for cid, c in CE.items():
            res, ol, mu_ = m.run_cell(task, model, SEEDS_TEST, wt, dts, float(c['headroom']), float(c['drift_scale']))
            rec = m.cell_record(res, m.POLICIES, cfg3, dn, j_dec, K, ol=ol)
            rec['mu_nom'] = mu_
            cells[cid] = (res, ol, rec)
        r6, rec = cells['h1.25'][0], cells['h1.25'][2]
        P_ = m.POLICIES
        g = (r6['acc_base'][:, 1, P_.index('H'), j_dec] - r6['acc_base'][:, 1, P_.index('S1'), j_dec]) * 100
        gm, gse, glo, ghi = indep_paired(g, tq)
        se1 = gm >= 2.0 and gm > 2.0 * gse

        def rmax(r, a, b):
            best, tests = 0.0, []
            for met in ('acc_base', 'acc_novel', 'capture', 'to_younger'):
                for jj in range(len(dts)):
                    x = (r[met][:, 0, P_.index(a), jj] - r[met][:, 0, P_.index(b), jj]) * 100
                    mn, se, lo, hi = indep_paired(x, tq)
                    tests.append((lo > -1.0 and hi < 1.0))
                    best = max(best, abs(mn))
            return best, tests
        rs2, t2_ = rmax(r6, 'S2', 'Hs')
        rs1, _ = rmax(r6, 'S1', 'H')
        rem = 1 - rs2 / rs1
        nwd = (r6['acc_sess'][:, 0, P_.index('S2'), :, K] - r6['acc_sess'][:, 0, P_.index('Hs'), :, K]) * 100
        nwi = [indep_paired(nwd[:, jj], tq) for jj in range(len(dts))]
        ok6 = (abs(rec['g0']['mean'] - gm) < 1e-9 and abs(rec['g0']['lo90'] - glo) < 1e-9 and rec['SE1'] == se1
               and abs(rec['S2_Hs']['r_max'] - rs2) < 1e-9 and abs(rec['S1_H']['r_max'] - rs1) < 1e-9 and abs(rec['removal'] - rem) < 1e-12
               and rec['SE2'] == (rem >= 0.9) and rec['S2_Hs']['n_failing'] == sum(not t for t in t2_)
               and all(abs(rec['newest_S2_minus_Hs'][jj]['mean'] - nwi[jj][0]) < 1e-9 and abs(rec['newest_S2_minus_Hs'][jj]['hi90'] - nwi[jj][3]) < 1e-9
                       for jj in range(len(dts))))
        fake = {k: np.zeros((10, 2, len(P_), len(dts))) for k in m.METRICS}
        fake['acc_sess'] = np.zeros((10, 2, len(P_), len(dts), K + 1))
        fake['acc_base'][:, 1, P_.index('H'), j_dec] = 0.02 + np.linspace(-1e-6, 1e-6, 10)   # this is exactly 2 pp on average
        b1 = r3.g0_effect(fake, P_, cfg3, j_dec)['effect_present']
        fake['acc_base'][:, 1, P_.index('H'), j_dec] = 0.0199
        b2 = r3.g0_effect(fake, P_, cfg3, j_dec)['effect_present']
        fake['capture'][:, 0, P_.index('S1'), 0] = 0.10
        fake['capture'][:, 0, P_.index('S2'), 0] = 0.01
        pt = r3.sensitivity_point(fake, P_, cfg3, dn, j_dec)
        ok6b = b1 and not b2 and abs(pt['removal'] - 0.9) < 1e-12
        fake['capture'][:, 0, P_.index('S2'), 0] = 0.0101
        ok6b = ok6b and not r3.sensitivity_point(fake, P_, cfg3, dn, j_dec)['SE2']
        ic6 = indep_cell(r6, dn, j_dec, K, tq)
        ok6 = ok6 and all(abs(rec['newest_level_1h_IND'][p_] - ic6['newest_level'][p_]) < 1e-9 for p_ in ('S2', 'Hs'))
        ok6 = ok6 and abs(rec['levels_1h_IND']['S2']['acc_all'] - ic6['s2_all']) < 1e-9 and rec['S2_Hs']['r_max_test'] == ic6['rs2_test']
        ok6 = ok6 and rec['S2_Hs']['reading'] == ic6['reading'] and rec['S2_Hs']['verdict'] == ic6['verdict']
        check('6 cell_record = independent statistics (g0, SE1, 28 tests, r_max and its test, reading, removal, SE2, newest residual and levels); thresholds at their boundaries',
              ok6 and ok6b, f'record {ok6}, boundaries {ok6b}')

        # 6b paired contrasts: values of every field against independent recomputations
        ok6c, det = True, []
        icell = {cid: indep_cell(cells[cid][0], dn, j_dec, K, tq) for cid in CE}
        for a_, b_ in cfg['contrasts']['pairs']:
            ra, rb = cells[a_][0], cells[b_][0]
            con = m.paired_contrast(ra, rb, cfg3, dn, j_dec, K, cells[a_][2], cells[b_][2])
            X = indep_contrast_full(ra, rb, icell[a_], icell[b_], dn, j_dec, K, tq)
            ind = X['ind']
            close = lambda s_, t: all(abs(s_[k] - t[i]) < 1e-9 for i, k in enumerate(('mean', 'se', 'lo90', 'hi90')))  # noqa: E731
            ok_a = close(con['g0'], ind['g0']) and all(close(con['newest_S2_minus_Hs'][jj], ind['newest'][jj]) for jj in range(len(dts)))
            ok_a = ok_a and all(close(con['S2_acc_all'][jj], ind['s2'][jj]) for jj in range(len(dts)))
            ok_a = ok_a and close(con['newest_S2_minus_Hs_1h'], ind['newest'][j_dec]) and close(con['S2_acc_all_1h'], ind['s2'][j_dec])
            ok_a = ok_a and len(con['S2_minus_Hs_tests']) == 28 and all(close(t, x) for t, x in zip(con['S2_minus_Hs_tests'], X['tests']))
            ok_a = ok_a and [(t['metric'], t['offset']) for t in con['S2_minus_Hs_tests']] == [(mt, o) for mt in Q1 for o in dn]
            ok_a = ok_a and all(t['excludes_0'] == (t['lo90'] > 0 or t['hi90'] < 0) and 'direction' not in t
                                for t in con['S2_minus_Hs_tests'] + con['newest_S2_minus_Hs'] + con['S2_acc_all'])
            for key in ('g0', 'newest_S2_minus_Hs_1h', 'S2_acc_all_1h'):
                st_ = con[key]
                ok_a = ok_a and st_['direction'] == ('UP' if st_['lo90'] > 0 else 'DOWN' if st_['hi90'] < 0 else 'NOT SHOWN')
                ok_a = ok_a and st_['within_margin'] == (st_['lo90'] > -1.0 and st_['hi90'] < 1.0)
            vo = con['values_only']
            ok_a = ok_a and (vo['newest_other_offsets']['k'], vo['newest_other_offsets']['n'], vo['S2_acc_all_other_offsets']['k'],
                             vo['S2_acc_all_other_offsets']['n'], vo['S2_minus_Hs_tests']['k'], vo['S2_minus_Hs_tests']['n']) == X['counts']
            ok_a = ok_a and abs(con['newest_abs_1h']['a'] - X['size'][0]) < 1e-9 and abs(con['newest_abs_1h']['b'] - X['size'][1]) < 1e-9
            ok_a = ok_a and abs(con['newest_abs_1h']['difference'] - (X['size'][0] - X['size'][1])) < 1e-9 and con['newest_abs_1h']['interval'] is None
            for key, xa, xb in (('r_max_S2_minus_Hs', icell[a_]['rs2'], icell[b_]['rs2']), ('r_max_S1_minus_H', icell[a_]['rs1'], icell[b_]['rs1']),
                                ('removal_pct', icell[a_]['removal'] * 100, icell[b_]['removal'] * 100)):
                x = con[key]
                ok_a = ok_a and abs(x['a'] - xa) < 1e-9 and abs(x['b'] - xb) < 1e-9 and abs(x['difference'] - (xa - xb)) < 1e-9 and x['interval'] is None
            back = m.paired_contrast(rb, ra, cfg3, dn, j_dec, K, cells[b_][2], cells[a_][2])
            ok_a = ok_a and abs(back['g0']['mean'] + con['g0']['mean']) < 1e-12 and abs(back['g0']['hi90'] + con['g0']['lo90']) < 1e-9
            ok_a = ok_a and m.pairing_ok(ra, rb, CE[a_]['headroom'] == CE[b_]['headroom'])
            perm = list(range(9, -1, -1))
            rp = {k: (v[perm] if isinstance(v, np.ndarray) and v.shape[:1] == (10,) else v) for k, v in rb.items()}
            rp['programmed'] = [rb['programmed'][i] for i in perm]
            ok_a = ok_a and not m.pairing_ok(ra, rp, False)
            det.append(f'{a_}: {ok_a}')
            ok6c = ok6c and ok_a
        bad = dict(cells['default'][0], programmed=copy.deepcopy(cells['default'][0]['programmed']))
        bad['programmed'][2]['seed'], bad['programmed'][3]['seed'] = bad['programmed'][3]['seed'], bad['programmed'][2]['seed']
        ok6c = ok6c and not m.pairing_ok(cells['h1.25'][0], bad, False)                # the draws are the same, the seed order is not
        bad = dict(cells['default'][0], programmed=copy.deepcopy(cells['default'][0]['programmed']))
        bad['programmed'][4]['draws_sha256'] = '0' * 64
        ok6c = ok6c and not m.pairing_ok(cells['h1.25'][0], bad, False)
        bad = dict(cells['default'][0], programmed=copy.deepcopy(cells['default'][0]['programmed']))
        bad['programmed'][4]['g_prog_sha256'] = '0' * 64
        ok6c = ok6c and not m.pairing_ok(cells['d1.5'][0], bad, True) and m.pairing_ok(cells['h1.25'][0], bad, False)
        ok6c = ok6c and m.direction(dict(lo90=0.0, hi90=1.0)) == 'NOT SHOWN' and m.direction(dict(lo90=1e-12, hi90=1.0)) == 'UP'
        ok6c = ok6c and m.direction(dict(lo90=-1.0, hi90=0.0)) == 'NOT SHOWN' and m.direction(dict(lo90=-1.0, hi90=-1e-12)) == 'DOWN'
        ok6c = ok6c and m.within_margin(dict(lo90=-0.999, hi90=0.999), 1.0) and not m.within_margin(dict(lo90=-0.5, hi90=1.0), 1.0)
        ok6c = ok6c and not m.within_margin(dict(lo90=-1.0, hi90=0.5), 1.0)
        check('6b paired contrasts = independent recomputation of every field (pre-specified triples with direction and margin, values-only '
              'intervals without direction, the 28 per-test contrasts, counts, |newest|, point values); pairing check', ok6c, '; '.join(det))

        # 6c I feed constructed per-seed vectors through paired_contrast at the cases that separate the rules
        ok6d, det6 = True, []
        zero = lambda: dict(**{k: np.zeros((10, 2, len(P_), len(dts))) for k in m.METRICS}, acc_sess=np.zeros((10, 2, len(P_), len(dts), K + 1)))   # noqa: E731
        zv = np.array([-1.5, -1.0, -0.7, -0.3, 0.0, 0.1, 0.4, 0.6, 1.1, 1.3])
        zv = (zv - zv.mean()) / zv.std(ddof=1)                                  # I use a vector with mean 0 and SD 1

        def vec(mean, half90):
            return mean + zv * (half90 / tq) * math.sqrt(10)                    # per-seed values whose 90 % interval is mean +- half90
        t95 = float(cfg['statistics']['t_quantiles_df9']['0.975'])
        for label, mean, half, want_dir, want_in in (('90 % excludes 0, 95 % does not', 1.0, 0.95, 'UP', False),
                                                     ('inside the margin', -0.4, 0.3, 'DOWN', True),
                                                     ('|mean| < 1, crossing +1', 0.8, 0.3, 'UP', False),
                                                     ('not shown, inside the margin', 0.1, 0.5, 'NOT SHOWN', True)):
            ra, rb = zero(), zero()
            d = vec(mean, half)
            ra['acc_base'][:, 1, P_.index('H'), j_dec] = d / 100               # g0 of cell a: H - S1 = d pp
            ra['acc_sess'][:, 0, P_.index('S2'), j_dec, K] = d / 100           # newest S2 - Hs of cell a at 1 h: d pp
            ra['acc_all'][:, 0, P_.index('S2'), j_dec] = d / 100               # all-class accuracy of S2 of cell a at 1 h: d pp above cell b
            fr = lambda: dict(S2_Hs=dict(r_max=0.5), S1_H=dict(r_max=10.0), removal=0.95, newest_S2_minus_Hs=[dict(mean=0.0)] * len(dts))  # noqa: E731
            for dirs in (True, False):
                con = m.paired_contrast(ra, rb, cfg3, dn, j_dec, K, fr(), fr(), directions=dirs)
                for key in ('g0', 'newest_S2_minus_Hs_1h', 'S2_acc_all_1h'):
                    st_ = con[key]
                    lo95 = st_['mean'] - t95 * st_['se']
                    ok_ = abs(st_['mean'] - mean) < 1e-9 and abs(st_['hi90'] - (mean + half)) < 1e-9 and st_['within_margin'] == want_in
                    ok_ = ok_ and st_['direction'] == (want_dir if dirs else None)
                    if label.startswith('90 %'):
                        ok_ = ok_ and st_['lo90'] > 0 > lo95                     # the case separates the 90 % and the 95 % interval
                    ok6d = ok6d and ok_
                    if not ok_:
                        det6.append(f'{label} {key} dirs {dirs}')
                sent_ = m.contrast_sentences(con, cfg, 'h1.25', j_dec, statement=dirs)
                for qi, s_ in enumerate(sent_[:3]):
                    ok6d = ok6d and (('within the +-1 pp margin' in s_) == want_in)
                    ok6d = ok6d and (('raised' in s_ or 'lowered' in s_) == (dirs and want_dir != 'NOT SHOWN'))
                    ok6d = ok6d and (s_.startswith('Reported (no direction)') == (not dirs))
        check('6c paired_contrast on constructed per-seed vectors: 90 % against 95 % interval, the margin flag from the interval '
              '(not from |mean|), not shown inside the margin, no direction on a reported data set', ok6d, '; '.join(det6))

        # 7 labels, the cells counted in 'all tested conditions', miniImageNet
        ok7 = True
        for se1_, se2_ in ((True, True), (True, False), (False, True), (False, False)):
            for cid_bad in CE:
                sts = {cid: m.statements(cells[cid][2], cfg, 'cifar100', cid) for cid in CE}
                rr = copy.deepcopy(cells[cid_bad][2])
                rr['SE1'], rr['SE2'] = se1_, se2_
                sts[cid_bad] = m.statements(rr, cfg, 'cifar100', cid_bad)
                st = sts[cid_bad]
                ok7 = ok7 and st['T1'] == ('PRESENT' if se1_ else 'NOT PRESENT') and st['T2'] == ('REMOVED' if se2_ else 'NOT REMOVED')
                ok7 = ok7 and st['extends'] == (se1_ and se2_) and st['in_all_tested_conditions']
                ok7 = ok7 and st['counts_as_statement'] == (cid_bad != 'default')
                atc = m.all_tested_conditions(sts)
                want = all((se1_ and se2_) if c == cid_bad else (icell[c]['SE1'] and icell[c]['SE2']) for c in CE)
                ok7 = ok7 and atc['cells'] == ['default', 'h1.25', 'd1.5'] and atc['holds'] == want
                ok7 = ok7 and (cid_bad in atc['failing']) == (not (se1_ and se2_))
                st_m = m.statements(rr, cfg, 'mini_imagenet', cid_bad)
                ok7 = ok7 and not st_m['counts_as_statement'] and not st_m['in_all_tested_conditions'] and st_m['role'] == 'reported'
        for cid in CE:
            st = m.statements(cells[cid][2], cfg, 'cifar100', cid)
            ok7 = ok7 and st['T3'] == icell[cid]['verdict'] and st['T3_inside'] == icell[cid]['inside'] and st['T3_reading'] == icell[cid]['reading']
            ok7 = ok7 and st['T1'] == ('PRESENT' if icell[cid]['SE1'] else 'NOT PRESENT') and st['T2'] == ('REMOVED' if icell[cid]['SE2'] else 'NOT REMOVED')
            ok7 = ok7 and all(abs(t['mean'] - round(x[0], 4)) < 1e-12 and abs(t['hi90'] - round(x[3], 4)) < 1e-12 for t, x in zip(st['T4'], icell[cid]['newest']))
        for holds, failing in ((True, ''), (False, 'd1.5')):
            ok7 = ok7 and cfg['statements']['wording']['all_tested_conditions'][str(holds).lower()].format(failing=failing) != ''
        rr = copy.deepcopy(cells['h1.25'][2])
        rr['newest_S2_minus_Hs'][2] = dict(rr['newest_S2_minus_Hs'][2], mean=0.123456, lo90=-0.987654, hi90=1.234567)
        t4 = m.statements(rr, cfg, 'cifar100', 'h1.25')['T4'][2]
        ok7 = ok7 and (t4['mean'], t4['lo90'], t4['hi90']) == (0.1235, -0.9877, 1.2346)
        check('7 labels against independent numbers (T1-T3, T3_inside, reading, T4 to 4 decimals); all three cells counted in all tested conditions on CIFAR-100; '
              'paired control never a statement; miniImageNet never counted', ok7)

        # 7b every sentence, exactly, from independently computed values (the three cells, both contrasts, the quoted cells)
        ok7b, det7 = True, []
        A0 = type('A', (), dict(synthetic=syn, reference=ref))()
        files0 = m.input_files(cfg, A0, 'cifar100', True)
        qrecs = {gid: m.quoted_cell(gid, files0, cfg, cfg3, dn, j_dec, K) for gid in ('ref', 'd1.25', 'd2')}
        with np.load(files0['e3_S']) as z:
            qind = {gid: indep_cell({k: z[f'{gid}_{k}'] for k in m.KEYS}, dn, j_dec, K, tq) for gid in ('ref', 'd1.25', 'd2')}
        for cid in CE:
            st = m.statements(cells[cid][2], cfg, 'cifar100', cid)
            qs = [qrecs[g_] for g_ in CE[cid]['quoted']['cifar100']]
            got = m.sentences(st, cells[cid][2], qs, cfg, cid)
            ic = icell[cid]
            want = expect_sentences(cfg, cid, ('PRESENT' if ic['SE1'] else 'NOT PRESENT', 'REMOVED' if ic['SE2'] else 'NOT REMOVED', ic['verdict']),
                                    dict(g0=ic['g0'], removal=ic['removal'], inside=ic['inside'], reading=ic['reading'], rs2=ic['rs2'],
                                         rs2_test=ic['rs2_test'], newest_1h=ic['newest'][j_dec]),
                                    [(f'part-S cell {g_}', qind[g_]['newest'][j_dec][0]) for g_ in CE[cid]['quoted']['cifar100']])
            ok7b = ok7b and got == want
            det7.append(f'{cid} {got == want}')
        for a_, b_ in cfg['contrasts']['pairs']:
            con = m.paired_contrast(cells[a_][0], cells[b_][0], cfg3, dn, j_dec, K, cells[a_][2], cells[b_][2])
            X = indep_contrast_full(cells[a_][0], cells[b_][0], icell[a_], icell[b_], dn, j_dec, K, tq)
            got = m.contrast_sentences(con, cfg, a_, j_dec)
            want = expect_contrast_sentences(cfg, a_, X['pre'], X['size'], X['counts'], X['points'])
            ok7b = ok7b and got == want
            det7.append(f'{a_} - {b_} {got == want}')
            words = ('raised', 'lowered', 'increased', 'decreased', 'larger', 'smaller', 'UP', 'DOWN')
            ok7b = ok7b and not any(w in got[3] + got[4] for w in words)            # I require size_value and values_only to carry no direction or size word
        q_e2 = m.quoted_cell('e2', m.input_files(cfg, A0, 'mini_imagenet', True), cfg, cfg3, dn, j_dec, K)
        sm = m.sentences(m.statements(cells['h1.25'][2], cfg, 'cifar100', 'h1.25'), cells['h1.25'][2], [q_e2], cfg, 'h1.25')
        ok7b = ok7b and f"the E2 cell (device seeds 0-9) {s3(q_e2['newest_S2_minus_Hs'][j_dec]['mean'])} pp" in sm[3]
        check('7b every sentence equals an independent rebuild from the arrays (T1-T4 of the three cells, both contrasts, the quoted cells)',
              ok7b, '; '.join(det7))

        # 7c every branch of the wording, exactly (constructed labels and intervals)
        ok7c, bad7 = True, []
        base = cells['d1.5'][2]
        for se1_ in (True, False):
            for se2_ in (True, False):
                for verdict, nf, reading, removal in (('EQUIVALENT', 0, None, 0.95), ('NOT EQUIVALENT', 3, 'OVER-CORRECTION', 0.8996),
                                                      ('NOT EQUIVALENT', 5, 'RESIDUAL RECENCY', 0.90031)):
                    for cid in CE:
                        rr = copy.deepcopy(base)
                        rr['SE1'], rr['SE2'], rr['removal'] = se1_, se2_, removal
                        rr['S2_Hs'].update(verdict=verdict, n_failing=nf, reading=reading)
                        st = m.statements(rr, cfg, 'cifar100', cid)
                        g, nw = rr['g0'], rr['newest_S2_minus_Hs'][j_dec]
                        want = expect_sentences(cfg, cid, ('PRESENT' if se1_ else 'NOT PRESENT', 'REMOVED' if se2_ else 'NOT REMOVED', verdict),
                                                dict(g0=(g['mean'], g['se'], g['lo90'], g['hi90']), removal=removal, inside=28 - nf, reading=reading,
                                                     rs2=rr['S2_Hs']['r_max'], rs2_test=rr['S2_Hs']['r_max_test'], newest_1h=(nw['mean'], nw['se'], nw['lo90'], nw['hi90'])),
                                                [('part-S cell ref', 0.1234), ('the E2 cell', -2.5)])
                        fq = [dict(id='ref', newest_S2_minus_Hs=[dict(mean=0.1234)] * len(dn)), dict(id='e2', newest_S2_minus_Hs=[dict(mean=-2.5)] * len(dn))]
                        got7 = m.sentences(st, rr, fq, cfg, cid)
                        if got7 != want and not bad7:
                            bad7.append(str([(x, y) for x, y in zip(got7, want) if x != y][:1]))
                        ok7c = ok7c and got7 == want
        ok7c = ok7c and m.removal_text(0.8996) == '89.96' and m.removal_text(0.9) == '90.00' and m.removal_text(0.97) == '97.0' and m.removal_text(0.8994) == '89.9'
        ok7c = ok7c and m.removal_text(0.899996) == '89.999' and m.removal_text(0.899951) == '89.995' and m.removal_text(0.8999) == '89.99'
        ok7c = ok7c and m.sg(-0.0001) == '0.000' and m.sg(0.0004) == '0.000' and m.sg(-0.0006) == '-0.001' and m.sg(-0.04, 1) == '0.0' and m.ci3(dict(mean=-0.0, lo90=-0.0002, hi90=0.2)) == '0.000 [0.000, +0.200]'
        con0 = m.paired_contrast(cells['h1.25'][0], cells['default'][0], cfg3, dn, j_dec, K, cells['h1.25'][2], cells['default'][2])
        cases = [(0.4, 0.1, 0.7), (1.6, 0.9, 2.3), (-0.3, -0.6, -0.05), (-2.0, -3.1, -0.9), (0.1, -0.2, 0.4), (-0.4, -1.2, 0.3), (0.8, 0.5, 1.1),
                 (-0.0002, -0.3, 0.3), (0.052, 0.0003, 0.1), (-0.05, -0.1, -0.0003)]
        for k_, statement in [(k, True) for k in range(len(cases))] + [(k, False) for k in range(len(cases))]:
            con = copy.deepcopy(con0)
            pre = []
            for qi, key in enumerate(('g0', 'newest_S2_minus_Hs_1h', 'S2_acc_all_1h')):
                mn, lo, hi = cases[(k_ + qi) % len(cases)]
                own_dir = ('UP' if lo > 0 else 'DOWN' if hi < 0 else 'NOT SHOWN') if statement else None     # my own rule, not m.direction
                con[key].update(mean=mn, lo90=lo, hi90=hi, direction=own_dir, within_margin=bool(lo > -1.0 and hi < 1.0))
                pre.append((PRE_NAMES[qi], (mn, 0.0, lo, hi)))
            con['newest_abs_1h'].update(a=1.25 + k_, b=0.5, difference=0.75 + k_)
            vo = con['values_only']
            vo['newest_other_offsets']['k'], vo['S2_acc_all_other_offsets']['k'], vo['S2_minus_Hs_tests']['k'] = k_, 6 - k_, 3 * k_
            for key in ('r_max_S2_minus_Hs', 'removal_pct'):
                con[key].update(a=0.5 + k_, b=0.25, difference=0.25 + k_)
            want = expect_contrast_sentences(cfg, 'h1.25', pre, (1.25 + k_, 0.5), (k_, 6, 6 - k_, 6, 3 * k_, 28),
                                             [('r_max of S2 - Hs', 0.5 + k_, 0.25, 'pp', 'pp'), ('The share of the bias removed', 0.5 + k_, 0.25, '%', 'percentage points')],
                                             statement=statement)
            got7 = m.contrast_sentences(con, cfg, 'h1.25', j_dec, statement=statement)
            if got7 != want and not bad7:
                bad7.append(str([(x, y) for x, y in zip(got7, want) if x != y][:1]))
            ok7c = ok7c and got7 == want
        ok7c = ok7c and 'within the +-1 pp margin' in cfg['contrasts']['wording']['margin_clause']
        ok7c = ok7c and m.sgd(0.0003) == '+0.000' and m.sgd(-0.0003) == '-0.000' and m.sgd(0.0) == '0.000' and m.sgd(0.0123) == '+0.012'
        con = copy.deepcopy(con0)                                  # I put a lower bound of +0.0003 on g0 and an upper bound of -0.0003 on S2
        con['g0'].update(mean=0.052, lo90=0.0003, hi90=0.1, direction='UP', within_margin=True)
        con['S2_acc_all_1h'].update(mean=-0.05, lo90=-0.1, hi90=-0.0003, direction='DOWN', within_margin=True)
        sc = m.contrast_sentences(con, cfg, 'h1.25', j_dec)
        ok7c = ok7c and '(paired difference +0.052 [+0.000, +0.100] pp' in sc[0] and '(paired difference -0.050 [-0.100, -0.000] pp' in sc[2]
        pl = m.contrast_lines('h1.25', 'default', con, True)[2]
        ok7c = ok7c and '+0.052 [+0.000, +0.100] UP' in pl and '-0.050 [-0.100, -0.000] DOWN' in pl
        ok7c = ok7c and '+0.000' not in m.contrast_lines('h1.25', 'default', con, False)[2]        # the reported line keeps the plain format
        for a_pct, b_pct, ta, tb, td in ((89.997, 90.02, '89.997', '90.02', '-0.023'), (98.04, 98.16, '98.0', '98.2', '-0.2'), (90.02, 89.97, '90.02', '89.97', '+0.05')):
            con = copy.deepcopy(con0)
            con['removal_pct'].update(a=a_pct, b=b_pct, difference=a_pct - b_pct)
            want_s = cfg['contrasts']['wording']['point_only'].format(quantity='The share of the bias removed', condition=CE['h1.25']['text'], a=ta, b=tb,
                                                                       unit='%', difference=td, diff_unit='percentage points')
            ok7c = ok7c and m.contrast_sentences(con, cfg, 'h1.25', j_dec)[-1] == want_s and rem_diff(a_pct, b_pct) == td
            ok7c = ok7c and m.contrast_lines('h1.25', 'default', con, True)[-1].endswith(f'removal {td} percentage points')
            rr = copy.deepcopy(cells['h1.25'][2])
            rr['removal'] = a_pct / 100
            row = [v for n_, v in m.summary_rows([('h1.25', rr)], j_dec) if n_ == 'share of the bias removed, %'][0]
            ok7c = ok7c and row == [ta] and rem_txt(a_pct / 100) == ta
        check('7c every wording branch exactly (labels, removal near 90 %, signed zero, quote labels; direction up / down and not shown inside '
              'and outside the margin, the reported form)', ok7c, '; '.join(bad7))

        # 7d I test wording() as a whole: CIFAR-100 with all tested conditions holding and failing at each cell, and miniImageNet
        ok7d, det7d = True, []
        cons_c = {a_: m.paired_contrast(cells[a_][0], cells[b_][0], cfg3, dn, j_dec, K, cells[a_][2], cells[b_][2]) for a_, b_ in cfg['contrasts']['pairs']}
        cons_x = {a_: indep_contrast_full(cells[a_][0], cells[b_][0], icell[a_], icell[b_], dn, j_dec, K, tq) for a_, b_ in cfg['contrasts']['pairs']}
        qq = {cid: [qrecs[g_] for g_ in CE[cid]['quoted']['cifar100']] for cid in CE}
        quotes_c = {g_: qrecs[g_] for g_ in ('ref', 'd1.25', 'd2')}
        qind_q = {cid: [(f'part-S cell {g_}', qind[g_]['newest'][j_dec][0]) for g_ in CE[cid]['quoted']['cifar100']] for cid in CE}
        for fail in [None] + list(CE):
            recs_ = {cid: copy.deepcopy(cells[cid][2]) for cid in CE}
            over = {}
            if fail is not None:
                recs_[fail]['SE2'] = False
                over[fail] = (icell[fail]['SE1'], False)
            sts_ = {cid: m.statements(recs_[cid], cfg, 'cifar100', cid) for cid in CE}
            atc_ = m.all_tested_conditions(sts_)
            got = m.wording(cfg, 'cifar100', sts_, recs_, quotes_c, {f'{a_} - default': cons_c[a_] for a_ in cons_c}, atc_, j_dec)
            want = expect_wording(cfg, 'cifar100', icell, cons_x, qind_q, labels_override=over)
            ok7d = ok7d and got == want
            ic_f = {c: dict(icell[c], SE2=False) if c == fail else icell[c] for c in CE}       # I build the labels of this case myself
            ok7d = ok7d and m.atc_line(atc_) == expect_atc_line(ic_f, list(CE))                 # the text line of all tested conditions
            ok7d = ok7d and m.labels_line(sts_) == expect_labels_line(ic_f, [c for c in CE if CE[c]['role'] == 'statement'], False)
            ok7d = ok7d and m.labels_line(sts_, True) == expect_labels_line(ic_f, [c for c in CE if CE[c]['role'] == 'statement'], False, test=True)
            ok7d = ok7d and '[statement]' not in m.labels_line(sts_, True)
            ok7d = ok7d and (fail is None or m.atc_line(atc_).endswith(f'no (not at {fail})'))
            det7d.append(f'fail {fail}: {got == want}')
        icm = {cid: dict(icell[cid]) for cid in CE}
        cons_m = {a_: m.paired_contrast(cells[a_][0], cells[b_][0], cfg3, dn, j_dec, K, cells[a_][2], cells[b_][2], directions=False) for a_, b_ in cfg['contrasts']['pairs']}
        sts_m = {cid: m.statements(cells[cid][2], cfg, 'mini_imagenet', cid) for cid in CE}
        got = m.wording(cfg, 'mini_imagenet', sts_m, {c: cells[c][2] for c in CE}, {}, {f'{a_} - default': cons_m[a_] for a_ in cons_m},
                        m.all_tested_conditions(sts_m), j_dec)
        want = expect_wording(cfg, 'mini_imagenet', icm, cons_x, {c: [] for c in CE})
        ok7d = ok7d and got == want and not got['cells'] and not got['all_tested_conditions']
        ok7d = ok7d and m.atc_line(m.all_tested_conditions(sts_m)) == expect_atc_line(icm, [])
        ok7d = ok7d and not any(w in x for v in got['contrasts'].values() for x in v for w in ('raised', 'lowered'))
        det7d.append(f'mini_imagenet: {got == want}')
        check('7d wording(), the labels line and the all-tested-conditions line = the independent rebuild (CIFAR-100: all tested conditions '
              'holding and failing at each cell; miniImageNet: reported forms only, no direction word, not judged)', ok7d, '; '.join(det7d))

        # 8 I construct a failure for every identity
        r8 = cells['h1.25'][0]
        good = m.identities(r8, H, 1.0, rec) == [] and m.identities(cells['d1.5'][0], 1.0, DS, dict(cells['d1.5'][2], ol2_equals_ol2t=False)) == []
        ok8 = good
        for change, want in (('clip', 'targets clipped'), ('base', 'largest base target'), ('s0s1', 'S0 and S1'), ('ol2', 'OL2 differs')):
            rr, cc = copy.deepcopy(rec), dict(r8, programmed=copy.deepcopy(r8['programmed']))
            if change == 'clip':
                cc['programmed'][3]['n_clipped'] = 1
            elif change == 'base':
                cc['programmed'][0]['max_base_target_rel'] = 1.0
            elif change == 's0s1':
                rr['s0_s1_mismatch'] = 1
            else:
                rr['ol2_equals_ol2t'] = False
            ok8 = ok8 and any(want in b for b in m.identities(cc, H, 1.0, rr))
        check('8 identities: every constructed failure detected, the runs pass, OL2 != OL2t allowed at drift_scale 1.5', ok8)

        # 9 I run the regressions on synthetic references and on changed copies of them
        dep = cfg['depends_on']
        A = type('A', (), dict(synthetic=syn, reference=ref))()
        files, files_m = m.input_files(cfg, A, 'cifar100', True), m.input_files(cfg, A, 'mini_imagenet', True)
        regs = list(cfg['common']['seeds_code_test_regression'])
        rows = [SEEDS_TEST.index(s) for s in regs]
        tm = e12.build_task(feats['mini_imagenet'], 'CL2N')
        hc = hashes['cifar100']
        gs = [m.regression_partS(gid, dsc, task, model, regs, rows, wt, dts, files, hc, dep) for gid, dsc in PART_S_CELLS]
        gs.append(m.regression_R2(task, model, regs, rows, wt, dts, files, hc, dep))
        gs.append(m.regression_R2(tm, model, regs, rows, wt, dts, files_m, hashes['mini_imagenet'], dep))
        good9 = all(g_['ok'] for g_ in gs)
        caught = []
        bad_dir = os.path.join(tmp, 'ref_bad')
        shutil.copytree(ref, bad_dir)
        fb = dict(files, e3_S=os.path.join(bad_dir, 'e3_cifar100_S.npz'), e3_decision=os.path.join(bad_dir, 'E3_decision_cifar100.json'),
                  e2=os.path.join(bad_dir, 'e2_cifar100_CL2N_PCMLike.npz'), e2_gain=os.path.join(bad_dir, 'e2_cifar100_CL2N_PCMLike.npz'))

        def tamper(key, fn):
            """the clean reference file of `key` with one change, written into bad_dir (every change starts from the clean file)"""
            with np.load(files[key]) as z:
                a_ = {k: z[k].copy() for k in z.files}
            fn(a_)
            np.savez_compressed(fb[key], **a_)

        def bump(name, idx, rel=None, add=None):
            def f(a_):
                a_[name][idx] = a_[name][idx] * (1 + rel) if rel is not None else a_[name][idx] + add
            return f

        def other_features(a_):
            meta = json.loads(str(a_['meta_json']))
            meta['features_sha256'] = hashes['mini_imagenet']
            a_['meta_json'] = np.array(json.dumps(meta))
        for gid, dsc, fn in (('ref', 1.0, bump('ref_acc_sess', (9, 0, 2, 3, 8), add=0.01)), ('ref', 1.0, bump('ref_table_OL2', (3, 4), rel=1e-15)),
                             ('ref', 1.0, bump('ref_gain_group', (0, 2, 3), rel=1e-15)), ('d2', 2.0, bump('d2_capture', (0, 1, 10, 5), add=0.01)),
                             ('d2', 2.0, bump('d2_table_OL2t', (2, 7), rel=1e-15)), ('d1.25', 1.25, bump('d1.25_gain_group', (9, 6, 1), rel=1e-15))):
            tamper('e3_S', fn)
            caught.append(not m.regression_partS(gid, dsc, task, model, regs, rows, wt, dts, fb, hc, dep)['ok'])
        shutil.copy(files['e3_S'], fb['e3_S'])
        caught.append(not m.regression_partS('ref', 1.0, task, model, regs, [1, 8], wt, dts, files, hc, dep)['ok'])
        caught.append(not m.regression_partS('d2', 1.25, task, model, regs, rows, wt, dts, files, hc, dep)['ok'])     # I run d2 with the wrong drift_scale
        D = e3sim.load_json(files['e3_decision'])
        [p for p in D['results']['S'] if p['id'] == 'd2'][0]['spec'] = {'drift_scale': 1.25}
        with open(fb['e3_decision'], 'w', encoding='utf-8') as f:
            json.dump(D, f)
        caught.append(not m.regression_partS('d2', 2.0, task, model, regs, rows, wt, dts, fb, hc, dep)['ok'])      # here the decision file names another drift_scale
        D = e3sim.load_json(files['e3_decision'])
        D['config_sha256'] = '0' * 64
        with open(fb['e3_decision'], 'w', encoding='utf-8') as f:
            json.dump(D, f)
        caught.append(not m.regression_partS('ref', 1.0, task, model, regs, rows, wt, dts, fb, hc, dep)['ok'])
        for fn in (bump('capture', (0, 1, 9, K, 6), add=0.001), bump('gain_group', (9, K, 2, 3), rel=1e-15), other_features):
            tamper('e2', fn)
            caught.append(not m.regression_R2(task, model, regs, rows, wt, dts, fb, hc, dep)['ok'])
        caught.append(not m.regression_R2(task, model, regs, [1, 8], wt, dts, files, hc, dep)['ok'])
        tamper('e2', bump('capture', (0, 1, 9, K, 6), add=0.001))
        check('9 regressions R1, R2, R3 pass on synthetic references of the frozen engines and fail on one changed value, other rows, '
              'another drift_scale, another plan, other features', good9 and all(caught), f'pass {[g_["ok"] for g_ in gs]}, caught {caught}')

        # 9b quoted cells
        okq = True
        for gid, _ in PART_S_CELLS:
            q = m.quoted_cell(gid, files, cfg, cfg3, dn, j_dec, K)
            pub = [p for p in e3sim.load_json(files['e3_decision'])['results']['S'] if p['id'] == gid][0]
            okq = okq and q['g0']['mean'] == pub['g0']['mean'] and q['id'] == gid and q['device_seeds'] == SEEDS_TEST and q['mu_nom'] == pub['mu_nom']
        qm_ = m.quoted_cell('e2', files_m, cfg, cfg3, dn, j_dec, K)
        okq = okq and qm_['policies'] == m.E2_POLICIES
        for gid, field in (('ref', 'g0'), ('d2', 'g0'), ('ref', 'SE2'), ('d1.25', 'SE1')):
            D2 = e3sim.load_json(files['e3_decision'])
            pub_ = [p for p in D2['results']['S'] if p['id'] == gid][0]
            if field == 'g0':
                pub_['g0']['mean'] += 0.01
            else:
                pub_[field] = not pub_[field]
            with open(fb['e3_decision'], 'w', encoding='utf-8') as f:
                json.dump(D2, f)
            try:
                m.quoted_cell(gid, dict(files, e3_decision=fb['e3_decision']), cfg, cfg3, dn, j_dec, K)
                okq = False
            except SystemExit as e:
                okq = okq and f'cell {gid}' in str(e)
        for gid in ('ref', 'd1.25', 'd2'):
            kq = cfg['known_before_freezing']['quoted_cells']['cifar100'][gid]
            fq = dict(id=gid, g0=dict(mean=kq['g0_H_minus_S1_base_1h']['mean']), S1_H=dict(r_max=kq['r_max_S1_minus_H']),
                      S2_Hs=dict(r_max=kq['r_max_S2_minus_Hs'], n_failing=28 - kq['S2_minus_Hs_inside']), removal=kq['removal_pct'] / 100,
                      newest_S2_minus_Hs=[dict(mean=kq['newest_S2_minus_Hs_1h']['mean']) if jj == j_dec else None for jj in range(len(dts))])
            okq = okq and m.quote_against_plan(fq, cfg, 'cifar100', j_dec) == []
            for name, change in (('g0', lambda f: f['g0'].update(mean=f['g0']['mean'] + 0.01)),
                                 ('r_max S1 - H', lambda f: f['S1_H'].update(r_max=f['S1_H']['r_max'] + 0.001)),
                                 ('r_max S2 - Hs', lambda f: f['S2_Hs'].update(r_max=f['S2_Hs']['r_max'] + 0.001)),
                                 ('removal', lambda f: f.update(removal=f['removal'] + 0.001)),
                                 ('newest 1 h', lambda f: f['newest_S2_minus_Hs'][j_dec].update(mean=f['newest_S2_minus_Hs'][j_dec]['mean'] + 0.01)),
                                 ('T3 inside', lambda f: f['S2_Hs'].update(n_failing=f['S2_Hs']['n_failing'] + 1))):
                f2 = copy.deepcopy(fq)
                change(f2)
                okq = okq and m.quote_against_plan(f2, cfg, 'cifar100', j_dec) == [name]
        check('9b quoted cells ref, d1.25, d2, E2 = decision file (else stop); each of the six compared fields changed in turn is caught', okq)

        # 10 I test every refusal, and I spy on the arguments of pairing_ok and identities inside main()
        h = e3sim.canonical_sha256(cfg)
        res_dir = os.path.join(tmp, 'res')
        rs = []
        sa = ['--synthetic', syn, '--reference', ref, '--results_dir', res_dir]
        _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h, '--results_dir', res_dir], no_features=True)
        rs.append(('DRAFT, before any feature is read', bool(e and 'DRAFT' in e) if str(cfg['frozen']).startswith('DRAFT') else True))
        _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', '0' * 64, '--results_dir', res_dir], no_features=True)
        rs.append(('wrong plan hash', bool(e and 'not the one given' in e)))
        for name, change, want in (('pinned code changed', {'depends_on|code_sha256_lf|e3_sens/e3_sim.py': '0' * 64}, 'code files differ'),
                                   ('margin not that of e3_config.json', {'statistics|margin_pp': 0.5}, 'differs from e3_config.json'),
                                   ('contrast not against default', {'contrasts|pairs': [['h1.25', 'd1.5'], ['d1.5', 'default']]}, 'against the default cell'),
                                   ('paired control not the E2 setting', {'cells|default|drift_scale': 1.5}, 'paired control'),
                                   ('quoted cell not a part-S drift cell', {'cells|d1.5|quoted|cifar100': ['d1.25', 'i30']}, 'not a drift_scale cell'),
                                   ('plan seeds overlap the code-test seeds', {'common|seeds': [900] + cfg['common']['seeds'][1:]}, 'overlap'),
                                   ('code test outside the seeds 900-909', {'common|seeds_code_test': list(range(890, 900)), 'common|seeds_code_test_regression': [890, 899]}, '900-909 only')):
            pdir = os.path.join(tmp, 'plan_' + name.replace(' ', '_'))
            _, hp = plan_copy(cfg, pdir, **change)
            _, e = call_main(pdir, ['--dataset', 'cifar100', '--plan_sha256', hp] + sa, no_features=True)
            rs.append((name, bool(e and want in e)))
        _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h, '--synthetic', syn, '--results_dir', res_dir], no_features=True)
        rs.append(('code test without references', bool(e and 'needs --synthetic and --reference' in e)))
        pdir = os.path.join(tmp, 'plan_pinned')
        _, hp = plan_copy(cfg, pdir, **{'features|mini_imagenet|sha256_of_arrays': hashes['cifar100']})
        _, e = call_main(pdir, ['--dataset', 'mini_imagenet', '--plan_sha256', hp] + sa)
        rs.append(('real (pinned) features in a code test', bool(e and 'must not use the real feature files' in e)))
        os.makedirs(res_dir, exist_ok=True)
        open(os.path.join(res_dir, 'E38_cifar100_synthetic.json'), 'w').close()
        _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h] + sa, no_features=True)
        rs.append(('outputs already written', bool(e and 'already written' in e)))
        os.remove(os.path.join(res_dir, 'E38_cifar100_synthetic.json'))
        _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h, '--synthetic', syn, '--reference', bad_dir, '--results_dir', res_dir])
        rs.append(('failed regression writes nothing', bool(e and 'regression check failed' in e) and not os.listdir(res_dir)))
        old_pair = m.pairing_ok
        m.pairing_ok = lambda *a: False
        try:
            _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h] + sa)
        finally:
            m.pairing_ok = old_pair
        rs.append(('unpaired cells stop the run and write nothing', bool(e and 'are not paired' in e) and not os.listdir(res_dir)))
        spy_p, spy_i = [], []
        old_p, old_i = m.pairing_ok, m.identities

        def p_spy(ra, rb, same_mapping):
            spy_p.append(bool(same_mapping))
            return old_p(ra, rb, same_mapping)

        def i_spy(res, headroom, drift_scale, rec):
            spy_i.append((float(headroom), float(drift_scale), float(rec['headroom']), float(rec['drift_scale'])))
            return old_i(res, headroom, drift_scale, rec)
        m.pairing_ok, m.identities = p_spy, i_spy
        try:
            _, e = call_main(HERE, ['--dataset', 'cifar100', '--plan_sha256', h, '--synthetic', syn, '--reference', ref, '--results_dir', os.path.join(tmp, 'spy')])
        finally:
            m.pairing_ok, m.identities = old_p, old_i
        want_i = [(float(c['headroom']), float(c['drift_scale'])) * 2 for c in CE.values()]
        want_p = [CE[a_]['headroom'] == CE[b_]['headroom'] for a_, b_ in cfg['contrasts']['pairs']]
        rs.append(('main passes each cell its own headroom and drift_scale and the right same_mapping flag', e is None and spy_i == want_i and spy_p == want_p == [False, True]))
        check('10 refusals and the arguments inside main(): ' + ', '.join(n for n, _ in rs), all(ok for _, ok in rs), str([n for n, ok in rs if not ok]))

        # 11 I run main() end to end on synthetic features and rebuild every number and line of its outputs
        out = os.path.join(tmp, 'out')
        ok11, det = True, []
        for ds in ('cifar100', 'mini_imagenet'):
            R, e = call_main(HERE, ['--dataset', ds, '--plan_sha256', h, '--synthetic', syn, '--reference', ref, '--results_dir', out])
            if e:
                ok11, det = False, det + [f'{ds}: {e}']
                continue
            outs = m.outputs_of(out, ds, '_synthetic')
            ok11 = ok11 and all(os.path.exists(f) for f in outs)
            J = e3sim.load_json(outs[1])
            t = e12.build_task(feats[ds], 'CL2N')
            saved = {}
            with np.load(outs[0]) as z:
                for cid, c in CE.items():
                    sv = {k: z[f'{cid}_{k}'] for k in m.KEYS + ['gain_group']}
                    tabs = {n: z[f'{cid}_table_{n}'] for n in m.OPEN_LOOP}
                    dr, olr, mur = m.run_cell(t, model, SEEDS_TEST, wt, dts, float(c['headroom']), float(c['drift_scale']))
                    same = all(np.array_equal(sv[k], dr[k], equal_nan=True) for k in sv) and all(np.array_equal(tabs[n], olr[n]) for n in m.OPEN_LOOP)
                    rs_ = m.cell_record(sv, m.POLICIES, cfg3, dn, j_dec, K, ol=tabs)
                    num = (abs(J['cells'][cid]['g0']['mean'] - rs_['g0']['mean']) < 1e-12 and abs(J['cells'][cid]['removal'] - rs_['removal']) < 1e-12
                           and J['statements'][cid]['T1'] == ('PRESENT' if rs_['SE1'] else 'NOT PRESENT') and J['cells'][cid]['mu_nom'] == mur)
                    ok11 = ok11 and same and num
                    saved[cid] = sv
                    det.append(f'{ds} {cid}: arrays {same}, record {num}')
            statement = ds == cfg['statements']['statement_dataset']
            ins0 = {cid: indep_cell(saved[cid], dn, j_dec, K, tq) for cid in CE}
            for a_, b_ in cfg['contrasts']['pairs']:
                X = indep_contrast_full(saved[a_], saved[b_], ins0[a_], ins0[b_], dn, j_dec, K, tq)
                cj = J['contrasts'][f'{a_} - {b_}']
                cl = lambda s_, t: all(abs(s_[k] - t[i]) < 1e-9 for i, k in enumerate(('mean', 'se', 'lo90', 'hi90')))  # noqa: E731
                okc = all(cl(cj[k], tt) for k, (_, tt) in zip(('g0', 'newest_S2_minus_Hs_1h', 'S2_acc_all_1h'), X['pre']))
                for k, (_, tt) in zip(('g0', 'newest_S2_minus_Hs_1h', 'S2_acc_all_1h'), X['pre']):
                    okc = okc and cj[k]['direction'] == (('UP' if tt[2] > 0 else 'DOWN' if tt[3] < 0 else 'NOT SHOWN') if statement else None)
                    okc = okc and cj[k]['within_margin'] == (tt[2] > -1.0 and tt[3] < 1.0)
                okc = okc and all(cl(cj['newest_S2_minus_Hs'][jj], X['ind']['newest'][jj]) and cl(cj['S2_acc_all'][jj], X['ind']['s2'][jj]) for jj in range(len(dn)))
                okc = okc and all(cl(t, x) and t['excludes_0'] == (x[2] > 0 or x[3] < 0) for t, x in zip(cj['S2_minus_Hs_tests'], X['tests']))
                vo = cj['values_only']
                okc = okc and (vo['newest_other_offsets']['k'], vo['newest_other_offsets']['n'], vo['S2_acc_all_other_offsets']['k'],
                               vo['S2_acc_all_other_offsets']['n'], vo['S2_minus_Hs_tests']['k'], vo['S2_minus_Hs_tests']['n']) == X['counts']
                okc = okc and abs(cj['newest_abs_1h']['a'] - X['size'][0]) < 1e-9 and abs(cj['newest_abs_1h']['b'] - X['size'][1]) < 1e-9
                for key, xa, xb in (('r_max_S2_minus_Hs', ins0[a_]['rs2'], ins0[b_]['rs2']), ('r_max_S1_minus_H', ins0[a_]['rs1'], ins0[b_]['rs1']),
                                    ('removal_pct', ins0[a_]['removal'] * 100, ins0[b_]['removal'] * 100)):
                    okc = okc and abs(cj[key]['a'] - xa) < 1e-9 and abs(cj[key]['b'] - xb) < 1e-9 and abs(cj[key]['difference'] - (xa - xb)) < 1e-9
                ok11 = ok11 and okc
                det.append(f'{ds} {a_} contrast fields {okc}')
            tsi = [indep_target_stats(t, cfg, h_) for h_ in sorted({float(c['headroom']) for c in CE.values()})]
            okt = all(abs(J['targets'][f"{x['headroom']:g}"][k] - x[k]) < 1e-9 for x in tsi for k in x)
            ok11 = ok11 and okt
            det.append(f'{ds} targets {okt}')
            ok11 = ok11 and J['valid'] and J['code_test'] and J['statements_count'] is False and J['wording']['label'] == m.label_of(True, ds, cfg)
            ok11 = ok11 and J['wording']['label'] == 'Wording a real run would print (SYNTHETIC code test: not a statement)'
            ok11 = ok11 and J['seeds'] == SEEDS_TEST and J['mu_nom_default_mapping'] == J['cells']['default']['mu_nom']
            ok11 = ok11 and sorted(J['quoted']) == (['d1.25', 'd2', 'ref'] if ds == 'cifar100' else ['e2'])
            with open(outs[2], encoding='utf-8') as f:
                txt = f.read()
            ins = {cid: indep_cell(saved[cid], dn, j_dec, K, tq) for cid in CE}
            if ds == 'cifar100':
                with np.load(os.path.join(ref, 'e3_cifar100_S.npz')) as z:
                    qn = [(g_, indep_cell({k: z[f'{g_}_{k}'] for k in m.KEYS}, dn, j_dec, K, tq),
                           str([p_ for p_ in e3sim.load_json(os.path.join(ref, 'E3_decision_cifar100.json'))['results']['S'] if p_['id'] == g_][0]['mu_nom']))
                          for g_ in sorted(J['quoted'])]
            else:
                with np.load(os.path.join(ref, 'e2_mini_imagenet_CL2N_PCMLike.npz')) as z:
                    names2 = [p_[0] if isinstance(p_, list) else p_ for p_ in json.loads(str(z['meta_json']))['policies']]
                    e2r = {k: np.stack([z[k][:, :, names2.index(p_), K] for p_ in m.E2_POLICIES], axis=2) for k in m.KEYS}
                qn = [('e2', indep_cell(e2r, dn, j_dec, K, tq), '')]
            cols = [(cid, ins[cid], str(J['cells'][cid]['mu_nom'])) for cid in CE] + qn
            rows_w = expect_rows(cols, j_dec, dn)
            cols_m = [(cid, J['cells'][cid]) for cid in CE] + [(g_, J['quoted'][g_]) for g_ in sorted(J['quoted'])]
            ok11 = ok11 and m.summary_rows(cols_m, j_dec) == rows_w
            ok11 = ok11 and all((f'  {name:<32}' + ''.join(f'{v:<30}' for v in vals)) in txt for name, vals in rows_w)
            lines = txt.splitlines()
            want_lines = [expect_targets_line(tsi)]
            cons_x = {}
            for a_, b_ in cfg['contrasts']['pairs']:
                X = indep_contrast_full(saved[a_], saved[b_], ins[a_], ins[b_], dn, j_dec, K, tq)
                cons_x[a_] = X
                block = expect_contrast_lines(a_, b_, X, J['contrasts'][f'{a_} - {b_}']['method'], statement)
                i0 = lines.index(block[1]) if block[1] in lines else -1
                okb = i0 > 0 and lines[i0 - 1:i0 - 1 + len(block)] == block
                ok11 = ok11 and okb
                det.append(f'{ds} {a_} block {okb}')
            stc = [c for c in CE if CE[c]['role'] == 'statement']
            want_lines += [expect_labels_line(ins, stc, not statement, test=True), expect_atc_line(ins, list(CE) if statement else [])]
            ok11 = ok11 and lines[0] == f'E3.8 {ds} (SYNTHETIC FEATURES: code test, no statement) | plan {h}' and '[statement]' not in txt
            okl = all(x in lines for x in want_lines)
            if ds == 'cifar100':
                qind_q = {cid: [(f'part-S cell {g_}', [x for x in qn if x[0] == g_][0][1]['newest'][j_dec][0]) for g_ in CE[cid]['quoted']['cifar100']] for cid in CE}
            else:
                qind_q = {cid: [] for cid in CE}
            ww = expect_wording(cfg, ds, ins, cons_x, qind_q)
            okw = all(J['wording'][k] == ww[k] for k in ('cells', 'contrasts', 'all_tested_conditions'))
            i1 = lines.index(J['wording']['label'] + ':')
            wl = [f'  {x}' for c in ww['cells'] for x in ww['cells'][c]] + [f'  {x}' for c in ww['contrasts'] for x in ww['contrasts'][c]] + [f'  {x}' for x in ww['all_tested_conditions']]
            okw = okw and lines[i1 + 1:i1 + 1 + len(wl)] == wl and len(lines) == i1 + 1 + len(wl)
            ok11 = ok11 and okl and okw
            det.append(f'{ds} lines {okl}, wording {okw}')
            if not statement:
                ok11 = ok11 and not any(w in x for x in lines for w in (' UP', ' DOWN', 'a direction may be stated', 'raised', 'lowered'))
            for vline in [x for x in lines if 'values, not a statement' in x]:
                ok11 = ok11 and not any(w in vline for w in (' UP', ' DOWN', 'NOT SHOWN', 'raised', 'lowered'))
            _, e2_ = call_main(HERE, ['--dataset', ds, '--plan_sha256', h, '--synthetic', syn, '--reference', ref, '--results_dir', out], no_features=True)
            ok11 = ok11 and bool(e2_ and 'already written' in e2_)
        check('11 end to end on synthetic features (both data sets): outputs, cells = direct calls, contrasts and records recomputed, no statement, rerun refused',
              ok11, '; '.join(det))

        # 12b I test the label of the wording, the header and statements_count at every combination of run and data set
        want_lab = {(True, 'cifar100'): 'Wording a real run would print (SYNTHETIC code test: not a statement)',
                    (True, 'mini_imagenet'): 'Wording a real run would print (SYNTHETIC code test: not a statement)',
                    (False, 'cifar100'): 'Allowed wording',
                    (False, 'mini_imagenet'): 'Reported wording (reported data set: values and intervals only, no direction, no statement)'}
        ok12b = all(m.label_of(t_, d_, cfg) == w_ for (t_, d_), w_ in want_lab.items())
        ok12b = ok12b and all('SYNTHETIC' not in m.label_of(False, d_, cfg) for d_ in ('cifar100', 'mini_imagenet'))
        ok12b = ok12b and all(cfg['outputs']['wording_label'][k] == want_lab[c_] for k, c_ in (('code test (either data set)', (True, 'cifar100')),
                                                                                              ('real run, CIFAR-100', (False, 'cifar100')),
                                                                                              ('real run, miniImageNet', (False, 'mini_imagenet'))))
        ok12b = ok12b and all(m.statements_count_of(t_, d_, cfg) == (not t_ and d_ == 'cifar100') for t_ in (True, False) for d_ in ('cifar100', 'mini_imagenet'))
        ok12b = ok12b and all(m.header_of(d_, 'abc', False) == f'E3.8 {d_} | plan abc' and 'SYNTHETIC' not in m.header_of(d_, 'abc', False)
                              and m.header_of(d_, 'abc', True) == f'E3.8 {d_} (SYNTHETIC FEATURES: code test, no statement) | plan abc' for d_ in ('cifar100', 'mini_imagenet'))
        check('12b the wording label, the header and statements_count at every combination (code test or real run, CIFAR-100 or miniImageNet)', ok12b)

        # 12 I check the plan itself
        C = cfg['common']
        used = seeds_of_tree(m.PLAN)
        S_, T_, Rg = set(C['seeds']), set(C['seeds_code_test']), set(cfg['regression']['seeds'])
        ok12 = (sorted(S_) == list(range(450, 460)) and not (S_ & set(used)) and not (S_ & T_) and not (S_ & Rg) and sorted(T_) == SEEDS_TEST
                and set(C['seeds_code_test_regression']) <= T_)
        cells_ok = ({k: (v['headroom'], v['drift_scale'], v['role']) for k, v in CE.items()} ==
                    {'default': (1.0, 1.0, 'paired control'), 'h1.25': (1.25, 1.0, 'statement'), 'd1.5': (1.0, 1.5, 'statement')}
                    and cfg['contrasts']['pairs'] == [['h1.25', 'default'], ['d1.5', 'default']]
                    and CE['d1.5']['quoted'] == {'cifar100': ['d1.25', 'd2'], 'mini_imagenet': []} and CE['h1.25']['quoted']['cifar100'] == ['ref']
                    and cfg['regression']['R3_cells'] == ['d1.25', 'd2'])
        try:
            m.check_plan_against_e3(cfg, cfg3)
            same_e3 = True
        except SystemExit:
            same_e3 = False
        pins = all(m.sha256_lf(os.path.join(EXP, *k.split('/'))) == v for k, v in cfg['depends_on']['code_sha256_lf'].items())
        W = cfg['statements']['wording']
        words = (set(W['T1']) == {'PRESENT', 'NOT PRESENT'} and set(W['T2']) == {'REMOVED', 'NOT REMOVED'}
                 and set(W['T3']) == {'EQUIVALENT', 'NOT EQUIVALENT'} and set(W['all_tested_conditions']) == {'true', 'false'}
                 and set(cfg['contrasts']['wording']) == {'direction', 'margin_clause', 'not_shown', 'reported', 'size_value', 'values_only', 'point_only'}
                 and '{margin_clause}' in cfg['contrasts']['wording']['not_shown'] and '{margin_clause}' in cfg['contrasts']['wording']['reported'])
        check('12 plan: seeds 450-459 unused elsewhere and disjoint, cells and contrasts, quoted and R3 cells, e3 values, code pins, wording',
              ok12 and cells_ok and same_e3 and pins and words, f'seeds {ok12}, cells {cells_ok}, e3 {same_e3}, pins {pins}, wording {words}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if e3s.program is not m.E3S_PROGRAM:
            e3s.program = m.E3S_PROGRAM
            check('mapping of e3_sim restored at the end', False)


def main():
    print(f'e38_selftest: plan {e3sim.canonical_sha256(plan())} | frozen: {plan()["frozen"][:40]}', flush=True)
    checks()
    n = sum(ok for _, ok, _ in RESULTS)
    print(f'{n} of {len(RESULTS)} checks passed', flush=True)
    raise SystemExit(0 if n == len(RESULTS) else 1)


if __name__ == '__main__':
    main()
