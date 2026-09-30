"""E3.4 code self-test (fake data only; no real features are read; about 2 minutes with 1 BLAS thread). Run before E3.4:
    python run_step.py e34_selftest.py
Number of checks: printed at the end. 3 checks run only where their files exist (the project folder after E3.3): the real
ImageNet and CIFAR-100 feature files in ../e1_fscil/features (code tests must refuse them by their path; the files are not
read) and results/E33_decision_cifar100.json / _mini_imagenet.json (the E3.3 patterns); 1 more with VALPREP_SH=<valprep.sh>.
1. Engine: the E3.3 quick checks with the ImageNet (9 writes) and CUB-200 (11 writes) write days; simulate_last33 on
   the ImageNet split structure (600 + 8 x 50 classes, synthetic vectors): 9 sessions, finite, S0/S1 mismatches 0; write
   times that do not match the sessions are refused.
2. ImageNet split on a synthetic file in the 1000 x 50 layout with duplicate images: counts, roles, exclusion of every
   copy, class order from the seed, an independent implementation of the written rule gives the same assignment and
   split_sha256, no dependence on the order of the arrays, determinism, too-short classes reported, class vectors of
   build_task_general = normalized means of the chosen images, label mapping = the one parsed from valprep.sh-style lines.
3. ImageNet input checks: the synthetic file passes with a test configuration; every failure mode is detected.
4. CUB-200 input checks of E3.4: a synthetic file that misses CEC Table 2 by more than 1 pp in sessions 7 and 9 passes
   (limitation reported) and fails the E3.3 check; every other E3.3 failure mode, the pinned file and the E3.3 record
   of the Table 2 differences are enforced.
5. Rules on constructed arrays: point / row / d_pattern / claims; the D pattern equals e33_rules.decision_D applied to
   three identical benchmarks; the CUB-200 statement with the recorded outcomes of CIFAR-100 and miniImageNet.
6. E3.3 regression: EXACT, WITHIN TOLERANCE and every FAILED case (synthetic CIFAR-100 features and E3.3 file).
7. Configuration e34_config.json: dependencies, keys equal to e33_config.json, code pins, constants of the extraction
   scripts, split parameters and counts, duplicate list, write days, settings, policies, seeds, predictions.
   With VALPREP_SH=<path to valprep.sh> also the label-mapping pin (optional).
8. End to end (code tests) with synthetic features, synthetic E3.3 runs and test configurations: ImageNet-layout and
   CUB-200 code tests finish with every outcome withheld; failed checks stop before the seed 10-19 runs; the guards
   refuse the real feature files; the text of a valid run (claims) from the code-test records; the scale series from
   E3.3-layout and E3.4-layout files, in this process and as a separate process (python e34_scale.py).
Prints PASS or FAIL per check; exit status 1 if any check fails. The numbers produced here have no meaning for results.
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
import time
from collections import defaultdict

import numpy as np

import e3_sim as e3s
import e33_sim as e33s
import e33_rules as r33
import e34_data as ed
import e34_rules as r34
import e2_sim as es
import pcm_model as pm
import e32_selftest as st32
import e33_selftest as st33

HERE = os.path.dirname(os.path.abspath(__file__))
P17 = list(e33s.E33_POLICIES)
OUTCOME_WORDS = tuple(sorted(set(st33.OUTCOME_WORDS) | set(st32.OUTCOME_WORDS) | {'CNd RECOMMENDED', 'CNd AS AN ALTERNATIVE',
                                                                                  'NOT EQUIVALENT', 'NOT SHOWN', 'WITHOUT AGE'}))
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail else ''), flush=True)


def outcome_words_in(text):
    return [w for w in OUTCOME_WORDS if w in text]


def run_main(sim, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            out = sim.main(argv)
        except SystemExit as e:
            out = dict(allowed=False, validity=dict(summary=f'SystemExit: {e}'), text='', exit=str(e))
    return out, buf.getvalue()


# ---------------------------------------------------------------- synthetic ImageNet-layout feature files
def synthetic_imagenet(n_cls=1000, per=50, d=4, seed=1, dup_pairs=((3, 7), (10, 11), (500, 999)), dup_triple=(20, 21, 22),
                       dup_within=None, top1=0.7, top5=0.9):
    """Arrays in the layout of e1_1_extract_features_imagenet.py (class-major, file-name order within a class). Duplicate
    images: for each pair (a, b) of classes, the first image of class b gets the file bytes of the first image of class a;
    dup_triple: three classes share one image; dup_within: (class, n): n pairs inside one class. Not real data."""
    r = np.random.default_rng(seed)
    wn = [f'n{1000000 + 37 * i:08d}' for i in range(n_cls)]                     # sorted synthetic WordNet ids
    nums = r.permutation(n_cls * per) + 1                                        # file numbers interleaved across classes
    labels = np.repeat(np.arange(n_cls), per)
    rel = [f'{wn[c]}/ILSVRC2012_val_{nums[i]:08d}.JPEG' for i, c in enumerate(labels)]
    order = sorted(range(len(rel)), key=lambda i: (labels[i], rel[i]))
    labels = labels[order]
    rel = [rel[i] for i in order]
    M = r.normal(0, 1, (n_cls, d))
    feats = (np.abs(M[labels] + 0.5 * r.normal(0, 1, (len(labels), d)))).astype(np.float32)
    sha = r.integers(0, 256, (len(labels), 32), dtype=np.uint8)
    first = {c: int(np.where(labels == c)[0][0]) for c in range(n_cls)}
    for a, b in dup_pairs:
        sha[first[b]] = sha[first[a]]
    if dup_triple:
        for c in dup_triple[1:]:
            sha[first[c]] = sha[first[dup_triple[0]]]
    if dup_within:
        c, n = dup_within
        ii = np.where(labels == c)[0]
        for k in range(n):
            sha[ii[2 * k + 1]] = sha[ii[2 * k]]
    p5 = r.integers(0, n_cls, (len(labels), 5))
    u = r.random(len(labels))
    p5[u < top1, 0] = labels[u < top1]
    sel = (u >= top1) & (u < top5)
    p5[sel, 3] = labels[sel]
    z = dict(feats=feats, labels=labels.astype(np.int64), rel_paths=np.array(rel), wnids=np.array(wn), pred_top5=p5.astype(np.int16),
             image_sha256=sha, fc_weight=r.normal(0, 1, (n_cls, d)).astype(np.float32), fc_bias=np.zeros(n_cls, np.float32))
    return z


def write_imagenet(folder, z, mutate=None):
    """Feature file + manifest in the layout of e1_1_extract_features_imagenet.py (synthetic)."""
    import e1_1_extract_features_imagenet as xi
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'features_imagenet_val_r18.npz')
    np.savez(path, **z)
    fh = ed.imagenet_arrays_sha256(path)
    top1, top5 = xi.top_k(z['pred_top5'].astype(np.int64), z['labels'].astype(np.int64))
    real_cfg = json.load(open(os.path.join(HERE, 'e34_config.json'), encoding='utf-8'))
    sc = {k: True for k in real_cfg['datasets']['imagenet']['inputs']['manifest_checks_true']}
    sc.update(n_images=len(z['labels']), n_wnid_folders=len(z['wnids']), backbone_top1_pct=top1, backbone_top5_pct=top5)
    man = dict(note='SYNTHETIC SELF-TEST FEATURES (not real data)', dataset='imagenet', weights=dict(file='synthetic', sha256='synthetic'),
               code_sha256={'e1_1_extract_features_imagenet.py': real_cfg['datasets']['imagenet']['inputs']['extraction_script_sha256']},
               versions=dict(note='synthetic'), source=dict(route='synthetic'), sanity_checks=sc, features_sha256_of_arrays=fh)
    if mutate:
        mutate(man)
    with open(os.path.join(folder, 'e1_1_manifest_imagenet.json'), 'w', encoding='utf-8') as f:
        json.dump(man, f)
    return path, fh


def imagenet_test_cfg(base_cfg, z, fh, split):
    """Test configuration: the frozen plan with the ImageNet split parameters `split` and pins of the synthetic file."""
    import e1_1_extract_features_imagenet as xi
    c = copy.deepcopy(base_cfg)
    D = c['datasets']['imagenet']
    D['split'] = dict(D['split'], **split)
    top1, top5 = xi.top_k(z['pred_top5'].astype(np.int64), z['labels'].astype(np.int64))
    rel = [str(p) for p in z['rel_paths'].tolist()]
    D['inputs'].update(features_sha256_of_arrays=fh, array_shapes={k: list(v.shape) for k, v in z.items()},
                       torchvision_metadata_top1_top5_pct=[top1, top5],
                       official_wnids_sha256=hashlib.sha256('\n'.join(str(w) for w in z['wnids'].tolist()).encode('utf-8')).hexdigest(),
                       label_mapping_sha256=ed.label_mapping_sha256(rel), duplicate_groups=ed.duplicate_groups(z['image_sha256'], rel))
    D['split']['split_sha256'] = ed.imagenet_split(z, D['split'])['info']['split_sha256']
    return c


def split_reference(z, sp):
    """Independent implementation of the rule written in e34_config.json datasets.imagenet.split.rule."""
    rel = [str(p) for p in z['rel_paths'].tolist()]
    lab = [int(x) for x in z['labels'].tolist()]
    by_bytes = defaultdict(list)
    for i, row in enumerate(np.asarray(z['image_sha256'])):
        by_bytes[row.tobytes()].append(i)
    excl = {i for v in by_bytes.values() if len(v) > 1 for i in v}
    per_class = defaultdict(list)
    for i, c in enumerate(lab):
        if i not in excl:
            per_class[c].append(i)
    g = np.random.default_rng(sp['seed'])
    perm = g.permutation(sp['n_classes'])
    new_of_old = {int(o): i for i, o in enumerate(perm.tolist())}
    test, vec = {}, {}
    for old in range(sp['n_classes']):
        imgs = sorted(per_class[old], key=lambda i: rel[i])
        p = g.permutation(len(imgs))
        seq = [imgs[k] for k in p]
        c = new_of_old[old]
        nv = sp['n_base_vector_images'] if c < sp['n_base'] else sp['n_shot']
        test[c], vec[c] = seq[:sp['n_test_per_class']], seq[sp['n_test_per_class']:sp['n_test_per_class'] + nv]
    lines = [f'train_base\t{c}\t{rel[i]}\n' for c in range(sp['n_base']) for i in vec[c]]
    for k in range(sp['n_sessions']):
        lines += [f'session_{k + 1}\t{c}\t{rel[i]}\n' for c in range(sp['n_base'] + sp['way'] * k, sp['n_base'] + sp['way'] * (k + 1)) for i in vec[c]]
    lines += [f'test\t{c}\t{rel[i]}\n' for c in range(sp['n_classes']) for i in test[c]]
    lines += [f'excluded\t-\t{p}\n' for p in sorted(rel[i] for i in excl)]
    return hashlib.sha256(''.join(lines).encode('utf-8')).hexdigest(), test, vec, sorted(excl)


def valprep_style_lines(rel):
    """Lines as in valprep.sh ('mv <file> <wnid>/'), in file-number order, and the mapping hash parsed from them."""
    pairs = sorted((p.split('/')[1], p.split('/')[0]) for p in rel)
    text = ''.join(f'mv {n} {w}/\n' for n, w in pairs)
    parsed = re.findall(r'^mv\s+(ILSVRC2012_val_\d{8}\.JPEG)\s+(n\d{8})/\s*$', text, flags=re.M)
    return hashlib.sha256(''.join(f'{n}\t{w}\n' for n, w in sorted(parsed)).encode('utf-8')).hexdigest(), len(parsed)


# ---------------------------------------------------------------- synthetic CUB-200 and CIFAR-100 inputs
def cub_limitation_features(table):
    """Synthetic CUB-200 features whose CEC-style accuracy is above `table` by about 1.3 pp in session 7 and 1.5 pp in
    session 9 and within 0.5 pp elsewhere (the pattern of the real limitation; not real data)."""
    target = [x + (1.3 if i == 6 else 1.5 if i == 8 else 0.0) for i, x in enumerate(table)]
    return st33.synthetic_cub_features(target)


def noisy_cub_features(seed=6, d=512, noise=2.0):
    """Synthetic CUB-200-layout features with class structure and noise, so that the device models change predictions
    (software accuracy about 74 % in session 1; a drift-age bias appears). For code tests only; not real data."""
    r = np.random.default_rng(seed)
    Mc = np.abs(r.normal(0, 1, (200, d))) + 0.1
    labels = np.repeat(np.arange(200), np.array([29] * 194 + [28] * 6))

    def draw(lab):
        return np.abs(Mc[lab] + noise * r.normal(0, 1, (len(lab), d))).astype(np.float32)
    tb_lab = np.repeat(np.arange(100), 30)
    sl = np.stack([np.repeat(np.arange(100 + 10 * k, 110 + 10 * k), 5) for k in range(10)])
    return dict(train_base_feats=draw(tb_lab), train_base_labels=tb_lab.astype(np.int64), train_base_index=np.arange(3000, dtype=np.int64),
                session_feats=np.stack([draw(sl[k]) for k in range(10)]), session_labels=sl.astype(np.int64),
                session_index=np.arange(500, dtype=np.int64).reshape(10, 50), test_feats=draw(labels), test_labels=labels.astype(np.int64),
                ckpt_fc=r.normal(0, 1, (200, d)).astype(np.float32))


def cub_test_cfg(base_cfg, fh, man_diff):
    c = copy.deepcopy(base_cfg)
    c['datasets']['cub200']['inputs'].update(features_sha256_of_arrays=fh, e33_recorded_minus_table2_pp=man_diff)
    return c


def write_fake_e33(path, runs, cfg, h33, fh, meta_mod=None, arr_mod=None):
    """Synthetic E3.3 CIFAR-100 result file (plain arrays of the 4 settings, seeds 10-19) in the layout of e33_simulation.py."""
    arrays = {}
    for rep, mname, role in cfg['e33_regression']['settings']:
        for m in e33s_res_keys():
            arrays[f'{rep}_{mname}_plain_{m}'] = np.array(runs[(rep, mname)][m])
    meta = dict(dataset='cifar100', policies=P17, seeds=list(range(10, 20)), write_days=cfg['e33_regression']['write_days'],
                config_sha256=h33, features_sha256=fh)
    if meta_mod:
        meta_mod(meta)
    if arr_mod:
        arr_mod(arrays)
    np.savez_compressed(path, meta_json=json.dumps(meta), **arrays)
    return path


def e33s_res_keys():
    import e33_simulation as e33sim
    return e33sim.RES_KEYS


# ---------------------------------------------------------------- main
def main():
    t_start = time.time()
    import e34_simulation as sim
    import e34_scale as scale
    import e33_simulation as e33sim
    import e3_simulation as e3sim
    import e1_1_extract_features_imagenet as xi
    import e1_1_extract_features_cub200 as xc
    cfg = json.load(open(os.path.join(HERE, 'e34_config.json'), encoding='utf-8'))
    cfg33 = json.load(open(os.path.join(HERE, 'e33_config.json'), encoding='utf-8'))
    h33 = e3sim.canonical_sha256(cfg33)
    C = cfg['common']
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    nJ, j_dec = len(dts), dts.index(float(C['decision_offset_s']))
    wt9 = [dd * es.DAY for dd in cfg['datasets']['imagenet']['write_days']]
    wt11 = [dd * es.DAY for dd in cfg['datasets']['cub200']['write_days']]
    W = dict(wt=wt9, dts=dts, dn=dn, seeds=C['seeds_confirmation'], j_dec=j_dec)
    SP = cfg['datasets']['imagenet']['split']

    print('1. engine (synthetic tasks)', flush=True)
    for label, wt in (('ImageNet write days (9 writes)', wt9), ('CUB-200 write days (11 writes)', wt11)):
        qc = st33.quick_checks(wt, dts, cfg33)
        check(f'E3.3 quick checks with the {label} all pass', all(ok for _, ok, _ in qc), '; '.join(n for n, ok, _ in qc if not ok))
    t0 = time.time()
    task = st33.synthetic_task_split(SP['n_base'], SP['way'], SP['n_sessions'], d=16, n_test=2, seed=5)
    ri = e33s.simulate_last33(task, pm.PCMLikeModel(), [0], wt9, dts, P17)
    check('ImageNet split structure (600 + 8 x 50 classes): acc_sess has 9 sessions, all finite, S0/S1 mismatches 0',
          ri['acc_sess'].shape[-1] == 9 and all(np.all(np.isfinite(ri[m])) for m in ('acc_all', 'acc_base', 'acc_novel', 'acc_sess'))
          and int(ri['s0_s1_pred_mismatch'].sum()) == 0, f'{time.time() - t0:.0f} s')
    try:
        e33s.simulate_last33(task, pm.PCMLikeModel(), [0], wt11, dts, P17)
        check('ImageNet split with 11 write times is refused', False)
    except AssertionError:
        check('ImageNet split with 11 write times is refused', True)

    print('2. ImageNet split (synthetic 1000 x 50 layout, 4-d features)', flush=True)
    z = synthetic_imagenet()
    rel = [str(p) for p in z['rel_paths'].tolist()]
    sp = dict(SP)
    out = ed.imagenet_split(z, sp)
    info = out['info']
    n_ex = 2 * 3 + 3
    check('duplicate groups: 3 pairs across classes and 1 triple, each group sorted, groups sorted',
          len(out['groups']) == 4 and sorted(len(g) for g in out['groups']) == [2, 2, 2, 3] and out['groups'] == sorted(out['groups'])
          and all(g == sorted(g) for g in out['groups']))
    check(f'every copy excluded ({n_ex} images) and none used', info['n_excluded'] == n_ex and not
          (set(out['excluded']) & {rel[i] for i in out['index']['train_base'] + sum(out['index']['sessions'], []) + out['index']['test']}))
    n_used = 600 * 20 + 8 * 250 + 1000 * 25
    check('counts: 12,000 base-vector images (600 x 20), 8 x 250 session images, 25,000 test images, the rest unused',
          info['n_train_base'] == 12000 and info['n_session_images'] == [250] * 8 and info['n_test'] == 25000
          and info['n_unused'] == 50000 - n_ex - n_used and info['classes_short'] == [], str(info)[:200])
    ref_hash, ref_test, ref_vec, ref_excl = split_reference(z, sp)
    idx = out['index']
    same_assign = (idx['test'] == [i for c in range(1000) for i in ref_test[c]] and idx['train_base'] == [i for c in range(600) for i in ref_vec[c]]
                   and all(idx['sessions'][k] == [i for c in range(600 + 50 * k, 650 + 50 * k) for i in ref_vec[c]] for k in range(8)))
    check('an independent implementation of the written rule gives the same assignment and split_sha256',
          same_assign and ref_hash == info['split_sha256'] and [rel[i] for i in ref_excl] == out['excluded'])
    feat = out['feat']
    perm = np.random.default_rng(sp['seed']).permutation(1000)
    lab = z['labels']
    check('class order: task class i holds the images of original class class_perm[i] (class_perm = default_rng(seed).permutation(1000))',
          np.array_equal(lab[idx['test']], perm[feat['test_labels']]) and np.array_equal(lab[idx['train_base']], perm[feat['train_base_labels']])
          and np.array_equal(lab[np.concatenate(idx['sessions'])], perm[feat['session_labels'].ravel()]) and np.array_equal(out['class_perm'], perm))
    roles_all = idx['train_base'] + sum(idx['sessions'], []) + idx['test']
    check('no image in two roles; 25 test images per class; base classes 20, novel classes 5 class-vector images',
          len(roles_all) == len(set(roles_all)) and np.all(np.bincount(feat['test_labels'], minlength=1000) == 25)
          and np.all(np.bincount(feat['train_base_labels'], minlength=600) == 20) and feat['session_feats'].shape == (8, 250, 4)
          and all(np.all(np.bincount(feat['session_labels'][k] - 600 - 50 * k, minlength=50) == 5) for k in range(8)))
    check('feature rows are the rows of the chosen images', np.array_equal(feat['test_feats'], z['feats'][idx['test']])
          and np.array_equal(feat['session_feats'][3], z['feats'][idx['sessions'][3]]))
    rp = np.random.default_rng(99).permutation(len(rel))
    zp = dict(z, feats=z['feats'][rp], labels=z['labels'][rp], rel_paths=z['rel_paths'][rp], pred_top5=z['pred_top5'][rp],
              image_sha256=z['image_sha256'][rp])
    outp = ed.imagenet_split(zp, sp)
    check('the split does not depend on the order of the arrays (rows shuffled: same split_sha256 and features)',
          outp['info']['split_sha256'] == info['split_sha256'] and np.array_equal(outp['feat']['test_feats'], feat['test_feats'])
          and np.array_equal(outp['feat']['train_base_feats'], feat['train_base_feats']))
    check('deterministic: the same seed gives the same split; another seed another split',
          ed.imagenet_split(z, sp)['info']['split_sha256'] == info['split_sha256']
          and ed.imagenet_split(z, dict(sp, seed=sp['seed'] + 1))['info']['split_sha256'] != info['split_sha256'])
    zs = synthetic_imagenet(dup_within=(5, 12))
    ss = ed.imagenet_split(zs, sp)['info']
    check('a class with 26 images left after the exclusion is reported as too short', ss['classes_short'] == [[5, 26]], str(ss['classes_short']))
    for rep in ('CL2N', 'L2'):
        t = e33s.build_task_general(feat, rep, 600, 50)
        stc = e33s.check_task_structure(t, 600, 50, 8, 1000)
        Fb = feat['train_base_feats'].astype(np.float64)
        mu = Fb.mean(0)
        dev = 0.0
        for c in (0, 599, 600, 777, 999):
            Fc = Fb[feat['train_base_labels'] == c] if c < 600 else feat['session_feats'][(c - 600) // 50].astype(np.float64)[feat['session_labels'][(c - 600) // 50] == c]
            if rep == 'CL2N':
                Fc = (Fc - mu) / (np.linalg.norm(Fc - mu, axis=1, keepdims=True) + 1e-12)
            v = Fc.mean(0)
            dev = max(dev, float(np.abs(t['P'][c] - v / (np.linalg.norm(v) + 1e-12)).max()))
        check(f'build_task_general on the split ({rep}): 600 + 8 x 50 classes, structure ok, class vectors = normalized means (5 classes, 1e-12)',
              stc['ok'] and stc['class_counts_per_session'] == [600] + [50] * 8 and dev <= 1e-12, f'{dev:.1e}')
    vh, nlines = valprep_style_lines(rel)
    check('label mapping hash = the hash parsed from valprep.sh-style lines (50,000 lines)', vh == ed.label_mapping_sha256(rel) and nlines == 50000)

    print('3. ImageNet input checks (test configuration of the synthetic file)', flush=True)
    tmp = tempfile.mkdtemp(prefix='e34_in_')
    try:
        path, fh = write_imagenet(os.path.join(tmp, 'ok'), z)
        tc = imagenet_test_cfg(cfg, z, fh, {})
        Dz = tc['datasets']['imagenet']
        ok, inf, det, spl = ed.check_inputs_imagenet(path, fh, Dz)
        check('the synthetic file passes every input check and returns the split', ok and spl is not None
              and spl['info']['split_sha256'] == info['split_sha256'], inf[-200:])
        check('array SHA-256 = the definition of the extraction script (text arrays as UTF-8 lines)',
              fh == xi.arrays_sha256({k: np.load(path)[k] for k in z}))

        def fails(label, D=None, mutate=None, zz=None, expect=None):
            sub = os.path.join(tmp, re.sub(r'\W+', '_', label))
            p2, fh2 = write_imagenet(sub, z if zz is None else zz, mutate=mutate)
            ok2, inf2, det2, spl2 = ed.check_inputs_imagenet(p2, fh2, Dz if D is None else D)
            check(f'ImageNet input check fails when: {label}', not ok2 and spl2 is None and (expect is None or expect in inf2), inf2[-150:])

        sub = os.path.join(tmp, 'nomanifest')
        p2, fh2 = write_imagenet(sub, z)
        os.remove(os.path.join(sub, 'e1_1_manifest_imagenet.json'))
        ok2, inf2, _, spl2 = ed.check_inputs_imagenet(p2, fh2, Dz)
        check('ImageNet input check fails when: the manifest is missing', not ok2 and spl2 is None and 'not found' in inf2, inf2[-100:])
        fails('the manifest names other arrays', mutate=lambda m: m.update(features_sha256_of_arrays='0' * 64), expect='manifest hash')
        fails('the features are not the pinned file', D=dict(Dz, inputs=dict(Dz['inputs'], features_sha256_of_arrays='1' * 64)), expect='fixed in e34_config')
        fails('a required manifest check is false', mutate=lambda m: m['sanity_checks'].update(forward_matches_torchvision=False), expect='forward_matches_torchvision')
        fails('the manifest names another extraction script', mutate=lambda m: m['code_sha256'].update({'e1_1_extract_features_imagenet.py': 'x'}), expect='extraction script')
        fails('the manifest Top-1 differs from the stored predictions', mutate=lambda m: m['sanity_checks'].update(backbone_top1_pct=m['sanity_checks']['backbone_top1_pct'] + 0.01), expect='differ from the manifest')
        t1, t5 = Dz['inputs']['torchvision_metadata_top1_top5_pct']
        fails('Top-1 is more than 0.5 pp from the torchvision metadata', D=dict(Dz, inputs=dict(Dz['inputs'], torchvision_metadata_top1_top5_pct=[t1 + 0.6, t5])), expect='torchvision metadata')
        fails('the WordNet ids are not the official list', D=dict(Dz, inputs=dict(Dz['inputs'], official_wnids_sha256='2' * 64)), expect='official')
        zl = dict(z, labels=z['labels'].copy())
        zl['labels'][7] = 8
        fails('a label does not match the folder of its image', zz=zl, D=dict(Dz, inputs=dict(Dz['inputs'], features_sha256_of_arrays=ed_hash(zl))), expect='folder')
        fails('the label mapping differs from valprep.sh', D=dict(Dz, inputs=dict(Dz['inputs'], label_mapping_sha256='3' * 64)), expect='valprep')
        fails('the duplicate list differs', D=dict(Dz, inputs=dict(Dz['inputs'], duplicate_groups=Dz['inputs']['duplicate_groups'][:-1])), expect='duplicate')
        fails('the split differs from split_sha256', D=dict(Dz, split=dict(Dz['split'], split_sha256='4' * 64)), expect='split_sha256')
        fails('an array has another shape than pinned', D=dict(Dz, inputs=dict(Dz['inputs'], array_shapes=dict(Dz['inputs']['array_shapes'], feats=[50000, 512]))), expect='shape')
        fails('the split needs another number of classes', D=dict(Dz, split=dict(Dz['split'], n_classes=100, n_base=60, way=5)), expect='classes')
        zr = dict(z, rel_paths=z['rel_paths'].copy())
        zr['rel_paths'][1] = zr['rel_paths'][0]
        fails('an image occurs twice in the file list', zz=zr, D=dict(Dz, inputs=dict(Dz['inputs'], features_sha256_of_arrays=ed_hash(zr))), expect='twice')
        rel_s = [str(p) for p in zs['rel_paths'].tolist()]
        ps, fhs = write_imagenet(os.path.join(tmp, 'short'), zs)
        Ds = dict(Dz, inputs=dict(Dz['inputs'], features_sha256_of_arrays=fhs, duplicate_groups=ed.duplicate_groups(zs['image_sha256'], rel_s)))
        oks, infs, _, spls = ed.check_inputs_imagenet(ps, fhs, Ds)
        check('ImageNet input check fails when: a class keeps too few images after the exclusion', not oks and 'too few images' in infs, infs[-150:])
        try:
            fails('the manifest lists the code hashes in another structure (no crash)', mutate=lambda m: m.update(code_sha256=['x']), expect='extraction script')
        except Exception as ex:                                              # noqa: BLE001  a crash is a failed check
            check('ImageNet input check fails when: the manifest lists the code hashes in another structure (no crash)', False, repr(ex))
        pw, fhw = write_imagenet(os.path.join(tmp, 'weights_list'), z, mutate=lambda m: m.update(weights=['x']))
        try:
            okw = ed.check_inputs_imagenet(pw, fhw, Dz)[0]
            check('a manifest whose weights entry has another structure does not crash (the weights are not a gate)', okw)
        except Exception as ex:                                              # noqa: BLE001
            check('a manifest whose weights entry has another structure does not crash (the weights are not a gate)', False, repr(ex))
        zn = dict(z, rel_paths=z['rel_paths'].copy())
        zn['rel_paths'][3] = str(zn['rel_paths'][3]).split('/')[1]
        try:
            fails('an image path has no class folder (no crash)', zz=zn, D=dict(Dz, inputs=dict(Dz['inputs'], features_sha256_of_arrays=ed_hash(zn))), expect='folder')
        except Exception as ex:                                              # noqa: BLE001
            check('ImageNet input check fails when: an image path has no class folder (no crash)', False, repr(ex))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('4. CUB-200 input checks of E3.4 (synthetic file with the pattern of the limitation)', flush=True)
    table = cfg['datasets']['cub200']['inputs']['cec_table2_decoupled_cosine']
    cubf = cub_limitation_features(table)
    tmp = tempfile.mkdtemp(prefix='e34_cub_')
    try:
        cpath, cfh = st33.write_cub(os.path.join(tmp, 'ok'), cubf, cfg33)
        man = json.load(open(os.path.join(tmp, 'ok', 'e1_1_manifest_cub200.json'), encoding='utf-8'))
        man_diff = man['sanity_checks']['cec_style_minus_table2_pp']
        ct = cub_test_cfg(cfg, cfh, man_diff)
        Dc = ct['datasets']['cub200']
        ok, inf, det = ed.check_inputs_cub200_e34(cpath, cfh, Dc)
        tcmp = det.get('table2_comparison') or {}
        check('synthetic CUB-200 file over Table 2 by > 1 pp in sessions 7 and 9 passes E3.4, limitation reported with sessions [7, 9]',
              ok and tcmp.get('sessions_over_1pp') == [7, 9] and tcmp.get('manifest_minus_table2_pp') == man_diff, inf[-220:])
        check('the recomputed differences equal the manifest (both reported)', tcmp.get('recomputed_minus_table2_pp') == man_diff)
        ok33, inf33, _ = e33s.check_inputs_cub200(cpath, cfh, cfg33['datasets']['cub200'])
        check('the same file fails the E3.3 check (Table 2 gate), and only because of Table 2',
              not ok33 and 'Table 2' in inf33 and all(('Table 2' in p or 'matches_cec_table2' in p) for p in inf33.split('PROBLEMS: ')[1].split('; ')), inf33[-200:])
        cases = [('the manifest is missing', None, 'nomanifest', 'not found'),
                 ('the manifest names other arrays', lambda m: m.update(features_sha256_of_arrays='0' * 64), None, 'manifest hash'),
                 ('a required check is false', lambda m: m['sanity_checks'].update(counts_as_official_cub_200_2011=False), None, 'counts_as_official'),
                 ('the split lists differ', lambda m: m['index_list_sha256'].update({'session_5.txt': 'x'}), None, 'split lists'),
                 ('the manifest Table 2 differences are not the E3.3 record', lambda m: m['sanity_checks'].update(cec_style_minus_table2_pp=[0.0] * 11), None, 'E3.3'),
                 ('the manifest accuracies differ from the recomputed ones by 0.2 pp',
                  lambda m: m['sanity_checks'].update(software_acc_cec_style_batch100_per_session=[a + 0.2 for a in m['sanity_checks']['software_acc_cec_style_batch100_per_session']]), None, 'recomputed')]
        for label, mut, special, expect in cases:
            sub = os.path.join(tmp, re.sub(r'\W+', '_', label))
            p2, fh2 = st33.write_cub(sub, cubf, cfg33, mutate=mut)
            if special == 'nomanifest':
                os.remove(os.path.join(sub, 'e1_1_manifest_cub200.json'))
            ok2, inf2, _ = ed.check_inputs_cub200_e34(p2, fh2, Dc)
            check(f'CUB-200 input check (E3.4) fails when: {label}', not ok2 and expect in inf2, inf2[-130:])
        pn, fhn = st33.write_cub(os.path.join(tmp, 'nulls'), cubf, cfg33, mutate=lambda m: m['sanity_checks'].update(cec_style_minus_table2_pp=[None] * 11))
        try:
            okn, infn, _ = ed.check_inputs_cub200_e34(pn, fhn, Dc)
            check('CUB-200 input check (E3.4) fails when: the manifest Table 2 differences are not numbers (no crash)', not okn and 'E3.3' in infn, infn[-120:])
        except Exception as ex:                                              # noqa: BLE001
            check('CUB-200 input check (E3.4) fails when: the manifest Table 2 differences are not numbers (no crash)', False, repr(ex))
        okp, infp, _ = ed.check_inputs_cub200_e34(cpath, cfh, dict(Dc, inputs=dict(Dc['inputs'], features_sha256_of_arrays='5' * 64)))
        check('CUB-200 input check (E3.4) fails when: the features are not the pinned file', not okp and 'fixed in e34_config' in infp)
        tiny = dict(cubf)
        tiny['ckpt_fc'] = cubf['ckpt_fc'][:100]
        p3, fh3 = st33.write_cub(os.path.join(tmp, 'shape'), tiny, cfg33)
        ok3, inf3, _ = ed.check_inputs_cub200_e34(p3, fh3, dict(Dc, inputs=dict(Dc['inputs'], features_sha256_of_arrays=fh3)))
        check('CUB-200 input check (E3.4) fails when: an array has another shape (ckpt_fc 100 x 512)', not ok3 and 'ckpt_fc' in inf3, inf3[-100:])
        uns = dict(cubf)
        order = np.arange(len(cubf['test_labels']))
        order[[0, -1]] = order[[-1, 0]]
        uns['test_labels'] = cubf['test_labels'][order]
        uns['test_feats'] = cubf['test_feats'][order]
        p7, fh7 = st33.write_cub(os.path.join(tmp, 'unsorted'), uns, cfg33, software_from=cubf)
        ok7, inf7, _ = ed.check_inputs_cub200_e34(p7, fh7, dict(Dc, inputs=dict(Dc['inputs'], features_sha256_of_arrays=fh7)))
        check('CUB-200 input check (E3.4): test labels not in class-major order are a failed check (no crash)', not ok7 and 'class-major' in inf7, inf7[-100:])
        short = dict(cubf)
        short['train_base_labels'] = cubf['train_base_labels'][:2999]
        p8, fh8 = st33.write_cub(os.path.join(tmp, 'labels'), short, cfg33, software_from=cubf)
        ok8, inf8, _ = ed.check_inputs_cub200_e34(p8, fh8, dict(Dc, inputs=dict(Dc['inputs'], features_sha256_of_arrays=fh8)))
        check('CUB-200 input check (E3.4): train_base_labels of the wrong length are a failed check (no crash)', not ok8 and 'train_base_labels' in inf8, inf8[-100:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('5. rules on constructed arrays', flush=True)
    base = st33.fake_res(P17)
    st33.add(base, 'H', 'acc_base', 0.05, j=j_dec)
    pt = r34.point(base, P17, cfg, dn, j_dec)
    check('point: parts R, C, N, M and the software accuracies; equal to the E3.3 rule functions',
          set(pt) == {'R', 'C', 'N', 'M', 'software'} and json.dumps(e3sim.jsonable(pt['C']), sort_keys=True) ==
          json.dumps(e3sim.jsonable(r33.c_point(base, P17, cfg33, dn, j_dec)), sort_keys=True)
          and json.dumps(e3sim.jsonable(pt['R']), sort_keys=True) == json.dumps(e3sim.jsonable(r33.r_point(base, P17, cfg33, dn, j_dec)), sort_keys=True))
    combos = [dict(CA1=True, CA2=True, age=True, newest=True, bias=True, exp='CNd RECOMMENDED'),
              dict(CA1=True, CA2=False, age=True, newest=True, bias=True, exp='CNd AS AN ALTERNATIVE'),
              dict(CA1=True, CA2=True, age=True, newest=False, bias=True, exp='CNd AS AN ALTERNATIVE'),
              dict(CA1=True, CA2=False, age=True, newest=False, bias=True, exp='CNd AS AN ALTERNATIVE'),
              dict(CA1=False, CA2=True, age=True, newest=True, bias=True, exp='S2 KEPT'),
              dict(CA1=True, CA2=True, age=False, newest=True, bias=True, exp='S2 KEPT'),
              dict(CA1=True, CA2=True, age=False, newest=False, bias=False, exp='S2 KEPT')]
    ok_all, ok_d = True, True
    for cmb in combos:
        c_ind = dict(CA1=dict(outcome='SUPERIOR' if cmb['CA1'] else 'NO CLEAR DIFFERENCE'),
                     CA2=dict(outcome='NON-INFERIOR' if cmb['CA2'] else 'NON-INFERIORITY NOT SHOWN'),
                     age_not_worse_than_S2=cmb['age'], newest_not_worse_than_S2=cmb['newest'])
        d = r34.d_pattern(c_ind, cmb['bias'])
        ok_all &= d['pattern'] == cmb['exp']
        rows3 = [dict(dataset=ds, role='primary', variant='plain', CA1=c_ind['CA1']['outcome'], CA2=c_ind['CA2']['outcome'], age_ok=cmb['age'],
                      newest_ok=cmb['newest'], bias_present=cmb['bias'], CB1_r_max=0.5, S2_Hs_r_max=0.7, r_new_CNd=1.0, r_new_S2=2.0)
                 for ds in ('cifar100', 'mini_imagenet', 'cub200')]
        ok_d &= r33.decision_D(rows3)['outcome'] == d['pattern']
    check('d_pattern: RECOMMENDED / AS AN ALTERNATIVE (CA2 or newest fails) / S2 KEPT (CA1 or age fails, or no bias), 7 combinations', ok_all)
    check('d_pattern = e33_rules.decision_D applied to three benchmarks with the same primary row (7 combinations)', ok_d)
    dfail = r34.d_pattern(dict(CA1=dict(outcome='SUPERIOR'), CA2=dict(outcome='NON-INFERIORITY NOT SHOWN'), age_not_worse_than_S2=True,
                               newest_not_worse_than_S2=False), True)
    check('d_pattern names the failed criteria (CA2, newest)', dfail['failed'] == ['CA2', 'newest'])
    rw = r34.row(dict(dataset='imagenet', representation='CL2N', device_model='PCMLike', role='primary'), pt)
    ci = pt['C']['IND']
    check('row: outcomes and numbers taken from the point (IND)', rw['R1'] == pt['R']['R1']['outcome'] and rw['CA2'] == ci['CA2']['outcome']
          and rw['r_new_S2'] == ci['S2_newest']['r_new'] and rw['CB1_r_max'] == ci['CB1']['block']['r_max'] and rw['M2'] == pt['M']['M2']['outcome']
          and rw['D_pattern'] == r34.d_pattern(ci, pt['C']['bias_present'])['pattern'])
    rec = cfg33['parts']['R']['recorded_outcomes']

    def rows4(ds, mod=None):
        out = []
        for role, rep, mname in (('primary', 'CL2N', 'PCMLike'), ('native', 'L2', 'PCMLike'), ('secondary', 'CL2N', 'Hermes'), ('secondary', 'L2', 'Hermes')):
            r = dict(dataset=ds, representation=rep, device_model=mname, role=role, R1='PRESENT', R2='HOLDS', R3='REVERSES', R4_acc_all='LOWERS',
                     R4_HM='RAISES', R5='RESIDUAL RECENCY', D_pattern='S2 KEPT', D_failed=['CA1'], r_new_CNd=1.0, r_new_S2=2.0, CB1_r_max=0.5,
                     S2_Hs_r_max=0.7)
            if mod:
                mod(r)
            out.append(r)
        return out
    cl = r34.claims(rows4('cub200'), 'cub200', rec)
    s = cl['statements']
    check('claims (CUB-200, all good): R1 primary / native / all 4 YES; three benchmarks R1 all 12 YES; R2 all 12 NO (recorded CIFAR-100 CL2N Hermes)',
          s['R1']['primary'] and s['R1']['native'] and s['R1']['all_settings'] and s['R1']['three_benchmarks']['all_settings']
          and s['R2']['three_benchmarks']['primary'] and not s['R2']['three_benchmarks']['all_settings']
          and any('cifar100 CL2N Hermes' in e for e in s['R2']['three_benchmarks']['exceptions']))
    cl = r34.claims(rows4('cub200', lambda r: r.update(R3='DOES NOT REVERSE') if r['role'] == 'primary' else None), 'cub200', rec)
    s = cl['statements']['R3']
    check('claims: CUB-200 primary DOES NOT REVERSE -> primary NO, three benchmarks primary NO with the exception named, native YES',
          not s['primary'] and not s['three_benchmarks']['primary'] and s['native'] and any(e.startswith('cub200 CL2N PCMLike') for e in s['three_benchmarks']['exceptions']))
    cl = r34.claims(rows4('cub200', lambda r: r.update(R5='OTHER RESIDUAL (OVER-CORRECTION)') if r['device_model'] == 'Hermes' else None), 'cub200', rec)
    s = cl['statements']['R5']
    check('claims: Hermes settings fail R5 -> primary and native YES, all 4 NO', s['primary'] and s['native'] and not s['all_settings'])
    cli = r34.claims(rows4('imagenet'), 'imagenet', None)
    check('claims (ImageNet): no three-benchmark statement; D pattern of the primary reported with r_new and r_max',
          all('three_benchmarks' not in v for v in cli['statements'].values()) and cli['D_pattern_primary']['pattern'] == 'S2 KEPT'
          and cli['D_pattern_primary']['r_new_S2'] == 2.0)
    try:
        r34.claims(rows4('imagenet')[:3], 'imagenet')
        check('claims refuses rows that are not the 4 settings', False)
    except AssertionError:
        check('claims refuses rows that are not the 4 settings', True)

    print('6. E3.3 regression (synthetic CIFAR-100 features and E3.3 file)', flush=True)
    shared = {}
    tmp = tempfile.mkdtemp(prefix='e34_reg_')
    keep_dir = tempfile.mkdtemp(prefix='e34_keep_')
    try:
        cf = st32.synthetic_features(16, n_train=6, n_test=4)
        cpath = st32.write_features(os.path.join(tmp, 'c'), 'cifar100', cf)
        cz = np.load(cpath)
        cfh = e33sim.arrays_sha256(cz)
        t0 = time.time()
        runs0 = sim.e33_regression_runs(cfg, W, cz, P17)
        e33p = write_fake_e33(os.path.join(tmp, 'e33_cifar100_runs.npz'), runs0, cfg, h33, cfh)
        rg = sim.e33_regression(cfg, W, h33, e33p, cpath, P17)
        check('regression: recomputation of the synthetic E3.3 file is EXACT (4 runs, every array)', rg['status'] == 'EXACT' and rg['runs'] == 4,
              f"{rg.get('values')} values, {time.time() - t0:.0f} s")
        t0 = time.time()
        e32_dir = os.path.join(tmp, 'e32')
        st33.write_fake_e32(e32_dir, 'cifar100', cpath, cfg33, wt9, dts)
        out33, log33 = run_main(e33sim, ['--dataset', 'cifar100', '--features', cpath, '--results_dir', os.path.join(tmp, 'r33'),
                                         '--e32_results_dir', e32_dir])
        p33 = os.path.join(tmp, 'r33', 'e33_cifar100_runs.npz')
        rg33 = sim.e33_regression(cfg, W, h33, p33, cpath, P17) if os.path.exists(p33) else dict(status='no file')
        check('cross-code: E3.3 main (e33_simulation.py, unchanged) on synthetic CIFAR-100 features writes a valid E3.3 file; the E3.4 '
              'recomputation reproduces its plain runs EXACT', out33.get('allowed') is True and rg33['status'] == 'EXACT',
              f"{rg33['status']}; {time.time() - t0:.0f} s; " + ('' if out33.get('allowed') else log33[-300:].replace('\n', ' ')))
        if os.path.exists(p33):
            shutil.copytree(os.path.dirname(cpath), os.path.join(keep_dir, 'cifar'))
            shutil.copy(p33, os.path.join(keep_dir, 'e33_cifar100_runs.npz'))
            shutil.copy(os.path.join(tmp, 'r33', 'E33_decision_cifar100.json'), os.path.join(keep_dir, 'E33_decision_cifar100.json'))
            shared['cifar'] = (os.path.join(keep_dir, 'cifar', os.path.basename(cpath)), os.path.join(keep_dir, 'e33_cifar100_runs.npz'))

        def status(meta_mod=None, arr_mod=None, runs=None, npz=None, cifar=None):
            p = npz or write_fake_e33(os.path.join(tmp, 'mod.npz'), runs0, cfg, h33, cfh, meta_mod, arr_mod)
            return sim.e33_regression(cfg, W, h33, p, cifar or cpath, P17, runs=runs0 if runs is None else runs)['status']

        def bump(key, fn):
            def f(a):
                a[key] = fn(np.array(a[key], dtype=a[key].dtype))
            return f
        check('regression: one value changed by 1 pp -> FAILED', status(arr_mod=bump('L2_Hermes_plain_acc_all', lambda x: (x.__setitem__((3, 0, 5, 2), x[3, 0, 5, 2] + 0.01), x)[1])) == 'FAILED')
        check('regression: a difference of 1e-4 pp -> WITHIN TOLERANCE', status(arr_mod=bump('CL2N_PCMLike_plain_acc_base', lambda x: (x.__setitem__((0, 0, 0, 0), x[0, 0, 0, 0] + 1e-6), x)[1])) == 'WITHIN TOLERANCE')
        r_perm = copy.deepcopy(runs0)
        a = r_perm[('CL2N', 'PCMLike')]['acc_novel']
        a[:, 0, 3, 2] = a[::-1, 0, 3, 2]
        spread = float(np.ptp(a[:, 0, 3, 2]) * 100)
        check('regression: seeds permuted within one cell (means and SEs unchanged) -> FAILED by the single-seed bound',
              spread > 1.0 and status(runs=r_perm) == 'FAILED', f'spread {spread:.2f} pp')
        check('regression: an integer array differs -> FAILED', status(arr_mod=bump('CL2N_PCMLike_plain_n_clipped', lambda x: x + 1)) == 'FAILED')
        check('regression: gain_group differs by a relative 1e-12 -> WITHIN TOLERANCE', status(arr_mod=bump('L2_PCMLike_plain_gain_group', lambda x: x * (1 + 1e-12))) == 'WITHIN TOLERANCE')
        check('regression: gain_group differs by a relative 1e-6 -> FAILED', status(arr_mod=bump('L2_PCMLike_plain_gain_group', lambda x: x * (1 + 1e-6))) == 'FAILED')
        check('regression: NaN in one seed of one cell where the other file has a number -> FAILED',
              status(arr_mod=bump('CL2N_PCMLike_plain_acc_novel', lambda x: (x.__setitem__((2, 0, 4, 3), np.nan), x)[1])) == 'FAILED')
        check('regression: NaN in all 10 seeds of one cell -> FAILED',
              status(arr_mod=bump('CL2N_PCMLike_plain_acc_novel', lambda x: (x.__setitem__((slice(None), 0, 4, 3), np.nan), x)[1])) == 'FAILED')
        check('regression: NaN in acc_nodrift -> FAILED', status(arr_mod=bump('L2_Hermes_plain_acc_nodrift', lambda x: (x.__setitem__((0, 0), np.nan), x)[1])) == 'FAILED')
        for label, mm in (('another configuration', lambda m: m.update(config_sha256='0' * 64)), ('other features', lambda m: m.update(features_sha256='1' * 64)),
                          ('seeds 0-9', lambda m: m.update(seeds=list(range(10)))), ('15 policies', lambda m: m.update(policies=P17[:15])),
                          ('other write days', lambda m: m.update(write_days=[7 * k for k in range(11)]))):
            check(f'regression: E3.3 file with {label} -> FAILED', status(meta_mod=mm) == 'FAILED')
        check('regression: a key missing -> FAILED', status(arr_mod=lambda ar: ar.pop('CL2N_Hermes_plain_wa_gamma')) == 'FAILED')
        check('regression: an array of another shape -> FAILED', status(arr_mod=lambda ar: ar.update(L2_PCMLike_plain_acc_all=ar['L2_PCMLike_plain_acc_all'][:9])) == 'FAILED')
        check('regression: missing E3.3 file -> FAILED', status(npz=os.path.join(tmp, 'none.npz')) == 'FAILED')
        check('regression: missing CIFAR-100 features -> FAILED', status(cifar=os.path.join(tmp, 'none', 'features_cifar100_cec.npz')) == 'FAILED')
        bad = os.path.join(tmp, 'bad_in')
        pbad = st32.write_features(bad, 'cifar100', cf)
        mp = os.path.join(bad, 'e1_1_manifest_cifar100.json')
        mj = json.load(open(mp, encoding='utf-8'))
        mj['data_md5_matches_official'] = False
        json.dump(mj, open(mp, 'w', encoding='utf-8'))
        check('regression: CIFAR-100 input check fails -> FAILED', status(cifar=pbad) == 'FAILED')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('7. configuration e34_config.json', flush=True)
    hs = {n: e3sim.canonical_sha256(json.load(open(p, encoding='utf-8'))) for n, p in
          (('e1', os.path.join(e3s.E1_DIR, 'e1_config.json')), ('e2', os.path.join(e3s.E2_DIR, 'e2_config.json')),
           ('e3', os.path.join(HERE, 'e3_config.json')), ('e32', os.path.join(HERE, 'e32_config.json')), ('e33', os.path.join(HERE, 'e33_config.json')))}
    dep = cfg['depends_on']
    check('SHA-256 of e1/e2/e3/e32/e33_config.json equal depends_on', all(hs[k] == dep[f'{k}_config_sha256'] for k in hs))
    check('config_checks: no problem (dependencies and every key of must_equal_e33_config)', sim.config_checks(cfg, cfg33, hs) == [])
    bad = copy.deepcopy(cfg)
    bad['rules']['equivalence_margin_pp'] = 0.5
    bad['depends_on']['e32_config_sha256'] = '0' * 64
    pr = sim.config_checks(bad, cfg33, hs)
    check('config_checks detects a changed rule and a changed dependency', any('rules.equivalence_margin_pp' in p for p in pr) and any('e32_config' in p for p in pr), str(pr))
    bad2 = copy.deepcopy(cfg)
    bad2['datasets']['cub200']['inputs']['manifest_checks_true'] = bad2['datasets']['cub200']['inputs']['manifest_checks_true'][:3]
    check('config_checks detects CUB-200 manifest checks that are not those of E3.3 without the Table 2 check',
          any('CUB-200 manifest checks' in p for p in sim.config_checks(bad2, cfg33, hs)))
    code_lf = sim.code_hashes_lf()
    check('the 23 code files have the pins of e34_config.json (LF-normalized SHA-256)', e33sim.code_pin_mismatch(cfg, code_lf) == [],
          str(e33sim.code_pin_mismatch(cfg, code_lf)))
    check('the 17 E1-E3.3 code files have the pins of e33_config.json (unchanged)', all(dep['code_sha256_lf'][k] == v for k, v in cfg33['depends_on']['code_sha256_lf'].items()))
    xin = cfg['datasets']['imagenet']['inputs']
    check('the extraction script is the one named in the ImageNet manifest (pin = manifest SHA-256 = file)',
          dep['code_sha256_lf']['e1_fscil/e1_1_extract_features_imagenet.py'] == xin['extraction_script_sha256'] == e33sim.sha256_lf(xi.__file__))
    check('constants of the extraction scripts: official WordNet ids, torchvision Top-1/Top-5, 0.5 pp; CEC Table 2 row, fc shape',
          xin['official_wnids_sha256'] == xi.OFFICIAL_WNIDS_SHA256 and xin['torchvision_metadata_top1_top5_pct'] == [xi.TV_TOP1, xi.TV_TOP5]
          and xin['top1_top5_tolerance_pp'] == xi.WARN_PP and cfg['datasets']['cub200']['inputs']['cec_table2_decoupled_cosine'] == xc.CEC_TABLE2_DECOUPLED_COSINE
          and tuple(cfg['datasets']['cub200']['inputs']['array_shapes']['ckpt_fc']) == xc.FC_SHAPE)
    check('ImageNet array shapes pinned: 50,000 x 512 features, 1000 WordNet ids', xin['array_shapes']['feats'] == [50000, 512] and xin['array_shapes']['wnids'] == [1000]
          and xin['array_shapes']['image_sha256'] == [50000, 32])
    kc = SP['known_counts']
    check('split: 600 + 8 x 50 = 1000 classes, 25 test + 20 / 5 class-vector images, seed 20260928; known counts consistent '
          '(12,000 / 8 x 250 / 25,000 / 58 excluded / rest unused)',
          SP['n_base'] + SP['way'] * SP['n_sessions'] == SP['n_classes'] == 1000 and (SP['n_test_per_class'], SP['n_base_vector_images'], SP['n_shot']) == (25, 20, 5)
          and SP['seed'] == 20260928 and kc['train_base_images'] == 600 * 20 and kc['session_images'] == [250] * 8 and kc['test_images'] == 25000
          and kc['excluded_images'] == 58 and kc['unused_images'] == 50000 - 58 - 12000 - 2000 - 25000 and kc['min_images_per_class_after_exclusion'] >= 45)
    dg = xin['duplicate_groups']
    check('duplicate list: 29 pairs, each pair in two different classes, 58 different files',
          len(dg) == 29 and all(len(g) == 2 and g[0].split('/')[0] != g[1].split('/')[0] for g in dg) and len({p for g in dg for p in g}) == 58)
    check('write days: ImageNet weekly with 9 writes (= CIFAR-100 of E3.3); CUB-200 = E3.3 (11 writes)',
          cfg['datasets']['imagenet']['write_days'] == cfg33['datasets']['cifar100']['write_days'] == [7 * k for k in range(9)]
          and cfg['datasets']['cub200']['write_days'] == cfg33['datasets']['cub200']['write_days'])
    check('settings, 17 policies and seeds 10-19 as E3.3; E3.3 regression on and pointing to the CIFAR-100 plain runs',
          C['settings'] == cfg33['common']['settings'] and cfg['policies']['policies_run'] == P17 and C['seeds_confirmation'] == list(range(10, 20))
          and cfg['e33_regression']['run'] is True and cfg['e33_regression']['settings'] == cfg33['datasets']['cifar100']['settings'])
    cin = cfg['datasets']['cub200']['inputs']
    check('CUB-200: the E3.3 record pinned in the configuration has sessions 7 and 9 over the Table 2 tolerance (the real manifest is compared '
          'with it at run time)', [s + 1 for s, d in enumerate(cin['e33_recorded_minus_table2_pp']) if s >= 1 and abs(d) > cin['table2_tolerance_pp']] == [7, 9])
    e33_files = {ds: os.path.join(HERE, 'results', f'E33_decision_{ds}.json') for ds in ('cifar100', 'mini_imagenet')}
    if all(os.path.exists(p) for p in e33_files.values()):
        pats = {}
        for ds, p in e33_files.items():
            rec = [r for r in json.load(open(p, encoding='utf-8'))['results']['records'] if r['role'] == 'primary'][0]['variants']['plain']['C']
            dp = r34.d_pattern(rec['IND'], rec['bias_present'])
            pats[ds] = dict(pattern=dp['pattern'], failed=dp['failed'])
        check('d_pattern.e33_patterns = e34_rules.d_pattern applied to the E3.3 decision files (primary settings)', pats == cfg['d_pattern']['e33_patterns'],
              str(pats))
    check('predictions, claims_allowed and not_allowed present', all(k in cfg for k in ('predictions', 'claims_allowed', 'not_allowed'))
          and 'before any E3.4 number' in cfg['predictions']['note'])
    vp = os.environ.get('VALPREP_SH')
    if vp and os.path.exists(vp):
        txt = open(vp, encoding='utf-8').read()
        parsed = re.findall(r'^mv\s+(ILSVRC2012_val_\d{8}\.JPEG)\s+(n\d{8})/\s*$', txt, flags=re.M)
        h = hashlib.sha256(''.join(f'{n}\t{w}\n' for n, w in sorted(parsed)).encode('utf-8')).hexdigest()
        check('VALPREP_SH: the label-mapping pin equals the mapping parsed from valprep.sh (50,000 lines)', h == xin['label_mapping_sha256'] and len(parsed) == 50000)

    print('8. end to end: code tests on synthetic features (outcomes withheld)', flush=True)
    tmp = tempfile.mkdtemp(prefix='e34_e2e_')
    orig_q, orig_s, orig_sim = st33.quick_checks, e33s.check_task_structure, e33s.simulate_last33
    try:
        res_dir = os.path.join(tmp, 'results')
        os.makedirs(os.path.join(tmp, 'e33'))
        if 'cifar' in shared:                                     # the E3.3 file written by E3.3's own main (section 6)
            cpath, e33p = shared['cifar']
            cz = np.load(cpath)
            runs0 = sim.e33_regression_runs(cfg, W, cz, P17)
        else:
            cf = st32.synthetic_features(16, n_train=6, n_test=4)
            cpath = st32.write_features(os.path.join(tmp, 'cifar'), 'cifar100', cf)
            cz = np.load(cpath)
            runs0 = sim.e33_regression_runs(cfg, W, cz, P17)
            e33p = write_fake_e33(os.path.join(tmp, 'e33', 'e33_cifar100_runs.npz'), runs0, cfg, h33, e33sim.arrays_sha256(cz))
        zi = synthetic_imagenet(n_cls=120, per=40, d=16, seed=4, dup_pairs=((1, 2), (50, 119)), dup_triple=None)
        ipath, ifh = write_imagenet(os.path.join(tmp, 'imagenet'), zi)
        small = dict(n_classes=120, n_base=80, way=5, n_sessions=8, n_test_per_class=10, n_base_vector_images=20, n_shot=5, seed=7)
        icfg = imagenet_test_cfg(cfg, zi, ifh, small)
        cub_dir = os.path.join(tmp, 'cub')
        cbpath, cbfh = st33.write_cub(cub_dir, noisy_cub_features(), cfg33)
        cman = json.load(open(os.path.join(cub_dir, 'e1_1_manifest_cub200.json'), encoding='utf-8'))
        tcfg = cub_test_cfg(icfg, cbfh, cman['sanity_checks']['cec_style_minus_table2_pp'])
        tcfg_path = os.path.join(tmp, 'e34_config_test.json')
        json.dump(tcfg, open(tcfg_path, 'w', encoding='utf-8'), indent=1)
        common = ['--code_test', '--config', tcfg_path, '--e33_runs', e33p, '--cifar_features', cpath]
        t0 = time.time()
        out_i, log_i = run_main(sim, ['--dataset', 'imagenet', '--features', ipath, '--results_dir', res_dir] + common)
        txt = out_i.get('text', '')
        Ji = json.load(open(os.path.join(res_dir, 'E34_decision_imagenet_codetest.json'), encoding='utf-8')) if os.path.exists(
            os.path.join(res_dir, 'E34_decision_imagenet_codetest.json')) else {}
        dump = json.dumps(Ji.get('numbers_without_verdict'))
        check('ImageNet-layout code test: finished, CODE TEST, E3.3 regression EXACT, split line printed, no rule outcome in text or json',
              out_i.get('allowed') is False and 'CODE TEST' in out_i['validity']['summary'] and 'E3.3 regression: EXACT' in txt and 'split          : seed 7' in txt
              and not outcome_words_in(txt) and Ji.get('verdict_summary') is None and Ji.get('results') is None and not outcome_words_in(dump)
              and '"outcome": "withheld"' in dump, f"{time.time() - t0:.0f} s; {outcome_words_in(txt) or outcome_words_in(dump)}; " + log_i[-300:].replace('\n', ' '))
        zr = np.load(os.path.join(res_dir, 'e34_imagenet_runs_codetest.npz'))
        meta = json.loads(str(zr['meta_json']))
        check('runs npz (code test): seeds 10-19, 17 policies, 9 write days, split SHA-256, 9 sessions in acc_sess',
              meta['seeds'] == list(range(10, 20)) and meta['policies'] == P17 and meta['write_days'] == [7 * k for k in range(9)]
              and meta['split_sha256'] == icfg['datasets']['imagenet']['split']['split_sha256'] and zr['CL2N_PCMLike_plain_acc_sess'].shape[-1] == 9
              and os.path.exists(os.path.join(res_dir, 'e34_imagenet_summary_codetest.csv')))
        check('the ImageNet-layout code test is not degenerate: the drift-age bias is present in all 4 settings',
              bool(out_i.get('rows')) and all(r['bias_present'] for r in out_i['rows']))
        check('a code test never writes the file names of a valid run', not any(os.path.exists(os.path.join(res_dir, f)) for f in
                                                                                ('E34_decision_imagenet.json', 'E34_decision_imagenet.txt', 'e34_imagenet_runs.npz')))
        t0 = time.time()
        out_c, log_c = run_main(sim, ['--dataset', 'cub200', '--features', cbpath, '--results_dir', res_dir] + common)
        txt_c = out_c.get('text', '')
        check('CUB-200 code test (noisy synthetic features, drift-age bias present): finished, LIMITATION line, no rule outcome, 11 sessions',
              out_c.get('allowed') is False and 'LIMITATION' in txt_c and 'sessions' in txt_c and not outcome_words_in(txt_c)
              and np.load(os.path.join(res_dir, 'e34_cub200_runs_codetest.npz'))['L2_Hermes_plain_acc_sess'].shape[-1] == 11,
              f"{time.time() - t0:.0f} s; " + log_c[-300:].replace('\n', ' '))
        check('the CUB-200 code test is not degenerate: the drift-age bias is present in all 4 settings',
              bool(out_c.get('rows')) and all(r['bias_present'] for r in out_c['rows']))
        # the text of a valid run, from the code-test records (formatting only; not a result)
        for ds, o in (('imagenet', out_i), ('cub200', out_c)):
            if o.get('rows') is None:
                check(f'{ds}: valid-run text (formatting)', False, 'no rows returned')
                continue
            cl = r34.claims(o['rows'], ds, cfg33['parts']['R']['recorded_outcomes'] if ds == 'cub200' else None)
            vt = sim.decision_text(dict(records=o['records']), 'x' * 64, ds, dict(summary='valid: test of the text only', verdicts_allowed=True),
                                   cl, o['info'], o['regression'], o['split_info'], o['limitation'], cfg['d_pattern']['e33_patterns'])
            check(f'{ds}: the text of a valid run prints the outcomes, the R5 directions, the CLAIMS block, the D pattern with the E3.3 patterns '
                  '(E3.3 decision D stays S2 KEPT)' + (' with the three-benchmark statements and the limitation' if ds == 'cub200' else
                                                        ' and the note that ImageNet is not an FSCIL benchmark'),
                  'withheld' not in vt and 'CLAIMS' in vt and 'D pattern (primary)' in vt and 'E3.3 decision D stays S2 KEPT' in vt
                  and 'E3.3 patterns' in vt and 'failing directions' in vt
                  and ('three benchmarks' in vt and 'LIMITATION' in vt if ds == 'cub200' else ('three benchmarks' not in vt and 'not an FSCIL benchmark' in vt)))
        # failed checks stop before the seed 10-19 runs
        res2 = os.path.join(tmp, 'results_invalid')

        def invalid_run(argv, label, expect):
            out, log = run_main(sim, argv + ['--results_dir', res2] + common)
            J = json.load(open(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'), encoding='utf-8'))
            ok = (out.get('allowed') is False and expect in out['validity']['summary'] and not outcome_words_in(out.get('text', ''))
                  and J['validity']['stopped_before_confirmation_runs'] and J['results'] is None and J['numbers_without_verdict'] is None
                  and 'no seed 10-19 simulation on imagenet was run' in log and not os.path.exists(os.path.join(res2, 'e34_imagenet_runs_codetest_invalid.npz')))
            check(f'{label}: stopped before the seed 10-19 runs, *_codetest_invalid files, no outcome, no runs file', ok,
                  out['validity']['summary'][:160])
            os.remove(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'))
        sys.modules['e33_selftest'].quick_checks = lambda *a: [('forced failure', False, 'test')]
        invalid_run(['--dataset', 'imagenet', '--features', ipath], 'engine identity failure', 'engine identity check failed')
        sys.modules['e33_selftest'].quick_checks = orig_q
        e33s.check_task_structure = lambda *a: dict(ok=False)
        invalid_run(['--dataset', 'imagenet', '--features', ipath], 'task structure failure', 'task structure check failed')
        e33s.check_task_structure = orig_s
        bad_cfg = copy.deepcopy(tcfg)
        bad_cfg['datasets']['imagenet']['inputs']['label_mapping_sha256'] = '6' * 64
        bad_cfg_path = os.path.join(tmp, 'bad_cfg.json')
        json.dump(bad_cfg, open(bad_cfg_path, 'w', encoding='utf-8'))
        out, log = run_main(sim, ['--dataset', 'imagenet', '--features', ipath, '--results_dir', res2, '--code_test', '--config', bad_cfg_path,
                                  '--e33_runs', e33p, '--cifar_features', cpath])
        check('failed input check (code test): stopped before any simulation, input checks FAILED', out.get('allowed') is False
              and 'input checks FAILED' in out['validity']['summary'] and 'no seed 10-19 simulation on imagenet was run' in log)
        os.remove(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'))
        e33b = write_fake_e33(os.path.join(tmp, 'e33', 'bad.npz'), runs0, cfg, h33, e33sim.arrays_sha256(cz),
                              arr_mod=lambda ar: ar['CL2N_PCMLike_plain_acc_all'].__setitem__((0, 0, 0, 0), ar['CL2N_PCMLike_plain_acc_all'][0, 0, 0, 0] + 0.02))
        out, log = run_main(sim, ['--dataset', 'imagenet', '--features', ipath, '--results_dir', res2, '--code_test', '--config', tcfg_path,
                                  '--e33_runs', e33b, '--cifar_features', cpath])
        J = json.load(open(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'), encoding='utf-8'))
        check('E3.3 regression FAILED: stopped before the seed 10-19 runs, the regression recorded', out.get('allowed') is False
              and 'E3.3 regression FAILED' in out['validity']['summary'] and J['regression']['status'] == 'FAILED'
              and not os.path.exists(os.path.join(res2, 'e34_imagenet_runs_codetest_invalid.npz')))
        os.remove(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'))

        def mism(task, model, seeds, *a, **k):
            r = orig_sim(task, model, seeds, *a, **k)
            if task['P'].shape[0] == 120:
                r['s0_s1_pred_mismatch'][0, 0] = 1
            return r
        e33s.simulate_last33 = mism
        out, log = run_main(sim, ['--dataset', 'imagenet', '--features', ipath, '--results_dir', res2] + common)
        e33s.simulate_last33 = orig_sim
        Jm = json.load(open(os.path.join(res2, 'E34_decision_imagenet_codetest_invalid.json'), encoding='utf-8'))
        dump = json.dumps(Jm['numbers_without_verdict'])
        check('S0/S1 mismatch after the runs: INVALID, outcomes withheld in text and json (numbers kept), *_codetest_invalid files',
              out.get('allowed') is False and 'S0/S1 mismatch' in out['validity']['summary'] and not outcome_words_in(out.get('text', ''))
              and Jm['results'] is None and Jm['verdict_summary'] is None and '"outcome": "withheld"' in dump and not outcome_words_in(dump)
              and os.path.exists(os.path.join(res2, 'e34_imagenet_runs_codetest_invalid.npz')), str(outcome_words_in(dump)))
        # guards
        out, _ = run_main(sim, ['--dataset', 'imagenet', '--features', ipath])
        check('--features without --code_test is refused', 'code tests only' in out.get('exit', ''))
        out, _ = run_main(sim, ['--dataset', 'imagenet', '--code_test', '--config', tcfg_path, '--features', ipath])
        check('a code test without the synthetic E3.3 inputs is refused', 'need --e33_runs' in out.get('exit', ''))
        real_in = os.path.join(e3s.E1_DIR, 'features', cfg['datasets']['imagenet']['features_file'])
        real_c = os.path.join(e3s.E1_DIR, 'features', 'features_cifar100_cec.npz')
        if os.path.exists(real_in):
            out, _ = run_main(sim, ['--dataset', 'imagenet', '--features', real_in] + common)
            check('a code test on the real ImageNet feature file is refused (by its path, before it is read)', 'synthetic features only' in out.get('exit', ''))
        if os.path.exists(real_c):
            argv = ['--dataset', 'imagenet', '--features', ipath, '--code_test', '--config', tcfg_path, '--e33_runs', e33p, '--cifar_features', real_c]
            out, _ = run_main(sim, argv)
            check('a code test with the real CIFAR-100 features for the regression is refused (by its path)', 'synthetic features only' in out.get('exit', ''))
        fake_dir = os.path.join(tmp, 'fake_real')
        fake_default, fake_fh = write_imagenet(fake_dir, zi)
        link = os.path.join(tmp, 'link.npz')
        try:
            os.symlink(fake_default, link)
        except OSError:                                   # Windows without the right to create links: the link part is skipped
            link = None
        other, other_fh = write_imagenet(os.path.join(tmp, 'other'), synthetic_imagenet(n_cls=120, per=40, d=16, seed=8, dup_pairs=((1, 2),), dup_triple=None))
        check('code-test guard: refuses the real file, a link to it, a copy with the same arrays (manifest or pinned hash); accepts other features',
              sim.code_test_guard(fake_default, fake_default, None, 'imagenet', None)
              and (link is None or sim.code_test_guard(link, fake_default, None, 'imagenet', None))
              and sim.code_test_guard(ipath, fake_default, ifh, 'imagenet', None) and sim.code_test_guard(other, os.path.join(tmp, 'nowhere.npz'), other_fh, 'imagenet', other_fh)
              and not sim.code_test_guard(other, fake_default, other_fh, 'imagenet', '7' * 64))
        cbad = copy.deepcopy(cfg)
        cbad['depends_on']['code_sha256_lf']['e3_sens/e34_rules.py'] = '0' * 64
        check('a code file that differs from its pin is detected', e33sim.code_pin_mismatch(cbad, sim.code_hashes_lf()) == ['e3_sens/e34_rules.py'])
        # scale series: E3.3-layout files written by E3.3's own main (section 6) for CIFAR-100 / miniImageNet; the E3.4 code-test
        # files for CUB-200 / ImageNet, marked valid here (a constructed test input; the numbers are synthetic)
        sdir = os.path.join(tmp, 'scale')
        os.makedirs(sdir)
        h34 = e3sim.canonical_sha256(cfg)
        e33_ok = os.path.exists(os.path.join(keep_dir, 'E33_decision_cifar100.json'))
        for ds in ('cifar100', 'mini_imagenet'):
            if e33_ok:                                     # the miniImageNet slot gets a copy relabelled as miniImageNet
                z33 = np.load(os.path.join(keep_dir, 'e33_cifar100_runs.npz'))
                np.savez_compressed(os.path.join(sdir, f'e33_{ds}_runs.npz'), meta_json=json.dumps(dict(json.loads(str(z33['meta_json'])), dataset=ds)),
                                    **{k: z33[k] for k in z33.files if k != 'meta_json'})
                j33 = json.load(open(os.path.join(keep_dir, 'E33_decision_cifar100.json'), encoding='utf-8'))
                json.dump(dict(j33, dataset=ds), open(os.path.join(sdir, f'E33_decision_{ds}.json'), 'w', encoding='utf-8'))
        for ds in ('cub200', 'imagenet'):
            zc = np.load(os.path.join(res_dir, f'e34_{ds}_runs_codetest.npz'))
            mc = json.loads(str(zc['meta_json']))
            np.savez_compressed(os.path.join(sdir, f'e34_{ds}_runs.npz'), meta_json=json.dumps(dict(mc, config_sha256=h34)),
                                **{k: zc[k] for k in zc.files if k != 'meta_json'})
            jc = json.load(open(os.path.join(res_dir, f'E34_decision_{ds}_codetest.json'), encoding='utf-8'))
            jc.update(config_sha256=h34, code_test=False, code_sha256_lf=cfg['depends_on']['code_sha256_lf'],
                      validity=dict(jc['validity'], verdicts_allowed=True))
            json.dump(jc, open(os.path.join(sdir, f'E34_decision_{ds}.json'), 'w', encoding='utf-8'))
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                so = scale.main(['--results_dir', sdir])
        except SystemExit as ex:
            so = dict(complete=False, rows=[], text=f'SystemExit: {ex}', notes=[str(ex)])
        check('scale series (E3.3 files written by E3.3 main + E3.4 layout): 4 benchmarks x 4 settings, complete, 100 / 100 / 200 / 1000 classes, '
              'the CUB-200 limitation and the ImageNet note printed, no statement about a trend',
              e33_ok and so['complete'] and len(so['rows']) == 16 and [r['n_classes'] for r in so['rows'][::4]] == [100, 100, 200, 1000]
              and 'no trend' in so['text'] and 'CUB-200 LIMITATION' in so['text'] and 'not an FSCIL benchmark' in so['text']
              and os.path.exists(os.path.join(sdir, 'E34_scale_series.json')), so['text'][-300:])
        import subprocess
        pr_ = subprocess.run([sys.executable, os.path.join(HERE, 'e34_scale.py'), '--results_dir', sdir], cwd=HERE, capture_output=True, text=True)
        check('scale series as a separate process (python e34_scale.py): exit status 0, complete', pr_.returncode == 0 and 'complete: yes' in pr_.stdout,
              (pr_.stderr or pr_.stdout)[-300:])
        for label, ds, prefix, mod in (('a code-test decision file', 'imagenet', 'E34', lambda j: j.update(code_test=True)),
                                       ('another configuration', 'cub200', 'E34', lambda j: j.update(config_sha256='0' * 64)),
                                       ('other code', 'cifar100', 'E33', lambda j: j['code_sha256_lf'].update({'e3_sens/e33_rules.py': 'x'})),
                                       ('no valid verdicts', 'mini_imagenet', 'E33', lambda j: j.update(validity=dict(verdicts_allowed=False))),
                                       ('runs of other features than its decision file', 'imagenet', 'E34', lambda j: j.update(features_sha256='0' * 64)),
                                       ('a decision file of another benchmark', 'mini_imagenet', 'E33', lambda j: j.update(dataset='cifar100'))):
            p = os.path.join(sdir, f'{prefix}_decision_{ds}.json')
            keep = open(p, encoding='utf-8').read()
            j = json.loads(keep)
            mod(j)
            json.dump(j, open(p, 'w', encoding='utf-8'))
            with contextlib.redirect_stdout(io.StringIO()):
                so = scale.main(['--results_dir', sdir])
            check(f'scale series excludes {label} ({ds}): not complete, note written, 12 rows', not so['complete'] and len(so['rows']) == 12
                  and any(n.startswith(ds) for n in so['notes']), str(so['notes']))
            open(p, 'w', encoding='utf-8').write(keep)
    finally:
        sys.modules['e33_selftest'].quick_checks = orig_q
        e33s.check_task_structure, e33s.simulate_last33 = orig_s, orig_sim
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(keep_dir, ignore_errors=True)

    n_pass = sum(results)
    print(f'\nE3.4 self-test: {n_pass} of {len(results)} checks passed ({time.time() - t_start:.0f} s)', flush=True)
    return 0 if n_pass == len(results) else 1


def ed_hash(z):
    """Array SHA-256 of an in-memory ImageNet-layout dict (definition of the extraction script)."""
    import e1_1_extract_features_imagenet as xi
    return xi.arrays_sha256(z)


if __name__ == '__main__':
    sys.exit(main())
