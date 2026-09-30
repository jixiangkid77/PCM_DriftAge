"""E3.4 (CPU, NumPy only): ImageNet-scale stress evaluation of the explicit memory (1000 classes; ImageNet-1K validation
features of the frozen torchvision ResNet-18) and CUB-200 (the third FSCIL benchmark, with the limitation recorded by
E3.3), with the rules of E3.3, on plain class vectors and device seeds 10-19:
  part R  bias (R1), removal by S2 (R2), reversal by S3 (R3), S1 - H at 1 h (R4), dynamic WA (R5)
  part C  CNd against S2 (CA1, CA2, CB1, CB2, comparisons with S2) and the D pattern of the benchmark (never changes E3.3's D)
  part N  CNs; part M  the CNd advantage without age differences
Every check is made before any seed 10-19 simulation on ImageNet or CUB-200 (configuration, code, inputs, engine
identity, task structure, W0, and the recomputation of E3.3's CIFAR-100 runs, itself a seed 10-19 recomputation on
CIFAR-100); if one fails, the run stops there and writes only a validity record (a configuration or code problem stops
at once with a message in the log).

Usage (from the e3_sens folder; only after KID has confirmed e34_config.json):
    python run_step.py e34_selftest.py                                        (fake data only)
    python run_step.py --tag imagenet e34_simulation.py --dataset imagenet    (about 25 minutes with 1 BLAS thread)
    python run_step.py --tag cub200 e34_simulation.py --dataset cub200
    python run_step.py e34_scale.py                       (after both runs: the descriptive scale series)
Code tests (e34_selftest.py): --code_test --features <synthetic> --config <test configuration> --e33_runs <synthetic E3.3
file> --cifar_features <synthetic CIFAR-100 features>; the real ImageNet, CUB-200 and CIFAR-100 files are refused.
Inputs : ../e1_fscil/features/features_imagenet_val_r18.npz + e1_1_manifest_imagenet.json (E1.1, ImageNet)
         ../e1_fscil/features/features_cub200_cec.npz + e1_1_manifest_cub200.json (E1.1, CUB-200)
         ../e1_fscil/features/features_cifar100_cec.npz and results/e33_cifar100_runs.npz (E3.3 regression)
         e1/e2/e3/e32/e33 configurations (frozen; SHA-256 must match); e34_config.json (frozen plan of E3.4)
Outputs (results/, or --results_dir): E34_decision_<dataset>.txt / .json, e34_<dataset>_runs.npz, e34_<dataset>_summary.csv.
         A run stopped by a failed check writes E34_decision_<dataset>_invalid.txt / .json only; a run found invalid after
         the seed 10-19 runs writes *_invalid files with every outcome withheld. A code test writes *_codetest (or
         *_codetest_invalid) files without any rule outcome.
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e33_sim as e33s
import e34_data as ed
import e34_rules as r34

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, e3s.E1_DIR)
sys.path.insert(0, e3s.E2_DIR)
import e1_2_g0_simulation as e12   # noqa: E402  check_inputs (E1 code, unchanged)
import e3_simulation as e3sim      # noqa: E402  helpers (E3 code, unchanged)
import e33_simulation as e33sim    # noqa: E402  helpers (E3.3 code, unchanged)

DAY = e3s.DAY
DATASETS = ('imagenet', 'cub200')
CODE_FILES = list(e33sim.CODE_FILES) + [(e3s.E1_DIR, 'e1_1_extract_features_imagenet.py'), (HERE, 'e34_data.py'),
                                        (HERE, 'e34_rules.py'), (HERE, 'e34_simulation.py'), (HERE, 'e34_selftest.py'),
                                        (HERE, 'e34_scale.py')]
canonical_sha256, file_sha256, load_json, dotted, jsonable, fmt_ci = (e3sim.canonical_sha256, e3sim.file_sha256, e3sim.load_json,
                                                                      e3sim.dotted, e3sim.jsonable, e3sim.fmt_ci)
RES_KEYS = e33sim.RES_KEYS
scrub = e33sim.scrub


def say(*a):
    print(*a, flush=True)


def ci95(st):
    return fmt_ci(st, 'lo95', 'hi95')


def code_hashes_lf():
    return {f'{os.path.basename(d)}/{f}': e33sim.sha256_lf(os.path.join(d, f)) for d, f in CODE_FILES}


def config_checks(cfg, cfg33, hashes):
    """Problems of the configuration: dependencies and the keys that must equal e33_config.json."""
    dep = cfg['depends_on']
    problems = [f'{k}_config.json is not the frozen file named in e34_config.json' for k in ('e1', 'e2', 'e3', 'e32', 'e33')
                if hashes[k] != dep[f'{k}_config_sha256']]
    problems += [f'e34_config differs from e33_config in {k}' for k, v in cfg['common']['must_equal_e33_config'].items()
                 if dotted(cfg, k) != dotted(cfg33, v)]
    table2_key = 'matches_cec_table2_sessions_2_to_11_within_1pp'
    if cfg['datasets']['cub200']['inputs']['manifest_checks_true'] != [k for k in cfg33['datasets']['cub200']['manifest_checks_true'] if k != table2_key]:
        problems.append('the CUB-200 manifest checks are not those of E3.3 without the Table 2 check')
    return problems


def runtime_info():
    """Numerical environment (recorded; EXACT reproduction of E3.3 depends on it): numpy, its BLAS build and, if
    threadpoolctl is installed, the BLAS library and CPU kernel in use."""
    out = dict(numpy=np.__version__, python=sys.version.split()[0])
    try:
        out['blas_build'] = np.show_config(mode='dicts')['Build Dependencies']['blas']
    except Exception as ex:                                              # informational only
        out['blas_build'] = f'unavailable ({type(ex).__name__})'
    try:
        import threadpoolctl
        out['threadpools'] = [{k: d.get(k) for k in ('internal_api', 'version', 'architecture', 'num_threads')}
                              for d in threadpoolctl.threadpool_info()]
    except Exception as ex:
        out['threadpools'] = f'unavailable ({type(ex).__name__})'
    return out


# ---------------------------------------------------------------- checks before the confirmation runs
def prepare(cfg, feat, D):
    """Class vectors (plain) of both representations with their checks: split structure, W0, clipping."""
    sp = D['split']
    tol = cfg['validity']['tolerances']
    tasks, struct, vec_checks, problems = {}, {}, {}, []
    for rep in cfg['common']['representations']:
        tasks[rep] = e33s.build_task_general(feat, rep, sp['n_base'], sp['way'])
        struct[rep] = e33s.check_task_structure(tasks[rep], sp['n_base'], sp['way'], sp['n_sessions'], sp['n_classes'])
        if not struct[rep]['ok']:
            problems.append(f'task structure check failed ({rep})')
        n_test = np.bincount(tasks[rep]['L'], minlength=sp['n_classes'])
        struct[rep]['test_images_per_class_min_max'] = [int(n_test.min()), int(n_test.max())]
        idn = e32s.static_identities(tasks[rep]['P'], tasks[rep]['sess'])
        w0 = bool(idn['max_norm_dev'] <= tol['static_identity'] and idn['max_static_wa_gamma_dev'] <= tol['static_identity'])
        vec_checks[rep] = dict(static=idn, W0_ok=w0, clip=e32s.clip_loss(tasks[rep]['P'], tasks[rep]['sess']))
        if not w0:
            problems.append(f'static identity W0 failed ({rep})')
    return dict(tasks=tasks, task_structure=struct, class_vector_checks=vec_checks, problems=problems)


def e33_regression_runs(cfg, W, feat, pols):
    """The plain CIFAR-100 runs of E3.3 recomputed with the E3.4 code path (4 settings, seeds 10-19, 17 policies)."""
    R = cfg['e33_regression']
    wt = [d * DAY for d in R['write_days']]
    runs = {}
    for rep, mname, role in R['settings']:
        model = e3s.make_model(mname, cfg['common']['device_params'][mname])
        task = e33s.build_task_general(feat, rep, R['split']['n_base'], R['split']['way'])
        runs[(rep, mname)] = e33s.simulate_last33(task, model, W['seeds'], wt, W['dts'], list(pols))
    return runs


def e33_regression(cfg, W, cfg33_hash, npz_path, cifar_path, pols, runs=None):
    """Recompute the plain CIFAR-100 runs of E3.3 (4 settings, seeds 10-19, 17 policies) and compare every array with the
    E3.3 result file: EXACT if all arrays are equal; WITHIN TOLERANCE as the E3.2 regression of E3.3 (means and SEs within
    regression_pp, single seeds within regression_seed_pp, gain_group and wa_gamma within a relative 1e-9, integer
    arrays equal) and, in addition, NaN at the same positions; otherwise FAILED. runs: precomputed recomputation
    (self-test only)."""
    R = cfg['e33_regression']
    if not os.path.exists(npz_path):
        return dict(status='FAILED', source=None, note=f'{os.path.basename(npz_path)} not found')
    if not os.path.exists(cifar_path):
        return dict(status='FAILED', source=None, note=f'{os.path.basename(cifar_path)} not found')
    feat = np.load(cifar_path)
    fhash = e33sim.arrays_sha256(feat)
    ok_in, info_in = e12.check_inputs(cifar_path, fhash, 'cifar100')
    if not ok_in:
        return dict(status='FAILED', source=None, note='CIFAR-100 input check failed: ' + info_in)
    tol = cfg['validity']['tolerances']
    src = os.path.basename(npz_path)
    with np.load(npz_path) as z:
        meta = json.loads(str(z['meta_json']))
        if meta.get('config_sha256') != cfg33_hash or meta.get('features_sha256') != fhash:
            return dict(status='FAILED', source=src, note='the E3.3 file was made with another configuration or other features')
        if meta.get('policies') != list(pols) or meta.get('seeds') != list(W['seeds']) or meta.get('write_days') != list(R['write_days']):
            return dict(status='FAILED', source=src, note='policies, seeds or write days of the E3.3 file differ')
        if runs is None:
            runs = e33_regression_runs(cfg, W, feat, pols)
        exact, dmax, dseed, n, other_ok = True, 0.0, 0.0, 0, True
        for rep, mname, role in R['settings']:
            res = runs[(rep, mname)]
            for m in RES_KEYS:
                key = f'{rep}_{mname}_plain_{m}'
                if key not in z.files:
                    return dict(status='FAILED', source=src, note=f'{key} missing in the E3.3 file')
                a, b = res[m], z[key]
                if a.shape != b.shape:
                    return dict(status='FAILED', source=src, note=f'{key}: shapes {a.shape} / {b.shape}')
                n += a.size
                if np.array_equal(a, b, equal_nan=True):
                    continue
                exact = False
                if a.dtype.kind == 'f' and not np.array_equal(np.isnan(a), np.isnan(b)):
                    other_ok = False                                  # a NaN where the other has a number: a real difference
                if m in e3s.METRICS or m in ('acc_sess', 'acc_nodrift'):
                    se = lambda x: np.nanstd(x, 0, ddof=1) / np.sqrt(x.shape[0])   # noqa: E731
                    dmax = max(dmax, float(np.nanmax(np.abs(np.nanmean(a, 0) - np.nanmean(b, 0)))) * 100,
                               float(np.nanmax(np.abs(se(a) - se(b)))) * 100)
                    dseed = max(dseed, float(np.nanmax(np.abs(a - b))) * 100)
                elif m in ('gain_group', 'wa_gamma'):
                    other_ok &= bool(np.allclose(a, b, rtol=1e-9, atol=0.0, equal_nan=True))
                else:
                    other_ok = False
    if exact:
        status = 'EXACT'
    elif dmax <= tol['regression_pp'] and dseed <= tol['regression_seed_pp'] and other_ok:
        status = 'WITHIN TOLERANCE'
    else:
        status = 'FAILED'
    return dict(status=status, source=src, runs=len(R['settings']), values=n, max_abs_diff_pp=dmax, max_abs_diff_single_seed_pp=dseed,
                other_arrays_ok=bool(other_ok))


# ---------------------------------------------------------------- confirmation runs (seeds 10-19)
def confirm(cfg, prep, dataset, D, W):
    params = cfg['common']['device_params']
    pols = list(cfg['policies']['policies_run'])
    assert tuple(pols) == e33s.E33_POLICIES
    recs, rows, arrays, blocks, problems = [], [], {}, [], []
    for rep, mname, role in D['settings']:
        model = e3s.make_model(mname, params[mname])
        t0 = time.time()
        say(f'\n--- {dataset} | {rep} | {model.describe()} | role: {role}')
        res = e33s.simulate_last33(prep['tasks'][rep], model, W['seeds'], W['wt'], W['dts'], pols)
        pt = r34.point(res, pols, cfg, W['dn'], W['j_dec'])
        mism = int(res['s0_s1_pred_mismatch'].sum())
        if mism:
            problems.append(f'S0/S1 mismatch ({rep} {mname})')
        rec = dict(dataset=dataset, representation=rep, device_model=mname, role=role, describe=model.describe(), s0_s1_mismatch=mism,
                   n_clipped=int(res['n_clipped'][0]), point=pt, clip=prep['class_vector_checks'][rep]['clip'],
                   base_1h={p: float(np.mean(res['acc_base'][:, 0, pols.index(p), W['j_dec']]) * 100) for p in pols},
                   novel_1h={p: float(np.mean(res['acc_novel'][:, 0, pols.index(p), W['j_dec']]) * 100) for p in pols},
                   all_1h={p: float(np.mean(res['acc_all'][:, 0, pols.index(p), W['j_dec']]) * 100) for p in pols},
                   newest_1h={p: float(np.mean(res['acc_sess'][:, 0, pols.index(p), W['j_dec'], -1]) * 100) for p in pols})
        recs.append(rec)
        rows.append(r34.row(dict(dataset=dataset, representation=rep, device_model=mname, role=role), pt))
        for m in RES_KEYS:
            arrays[f'{rep}_{mname}_plain_{m}'] = res[m]
        blocks.append((dataset, f'{rep}_{mname}', 'plain', res, pols))
        say(f'  done ({time.time() - t0:.0f} s)')
    return dict(records=recs, rows=rows, arrays=arrays, blocks=blocks, problems=problems)


# ---------------------------------------------------------------- report
def early_text(dataset, validity, inputs_info, quick, prep, reg, cfg_hash):
    L = [f'E3.4 VALIDITY RECORD (stopped before any seed 10-19 simulation on {dataset}) | dataset {dataset}',
         f"  validity       : {validity['summary']}",
         f'  inputs         : {inputs_info}',
         f"  engine checks  : {sum(ok for _, ok, _ in quick)} of {len(quick)} passed" + ''.join(f'; FAILED: {n}' for n, ok, _ in quick if not ok)]
    if prep is not None:
        L.append(f"  class vectors  : structure {prep['task_structure']}; problems {prep['problems'] or 'none'}")
    if reg is not None:
        L.append(f"  E3.3 regression: {reg['status']} ({reg.get('note', '')}{'' if 'values' not in reg else str(reg['values']) + ' values'})")
    L.append(f'  no rule outcome and no number of the seed 10-19 runs on {dataset} exists for this run')
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def decision_text(R, cfg_hash, dataset, validity, claims, inputs_info, reg, split_info, limitation, e33_patterns=None):
    allowed = validity['verdicts_allowed']

    def V(x):
        return x if allowed else 'withheld'
    L = [f'E3.4 DECISION (frozen rules of e34_config.json, E3.3 rules reused) | dataset {dataset} | device seeds 10-19 | plain class vectors',
         f"  validity       : {validity['summary']}",
         f'  inputs         : {inputs_info}']
    if split_info is not None:
        L.append(f"  split          : seed {split_info['seed']}; excluded duplicate images {split_info['n_excluded']} ({split_info['n_duplicate_groups']} "
                 f"groups of identical files); base class vectors from {split_info['n_train_base']} images; session images "
                 f"{split_info['n_session_images'][0]} x {len(split_info['n_session_images'])}; test images {split_info['n_test']}; split SHA-256 "
                 f"{split_info['split_sha256'][:16]}...")
    if dataset == 'imagenet':
        L.append('  NOTE           : stress evaluation of the explicit memory with 1000 class vectors; the backbone was trained on all 1000 '
                 'classes, so this is not an FSCIL benchmark and no FSCIL accuracy is claimed')
    if limitation:
        L.append(f'  LIMITATION     : {limitation}')
    if not allowed:
        L.append('  RULE OUTCOMES  : withheld (' + '; '.join(validity['problems']) + '); numbers below are for diagnosis only')
    L.append('  E3.3 regression: ' + (f"{reg['status']} ({reg.get('runs', 0)} CIFAR-100 runs, seeds 10-19, {reg.get('values', 0)} values; largest "
                                      f"difference {reg.get('max_abs_diff_pp', 0):.2g} pp)" if reg else 'not run'))
    recs = R['records']
    L.append('  PART R  R1 H - S1 base 1 h (SAME) >= 2 pp and > 2 SE | R2 removal 1 - r_max(S2 - Hs) / r_max(S1 - H) >= 90 % | R3 S3 - S2 novel 7 days '
             '<= -1 pp, 95 % CI < 0 | R4 S1 - H at 1 h | R5 WAd - HWAd (28 tests)')
    for rec in recs:
        r = rec['point']['R']
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): R1 {V(r['R1']['outcome'])} {fmt_ci(r['R1']['g0'])} | R2 "
                 f"{V(r['R2']['outcome'])} {r['R2']['removal'] * 100:.1f} % (S2 - Hs {V(r['R2']['S2_Hs_label'])}, r_max {r['R2']['S2_Hs']['r_max']:.2f}; "
                 f"S1 - H r_max {r['R2']['S1_H']['r_max']:.2f}) | R3 {V(r['R3']['outcome'])} {ci95(r['R3'])} | R4 all {V(r['R4']['acc_all']['outcome'])} "
                 f"{ci95(r['R4']['acc_all']['at_decision'])}, HM {V(r['R4']['HM']['outcome'])} {ci95(r['R4']['HM']['at_decision'])} | R5 "
                 f"{V(r['R5']['outcome'])} (r_max {r['R5']['block']['r_max']:.2f}; removal {r['R5']['removal'] * 100:.1f} %"
                 + (f"; failing directions: {', '.join(r['R5']['signatures']['failing']) or 'none'}" if allowed else '') + ')')
    L.append('  PART C  CNd vs S2, IND: CA1 all-class 1 h (95 % CI > 0) | CA2 base (90 % lower end > -1 pp at every offset) | CB1 CNd - HCNd (28 tests) | '
             'CB2 newest session CNd - HCNd (+-1 pp) | S2 comparators | D pattern of this benchmark (E3.3 rule; E3.3 decision D unchanged)')
    for rec in recs:
        v = rec['point']
        c = v['C']['IND']
        d = r34.d_pattern(c, v['C']['bias_present'])
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): CA1 {V(c['CA1']['outcome'])} {ci95(c['CA1']['at_decision'])} "
                 f"(every offset: {V('yes' if c['CA1']['superior_at_every_offset'] else 'no')}) | CA2 {V(c['CA2']['outcome'])} (1 h "
                 f"{fmt_ci(c['CA2']['at_decision'])}; lowest lower end {c['CA2']['worst']['lo90']:+.2f} at {c['CA2']['worst']['offset']}) | CB1 "
                 f"{V(c['CB1']['outcome'])} (r_max {c['CB1']['block']['r_max']:.2f}) | CB2 {V(c['CB2']['outcome'])} (r_new {c['CB2']['r_new']:.2f} at "
                 f"{c['CB2']['r_new_offset']})")
        L.append(f"        {'':<12} S2 - Hs {V(c['S2_Hs']['outcome'])} (r_max {c['S2_Hs']['r_max']:.2f}), newest S2 - Hs {V(c['S2_newest']['outcome'])} "
                 f"(r_new {c['S2_newest']['r_new']:.2f}) | age {V('yes' if c['age_not_worse_than_S2'] else 'no')}, newest "
                 f"{V('yes' if c['newest_not_worse_than_S2'] else 'no')} | D pattern {V(d['pattern'])}"
                 + ((' (no drift-age bias in this run: CB1 and CB2 not evaluated)' if not d['bias_present'] else f" (failed: {', '.join(d['failed'])})")
                    if (d['failed'] and allowed) else '')
                 + f" | software base/novel/all {v['software']['acc_base']:.2f}/{v['software']['acc_novel']:.2f}/{v['software']['acc_all']:.2f} | "
                   f"clipped {rec['n_clipped']}")
    L.append('  PART N / M  N1 CNs - HCNs | N2 CNs - S2 | N3 CNd - CNs all 1 h | M1 HCNd - Hs all 1 h | M2 (CNd - S2) - 2 (HCNd - Hs)')
    for rec in recs:
        n, mm = rec['point']['N']['IND'], rec['point']['M']
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): N1 {V(n['N1']['outcome'])} (r_max {n['N1']['block']['r_max']:.2f}) | "
                 f"N2 {V(n['N2']['outcome'])} (r_max {n['N2']['block']['r_max']:.2f}) | N3 {V(n['N3']['outcome'])} {ci95(n['N3']['at_decision'])} | "
                 f"M1 {V(mm['M1']['outcome'])} {ci95(mm['M1']['at_decision'])} | M2 {V(mm['M2']['outcome'])} {ci95(mm['M2']['at_decision'])}")
    if claims is not None and allowed:
        L.append(f"  CLAIMS ({dataset}; primary / native / all 4 settings" + ('; three FSCIL benchmarks with the recorded CIFAR-100 and miniImageNet '
                                                                           'outcomes' if dataset == 'cub200' else '') + ')')
        for key, st in claims['statements'].items():
            line = (f"    {key:<11} {st['good']}: primary {'YES' if st['primary'] else 'NO'}; native {'YES' if st['native'] else 'NO'}; all 4 "
                    f"{'YES' if st['all_settings'] else 'NO'}")
            if 'three_benchmarks' in st:
                tb = st['three_benchmarks']
                line += (f" | three benchmarks: primary {'YES' if tb['primary'] else 'NO'}, native {'YES' if tb['native'] else 'NO'}, all 12 "
                         f"{'YES' if tb['all_settings'] else 'NO'}" + (f" (exceptions: {'; '.join(tb['exceptions'])})" if tb['exceptions'] else ''))
            L.append(line)
        dp = claims['D_pattern_primary']
        L.append(f"    D pattern (primary): {dp['pattern']}"
                 + ((' (no drift-age bias in this run: CB1 and CB2 not evaluated)' if not dp.get('bias_present', True)
                     else f" (failed: {', '.join(dp['failed'])})") if dp['failed'] else '')
                 + f"; r_new CNd {dp['r_new_CNd']:.2f} / S2 {dp['r_new_S2']:.2f}; r_max CNd {dp['CB1_r_max']:.2f} / S2 {dp['S2_Hs_r_max']:.2f}")
        if e33_patterns:
            L.append('    E3.3 patterns (seeds 10-19, each benchmark alone): ' + '; '.join(
                f"{ds} {p['pattern']}" + (f" (failed: {', '.join(p['failed'])})" if p['failed'] else '') for ds, p in e33_patterns.items()))
        L.append('    E3.3 decision D stays S2 KEPT; E3.4 reports patterns only.')
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def write_decision(out_dir, dataset, sfx, txt, record):
    with open(os.path.join(out_dir, f'E34_decision_{dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt)
    with open(os.path.join(out_dir, f'E34_decision_{dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(record, f, indent=1, ensure_ascii=False)


# ---------------------------------------------------------------- main
def code_test_guard(fpath, default_path, fhash, dataset, real_pinned_hash):
    """Code tests are for synthetic features only: refused if the file is the real feature file (same path after
    resolving links), has the array hash recorded in the real manifest next to the default path, or has the array hash
    pinned in the real e34_config.json (a copy)."""
    return bool(e33sim.real_features_refused(fpath, default_path, fhash, dataset)
                or (fhash is not None and real_pinned_hash is not None and fhash == real_pinned_hash))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=list(DATASETS))
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--code_test', action='store_true', help=argparse.SUPPRESS)      # synthetic features and a test configuration only
    ap.add_argument('--features', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--config', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--e33_runs', default=None, help=argparse.SUPPRESS)              # code test: synthetic E3.3 CIFAR-100 runs
    ap.add_argument('--cifar_features', default=None, help=argparse.SUPPRESS)        # code test: synthetic CIFAR-100 features
    args = ap.parse_args(argv)
    t_all = time.time()
    default_cfg = os.path.join(HERE, 'e34_config.json')
    if not args.code_test and any(x is not None for x in (args.features, args.config, args.e33_runs, args.cifar_features)):
        raise SystemExit('--features, --config, --e33_runs and --cifar_features are for code tests only (--code_test): stop')
    cfg = load_json(args.config or default_cfg)
    cfg_hash = canonical_sha256(cfg)
    cfg33 = load_json(os.path.join(HERE, 'e33_config.json'))
    hashes = dict(e1=canonical_sha256(load_json(os.path.join(e3s.E1_DIR, 'e1_config.json'))),
                  e2=canonical_sha256(load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))),
                  e3=canonical_sha256(load_json(os.path.join(HERE, 'e3_config.json'))),
                  e32=canonical_sha256(load_json(os.path.join(HERE, 'e32_config.json'))), e33=canonical_sha256(cfg33))
    say(f"e34_config.json: {cfg['name']} {cfg['version']} | SHA-256 (canonical) {cfg_hash}" + ('  [CODE TEST]' if args.code_test else ''))
    say('e33/e32/e3/e2/e1_config.json: ' + ', '.join(f'{k} {hashes[k][:16]}...' for k in ('e33', 'e32', 'e3', 'e2', 'e1')))
    cp = config_checks(cfg, cfg33, hashes)
    if cp:
        raise SystemExit(f'configuration problems: {cp}: stop')
    code = {f'{os.path.basename(d)}/{f}': file_sha256(os.path.join(d, f)) for d, f in CODE_FILES}
    code_lf = code_hashes_lf()
    say('code SHA-256: ' + ', '.join(f'{k} {v[:12]}' for k, v in code.items()))
    pin = e33sim.code_pin_mismatch(cfg, code_lf)
    if pin and not args.code_test:
        raise SystemExit(f'code files differ from the versions pinned in e34_config.json (LF-normalized SHA-256): {pin}: stop')
    D = cfg['datasets'][args.dataset]
    real_cfg = load_json(default_cfg) if args.code_test else cfg
    default_features = os.path.join(e3s.E1_DIR, 'features', real_cfg['datasets'][args.dataset]['features_file'])
    default_cifar = os.path.join(e3s.E1_DIR, 'features', 'features_cifar100_cec.npz')
    fpath = args.features or default_features
    real_pinned = {}
    if args.code_test:
        if args.features is None:
            raise SystemExit('code tests need --features <synthetic file>: stop')
        real_pinned = {ds: v['inputs']['features_sha256_of_arrays'] for ds, v in real_cfg['datasets'].items()}
        if code_test_guard(fpath, default_features, None, args.dataset, None):
            raise SystemExit('code tests are for synthetic features only: stop')
    if not os.path.exists(fpath):
        raise SystemExit(f'features not found: {fpath}')
    fhash = ed.imagenet_arrays_sha256(fpath) if args.dataset == 'imagenet' else e33sim.arrays_sha256(np.load(fpath))
    if args.code_test and code_test_guard(fpath, default_features, fhash, args.dataset, real_pinned.get(args.dataset)):
        raise SystemExit('code tests are for synthetic features only: this file has the arrays of the real features: stop')
    e33_npz, cifar_path = os.path.join(HERE, 'results', 'e33_cifar100_runs.npz'), default_cifar
    if args.code_test and cfg['e33_regression']['run']:
        if args.e33_runs is None or args.cifar_features is None:
            raise SystemExit('code tests with the E3.3 regression need --e33_runs and --cifar_features (synthetic): stop')
        e33_npz, cifar_path = args.e33_runs, args.cifar_features
        if code_test_guard(cifar_path, default_cifar, None, 'cifar100', None) or (
                os.path.exists(cifar_path) and code_test_guard(cifar_path, default_cifar, e33sim.arrays_sha256(np.load(cifar_path)), 'cifar100', None)):
            raise SystemExit('code tests are for synthetic features only (--cifar_features): stop')
    say(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fhash}')
    split_info, limitation, split, feat = None, None, None, None
    if args.dataset == 'imagenet':
        inputs_ok, info, input_details, split = ed.check_inputs_imagenet(fpath, fhash, D)
        if split is not None:
            feat, split_info = split['feat'], split['info']
    else:
        feat = np.load(fpath)
        inputs_ok, info, input_details = ed.check_inputs_cub200_e34(fpath, fhash, D)
        tc = input_details.get('table2_comparison')
        limitation = (f"these CUB-200 features did not reproduce CEC Table 2 (Decoupled-Cosine) within the 1 pp of E3.3 in sessions "
                      f"{tc['sessions_over_1pp']} (CEC-style accuracy minus Table 2: {tc['manifest_minus_table2_pp']}); E3.4 reports this and does "
                      "not use it as a gate (frozen plan); CUB-200 results are supporting evidence") if tc else 'the comparison with CEC Table 2 could not be computed'
    say(info)
    C = cfg['common']
    W = dict(wt=[d * DAY for d in D['write_days']], dts=[float(x) for x in C['eval_offsets_s']], dn=C['eval_offset_names'],
             seeds=C['seeds_confirmation'])
    W['j_dec'] = W['dts'].index(float(C['decision_offset_s']))
    assert cfg['calibration_delay_s'] == e3s.CAL_DELAY
    import e33_selftest
    quick = e33_selftest.quick_checks(W['wt'], W['dts'], cfg33)
    say(f"engine identity checks on a synthetic task: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed"
        + ''.join(f"\n  FAILED: {n} ({d})" for n, ok, d in quick if not ok))
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    base_record = dict(config_sha256=cfg_hash, dependency_config_sha256=hashes, code_sha256=code, code_sha256_lf=code_lf,
                       code_pin_mismatch=pin, features_sha256=fhash, inputs_info=info, input_details=jsonable(input_details),
                       engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick], dataset=args.dataset,
                       code_test=bool(args.code_test), limitation=limitation, split=jsonable(split_info), runtime=jsonable(runtime_info()))

    def stop(label, problems, prep=None, reg=None):
        if args.code_test and not label.startswith('CODE TEST'):
            label = 'CODE TEST, ' + label
        validity = dict(summary=f"{label}: input checks {'passed' if inputs_ok else 'FAILED'}; problems: {'; '.join(problems)}",
                        verdicts_allowed=False, problems=problems, stopped_before_confirmation_runs=True)
        txt = early_text(args.dataset, validity, info, quick, prep, reg, cfg_hash)
        say('\n' + txt)
        rec = dict(base_record, verdict_summary=None, results=None, numbers_without_verdict=None, validity=validity, regression=reg,
                   class_vectors=None if prep is None else jsonable({k: prep[k] for k in ('task_structure', 'class_vector_checks', 'problems')}))
        write_decision(out_dir, args.dataset, '_codetest_invalid' if args.code_test else '_invalid', txt, rec)
        say(f'\nE3.4 stopped ({time.time() - t_all:.0f} s): no seed 10-19 simulation on {args.dataset} was run.')
        return dict(allowed=False, validity=validity, text=txt, claims=None, rows=None)

    if not inputs_ok:
        return stop('CODE TEST' if args.code_test else 'INVALID-INPUT', ['input checks failed'])
    if not all(ok for _, ok, _ in quick):
        return stop('INVALID', ['engine identity check failed'])
    prep = prepare(cfg, feat, D)
    say(f"class vectors: structure {prep['task_structure']} | problems: {prep['problems'] or 'none'}")
    if prep['problems']:
        return stop('INVALID', prep['problems'], prep=prep)
    reg = None
    if cfg['e33_regression']['run']:
        t0 = time.time()
        reg = e33_regression(cfg, W, hashes['e33'], e33_npz, cifar_path, cfg['policies']['policies_run'])
        say(f"E3.3 regression (CIFAR-100, plain, seeds 10-19, 17 policies): {reg['status']} ({reg.get('note', '')}"
            f"{'' if 'values' not in reg else str(reg['values']) + ' values'}; {time.time() - t0:.0f} s)")
        if reg['status'] == 'FAILED':
            return stop('INVALID', ['E3.3 regression FAILED'], prep=prep, reg=reg)
    R = confirm(cfg, prep, args.dataset, D, W)
    problems = R['problems'] + (['code test'] if args.code_test else [])
    allowed = not problems
    label = 'valid' if allowed else ('CODE TEST' if args.code_test and not R['problems'] else 'INVALID')
    sfx = '' if allowed else (('_codetest_invalid' if R['problems'] else '_codetest') if args.code_test else '_invalid')
    validity = dict(summary=f"{label}: input checks passed; problems: {'; '.join(problems) if problems else 'none'}",
                    verdicts_allowed=bool(allowed), problems=problems, stopped_before_confirmation_runs=False)
    np.savez_compressed(os.path.join(out_dir, f'e34_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, settings=D['settings'], variants=['plain'], policies=cfg['policies']['policies_run'],
        read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=W['dn'], seeds=W['seeds'], write_days=D['write_days'],
        config_sha256=cfg_hash, features_sha256=fhash, split_sha256=None if split_info is None else split_info['split_sha256'],
        keys='<repr>_<model>_plain_<array>')), **R['arrays'])
    e33sim.save_csv33(os.path.join(out_dir, f'e34_{args.dataset}_summary{sfx}.csv'), R['blocks'], W['dn'])
    claims = None
    if allowed:
        claims = r34.claims(R['rows'], args.dataset, cfg33['parts']['R']['recorded_outcomes'] if args.dataset == 'cub200' else None)
    txt = decision_text(R, cfg_hash, args.dataset, validity, claims, info, reg, split_info, limitation, cfg['d_pattern'].get('e33_patterns'))
    say('\n' + txt)
    numbers = jsonable(dict(records=R['records'], rows=R['rows'], regression=reg, task_structure=prep['task_structure'],
                            class_vector_checks=prep['class_vector_checks'], split=split_info))
    write_decision(out_dir, args.dataset, sfx, txt, dict(base_record, verdict_summary=jsonable(dict(rows=R['rows'], claims=claims)) if allowed else None,
                                                        results=numbers if allowed else None,
                                                        numbers_without_verdict=None if allowed else scrub(dict(numbers, rows=None)),
                                                        validity=jsonable(validity), regression=reg))
    say(f'\nE3.4 finished ({time.time() - t_all:.0f} s).')
    return dict(allowed=allowed, validity=validity, text=txt, claims=claims, rows=R['rows'], records=R['records'], regression=reg,
                split_info=split_info, limitation=limitation, info=info, cfg_hash=cfg_hash)


if __name__ == '__main__':
    main()
