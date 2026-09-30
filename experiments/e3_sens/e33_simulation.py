"""E3.3 (CPU, NumPy only): pre-registered confirmation of read-time length normalization (CNd) against session-wise
recalibration (S2) on three benchmarks, and replication of the core E1-E3.2 results on CUB-200.
  part C  CNd vs S2 on plain class vectors: all-class accuracy (CA1), base accuracy (CA2), age effect (CB1), newest session (CB2)
  part N  per-session length normalization without a reference (CNs)
  part M  the CNd advantage without differences in the times since programming
  part T  the part-C rules on TEEN-calibrated class vectors
  part R  CUB-200 only: bias (R1), removal by S2 (R2), reversal by S3 (R3), T4 (R4), dynamic WA (R5), TEEN T0-T4 (R6)
  decision D (contribution 3) and the three-benchmark statements, once the decision files of all three benchmarks exist
Every verdict uses device seeds 10-19. All checks that do not need them run first (inputs, engine identity, class
vectors, TEEN checks, W0 and, on CIFAR-100 and miniImageNet, the recomputation of the E3.2 result files with seeds 0-9);
if any fails, the run stops before any seed 10-19 simulation and writes only a validity record (so that a rerun after a
documented fix is still blind).

Usage (Linux, PC or Colab; from the e3_sens folder):
    python run_step.py e33_selftest.py
    python run_step.py --tag cifar100 e33_simulation.py --dataset cifar100
    python run_step.py --tag mini_imagenet e33_simulation.py --dataset mini_imagenet
    python run_step.py --tag cub200 e33_simulation.py --dataset cub200
Inputs : ../e1_fscil/features/features_<dataset>_cec.npz and its manifest (E1.1; CUB-200: e1_1_extract_features_cub200.py)
         ../e1_fscil/e1_config.json, ../e2_comp/e2_config.json, e3_config.json, e32_config.json (frozen; SHA-256 must match)
         results/e32_<dataset>_T.npz            E3.2 runs (CIFAR-100 and miniImageNet: regression check with seeds 0-9)
         results/E33_decision_<other>.json      E3.3 of the other benchmarks, if present (three-benchmark statements, decision D)
         e33_config.json                        frozen pre-registration of E3.3 (its SHA-256 is printed)
Outputs (folder results/, or --results_dir):
         E33_decision_<dataset>.txt / .json     verdicts, numbers, validity (valid full runs only)
         e33_<dataset>_runs.npz                 every metric per seed / read model / policy / offset for every setting and
                                                variant (seeds 10-19); the TEEN-calibrated class vectors and softmax weights
         e33_<dataset>_summary.csv              mean and standard error per cell (incl. HM and the newest-session accuracy)
         An invalid run writes E33_decision_<dataset>_invalid.txt / .json instead (never over a valid decision file); a code
         test (--parts, synthetic features only) writes *_subset or *_subset_invalid files. Rule outcomes are printed only in
         the decision text of a valid full run.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e32_rules as r32
import e33_sim as e33s
import e33_rules as r33

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, e3s.E1_DIR)
sys.path.insert(0, e3s.E2_DIR)
import e1_2_g0_simulation as e12   # noqa: E402  build_task (identity check), check_inputs (E1 code, unchanged)
import e3_simulation as e3sim      # noqa: E402  helpers (E3 code, unchanged)

DAY = e3s.DAY
DATASETS = ('cifar100', 'mini_imagenet', 'cub200')
PART_TITLES = {'C': 'CNd vs S2', 'N': 'per-session normalization CNs', 'M': 'advantage without age differences',
               'T': 'TEEN-calibrated class vectors', 'R': 'CUB-200 replication of E1-E3.2'}
CODE_FILES = [(e3s.E1_DIR, 'pcm_model.py'), (e3s.E1_DIR, 'fscil_sim.py'), (e3s.E1_DIR, 'e1_2_g0_simulation.py'),
              (e3s.E1_DIR, 'e1_1_extract_features_cub200.py'), (e3s.E2_DIR, 'e2_sim.py'), (e3s.E2_DIR, 'e2_rules.py'),
              (HERE, 'e3_sim.py'), (HERE, 'e3_rules.py'), (HERE, 'e3_simulation.py'), (HERE, 'e32_sim.py'), (HERE, 'e32_rules.py'),
              (HERE, 'e32_simulation.py'), (HERE, 'e32_selftest.py'), (HERE, 'e33_sim.py'), (HERE, 'e33_rules.py'),
              (HERE, 'e33_simulation.py'), (HERE, 'e33_selftest.py')]
canonical_sha256, file_sha256, load_json, dotted, jsonable, fmt_ci = (e3sim.canonical_sha256, e3sim.file_sha256, e3sim.load_json,
                                                                      e3sim.dotted, e3sim.jsonable, e3sim.fmt_ci)
RES_KEYS = list(e3s.METRICS) + ['acc_sess', 'gain_group', 'wa_gamma', 'acc_nodrift', 'n_clipped', 's0_s1_pred_mismatch']
OUTCOME_KEYS = {'outcome', 'outcome_SAME', 'verdict', 'reading', 'equivalent', 'noninferior', 'noninferior_at_decision',
                'superior_at_every_offset', 'passes', 'effect_present', 'bias_present', 'category', 'r_max_ci_excludes_0', 'mixed',
                'failing', 'n_failing', 'failing_offsets', 'opposite_offsets', 'signatures', 'age_not_worse_than_S2',
                'newest_not_worse_than_S2', 'S2_Hs_label', 'superiority', 'SE1', 'SE2', 'O3_outcome'}


def say(*a):
    print(*a, flush=True)


def ci95(st):
    return fmt_ci(st, 'lo95', 'hi95')


def sha256_lf(path):
    """SHA-256 of a text file with CRLF line ends normalized to LF (the same on Windows and Linux checkouts)."""
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read().replace(b'\r\n', b'\n')).hexdigest()


def code_hashes_lf():
    return {f'{os.path.basename(d)}/{f}': sha256_lf(os.path.join(d, f)) for d, f in CODE_FILES}


def code_pin_mismatch(cfg, hashes):
    pinned = cfg['depends_on'].get('code_sha256_lf', {})
    return sorted(k for k in set(pinned) | set(hashes) if pinned.get(k) != hashes.get(k))


def scrub(o):
    """Replace every rule outcome by 'withheld' (decision json of an invalid run or a code test)."""
    if isinstance(o, dict):
        return {k: ('withheld' if k in OUTCOME_KEYS else scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(v) for v in o]
    return o


def real_features_refused(fpath, default_path, fhash, dataset):
    """Code tests (--parts) are for synthetic features only: refused if the file is the real feature file (same path after
    resolving links) or has the array hash recorded in the real manifest next to the default path (a copy)."""
    if os.path.exists(default_path) and os.path.realpath(fpath) == os.path.realpath(default_path):
        return True
    man = os.path.join(os.path.dirname(default_path), f'e1_1_manifest_{dataset}.json')
    if fhash is not None and os.path.exists(man):
        try:
            with open(man, encoding='utf-8') as f:
                return json.load(f).get('features_sha256_of_arrays') == fhash
        except (OSError, ValueError, AttributeError):
            return True
    return False


def arrays_sha256(z):
    fh = hashlib.sha256()
    for key in sorted(z.files):
        fh.update(np.ascontiguousarray(z[key]).tobytes())
    return fh.hexdigest()


# ---------------------------------------------------------------- checks before the confirmation runs
def prepare(cfg, feat, dataset, variants_run):
    """Class vectors of every representation and variant with their checks: split structure, identity with the E1
    builder (CIFAR-100 / miniImageNet), TEEN checks, W0, clipping. Returns dict with 'problems'."""
    D = cfg['datasets'][dataset]
    sp = D['split']
    hp_all = cfg['teen']['hyperparameters'][dataset]
    tol = cfg['validity']['tolerances']
    tasks, struct, ident, problems, variants, vec_checks = {}, {}, {}, [], {}, {}
    for rep in cfg['common']['representations']:
        tasks[rep] = e33s.build_task_general(feat, rep, sp['n_base'], sp['way'])
        struct[rep] = e33s.check_task_structure(tasks[rep], sp['n_base'], sp['way'], sp['n_sessions'], sp['n_classes'])
        if not struct[rep]['ok']:
            problems.append(f'task structure check failed ({rep})')
        if dataset in ('cifar100', 'mini_imagenet'):
            ref = e12.build_task(feat, rep)
            ident[rep] = bool(all(np.array_equal(tasks[rep][k], ref[k]) for k in ('P', 'sess', 'Q', 'L')))
            if not ident[rep]:
                problems.append(f'build_task_general differs from e1_2_g0_simulation.build_task ({rep})')
        for var in variants_run:
            hp = hp_all.get(var) if var != 'plain' else None
            tv, Wsm = e32s.make_variant(tasks[rep], var, hp)
            chk = e32s.teen_checks(tasks[rep], tv, Wsm, tol['unit_norm'], tol['softmax_sum']) if var != 'plain' else None
            idn = e32s.static_identities(tv['P'], tv['sess'])
            w0 = bool(idn['max_norm_dev'] <= tol['static_identity'] and idn['max_static_wa_gamma_dev'] <= tol['static_identity'])
            variants[(rep, var)] = (tv, Wsm, hp)
            vec_checks[f'{rep} {var}'] = dict(teen_checks=chk, static=idn, W0_ok=w0, clip=e32s.clip_loss(tv['P'], tv['sess']))
            if chk is not None and not chk['ok']:
                problems.append(f'TEEN check failed ({rep} {var})')
            if not w0:
                problems.append(f'static identity W0 failed ({rep} {var})')
    return dict(tasks=tasks, variants=variants, task_structure=struct, build_task_identity=ident, class_vector_checks=vec_checks,
                problems=problems)


def e32_regression(runs0, tvecs, path, cfg32_hash, feat_hash, seeds, tol):
    """runs0: (rep, model, variant) -> res of the 15 E3.2 policies with seeds 0-9; tvecs: (rep, variant) -> (P, softmax
    weights). EXACT if every array is equal; WITHIN TOLERANCE if the means and SEs over seeds of the metrics, acc_sess and
    acc_nodrift differ by <= e32_regression_pp and every single seed by <= e32_regression_seed_pp, gain_group and wa_gamma
    agree within a relative 1e-9, the integer arrays are equal and the TEEN vectors agree within teen_vectors."""
    if not os.path.exists(path):
        return dict(status='SKIPPED', source=None, note=f'{os.path.basename(path)} not found')
    src = os.path.basename(path)
    with np.load(path) as z:
        meta = json.loads(str(z['meta_json']))
        if meta.get('config_sha256') != cfg32_hash:
            return dict(status='FAILED', source=src, note='the E3.2 file was made with another configuration')
        if meta.get('features_sha256') != feat_hash:
            return dict(status='FAILED', source=src, note='the E3.2 file was made from other features')
        if meta.get('policies') != list(e33s.E32_POLICIES) or meta.get('seeds') != list(seeds):
            return dict(status='FAILED', source=src, note='policies or seeds of the E3.2 file differ')
        exact, dmax, dseed, n, other_ok, vec_max = True, 0.0, 0.0, 0, True, 0.0
        for (rep, mname, var), res in runs0.items():
            for m in RES_KEYS:
                key = f'{rep}_{mname}_{var}_{m}'
                if key not in z.files:
                    return dict(status='FAILED', source=src, note=f'{key} missing in the E3.2 file')
                a, b = res[m], z[key]
                if a.shape != b.shape:
                    return dict(status='FAILED', source=src, note=f'{key}: shapes {a.shape} / {b.shape}')
                n += a.size
                if np.array_equal(a, b, equal_nan=True):
                    continue
                exact = False
                if m in e3s.METRICS or m in ('acc_sess', 'acc_nodrift'):
                    se = lambda x: np.nanstd(x, 0, ddof=1) / np.sqrt(x.shape[0])   # noqa: E731
                    dmax = max(dmax, float(np.nanmax(np.abs(np.nanmean(a, 0) - np.nanmean(b, 0)))) * 100,
                               float(np.nanmax(np.abs(se(a) - se(b)))) * 100)
                    dseed = max(dseed, float(np.nanmax(np.abs(a - b))) * 100)
                elif m in ('gain_group', 'wa_gamma'):
                    other_ok &= bool(np.allclose(a, b, rtol=1e-9, atol=0.0, equal_nan=True))
                else:
                    other_ok = False
        for (rep, var), (P, Wsm) in tvecs.items():
            for key, arr in ((f'{rep}_{var}_P', P), (f'{rep}_{var}_softmax_weights', Wsm)):
                if key not in z.files or z[key].shape != arr.shape:
                    return dict(status='FAILED', source=src, note=f'{key} missing or of another shape')
                vec_max = max(vec_max, float(np.abs(z[key] - arr).max()))
    vec_ok = vec_max <= tol['teen_vectors']
    if exact and vec_max == 0.0:
        status = 'EXACT'
    elif dmax <= tol['e32_regression_pp'] and dseed <= tol['e32_regression_seed_pp'] and other_ok and vec_ok:
        status = 'WITHIN TOLERANCE'
    else:
        status = 'FAILED'
    return dict(status=status, source=src, runs=len(runs0), values=n, max_abs_diff_pp=dmax, max_abs_diff_single_seed_pp=dseed,
                other_arrays_ok=bool(other_ok), teen_vectors_max_abs_diff=vec_max)


def regression(cfg, prep, dataset, W, feat_hash, e32_path, variants_run):
    """Recompute the E3.2 runs (seeds 0-9, the 15 E3.2 policies) and compare them with the E3.2 result file."""
    D = cfg['datasets'][dataset]
    params = cfg['common']['device_params']
    runs0, tvecs = {}, {}
    for rep, mname, role in D['settings']:
        model = e3s.make_model(mname, params[mname])
        for var in variants_run:
            tv, Wsm, _ = prep['variants'][(rep, var)]
            runs0[(rep, mname, var)] = e33s.simulate_last33(tv, model, W['seeds_regression'], W['wt'], W['dts'], list(e33s.E32_POLICIES))
            if var != 'plain':
                tvecs[(rep, var)] = (tv['P'], Wsm)
    return e32_regression(runs0, tvecs, e32_path, cfg['depends_on']['e32_config_sha256'], feat_hash, W['seeds_regression'],
                          cfg['validity']['tolerances'])


# ---------------------------------------------------------------- confirmation runs (seeds 10-19)
def confirm(cfg, prep, dataset, W, variants_run):
    D = cfg['datasets'][dataset]
    params = cfg['common']['device_params']
    wt, dts, dn, j_dec = W['wt'], W['dts'], W['dn'], W['j_dec']
    pols = list(cfg['policies']['policies_run'])
    assert tuple(pols) == e33s.E33_POLICIES
    recs, arrays, blocks, problems = [], {}, [], []
    for rep, mname, role in D['settings']:
        model = e3s.make_model(mname, params[mname])
        say(f'\n--- {dataset} | {rep} | {model.describe()} | role: {role}')
        rec = dict(dataset=dataset, representation=rep, device_model=mname, role=role, variants={})
        runs = {}
        for var in variants_run:
            t0 = time.time()
            tv, Wsm, hp = prep['variants'][(rep, var)]
            vc = prep['class_vector_checks'][f'{rep} {var}']
            res = e33s.simulate_last33(tv, model, W['seeds'], wt, dts, pols)
            runs[var] = res
            v = dict(hp=hp, teen_checks=vc['teen_checks'], static=vc['static'], clip=vc['clip'], W0_ok=vc['W0_ok'], describe=model.describe(),
                     s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()), n_clipped=int(res['n_clipped'][0]),
                     software=r32.software(res), C=r33.c_point(res, pols, cfg, dn, j_dec),
                     acc_all_offsets={p: [float(np.mean(res['acc_all'][:, 0, pols.index(p), j]) * 100) for j in range(len(dn))] for p in pols},
                     HM_offsets={p: [float(np.mean(r32.hm_pp(res, pols, p, 0, j))) for j in range(len(dn))] for p in pols},
                     base_1h={p: float(np.mean(res['acc_base'][:, 0, pols.index(p), j_dec]) * 100) for p in pols},
                     novel_1h={p: float(np.mean(res['acc_novel'][:, 0, pols.index(p), j_dec]) * 100) for p in pols},
                     newest_1h={p: float(np.mean(res['acc_sess'][:, 0, pols.index(p), j_dec, -1]) * 100) for p in pols},
                     capture_1min={p: float(np.mean(res['capture'][:, 0, pols.index(p), 0]) * 100) for p in pols})
            if v['s0_s1_mismatch']:
                problems.append(f'S0/S1 mismatch ({rep} {mname} {var})')
            if var == 'plain':
                v['N'] = r33.n_point(res, pols, cfg, dn, j_dec)
                v['M'] = r33.m_point(res, pols, cfg, dn, j_dec)
                if 'R' in D['parts']:
                    v['R'] = r33.r_point(res, pols, cfg, dn, j_dec)
            for m in RES_KEYS:
                arrays[f'{rep}_{mname}_{var}_{m}'] = res[m]
            if var != 'plain' and f'{rep}_{var}_P' not in arrays:
                arrays[f'{rep}_{var}_P'] = tv['P']
                arrays[f'{rep}_{var}_softmax_weights'] = Wsm
            blocks.append((dataset, f'{rep}_{mname}', var, res, pols))
            rec['variants'][var] = v
            say(f'  {var:<10}: done ({time.time() - t0:.0f} s)')
        if 'R' in D['parts']:
            for var in variants_run:
                if var != 'plain':
                    rec['variants'][var]['R6'] = r33.r6_point(runs[var], runs['plain'], pols, cfg, dn, j_dec)
        recs.append(rec)
    return dict(records=recs, arrays=arrays, blocks=blocks, problems=problems)


# ---------------------------------------------------------------- summaries, combination, report
def summary_rows(recs, dataset):
    rows_C, rows_R = [], []
    for rec in recs:
        base = dict(dataset=dataset, representation=rec['representation'], device_model=rec['device_model'], role=rec['role'])
        for var, v in rec['variants'].items():
            rows_C.append(r33.c_row(dict(base, variant=var), v['C'], v.get('N'), v.get('M')))
        if 'R' in rec['variants']['plain']:
            rows_R.append(r33.r_row(dict(base, variant='plain'), rec['variants']['plain']['R'],
                                    {var: v['R6'] for var, v in rec['variants'].items() if var != 'plain'}))
    return rows_C, rows_R


def other_files(results_dir, dataset, cfg_hash, code_lf):
    """Verdict summaries of E3.3 for the other benchmarks (valid full runs, same configuration and code)."""
    out, notes = {}, []
    for ds in DATASETS:
        if ds == dataset:
            continue
        p = os.path.join(results_dir, f'E33_decision_{ds}.json')
        if not os.path.exists(p):
            notes.append(f'E33_decision_{ds}.json not found')
            continue
        J = load_json(p)
        if J.get('config_sha256') != cfg_hash:
            notes.append(f'E33_decision_{ds}.json was made with another configuration')
        elif J.get('code_sha256_lf') != code_lf:
            notes.append(f'E33_decision_{ds}.json was made with other code')
        elif not J.get('verdict_summary') or not (J.get('validity') or {}).get('verdicts_allowed'):
            notes.append(f'E33_decision_{ds}.json has no valid verdicts')
        else:
            out[ds] = J['verdict_summary']
    return out, notes


def early_text(dataset, validity, inputs_info, quick, prep, reg, cfg_hash):
    """Validity record of a run stopped before the seed 10-19 simulations."""
    L = [f'E3.3 VALIDITY RECORD (stopped before any seed 10-19 simulation) | dataset {dataset}',
         f"  validity       : {validity['summary']}",
         f'  inputs         : {inputs_info}',
         f"  engine checks  : {sum(ok for _, ok, _ in quick)} of {len(quick)} passed" + ''.join(f'; FAILED: {n}' for n, ok, _ in quick if not ok)]
    if prep is not None:
        L.append(f"  class vectors  : structure {prep['task_structure']}; identity with E1 build_task {prep['build_task_identity']}; problems "
                 f"{prep['problems'] or 'none'}")
    if reg is not None:
        L.append(f"  E3.2 regression: {reg['status']} ({reg.get('note', '')}{'' if 'values' not in reg else str(reg['values']) + ' values'})")
    L.append('  no rule outcome and no number of the confirmation runs exists for this run')
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def decision_text(res_d, cfg, cfg_hash, dataset, validity, claims, inputs_info, reg):
    allowed = validity['verdicts_allowed']

    def V(x):
        return x if allowed else 'withheld'
    L = [f'E3.3 DECISION (pre-registered rules in e33_config.json) | dataset {dataset} | device seeds 10-19',
         f"  validity       : {validity['summary']}",
         f'  inputs         : {inputs_info}']
    if not allowed:
        L.append('  RULE OUTCOMES  : withheld (' + '; '.join(validity['problems']) + '); numbers below are for diagnosis only')
    L.append('  E3.2 regression: ' + ('not applicable (no E3.2 run on this benchmark)' if reg is None else
                                      f"{reg['status']} ({reg.get('runs', 0)} runs, seeds 0-9, {reg.get('values', 0)} values; largest difference "
                                      f"{reg.get('max_abs_diff_pp', 0):.2g} pp)"))
    recs = res_d['records']
    L.append('  PART C  CNd vs S2, plain class vectors, IND: CA1 all-class accuracy at 1 h (95 % CI > 0) | CA2 base accuracy (90 % lower end > -1 pp '
             'at every offset) | CB1 CNd - HCNd (28 tests) | CB2 newest session CNd - HCNd (7 offsets, +-1 pp) | comparisons with S2 used by D')
    for rec in recs:
        v = rec['variants']['plain']
        c, cs = v['C']['IND'], v['C']['SAME']
        g0 = v['C']['g0']
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): G0-type effect {fmt_ci(g0)} (bias present: "
                 f"{V('yes' if v['C']['bias_present'] else 'no')}) | CA1 {V(c['CA1']['outcome'])} {ci95(c['CA1']['at_decision'])} (every offset: "
                 f"{V('yes' if c['CA1']['superior_at_every_offset'] else 'no')}) | CA2 {V(c['CA2']['outcome'])} (1 h {fmt_ci(c['CA2']['at_decision'])}; "
                 f"lowest lower end {c['CA2']['worst']['lo90']:+.2f} at {c['CA2']['worst']['offset']}) | CB1 {V(c['CB1']['outcome'])} (r_max "
                 f"{c['CB1']['block']['r_max']:.2f}, {c['CB1']['block']['r_max_test']}; tests outside +-1 pp: {V(str(c['CB1']['block']['n_failing']))}) | "
                 f"CB2 {V(c['CB2']['outcome'])} (r_new {c['CB2']['r_new']:.2f} at {c['CB2']['r_new_offset']})")
        L.append(f"        {'':<12} S2 comparators: S2 - Hs {V(c['S2_Hs']['outcome'])} (r_max {c['S2_Hs']['r_max']:.2f}), newest S2 - Hs "
                 f"{V(c['S2_newest']['outcome'])} (r_new {c['S2_newest']['r_new']:.2f} at {c['S2_newest']['r_new_offset']}) | age not worse than S2: "
                 f"{V('yes' if c['age_not_worse_than_S2'] else 'no')}; newest not worse than S2: {V('yes' if c['newest_not_worse_than_S2'] else 'no')}")
        L.append(f"        {'':<12} reported: HM CNd - S2 1 h {ci95(c['reported']['HM']['at_decision'])}, novel {ci95(c['reported']['acc_novel']['at_decision'])} | "
                 f"SAME: CA1 {V(cs['CA1']['outcome'])} {ci95(cs['CA1']['at_decision'])}, CA2 {V(cs['CA2']['outcome'])}, CB1 {V(cs['CB1']['outcome'])} "
                 f"(r_max {cs['CB1']['block']['r_max']:.2f}), CB2 {V(cs['CB2']['outcome'])} (r_new {cs['CB2']['r_new']:.2f}; S2 {cs['S2_newest']['r_new']:.2f}) | "
                 f"software base/novel/all {v['software']['acc_base']:.2f}/{v['software']['acc_novel']:.2f}/{v['software']['acc_all']:.2f} | clipped {v['n_clipped']}")
    L.append('  PART N  CNs (per-session normalization with the L2 norm, no stored reference): N1 CNs - HCNs (28 tests) | N2 CNs - S2 (28 tests) | '
             'N3 CNd - CNs all-class accuracy at 1 h')
    for rec in recs:
        n = rec['variants']['plain']['N']['IND']
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): N1 {V(n['N1']['outcome'])} (r_max {n['N1']['block']['r_max']:.2f}) | "
                 f"N2 {V(n['N2']['outcome'])} (r_max {n['N2']['block']['r_max']:.2f}, {n['N2']['block']['r_max_test']}) | N3 {V(n['N3']['outcome'])} "
                 f"{ci95(n['N3']['at_decision'])} | reported: newest CNs - HCNs r_new {n['CNs_newest']['r_new']:.2f}")
    L.append('  PART M  M1 HCNd - Hs all-class accuracy at 1 h (95 % CI > 0) | M2 static share above one half: (CNd - S2) - 2 (HCNd - Hs) at 1 h, 95 % CI')
    for rec in recs:
        m = rec['variants']['plain']['M']
        L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): M1 {V(m['M1']['outcome'])} {ci95(m['M1']['at_decision'])} | "
                 f"M2 {V(m['M2']['outcome'])} {ci95(m['M2']['at_decision'])} (static share {m['M2']['static_share_1h'] * 100:.0f} %) | CNd - S2 1 h "
                 f"{ci95(m['CNd_minus_S2_1h'])}, age-dependent part {ci95(m['age_dependent_part_1h'])}")
    L.append('  PART T  TEEN-calibrated class vectors (teen_code primary, teen_paper secondary): the part-C rules')
    for rec in recs:
        for var, v in rec['variants'].items():
            if var == 'plain':
                continue
            c = v['C']['IND']
            L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} {var:<10}: bias present {V('yes' if v['C']['bias_present'] else 'no')} | CA1 "
                     f"{V(c['CA1']['outcome'])} {ci95(c['CA1']['at_decision'])} | CA2 {V(c['CA2']['outcome'])} (lowest {c['CA2']['worst']['lo90']:+.2f}) | CB1 "
                     f"{V(c['CB1']['outcome'])} (r_max {c['CB1']['block']['r_max']:.2f}; S2 - Hs {c['S2_Hs']['r_max']:.2f}) | CB2 {V(c['CB2']['outcome'])} "
                     f"(r_new {c['CB2']['r_new']:.2f}; S2 {c['S2_newest']['r_new']:.2f}) | cosine to plain min {v['teen_checks']['novel_cos_to_plain_min']:.3f}")
    if any('R' in rec['variants']['plain'] for rec in recs):
        L.append('  PART R  CUB-200: R1 H - S1 base 1 h >= 2 pp and > 2 SE | R2 removal >= 90 % | R3 S3 - S2 novel 7 days <= -1 pp, 95 % CI < 0 | '
                 'R4 S1 - H at 1 h | R5 WAd - HWAd | R6 TEEN T0-T4')
        for rec in recs:
            r = rec['variants']['plain']['R']
            L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): R1 {V(r['R1']['outcome'])} {fmt_ci(r['R1']['g0'])} | R2 "
                     f"{V(r['R2']['outcome'])} {r['R2']['removal'] * 100:.1f} % (S2 - Hs {V(r['R2']['S2_Hs_label'])}, r_max {r['R2']['S2_Hs']['r_max']:.2f}) | "
                     f"R3 {V(r['R3']['outcome'])} {ci95(r['R3'])} | R4 all {V(r['R4']['acc_all']['outcome'])} {ci95(r['R4']['acc_all']['at_decision'])}, HM "
                     f"{V(r['R4']['HM']['outcome'])} {ci95(r['R4']['HM']['at_decision'])} | R5 {V(r['R5']['outcome'])} (r_max {r['R5']['block']['r_max']:.2f}; "
                     f"removal {r['R5']['removal'] * 100:.1f} %)")
            for var, v in rec['variants'].items():
                if var == 'plain':
                    continue
                t = v['R6']
                L.append(f"        {var:<10}: T0 {V(t['T0']['outcome'])} (HM {t['T0']['delta']['HM']:+.2f}) | T1 {V(t['T1']['outcome'])} {fmt_ci(t['T1']['g0'])} | "
                         f"T2 {V(t['T2']['outcome'])} {t['T2']['removal'] * 100:.1f} % | T3 {V(t['T3']['outcome'])} {ci95(t['T3'])} | T4 all "
                         f"{V(t['T4']['acc_all']['outcome'])}, HM {V(t['T4']['HM']['outcome'])}")
    if claims is not None and allowed:
        cC, cR = claims.get('C'), claims.get('R')

        def yn(x):
            return 'pending (a benchmark is missing)' if x is None else ('YES' if x else 'NO')
        if cC:
            L.append(f"  CLAIMS (three benchmarks; primary settings unless stated; datasets present: {', '.join(cC['datasets'])})")
            for key, word in (('CA1', 'CNd higher all-class accuracy than S2 at 1 h'), ('CA1_every', 'at every offset'),
                              ('CA2', 'base accuracy non-inferior at every offset'), ('CA2_1h', 'base accuracy non-inferior at 1 h'),
                              ('CB1', 'CNd removes the age effect (28 tests)'), ('CB1_pass', 'removed or youth benefit (E2 reading)'),
                              ('age_ok', 'age residual of CNd not worse than S2'),
                              ('newest_ok', 'newest-session residual of CNd not worse than S2'), ('N1', 'CNs removes the age effect'),
                              ('N2', 'CNs equivalent to S2'), ('N3', 'CNd above CNs'), ('M1', 'HCNd above Hs'),
                              ('M2', 'mostly static (share above one half)'), ('M1_with_CA1', 'M sentence 1: CA1 and M1'),
                              ('M_both', 'M sentence 2: CA1, M1 and M2')):
                c = cC[key]
                L.append(f"    {key:<10} {word}: {yn(c['three_benchmarks_primary'])}; all 12 settings: {yn(c['all_settings'])}"
                         + (f" | exceptions: {'; '.join(c['exceptions'])}" if c['exceptions'] else ''))
            L.append(f"    CB2 (newest session, primary): {'; '.join(cC['CB2_primary'])}; no residual on all three: {yn(cC['CB2_residual_all_three_primary'])}")
            for key in ('teen_code_CB1', 'teen_code_CA1'):
                c = cC[key]
                L.append(f"    {key}: primary and native of all three: {yn(c['primary_and_native'])}; all 12: {yn(c['all_settings'])}"
                         + (f" | exceptions: {'; '.join(c['exceptions'])}" if c['exceptions'] else ''))
            d = cC['D']
            if d['outcome'] is None:
                L.append(f"  DECISION D (contribution 3): {d['note']}")
            else:
                L.append(f"  DECISION D (contribution 3): {d['outcome']}" + (f" | failed criteria: {'; '.join(d['failed'])}" if d['failed'] else '')
                         + ' | r_max CNd / S2: ' + ', '.join(f"{ds} {x['CNd']:.2f} / {x['S2']:.2f}" for ds, x in d['r_max'].items())
                         + ' | r_new CNd / S2: ' + ', '.join(f"{ds} {x['CNd']:.2f} / {x['S2']:.2f}" for ds, x in d['r_new'].items()))
        if cR:
            for key, c in cR.items():
                if c.get('three_benchmarks_primary') is None:
                    L.append(f'  CLAIM R {key}: pending (CUB-200 outcomes missing)')
                    continue
                L.append(f"  CLAIM R {key} ({c['variant']}, {c['good']}): all three benchmarks, primary: {'YES' if c['three_benchmarks_primary'] else 'NO'}; "
                         f"native: {'YES' if c['native'] else 'NO'}; all 12 settings: {'YES' if c['all_settings'] else 'NO'} | CUB-200: "
                         + ', '.join(f'{s} {o}' for s, o in c['cub200'].items()) + (f" | exceptions: {'; '.join(c['exceptions'])}" if c['exceptions'] else ''))
        for n in claims.get('notes', []):
            L.append(f'  note: {n}')
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def save_csv33(path, blocks, dn):
    """Mean and SE per cell (pp): the 6 metrics, HM and the newest-session accuracy."""
    with open(path, 'w', encoding='utf-8') as f:
        f.write('dataset,setting,variant,read_model,policy,offset,metric,mean_pct,se_pct,n_seeds\n')
        for ds, setting, var, res, pols in blocks:
            n = res['acc_base'].shape[0]
            for ri, rm in enumerate(e3s.READ_MODELS):
                for pi, p in enumerate(pols):
                    for m in list(e3s.METRICS) + ['HM', 'newest_session']:
                        if m == 'HM':
                            v_all = r33.metric_pp(res, pols, p, 'HM', rm)
                        elif m == 'newest_session':
                            v_all = res['acc_sess'][:, ri, pi, :, -1] * 100
                        else:
                            v_all = res[m][:, ri, pi, :] * 100
                        for j, name in enumerate(dn):
                            v = v_all[:, j]
                            f.write(f'{ds},{setting},{var},{rm},{p},{name},{m},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(n):.4f},{n}\n')


def write_decision(out_dir, dataset, sfx, txt, record):
    with open(os.path.join(out_dir, f'E33_decision_{dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt)
    with open(os.path.join(out_dir, f'E33_decision_{dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(record, f, indent=1, ensure_ascii=False)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=list(DATASETS))
    ap.add_argument('--features', default=None, help='default: ../e1_fscil/features/features_<dataset>_cec.npz')
    ap.add_argument('--parts', default=None, help='subset of the parts (code tests on synthetic data only; no rule outcomes); default: all')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--e32_results_dir', default=os.path.join(HERE, 'results'))
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = load_json(os.path.join(HERE, 'e33_config.json'))
    cfg_hash = canonical_sha256(cfg)
    cfg32 = load_json(os.path.join(HERE, 'e32_config.json'))
    hashes = dict(e1=canonical_sha256(load_json(os.path.join(e3s.E1_DIR, 'e1_config.json'))),
                  e2=canonical_sha256(load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))),
                  e3=canonical_sha256(load_json(os.path.join(HERE, 'e3_config.json'))), e32=canonical_sha256(cfg32))
    say(f'e33_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    say('e32/e3/e2/e1_config.json: ' + ', '.join(f'{k} {hashes[k][:16]}...' for k in ('e32', 'e3', 'e2', 'e1')))
    dep = cfg['depends_on']
    if (hashes['e1'], hashes['e2'], hashes['e3'], hashes['e32']) != (dep['e1_config_sha256'], dep['e2_config_sha256'],
                                                                     dep['e3_config_sha256'], dep['e32_config_sha256']):
        raise SystemExit('e1/e2/e3/e32_config.json is not the frozen pre-registration named in e33_config.json: stop')
    mism = [k for k, v in cfg['common']['must_equal_e32_config'].items() if dotted(cfg, k) != dotted(cfg32, v)]
    if mism:
        raise SystemExit(f'e33_config differs from e32_config in {mism}: stop')
    code = {f'{os.path.basename(d)}/{f}': file_sha256(os.path.join(d, f)) for d, f in CODE_FILES}
    code_lf = code_hashes_lf()
    say('code SHA-256: ' + ', '.join(f'{k} {v[:12]}' for k, v in code.items()))
    pin = code_pin_mismatch(cfg, code_lf)
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e33_config.json (LF-normalized SHA-256): {pin}: stop')
    D = cfg['datasets'][args.dataset]
    parts_all = D['parts']
    parts = parts_all if args.parts is None else [p for p in parts_all if p in args.parts.split(',')]
    subset = parts != parts_all
    default_features = os.path.join(e3s.E1_DIR, 'features', f'features_{args.dataset}_cec.npz')
    fpath = args.features or default_features
    if subset and real_features_refused(fpath, default_features, None, args.dataset):
        raise SystemExit('code tests (--parts) are for synthetic features only: give --features <synthetic file>: stop')
    if not os.path.exists(fpath):
        raise SystemExit(f'features not found: {fpath}')
    feat = np.load(fpath)
    fhash = arrays_sha256(feat)
    if subset and real_features_refused(fpath, default_features, fhash, args.dataset):
        raise SystemExit('code tests (--parts) are for synthetic features only: this file has the arrays of the real features: stop')
    say(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fhash} | base train {feat["train_base_feats"].shape}, '
        f'sessions {feat["session_feats"].shape}, test {feat["test_feats"].shape}')
    if args.dataset == 'cub200':
        inputs_ok, info, input_details = e33s.check_inputs_cub200(fpath, fhash, D)
    else:
        inputs_ok, info = e12.check_inputs(fpath, fhash, args.dataset)
        input_details = None
    say(info)
    C = cfg['common']
    wt = [d * DAY for d in D['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    W = dict(wt=wt, dts=dts, dn=C['eval_offset_names'], seeds=C['seeds_confirmation'], seeds_regression=C['seeds_regression'],
             j_dec=dts.index(float(C['decision_offset_s'])))
    assert cfg['calibration_delay_s'] == e3s.CAL_DELAY
    say(f"parts: {', '.join(p + ' (' + PART_TITLES[p] + ')' for p in parts)}" + ('  [SUBSET: code test only, no rule outcomes]' if subset else ''))
    import e33_selftest
    t_q = time.time()
    quick = e33_selftest.quick_checks(wt, dts, cfg)
    say(f"engine identity checks on a synthetic task: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed ({time.time() - t_q:.0f} s)"
        + ''.join(f"\n  FAILED: {n} ({d})" for n, ok, d in quick if not ok))
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    base_record = dict(config_sha256=cfg_hash, e32_config_sha256=hashes['e32'], e3_config_sha256=hashes['e3'], e2_config_sha256=hashes['e2'],
                       e1_config_sha256=hashes['e1'], code_sha256=code, code_sha256_lf=code_lf, features_sha256=fhash, inputs_info=info,
                       input_details=jsonable(input_details), engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick],
                       dataset=args.dataset)
    variants_run = list(cfg['teen']['variants']) if ({'T', 'R'} & set(parts)) else ['plain']   # a code test without T and R: plain only

    def stop(label, problems, prep=None, reg=None):
        validity = dict(summary=f"{label}: input checks {'passed' if inputs_ok else 'FAILED'}; problems: {'; '.join(problems)}",
                        verdicts_allowed=False, problems=problems, parts_run=parts, stopped_before_confirmation_runs=True)
        txt = early_text(args.dataset, validity, info, quick, prep, reg, cfg_hash)
        say('\n' + txt)
        rec = dict(base_record, verdict_summary=None, results=None, numbers_without_verdict=None, validity=validity, regression=reg,
                   class_vectors=None if prep is None else jsonable({k: prep[k] for k in ('task_structure', 'build_task_identity',
                                                                                          'class_vector_checks', 'problems')}))
        write_decision(out_dir, args.dataset, '_subset_invalid' if subset else '_invalid', txt, rec)
        say(f'\nE3.3 stopped ({time.time() - t_all:.0f} s): no seed 10-19 simulation was run.')
        return dict(allowed=False, validity=validity, text=txt, claims=None)

    if not inputs_ok:
        return stop('INVALID-INPUT', ['input checks failed'])
    if not all(ok for _, ok, _ in quick):
        return stop('INVALID', ['engine identity check failed'])
    prep = prepare(cfg, feat, args.dataset, variants_run)
    say(f"class vectors: structure {prep['task_structure']}" + (f" | identity with E1 build_task {prep['build_task_identity']}" if prep['build_task_identity'] else '')
        + f" | problems: {prep['problems'] or 'none'}")
    if prep['problems']:
        return stop('INVALID', prep['problems'], prep=prep)
    reg = None
    if D['e32_regression']:
        t0 = time.time()
        e32_path = os.path.join(args.e32_results_dir, f'e32_{args.dataset}_T.npz')
        reg = regression(cfg, prep, args.dataset, W, fhash, e32_path, variants_run)
        say(f"E3.2 regression (seeds 0-9, 15 policies): {reg['status']} ({reg.get('note', '')}{'' if 'values' not in reg else str(reg['values']) + ' values'}; "
            f"{time.time() - t0:.0f} s)")
        if reg['status'] in ('FAILED', 'SKIPPED'):
            return stop('INVALID', [f"E3.2 regression {reg['status']}"], prep=prep, reg=reg)
    R = confirm(cfg, prep, args.dataset, W, variants_run)
    problems = R['problems']
    allowed = not problems and not subset
    label = 'INVALID' if problems else ('CODE TEST (subset of parts)' if subset else 'valid')
    sfx = '' if allowed else (('_subset_invalid' if problems else '_subset') if subset else '_invalid')
    validity = dict(summary=f"{label}: input checks passed; problems: {'; '.join(problems) if problems else 'none'}", verdicts_allowed=bool(allowed),
                    problems=problems + (['subset of parts'] if subset else []), parts_run=parts, stopped_before_confirmation_runs=False)
    np.savez_compressed(os.path.join(out_dir, f'e33_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, settings=D['settings'], variants=variants_run, policies=cfg['policies']['policies_run'],
        read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=W['dn'], seeds=W['seeds'], write_days=D['write_days'],
        config_sha256=cfg_hash, features_sha256=fhash,
        keys='<repr>_<model>_<variant>_<array>; <repr>_<variant>_P / _softmax_weights (TEEN variants)')), **R['arrays'])
    save_csv33(os.path.join(out_dir, f'e33_{args.dataset}_summary{sfx}.csv'), R['blocks'], W['dn'])
    claims, summary_v = None, None
    if allowed:
        rows_C, rows_R = summary_rows(R['records'], args.dataset)
        summary_v = dict(C=rows_C, R=rows_R)
        others, notes = other_files(out_dir, args.dataset, cfg_hash, code_lf)
        all_C = rows_C + [r for o in others.values() for r in o.get('C', [])]
        cub_R = rows_R if args.dataset == 'cub200' else (others.get('cub200') or {}).get('R', [])
        claims = dict(C=r33.claims_C(all_C), notes=notes)
        claims['R'] = r33.claims_R(cub_R, cfg['parts']['R']['recorded_outcomes']) if cub_R else None
        summary_v['claims'] = claims
    txt = decision_text(R, cfg, cfg_hash, args.dataset, validity, claims, info, reg)
    say('\n' + txt)
    numbers = jsonable(dict(records=R['records'], regression=reg, task_structure=prep['task_structure'],
                            build_task_identity=prep['build_task_identity'], class_vector_checks=prep['class_vector_checks']))
    write_decision(out_dir, args.dataset, sfx, txt, dict(base_record, verdict_summary=jsonable(summary_v), results=(numbers if allowed else None),
                                                        numbers_without_verdict=(None if allowed else scrub(numbers)),
                                                        validity=jsonable(validity), regression=reg))
    say(f'\nE3.3 finished ({time.time() - t_all:.0f} s).')
    return dict(allowed=allowed, validity=validity, text=txt, claims=claims)


if __name__ == '__main__':
    main()
