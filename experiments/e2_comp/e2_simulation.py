"""E2 (stage 2, CPU, NumPy only): pre-registered comparison of compensation policies, calibration granularity and
calibration schedules on the FSCIL benchmark, using the features extracted by E1.1.

Usage (PC: conda env pcm_sim, from D:\\Project\\PCM_DriftAge\\e2_comp; or a Colab cell):
    python run_step.py --tag cifar100 e2_simulation.py --dataset cifar100
Inputs : ../e1_fscil/features/features_<dataset>_cec.npz and e1_1_manifest_<dataset>.json   (E1.1)
         ../e1_fscil/e1_config.json   the primary setting of E2 must equal the E1 primary setting
         e2_config.json               frozen pre-registration of E2 (its SHA-256 is printed)
         ../e1_fscil/results_pc or ../e1_fscil/results   E1 summary files and G0 decision (regression check)
Outputs (folder results/, or --results_dir):
         results/E2_decision_cifar100.txt / .json                (primary dataset)
         results/E2_replication_mini_imagenet.txt / .json        (miniImageNet)
         results/e2_<dataset>_<repr>_<model>.npz                  every metric per seed/read model/policy/session/time
         results/e2_<dataset>_<repr>_<model>_summary.csv          mean and standard error per cell
         results/e2_<dataset>_<repr>_<model>_E2-{A..E}_*.png       five figures
The primary setting runs first and its decision file is written before any secondary setting is computed.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

import e2_sim as es
import e2_rules as er

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, es.E1_DIR)
import e1_2_g0_simulation as e12   # noqa: E402  (build_task, make_device_model, check_inputs; E1 code, unchanged)
import fscil_sim as fs             # noqa: E402

DAY = es.DAY
SOFT = 'no G0-type effect'


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def say(*a):
    print(*a, flush=True)


def fmt_ci(st, lo='lo90', hi='hi90'):
    return f"{st['mean']:+.2f} [{st[lo]:+.2f}, {st[hi]:+.2f}]"


def e1_regression(res, names, K, dt_names, e1_dir, dataset, tag, dec_point, tol):
    """Compare the E1 policies (read model SAME) with the E1 summary file and G0 decision of the same setting."""
    rm = es.READ_MODELS.index('SAME')
    mine = {}
    for m in fs.METRICS:
        for p in es.E1_POLICIES:
            pi = names.index(p)
            for k in range(K + 1):
                for j, dn in enumerate(dt_names):
                    v = res[m][:, rm, pi, k, j] * 100
                    if np.all(np.isnan(v)):
                        continue
                    mine[(str(k), dn, p, m)] = (float(f'{np.nanmean(v):.4f}'), float(f'{np.nanstd(v, ddof=1) / np.sqrt(len(v)):.4f}'))
    tried = []
    for sub in ('results_pc', 'results'):
        path = os.path.join(e1_dir, sub, f'e1_2_{tag}_summary.csv')
        if not os.path.exists(path):
            continue
        ref = {}
        with open(path, encoding='utf-8') as f:
            next(f)
            for line in f:
                k, dn, p, m, mean, se, n = line.rstrip('\r\n').split(',')
                ref[(k, dn, p, m)] = (float(mean), float(se))
        keys = set(ref) | set(mine)
        missing = [key for key in keys if key not in ref or key not in mine]
        dmax, n_diff = 0.0, 0
        for key in keys:
            if key in ref and key in mine:
                dd = max(abs(ref[key][0] - mine[key][0]), abs(ref[key][1] - mine[key][1]))
                dmax = max(dmax, dd)
                n_diff += dd > 0
        g0 = None
        if dec_point is not None:
            dpath = os.path.join(e1_dir, sub, f'E1_G0_decision_{dataset}.json')
            if not os.path.exists(dpath):
                g0 = float('inf')
            else:
                k_dec, j_dec = dec_point
                iH, iS1 = names.index('H'), names.index('S1')
                d = (res['acc_base'][:, rm, iH, k_dec, j_dec] - res['acc_base'][:, rm, iS1, k_dec, j_dec]) * 100
                e1d = load_json(dpath)['per_seed_delta_pp']
                g0 = float(np.max(np.abs(np.array([round(float(x), 3) for x in d]) - np.asarray(e1d))))
        ok = (not missing) and dmax <= tol['cell_pp'] and (g0 is None or g0 <= tol['g0_per_seed_pp'])
        status = ('EXACT' if (not missing and dmax == 0 and (g0 is None or g0 == 0)) else
                  ('WITHIN TOLERANCE' if ok else 'FAILED'))
        tried.append(dict(folder=sub, status=status, cells=len(keys), missing_cells=len(missing),
                          cells_differing=int(n_diff), max_abs_diff_pp=dmax, g0_max_abs_diff_pp=g0))
        if ok:
            return dict(**tried[-1], tried=tried)
    if not tried:
        return dict(status='SKIPPED', note='no E1 summary file of this setting in results_pc or results', tried=[])
    return dict(**tried[-1], tried=tried)


def save_summary_csv(res, names, K, dt_names, path):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('read_model,session,offset,policy,metric,mean_pct,se_pct,n_seeds\n')
        n = res['acc_base'].shape[0]
        for ri, rm in enumerate(es.READ_MODELS):
            for pi, p in enumerate(names):
                for k in range(K + 1):
                    for j, dn in enumerate(dt_names):
                        for m in es.METRICS:
                            v = res[m][:, ri, pi, k, j] * 100
                            if not np.all(np.isnan(v)):
                                f.write(f'{rm},{k},{dn},{p},{m},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(n):.4f},{n}\n')
                        if k == K:
                            for a in range(K + 1):
                                v = res['acc_sess'][:, ri, pi, k, j, a] * 100
                                f.write(f'{rm},{k},{dn},{p},acc_sess_{a},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(n):.4f},{n}\n')


def ms(v):
    v = np.asarray(v, dtype=float)
    return f'{np.nanmean(v):5.1f}±{np.nanstd(v, ddof=1) / np.sqrt(len(v)):3.1f}'


def print_policy_table(res, names, K, dt_names, rm_name, policies, title):
    rm = es.READ_MODELS.index(rm_name)
    say(f'\n{title} (read model {rm_name}, after the 9th write): base acc | novel acc | all acc | HM | base->newest | older->younger')
    for j, dn in enumerate(dt_names):
        for p in policies:
            pi = names.index(p)
            hm = er.harmonic_mean(res, names, rm_name, p, K, j)
            say(f'{dn:>8} | {p:<11} | {ms(res["acc_base"][:, rm, pi, K, j] * 100)} | {ms(res["acc_novel"][:, rm, pi, K, j] * 100)} | '
                f'{ms(res["acc_all"][:, rm, pi, K, j] * 100)} | {ms(hm)} | {ms(res["capture"][:, rm, pi, K, j] * 100)} | '
                f'{ms(res["to_younger"][:, rm, pi, K, j] * 100)}')


def decide(res, names, cfg, model, task, write_times, dts, dt_names, counts, dec_point, gratios):
    K = len(write_times) - 1
    out = {}
    for rm in es.READ_MODELS:
        out[rm] = dict(Q1=er.q1(res, names, cfg, K, dt_names, rm), Q2=er.q2(res, names, cfg, K, dt_names, rm),
                       Q3=er.q3(res, names, cfg, K, dt_names, rm, counts),
                       S3_reversal=er.s3_reversal(res, names, cfg, K, dt_names, rm))
    out['R2'] = er.r2(gratios, cfg, model, task, write_times, dts, dt_names)
    out['reallocation'] = er.reallocation(res, names, cfg, K, dec_point[1])
    k_dec, j_dec = dec_point
    rm_s = es.READ_MODELS.index('SAME')
    d = (res['acc_base'][:, rm_s, names.index('H'), k_dec, j_dec] - res['acc_base'][:, rm_s, names.index('S1'), k_dec, j_dec]) * 100
    g0 = dict(per_seed_delta_pp=[round(float(x), 3) for x in d], **er.paired(d, cfg))
    pc = cfg['rules']['precondition']
    g0['effect_present'] = bool(g0['mean'] >= pc['min_effect_pp'] and g0['mean'] > pc['se_multiplier'] * g0['se'])
    out['G0_recomputed'] = g0
    out['R2']['capture_simulated_S1_last_session'] = [float(np.mean(res['capture'][:, rm_s, names.index('S1'), K, j]) * 100)
                                                      for j in range(len(dts))]
    mu = out['R2']['mu_eff']
    for rm in es.READ_MODELS:
        for row in out[rm]['Q3']['rows']:
            row['analytic_worst_gain_error'] = float(row['ratio'] ** mu - 1)
    # pinned abstract numbers (reporting rule of the pre-registration)
    q3 = out['IND']['Q3']
    if q3['verdict'] != 'NONE':
        pols = [es.clock_name(q3['verdict'], p) for p in cfg['calibration']['log_clock_phases']]
        z_val = max(q3['calibrations_at_r_star'])
    else:
        pols, z_val = ['S2'], 'every evaluation'
    rm_i = es.READ_MODELS.index('IND')
    w_val = 0.0
    for pn in pols:
        for j in range(len(dts)):
            st = er.paired(er._diff(res, 'acc_base', rm_i, names.index(pn), names.index('Hs'), K, j), cfg)
            w_val = max(w_val, abs(st['lo90']), abs(st['hi90']))
    out['abstract_numbers'] = dict(X_pp=g0['mean'], W_pp=w_val, Z_calibrations_per_session=z_val, policies_for_W=pols)
    # test-set resampling (context only)
    dn_dec = dt_names[j_dec]
    ctx = [('S2', 'Hs', 'IND', m, dt_names) for m in cfg['rules']['Q1']['metrics']]
    ctx += [(ps, ph, 'IND', 'acc_base', [dn_dec]) for _, ps, ph in cfg['rules']['Q2']['ladder']]
    ctx += [(es.clock_name(r, 0), 'Hs', 'IND', 'acc_base', [dn_dec]) for r in sorted(cfg['calibration']['log_clock_ratios'])]
    out['bootstrap_context'] = er.bootstrap_context(res, names, cfg, ctx, K, dt_names)
    return out


def verdict_text(D, cfg, cfg_hash, setting_line, validity, K, dt_names, title='E2 DECISION'):
    q = D['IND']
    L = [f'{title} (pre-registered rules in e2_config.json)',
         f'  setting        : {setting_line}',
         f"  validity       : {validity['summary']}"]
    g0 = D['G0_recomputed']
    L.append(f"  G0 (recomputed): H - S1 at the decision point {g0['mean']:+.2f} pp (SE {g0['se']:.2f}); per seed {g0['per_seed_delta_pp']}")
    if not validity['verdicts_allowed']:
        L.append('  VERDICTS       : withheld (' + validity['summary'] + ')')
        L.append(f'  config SHA-256 : {cfg_hash}')
        return '\n'.join(L) + '\n'
    margin = cfg['rules']['equivalence_margin_pp']
    L.append(f"  Q1  S2 - Hs    : {q['Q1']['verdict']}" + (f" ({q['Q1']['reading']})" if q['Q1']['reading'] else '') +
             f"  (read model IND; margin +-{margin} pp, 90 % CI)")
    for t in q['Q1']['tests']:
        L.append(f"        {t['metric']:<10} {t['offset']:>7}: {fmt_ci(t)} {'ok' if t['equivalent'] else 'NOT EQUIVALENT'}")
    L.append(f"  Q2  g*         : {q['Q2']['verdict']}  (fixed sequence from the finest level)")
    for lv in q['Q2']['levels']:
        wa = lv['worst_age']
        s = (f"        {lv['level']:<8} {lv['contrast']:<10}: age {'PASS' if lv['age_passes'] else 'FAIL'} "
             f"(worst {wa['metric']} {wa['offset']}: {fmt_ci(wa)})")
        if lv['worst_abs'] is not None:
            wb = lv['worst_abs']
            s += (f" | vs finer {'PASS' if lv['abs_passes'] else 'FAIL'} "
                  f"(largest gain of a finer level: {wb['contrast']} {wb['metric']} {wb['offset']}: {fmt_ci(wb)})")
        L.append(s)
    q3 = q['Q3']
    L.append(f"  Q3  r*         : {q3['verdict']}" + (f"  (calibrations per session until 7 days after the 9th write: {q3['calibrations_at_r_star']})"
                                                     if q3['verdict'] != 'NONE' else ''))
    for row in q3['rows']:
        w = row['worst']
        L.append(f"        r = {row['ratio']:<5g} vs Hs {'PASS' if row['passes'] else 'FAIL'}  base group {row['calibrations_per_session'][0]:>3} calibrations  "
                 f"analytic worst gain error {row['analytic_worst_gain_error'] * 100:4.1f} %  (worst {w['contrast']} {w['metric']} {w['offset']}: {fmt_ci(w)})"
                 f"  | vs S2 {'PASS' if row['passes_vs_S2'] else 'FAIL'}")
    s3 = q['S3_reversal']
    L.append(f"  S3 reversal    : {s3['verdict']}  (novel accuracy S3 - S2 at {s3['offset']}: {fmt_ci(s3, 'lo95', 'hi95')}, 95 % CI; needs mean <= -{margin})")
    r2 = D['R2']
    L.append(f"  R2 (gain law)  : {r2['verdict']}  (single-exponent law, max |law/sim - 1| {r2['max_abs_resid'] * 100:.2f} % over "
             f"{len(r2['resid']) * len(r2['resid'][0])} points, tolerance {r2['tolerance'] * 100:.0f} %; {r2['n_device_seeds']} device seeds, "
             f"largest relative SE of the simulated ratio {r2['max_rel_se'] * 100:.2f} %)")
    L.append(f"        mu_eff {r2['mu_eff']:.4f} (95 % CI {r2['mu_eff_ci95'][0]:.4f}-{r2['mu_eff_ci95'][1]:.4f}); target-conductance-weighted mean "
             f"drift exponent {r2['mu_weighted_target']:.4f}; semi-analytic curve (E1-C) vs simulation: max |dev| {r2['max_abs_semi_dev'] * 100:.2f} %, "
             f"mean {r2['mean_semi_dev'] * 100:+.2f} %")
    L.append('        capture of base queries by the newest session (%), predicted by the law / simulated S1: ' +
             ', '.join(f"{dn} {a:.1f}/{b:.1f}" for dn, a, b in zip(dt_names, r2['capture_predicted_last_session'],
                                                                 r2['capture_simulated_S1_last_session'])))
    ra = D['reallocation']
    L.append(f"  reallocation   : newest session {ra['newest_verdict']} (S1 - H {fmt_ci(ra['newest'], 'lo95', 'hi95')}); "
             f"older sessions on average {ra['older_verdict']} (mean of 1-{K - 1}: {fmt_ci(ra['older_mean'], 'lo95', 'hi95')}); "
             f"gain grows with recency {ra['trend_verdict']} (slope per session {fmt_ci(ra['trend_slope'], 'lo95', 'hi95')}), 95 % CI")
    L.append('        S1 - H accuracy per true session at the decision point: ' +
             ', '.join(f"{s}: {st['mean']:+.1f}" for s, st in enumerate(ra['per_session'])))
    s = D['SAME']
    L.append(f"  read model SAME (secondary): Q1 {s['Q1']['verdict']} | Q2 g* {s['Q2']['verdict']} | Q3 r* {s['Q3']['verdict']} | "
             f"S3 reversal {s['S3_reversal']['verdict']}")
    diff = [n for n in ('Q1', 'Q2', 'Q3', 'S3_reversal') if s[n]['verdict'] != q[n]['verdict']]
    L.append('        verdicts that depend on the read model: ' + (', '.join(diff) if diff else 'none'))
    a = D['abstract_numbers']
    L.append(f"  abstract numbers (pinned): [X] {a['X_pp']:.2f} pp | [W] {a['W_pp']:.2f} pp ({', '.join(a['policies_for_W'])} vs Hs, "
             f"largest |90 % bound| of base accuracy) | [Z] {a['Z_calibrations_per_session']} calibrations per session")
    L.append('  context only (test-set resampling, 95 %, images / classes):')
    for b in D['bootstrap_context']:
        L.append(f"        {b['contrast']:<16} {b['metric']:<10} {b['offset']:>7}: {b['mean']:+.2f}  "
                 f"images [{b['images_95'][0]:+.2f}, {b['images_95'][1]:+.2f}]  classes [{b['classes_95'][0]:+.2f}, {b['classes_95'][1]:+.2f}]")
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def replication_text(D, cfg, cfg_hash, setting_line, validity, out_dir):
    """miniImageNet: the pre-registered replication criteria (never change a CIFAR-100 verdict)."""
    q = D['IND']
    ref_path = os.path.join(out_dir, 'E2_decision_cifar100.json')
    ref, ref_note = None, 'results/E2_decision_cifar100.json not found'
    if os.path.exists(ref_path):
        J = load_json(ref_path)
        if J['validity']['verdicts_allowed'] and J['verdicts'] is not None:
            ref = J['verdicts']['IND']
        else:
            ref_note = 'the CIFAR-100 run has no valid verdicts'
    g0 = D['G0_recomputed']
    valid = validity['verdicts_allowed']
    crit = [('1 G0-type effect (>= 2.0 pp and > 2 SE)', g0['effect_present'], f"{g0['mean']:+.2f} pp (SE {g0['se']:.2f})")]
    if not g0['effect_present']:
        for name in ('2 Q1 EQUIVALENT', '3 CIFAR-100 g* passes', '4 CIFAR-100 r* passes', '5 R2 PASS'):
            crit.append((name, None, 'NOT EVALUATED: no G0-type effect to remove'))
    else:
        crit.append(('2 Q1 EQUIVALENT', q['Q1']['verdict'] == 'EQUIVALENT',
                     q['Q1']['verdict'] + (f" ({q['Q1']['reading']})" if q['Q1']['reading'] else '')))
        if ref is None:
            crit.append(('3 CIFAR-100 g* passes', None, 'NOT EVALUATED: ' + ref_note))
            crit.append(('4 CIFAR-100 r* passes', None, 'NOT EVALUATED: ' + ref_note))
        else:
            g_ref = ref['Q2']['verdict']
            if g_ref == 'NONE':
                crit.append(('3 CIFAR-100 g* passes', None, 'NOT EVALUATED: CIFAR-100 g* is NONE'))
            else:
                lvls = [lv['level'] for lv in q['Q2']['levels']]
                ok = all(lv['age_passes'] and lv['abs_passes'] for lv in q['Q2']['levels'][lvls.index(g_ref):])
                crit.append((f'3 CIFAR-100 g* ({g_ref}) passes', ok, f"miniImageNet g* {q['Q2']['verdict']}"))
            r_ref = ref['Q3']['verdict']
            if r_ref == 'NONE':
                crit.append(('4 CIFAR-100 r* passes', None, 'NOT EVALUATED: CIFAR-100 r* is NONE'))
            else:
                ok = all(row['passes'] for row in q['Q3']['rows'] if row['ratio'] <= r_ref)
                crit.append((f'4 CIFAR-100 r* ({r_ref:g}) passes', ok, f"miniImageNet r* {q['Q3']['verdict']}"))
        crit.append(('5 R2 PASS', D['R2']['verdict'] == 'PASS',
                     f"mu_eff {D['R2']['mu_eff']:.4f}, max |law/sim - 1| {D['R2']['max_abs_resid'] * 100:.2f} %"))
    L = ['E2 REPLICATION ON miniImageNet (pre-registered criteria in e2_config.json; never changes a CIFAR-100 verdict)',
         f'  setting        : {setting_line}', f"  validity       : {validity['summary']}"]
    out = []
    for name, ok, detail in crit:
        v = ('NO VERDICT (invalid run)' if not valid else
             ('NOT EVALUATED' if ok is None else ('REPLICATED' if ok else 'NOT REPLICATED')))
        out.append(dict(criterion=name, verdict=v, detail=detail))
        L.append(f'  {name:<40}: {v}  ({detail})')
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n', out


def jsonable(o):
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.floating, np.integer, np.bool_)):
        o = o.item()
    if isinstance(o, np.ndarray):
        return jsonable(o.tolist())
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None)
    ap.add_argument('--e1_dir', default=es.E1_DIR)
    ap.add_argument('--no_figures', action='store_true')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args()
    cfg = load_json(os.path.join(HERE, 'e2_config.json'))
    cfg_hash = canonical_sha256(cfg)
    cfg1 = load_json(os.path.join(args.e1_dir, 'e1_config.json'))
    say(f'e2_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    say(f'e1_config.json: {cfg1["name"]} {cfg1["version"]} | SHA-256 (canonical) {canonical_sha256(cfg1)}')
    P = cfg['primary']
    mism = [k for k in P['must_equal_e1_config'] if P[k] != cfg1['primary'][k]]
    if mism:
        raise SystemExit(f'e2_config primary differs from e1_config primary in {mism}: fix the configuration')
    fpath = args.features or os.path.join(args.e1_dir, 'features', f'features_{args.dataset}_cec.npz')
    if not os.path.exists(fpath):
        raise SystemExit(f'features not found: {fpath} (run E1.1 first)')
    feat = np.load(fpath)
    fh = hashlib.sha256()
    for key in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[key]).tobytes())
    say(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fh.hexdigest()} | base train {feat["train_base_feats"].shape}, '
        f'sessions {feat["session_feats"].shape}, test {feat["test_feats"].shape}')
    inputs_ok, info = e12.check_inputs(fpath, fh.hexdigest(), args.dataset)
    say(info)
    write_times = [d * DAY for d in P['write_days']]
    dts = [float(x) for x in P['eval_offsets_s']]
    dt_names = P['eval_offset_names']
    K = len(write_times) - 1
    dec_point = (P['decision_point']['session'], dts.index(float(P['decision_point']['offset_s'])))
    seeds = P['seeds']
    cal = cfg['calibration']
    ratios, phases = cal['log_clock_ratios'], cal['log_clock_phases']
    assert cal['delay_s'] == es.CAL_DELAY
    r2_seeds = list(range(cfg['rules']['R2']['device_seeds']))
    assert r2_seeds[:len(seeds)] == list(seeds)
    counts = es.calibration_counts(write_times, write_times[-1] + dts[-1], ratios, phases)
    say('calibrations per session group until 7 days after the 9th write (sessions 0..8; phase 0 of each clock): ' +
        '; '.join(f'{k} {v}' for k, v in counts.items() if k.endswith('_p0') or k == 'S3'))
    out_dir = os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    settings = [(P['representation'], P['device_model'], P['device_params'])]
    for rep, mname, params in (('CL2N', 'PCMLike', P['device_params']), ('L2', 'PCMLike', P['device_params']),
                               ('CL2N', 'Hermes', {}), ('L2', 'Hermes', {})):
        if (rep, mname) != (P['representation'], P['device_model']):
            settings.append((rep, mname, params))
    is_primary_dataset = args.dataset == P['dataset']
    for si, (rep, mname, params) in enumerate(settings):
        first = si == 0
        model = e12.make_device_model(mname, params)
        task = e12.build_task(feat, rep)
        role = ('PRIMARY (E2 verdicts)' if (first and is_primary_dataset) else
                ('miniImageNet replication' if first else 'secondary (not a verdict)'))
        say(f'\n=== {role} | {args.dataset} | {rep} | {model.describe()} | {len(seeds)} seeds ===')
        t0 = time.time()
        res, POL = es.simulate(lambda s: task, model, seeds, write_times, dts, ratios, phases, primary=dec_point,
                               log=lambda msg: say(f'{msg} ({time.time() - t0:.0f} s)'))
        names = [p[0] for p in POL]
        tag = f'{args.dataset}_{rep}_{mname}'
        mm = res['s0_s1_pred_mismatch'].sum(0)
        reg = e1_regression(res, names, K, dt_names, args.e1_dir, args.dataset, tag,
                            dec_point if (first and is_primary_dataset) else None,
                            cfg['rules']['validity']['e1_regression_tolerance'])
        say(f'simulated in {time.time() - t0:.0f} s | clipped weights: {int(res["n_clipped"][0])} | S0/S1 prediction mismatches: '
            f'IND {int(mm[0])}, SAME {int(mm[1])} | E1 regression: {reg["status"]}'
            + (f" ({reg['folder']}: {reg['cells']} cells, {reg['cells_differing']} differing, max {reg['max_abs_diff_pp']:.4f} pp)"
               if reg.get('folder') else ''))
        t1 = time.time()
        gratios = es.gain_ratios(model, task, r2_seeds, write_times, dts, log=lambda msg: say(f'{msg} ({time.time() - t1:.0f} s)'))
        g_main = np.array([[res['gain_group'][s, k][:, k] / res['gain_group'][s, k][:, 0] for k in range(1, K + 1)]
                           for s in range(len(seeds))])
        gains_consistent = bool(np.array_equal(gratios[:len(seeds)], g_main))
        say(f'R2 gain ratios from {len(r2_seeds)} device seeds in {time.time() - t1:.0f} s | '
            f'first {len(seeds)} seeds identical to the main run: {gains_consistent}')
        D = decide(res, names, cfg, model, task, write_times, dts, dt_names, counts, dec_point, gratios)
        problems = []
        if not inputs_ok:
            problems.append('input checks failed')
        if int(mm.sum()) != 0:
            problems.append('S0/S1 mismatch')
        if reg['status'] in ('FAILED', 'SKIPPED'):
            problems.append(f"E1 regression {reg['status']}")
        if not gains_consistent:
            problems.append('R2 gain ratios inconsistent with the main run')
        if not D['G0_recomputed']['effect_present']:
            problems.append(SOFT)
        hard = [p for p in problems if p != SOFT]
        if first and is_primary_dataset:
            allowed = not problems
        else:
            allowed = not hard
        label = ('INVALID-INPUT' if not inputs_ok else ('INVALID' if hard else ('PRECONDITION NOT MET' if problems else '')))
        summary = ('input checks ' + ('passed' if inputs_ok else 'FAILED') + f' | S0/S1 mismatches {int(mm.sum())} | '
                   f"E1 regression {reg['status']} | R2 gains consistent {gains_consistent}" +
                   (f" -> {label} ({'; '.join(problems)})" if label and not allowed else '') +
                   (f" | note: {'; '.join(problems)}" if problems and allowed else ''))
        validity = dict(summary=summary, verdicts_allowed=bool(allowed), problems=problems, e1_regression=reg,
                        gains_consistent=gains_consistent)
        setting_line = f'{args.dataset} | {rep} | {model.describe()} | {len(seeds)} device seeds | primary read model IND'
        numbers = jsonable(D)
        if first and is_primary_dataset:
            txt = verdict_text(D, cfg, cfg_hash, setting_line, validity, K, dt_names)
            say('\n' + txt)
            with open(os.path.join(out_dir, f'E2_decision_{args.dataset}.txt'), 'w', encoding='utf-8') as f:
                f.write(txt)
            summary_v = None
            if allowed:
                summary_v = {rm: {k: numbers[rm][k]['verdict'] for k in ('Q1', 'Q2', 'Q3', 'S3_reversal')} for rm in es.READ_MODELS}
                summary_v.update(R2=numbers['R2']['verdict'], Q1_reading=numbers['IND']['Q1']['reading'],
                                 reallocation={k: numbers['reallocation'][k] for k in ('newest_verdict', 'older_verdict', 'trend_verdict')})
            with open(os.path.join(out_dir, f'E2_decision_{args.dataset}.json'), 'w', encoding='utf-8') as f:
                json.dump(dict(verdict_summary=summary_v, verdicts=(numbers if allowed else None),
                               numbers_without_verdict=(None if allowed else numbers), validity=jsonable(validity),
                               config_sha256=cfg_hash, features_sha256=fh.hexdigest(), setting=tag, counts=counts),
                          f, indent=1, ensure_ascii=False)
        elif first:
            rep_txt, crit = replication_text(D, cfg, cfg_hash, setting_line, validity, out_dir)
            say('\n' + rep_txt)
            with open(os.path.join(out_dir, f'E2_replication_{args.dataset}.txt'), 'w', encoding='utf-8') as f:
                f.write(rep_txt)
            with open(os.path.join(out_dir, f'E2_replication_{args.dataset}.json'), 'w', encoding='utf-8') as f:
                json.dump(dict(criteria=crit, numbers=numbers, validity=jsonable(validity), config_sha256=cfg_hash,
                               features_sha256=fh.hexdigest(), setting=tag, counts=counts), f, indent=1, ensure_ascii=False)
        else:
            say('\n' + verdict_text(D, cfg, cfg_hash, setting_line, validity, K, dt_names, title='SECONDARY SETTING (not a verdict)'))
        print_policy_table(res, names, K, dt_names, 'IND', ['S0', 'S1', 'S2n', 'S2', 'S2b', 'S2c', 'S3', 'H', 'H2n', 'Hs', 'Hb', 'Hc', 'F'],
                           'granularity and controls')
        print_policy_table(res, names, K, dt_names, 'IND', [es.clock_name(r, 0) for r in ratios], 'log clocks, phase 0')
        print_policy_table(res, names, K, dt_names, 'SAME', ['S2n', 'S2', 'S2b', 'S2c', 'S3', 'H2n', 'Hs', 'Hb', 'Hc'], 'granularity')
        meta = dict(dataset=args.dataset, representation=rep, device_model=mname, device_params=params,
                    device_describe=model.describe(), t0=model.t_0, write_days=P['write_days'], dts=dts, dt_names=dt_names,
                    seeds=seeds, policies=names, read_models=list(es.READ_MODELS), metrics=es.METRICS, ratios=ratios,
                    phases=phases, counts=counts, config_sha256=cfg_hash, features_sha256=fh.hexdigest(),
                    decision_point=list(dec_point), verdicts_allowed=bool(allowed),
                    title=f'{args.dataset}, {rep}, {model.name}, {len(seeds)} seeds')
        base = os.path.join(out_dir, f'e2_{tag}')
        np.savez_compressed(base + '.npz', meta_json=json.dumps(meta), decisions_json=json.dumps(numbers),
                            r2_gain_ratios=gratios, **res)
        save_summary_csv(res, names, K, dt_names, base + '_summary.csv')
        if not args.no_figures:
            import e2_figures
            paths = e2_figures.make_all(res, meta, D, cfg, base)
            say('figures: ' + ', '.join(os.path.basename(p) for p in paths))
    say('\nE2 finished.')


if __name__ == '__main__':
    main()
