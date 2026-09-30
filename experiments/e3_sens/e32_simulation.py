"""E3.2 (CPU, NumPy only): pre-registered supplementary experiment on the features extracted by E1.1.
  part T  TEEN-calibrated class vectors: does the drift-age bias persist, does session-wise recalibration still remove it,
          does write-time calibration still reverse it, and what does the bias do to all-class accuracy and the harmonic mean
  part W  dynamic weight aligning (WAd) and dynamic cosine normalization (CNd) re-applied at every evaluation
  part O  E3 part O (open versus closed loop, R7) on miniImageNet

Usage (Linux, PC or Colab; from the e3_sens folder):
    python run_step.py e32_selftest.py
    python run_step.py --tag cifar100 e32_simulation.py --dataset cifar100
    python run_step.py --tag mini_imagenet e32_simulation.py --dataset mini_imagenet
Inputs : ../e1_fscil/features/features_<dataset>_cec.npz and e1_1_manifest_<dataset>.json   (E1.1)
         ../e1_fscil/e1_config.json, ../e2_comp/e2_config.json, e3_config.json   (frozen; SHA-256 must match e32_config.json)
         ../e2_comp/results/e2_<dataset>_<repr>_<model>.npz (or _summary.csv)   E2 results (regression check)
         results/E3_decision_cifar100.json         E3 part O on CIFAR-100 (statements for both benchmarks; miniImageNet run)
         results/E32_decision_<other dataset>.json E3.2 of the other dataset, if present (statements for both benchmarks)
         e32_config.json                           frozen pre-registration of E3.2 (its SHA-256 is printed)
Outputs (folder results/, or --results_dir):
         E32_decision_<dataset>.txt / .json     verdicts of every part run for the dataset
         e32_<dataset>_T.npz                   every metric per seed / read model / policy / offset, per setting and variant;
                                               the TEEN-calibrated class vectors and softmax weights
         e32_<dataset>_O.npz                   part O runs (miniImageNet)
         e32_<dataset>_summary.csv             mean and standard error per cell
Rule outcomes are printed only in the final decision text of a valid run with all parts of the dataset. No figures are
made here; they can be drawn from the npz files afterwards (they do not enter any rule).
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

import e3_sim as e3s
import e3_rules as r3
import e32_sim as e32s
import e32_rules as r32

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, e3s.E1_DIR)
sys.path.insert(0, e3s.E2_DIR)
import e1_2_g0_simulation as e12   # noqa: E402  build_task, check_inputs (E1 code, unchanged)
import e2_rules as er              # noqa: E402
import e3_simulation as e3sim      # noqa: E402  helpers and open_loop_model_error (E3 code, unchanged)

DAY = e3s.DAY
PART_TITLES = {'T': 'TEEN-calibrated class vectors', 'W': 'dynamic weight aligning / cosine normalization',
               'O': 'open vs closed loop (miniImageNet)'}
CODE_FILES = [(e3s.E1_DIR, 'pcm_model.py'), (e3s.E1_DIR, 'fscil_sim.py'), (e3s.E1_DIR, 'e1_2_g0_simulation.py'),
              (e3s.E2_DIR, 'e2_sim.py'), (e3s.E2_DIR, 'e2_rules.py'), (HERE, 'e3_sim.py'), (HERE, 'e3_rules.py'),
              (HERE, 'e3_simulation.py'), (HERE, 'e32_sim.py'), (HERE, 'e32_rules.py'), (HERE, 'e32_simulation.py'),
              (HERE, 'e32_selftest.py')]
canonical_sha256, file_sha256, load_json, dotted, jsonable, fmt_ci = (e3sim.canonical_sha256, e3sim.file_sha256, e3sim.load_json,
                                                                      e3sim.dotted, e3sim.jsonable, e3sim.fmt_ci)
OTHER = {'cifar100': 'mini_imagenet', 'mini_imagenet': 'cifar100'}
OUTCOME_KEYS = {'outcome', 'outcome_SAME', 'verdict', 'reading', 'equivalent', 'noninferior', 'passes', 'effect_present', 'SE1', 'SE2',
                'O3_outcome', 'category', 'r_max_ci_excludes_0', 'mixed', 'failing', 'n_failing', 'signatures'}


def sig_text(sig):
    """Failing directions of a Q1-form block as one token (withheld as a whole in an invalid run)."""
    return (', '.join(sig['failing']) or '-') + (' (mixed: recency and over-correction)' if sig['mixed'] else '')


def sha256_lf(path):
    """SHA-256 of a text file with CRLF line ends normalized to LF (the same on Windows and Linux checkouts)."""
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read().replace(b'\r\n', b'\n')).hexdigest()


def code_hashes_lf():
    return {f'{os.path.basename(d)}/{f}': sha256_lf(os.path.join(d, f)) for d, f in CODE_FILES}


def code_pin_mismatch(cfg, hashes):
    """Code files whose LF-normalized SHA-256 differs from the pinned value in e32_config.json (depends_on.code_sha256_lf)."""
    pinned = cfg['depends_on'].get('code_sha256_lf', {})
    return sorted(k for k in set(pinned) | set(hashes) if pinned.get(k) != hashes.get(k))


def scrub(o):
    """Replace every rule outcome by 'withheld' (decision json of an invalid run or a code test)."""
    if isinstance(o, dict):
        return {k: ('withheld' if k in OUTCOME_KEYS else scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(v) for v in o]
    return o


def say(*a):
    print(*a, flush=True)


def ci95(st):
    return fmt_ci(st, 'lo95', 'hi95')


# ---------------------------------------------------------------- regression check (E2)
def e2_regression32(res, names, e2_results_dir, dataset, rep, mname, K, dt_names, tol_pp):
    """Policies E2 simulated (e32_sim.E2_POLICIES present in names) after the last write against the E2 npz (per seed)
    or, without it, the summary csv (4 decimals). As e3_simulation.e2_regression, with S2n and H2n included."""
    shared = [p for p in names if p in e32s.E2_POLICIES]
    base = os.path.join(e2_results_dir, f'e2_{dataset}_{rep}_{mname}')
    mets = list(e3s.METRICS) + ['acc_sess']
    if os.path.exists(base + '.npz'):
        with np.load(base + '.npz') as z:
            pol2 = json.loads(str(z['meta_json']))['policies']
            arrays = {m: z[m] for m in mets}
        exact, dmax, n = True, 0.0, 0
        for m in mets:
            for p in shared:
                if p not in pol2:
                    return dict(status='FAILED', source=os.path.basename(base + '.npz'), note=f'policy {p} missing in the E2 file')
                a = res[m][:, :, names.index(p)]
                b = arrays[m][:, :, pol2.index(p), K] if m != 'acc_sess' else arrays[m][:, :, pol2.index(p), K][..., :K + 1]
                if a.shape != b.shape:
                    return dict(status='FAILED', source=os.path.basename(base + '.npz'), note=f'{m}/{p}: shapes {a.shape} / {b.shape}')
                n += a.size
                if not np.array_equal(a, b, equal_nan=True):
                    exact = False
                    se = lambda x: np.nanstd(x, 0, ddof=1) / np.sqrt(x.shape[0])   # noqa: E731
                    dmax = max(dmax, float(np.nanmax(np.abs(np.nanmean(a, 0) - np.nanmean(b, 0)))) * 100,
                               float(np.nanmax(np.abs(se(a) - se(b)))) * 100)
        status = 'EXACT' if exact else ('WITHIN TOLERANCE' if dmax <= tol_pp else 'FAILED')
        return dict(status=status, source=os.path.basename(base + '.npz'), values=n, max_abs_diff_pp=dmax, policies=shared)
    if os.path.exists(base + '_summary.csv'):
        ref = {}
        with open(base + '_summary.csv', encoding='utf-8') as f:
            next(f)
            for line in f:
                rm, k, dn, p, m, mean, se, n = line.rstrip('\r\n').split(',')
                if int(k) == K:
                    ref[(rm, dn, p, m)] = (float(mean), float(se))
        dmax, n, missing = 0.0, 0, 0
        for ri, rm in enumerate(e3s.READ_MODELS):
            for p in shared:
                cells = [(m, j, res[m][:, ri, names.index(p), j]) for m in e3s.METRICS for j in range(len(dt_names))]
                cells += [(f'acc_sess_{a}', j, res['acc_sess'][:, ri, names.index(p), j, a]) for a in range(K + 1) for j in range(len(dt_names))]
                for m, j, v in cells:
                    v = v * 100
                    mine = (float(f'{np.nanmean(v):.4f}'), float(f'{np.nanstd(v, ddof=1) / np.sqrt(len(v)):.4f}'))
                    key = (rm, dt_names[j], p, m)
                    if key not in ref:
                        missing += 1
                        continue
                    n += 1
                    dmax = max(dmax, abs(mine[0] - ref[key][0]), abs(mine[1] - ref[key][1]))
        status = ('FAILED' if missing else ('EXACT' if dmax == 0 else ('WITHIN TOLERANCE' if dmax <= tol_pp else 'FAILED')))
        return dict(status=status, source=os.path.basename(base + '_summary.csv'), values=n, missing=missing,
                    max_abs_diff_pp=dmax, policies=shared)
    return dict(status='SKIPPED', source=None, note=f'no E2 result file e2_{dataset}_{rep}_{mname}.npz / _summary.csv in {e2_results_dir}')


# ---------------------------------------------------------------- part T (and W, from the same runs)
RES_KEYS = list(e3s.METRICS) + ['acc_sess', 'gain_group', 'wa_gamma', 'acc_nodrift', 'n_clipped', 's0_s1_pred_mismatch']


def run_part_T(cfg, feat, dataset, W):
    Tc = cfg['parts']['T']
    params = cfg['common']['device_params']
    hp_all = cfg['teen']['hyperparameters'][dataset]
    tol = cfg['validity']['tolerances']
    wt, dts, dn, seeds, K, j_dec = W['wt'], W['dts'], W['dn'], W['seeds'], W['K'], W['j_dec']
    pols = list(Tc['policies'])
    recs, arrays, blocks, tasks = [], {}, [], {}
    for rep, mname, role in Tc['settings'][dataset]:
        assert role in Tc['roles'], role
        if rep not in tasks:
            tasks[rep] = e12.build_task(feat, rep)
        task = tasks[rep]
        model = e3s.make_model(mname, params[mname])
        say(f'\n--- part T | {dataset} | {rep} | {model.describe()} | role: {role}')
        rec = dict(dataset=dataset, representation=rep, device_model=mname, role=role, variants={})
        runs = {}
        for var in Tc['variants']:
            t0 = time.time()
            hp = hp_all.get(var) if var != 'plain' else None
            tv, Wsm = e32s.make_variant(task, var, hp)
            chk = e32s.teen_checks(task, tv, Wsm, tol['unit_norm'], tol['softmax_sum']) if var != 'plain' else None
            ident = e32s.static_identities(tv['P'], tv['sess'])
            clip = e32s.clip_loss(tv['P'], tv['sess'])
            res = e32s.simulate_last32(tv, model, seeds, wt, dts, pols)
            runs[var] = res
            v = dict(hp=hp, teen_checks=chk, static=ident, clip=clip,
                     W0_ok=bool(ident['max_norm_dev'] <= tol['static_identity'] and ident['max_static_wa_gamma_dev'] <= tol['static_identity']),
                     s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()), n_clipped=int(res['n_clipped'][0]),
                     describe=model.describe(), W=r32.w_point(res, pols, cfg, dn),
                     capture_1min={p: float(np.mean(res['capture'][:, 0, pols.index(p), 0]) * 100) for p in pols},
                     acc_all_1h={p: float(np.mean(res['acc_all'][:, 0, pols.index(p), j_dec]) * 100) for p in pols},
                     HM_1h={p: float(np.mean(r32.hm_pp(res, pols, p, 0, j_dec))) for p in pols},
                     HM_offsets={p: [float(np.mean(r32.hm_pp(res, pols, p, 0, j))) for j in range(len(dn))] for p in pols})
            if var == 'plain':
                v['e2_regression'] = e2_regression32(res, pols, W['e2_results_dir'], dataset, rep, mname, K, dn,
                                                     tol['e2_regression_pp'])
                v['plain'] = r32.plain_point(res, pols, cfg, dn, j_dec)
            for m in RES_KEYS:
                arrays[f'{rep}_{mname}_{var}_{m}'] = res[m]
            if var != 'plain' and f'{rep}_{var}_P' not in arrays:
                arrays[f'{rep}_{var}_P'] = tv['P']
                arrays[f'{rep}_{var}_softmax_weights'] = Wsm
            blocks.append(('T', f'{rep}_{mname}', var, res, pols))
            rec['variants'][var] = v
            w1, c1 = v['W']['W1']['block'], v['W']['C1']['block']
            sw = r32.software(res)
            line = (f"  {var:<10}: software base/novel/all/HM {sw['acc_base']:.2f}/{sw['acc_novel']:.2f}/{sw['acc_all']:.2f}/{sw['HM']:.2f} | "
                    f"H - S1 base 1 h {fmt_ci(r3.g0_effect(res, pols, cfg, j_dec))} | S1 - H 1 h: all "
                    f"{np.mean(r32.metric_pp(res, pols, 'S1', 'acc_all', 0, j_dec) - r32.metric_pp(res, pols, 'H', 'acc_all', 0, j_dec)):+.2f}, HM "
                    f"{np.mean(r32.hm_pp(res, pols, 'S1', 0, j_dec) - r32.hm_pp(res, pols, 'H', 0, j_dec)):+.2f} | r_max WAd - HWAd {w1['r_max']:.2f} "
                    f"({w1['r_max_test']}), CNd - HCNd {c1['r_max']:.2f} ({c1['r_max_test']}) | clipped {v['n_clipped']} | {time.time() - t0:.0f} s")
            if var == 'plain':
                line += f" | E2 regression {v['e2_regression']['status']}"
            else:
                line += (f" | cosine to plain: min {chk['novel_cos_to_plain_min']:.3f}, mean {chk['novel_cos_to_plain_mean']:.3f} | largest norm "
                         f"loss by clipping {clip['max_rel_norm_loss'] * 100:.2f} %")
            say(line)
        for var in Tc['variants']:
            if var != 'plain':
                t = r32.t_point(runs[var], runs['plain'], pols, cfg, dn, j_dec)
                rec['variants'][var]['T'] = t
                say(f"  {var:<10}: removal {t['T2']['removal'] * 100:.1f} % (S2 - Hs r_max {t['T2']['S2_Hs']['r_max']:.3f}) | S3 - S2 novel 7 d "
                    f"{ci95(t['T3'])} | change of H - S1 vs plain {ci95(t['T1']['change_vs_plain'])} | software HM change "
                    f"{t['T0']['delta']['HM']:+.2f}; TEEN - plain under S2 at 1 h: HM {ci95(t['teen_minus_plain_1h']['S2']['HM'])}")
        recs.append(rec)
    return recs, arrays, blocks


# ---------------------------------------------------------------- part O (miniImageNet; E3 engine and rules unchanged)
def run_part_O(cfg, cfg3, feat, W):
    Oc = cfg['parts']['O']
    _, rep, mname = Oc['setting']
    params = cfg['common']['device_params'][mname]
    grid3 = {g[0]: g[2] for g in cfg3['parts']['S']['grid']}
    task = e12.build_task(feat, rep)
    nominal = e3s.make_model(mname, params)
    mu_nom = round(e3s.weighted_mean_mu(nominal, task), 4)
    pols = list(Oc['policies'])
    out, arrays, blocks = [], {}, []
    say(f'\n--- part O | miniImageNet | {rep} | {nominal.describe()} | mu_nom {mu_nom}')
    for gid in Oc['grid_points']:
        t0 = time.time()
        spec = grid3[gid]
        assert set(spec) <= {'drift_scale'} and Oc['true_drift_scale'][gid] == spec.get('drift_scale', 1.0), gid
        model = e3s.make_model(mname, params, **({'drift_scale': spec['drift_scale']} if 'drift_scale' in spec else {}))
        ol = e3s.open_loop_tables(nominal, model, task, W['wt'], W['dts'], mu_nom)
        res = e3s.simulate_last(task, model, W['seeds'], W['wt'], W['dts'], pols, ol=ol)
        pt = r3.open_loop_point(res, pols, cfg3, W['dn'], Oc['true_drift_scale'][gid])
        sens = r3.sensitivity_point(res, pols, cfg3, W['dn'], W['j_dec'])
        pt.update(id=gid, mu_nom=mu_nom, describe=model.describe(), s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()),
                  n_clipped=int(res['n_clipped'][0]), open_loop_model_error=e3sim.open_loop_model_error(res, ol),
                  sensitivity=dict(g0=sens['g0'], SE1=sens['SE1'], removal=sens['removal'], SE2=sens['SE2'],
                                   S2_Hs_r_max=sens['S2_Hs']['r_max'], S1_H_r_max=sens['S1_H']['r_max']),
                  capture_1min={p: float(np.mean(res['capture'][:, 0, pols.index(p), 0]) * 100) for p in pols})
        if gid == 'ref':
            pt['e2_regression'] = e2_regression32(res, pols, W['e2_results_dir'], 'mini_imagenet', rep, mname, W['K'], W['dn'],
                                                  cfg['validity']['tolerances']['e2_regression_pp'])
            pt['ol2_equals_ol2t'] = bool(all(np.array_equal(res[m][:, :, pols.index('OL2')], res[m][:, :, pols.index('OL2t')], equal_nan=True)
                                             for m in e3s.METRICS))
        for m in list(e3s.METRICS) + ['acc_sess', 'gain_group', 'n_clipped', 's0_s1_pred_mismatch']:
            arrays[f'{gid}_{m}'] = res[m]
        for n_ol, tab in ol.items():
            arrays[f'{gid}_table_{n_ol}'] = tab
        blocks.append(('O', f'{rep}_{mname}', gid, res, pols))
        me = pt['open_loop_model_error']
        say(f"  O {gid:<6} drift_scale {pt['drift_scale']:<4g}: r_max OL2 - S2 {pt['OL2_S2']['r_max']:.2f} ({pt['OL2_S2']['r_max_test']}), "
            f"OL2 - OL2t {pt['OL2_OL2t']['r_max']:.2f}, OL1 - S2 {pt['OL1_S2']['r_max']:.2f} | largest upper bound OL2t - S2 "
            f"{pt['O3']['worst']['hi90']:+.2f} | static: S0 - H base 1 h {fmt_ci(pt['static']['S0_minus_H_base_1h'])}, S3 - S2 novel 7 days "
            f"{fmt_ci(pt['static']['S3_minus_S2_novel_7days'])} | H - S1 base 1 h {fmt_ci(sens['g0'])}, removal {sens['removal'] * 100:.1f} % | "
            f"model error OL2 {me['OL2'] * 100:.2f} %, OL2t {me['OL2t'] * 100:.2f} % | {time.time() - t0:.0f} s"
            + (f" | E2 regression {pt['e2_regression']['status']}" if gid == 'ref' else ''))
        out.append(pt)
    return out, arrays, blocks


# ---------------------------------------------------------------- claims and report
def summary_rows(D, dataset):
    rows_T, rows_W = [], []
    for rec in D.get('T', []):
        for var, v in rec['variants'].items():
            base = dict(dataset=dataset, representation=rec['representation'], device_model=rec['device_model'], role=rec['role'])
            if var == 'plain':
                rows_W.append(dict(base, W1=v['W']['W1']['outcome'], W1_mixed=v['W']['W1']['signatures']['mixed'], C1=v['W']['C1']['outcome']))
            else:
                t = v['T']
                rows_T.append(dict(base, variant=var, T0=t['T0']['outcome'], T1=t['T1']['outcome'], T2=t['T2']['outcome'],
                                   T3=t['T3']['outcome'], T4_acc_all=t['T4']['acc_all']['outcome'], T4_HM=t['T4']['HM']['outcome']))
    return rows_T, rows_W


def other_dataset(results_dir, dataset, cfg_hash, code_lf):
    """Verdict summary of E3.2 for the other dataset if its decision file is valid and was made with the same configuration
    and the same code (LF-normalized SHA-256 of every code file)."""
    p = os.path.join(results_dir, f'E32_decision_{OTHER[dataset]}.json')
    if not os.path.exists(p):
        return None, f'E32_decision_{OTHER[dataset]}.json not found: this dataset only'
    J = load_json(p)
    if J.get('config_sha256') != cfg_hash:
        return None, f'E32_decision_{OTHER[dataset]}.json was made with another configuration: this dataset only'
    if J.get('code_sha256_lf') != code_lf:
        return None, f'E32_decision_{OTHER[dataset]}.json was made with other code: this dataset only'
    if not J.get('verdict_summary'):
        return None, f'E32_decision_{OTHER[dataset]}.json has no valid verdicts: this dataset only'
    return J['verdict_summary'], ''


def e3_part_O(e3_results_dir, e3_hash):
    """Part O verdicts of E3 (CIFAR-100) if the decision file is valid and belongs to the frozen e3_config.json."""
    p = os.path.join(e3_results_dir, 'E3_decision_cifar100.json')
    if not os.path.exists(p):
        return None
    J = load_json(p)
    if J.get('config_sha256') != e3_hash or not (J.get('validity') or {}).get('verdicts_allowed'):
        return None
    return (J.get('verdict_summary') or {}).get('O')


def decision_text(D, cfg, cfg_hash, dataset, validity, claims):
    allowed = validity['verdicts_allowed']

    def V(x):
        return x if allowed else 'withheld'
    L = [f'E3.2 DECISION (pre-registered rules in e32_config.json) | dataset {dataset}',
         f"  validity       : {validity['summary']}"]
    if not allowed:
        L.append('  RULE OUTCOMES  : withheld (' + '; '.join(validity['problems']) + '); numbers below are for diagnosis only')
    hp = cfg['teen']['hyperparameters'][dataset]
    if 'T' in D:
        L.append('  PART T  TEEN-calibrated class vectors (teen_code = official code, weight ' + f"{hp['teen_code']['weight']:g}"
                 + f"; teen_paper = paper Eq. 7, alpha {hp['teen_paper']['weight']:g}; softmax_t {hp['teen_code']['softmax_t']:g}). T1 H - S1 base 1 h "
                 '>= 2 pp and > 2 SE (SAME); T2 removal >= 90 % (IND); T3 S3 - S2 novel 7 days <= -1 pp, 95 % CI < 0; T4 S1 - H at 1 h, 95 % CI')
        for rec in D['T']:
            p = rec['variants']['plain']['plain']
            L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}) plain: H - S1 {fmt_ci(p['g0'])} | removal "
                     f"{p['removal'] * 100:.1f} % | S3 - S2 {ci95(p['S3_minus_S2_novel_7d'])} | S1 - H 1 h all {ci95(p['S1_minus_H_1h']['acc_all'])}, HM "
                     f"{ci95(p['S1_minus_H_1h']['HM'])} | software HM {p['software']['HM']:.2f} | E2 regression "
                     f"{rec['variants']['plain']['e2_regression']['status']}")
            for var, v in rec['variants'].items():
                if var == 'plain':
                    continue
                t = v['T']
                L.append(f"      {var:<10}: T0 {V(t['T0']['outcome'])} (software HM {t['T0']['delta']['HM']:+.2f}, novel {t['T0']['delta']['acc_novel']:+.2f}, "
                         f"base {t['T0']['delta']['acc_base']:+.2f}) | T1 {V(t['T1']['outcome'])} {fmt_ci(t['T1']['g0'])} (vs plain "
                         f"{ci95(t['T1']['change_vs_plain'])}) | T2 {V(t['T2']['outcome'])} {t['T2']['removal'] * 100:.1f} % | T3 {V(t['T3']['outcome'])} "
                         f"{ci95(t['T3'])} | T4 all {V(t['T4']['acc_all']['outcome'])} {ci95(t['T4']['acc_all']['at_decision'])}, HM "
                         f"{V(t['T4']['HM']['outcome'])} {ci95(t['T4']['HM']['at_decision'])}")
                L.append(f"        {'':<10}  S2 - Hs r_max {t['T2']['S2_Hs']['r_max']:.3f} (Q1 {V(t['T2']['S2_Hs']['verdict'])}), S1 - H r_max "
                         f"{t['T2']['S1_H']['r_max']:.2f}, newest session S2 - Hs 1 h {ci95(t['T2']['newest_S2_minus_Hs_1h'])} | cosine to plain min "
                         f"{v['teen_checks']['novel_cos_to_plain_min']:.3f} | clipped weights {v['clip']['n_weights_beyond_base_max']}, largest norm loss "
                         f"{v['clip']['max_rel_norm_loss'] * 100:.2f} % | TEEN - plain under S2 at 1 h: all {ci95(t['teen_minus_plain_1h']['S2']['acc_all'])}, "
                         f"HM {ci95(t['teen_minus_plain_1h']['S2']['HM'])}")
    if 'W' in D and 'T' in D:
        L.append('  PART W  dynamic WA (WAd - HWAd) and dynamic cosine normalization (CNd - HCNd), plain class vectors, 28 Q1-form tests (IND); '
                 'W0 static identity')
        for rec in D['T']:
            v = rec['variants']['plain']
            w = v['W']
            L.append(f"    {rec['representation']:<4} {rec['device_model']:<7} ({rec['role']}): W0 {'ok' if all(x['W0_ok'] for x in rec['variants'].values()) else 'FAILED'} | "
                     f"W1 {V(w['W1']['outcome'])} (r_max {w['W1']['block']['r_max']:.2f}, {w['W1']['block']['r_max_test']}; tests outside +-1 pp: "
                     f"{V(str(w['W1']['block']['n_failing']))}; failing directions {V(sig_text(w['W1']['signatures']))}; removal {w['W1']['removal'] * 100:.1f} %) | "
                     f"C1 {V(w['C1']['outcome'])} (r_max {w['C1']['block']['r_max']:.2f}, {w['C1']['block']['r_max_test']}; tests outside +-1 pp: "
                     f"{V(str(w['C1']['block']['n_failing']))}; failing directions {V(sig_text(w['C1']['signatures']))}; removal {w['C1']['removal'] * 100:.1f} %) | "
                     f"reported: WAd - S2n r_max {w['W1']['vs_structural']['r_max']:.2f} (tests outside +-1 pp: {V(str(w['W1']['vs_structural']['n_failing']))}), "
                     f"CNd - S2c r_max {w['C1']['vs_structural']['r_max']:.2f} (tests outside +-1 pp: {V(str(w['C1']['vs_structural']['n_failing']))})")
    if 'O' in D:
        L.append('  PART O  open vs closed loop on miniImageNet (E3 rules: O1 OL2 - S2 at ref, O2 OL2 - OL2t, O3 OL2t - S2; S2 read model IND)')
        for p in D['O']:
            w = p['O3']['worst']
            me = p['open_loop_model_error']
            L.append(f"    drift_scale {p['drift_scale']:<4g}: {p['rule']} {V(p['outcome'])} | r_max OL2 - S2 {p['OL2_S2']['r_max']:.2f}, "
                     f"OL2 - OL2t {p['OL2_OL2t']['r_max']:.2f}, OL1 - S2 {p['OL1_S2']['r_max']:.2f} | O3 {V(p['O3_outcome'])} (largest upper bound "
                     f"OL2t - S2 {w['hi90']:+.2f}, {w['metric']} {w['offset']}) | model error OL2 {me['OL2'] * 100:.2f} %, OL2t {me['OL2t'] * 100:.2f} % | "
                     f"reported: H - S1 {fmt_ci(p['sensitivity']['g0'])}, removal {p['sensitivity']['removal'] * 100:.1f} %")
    if claims is not None and allowed:
        cT, cW, cO = claims.get('T'), claims.get('W'), claims.get('O')
        if cT:
            for rule, word in (('T1', 'bias persists with TEEN'), ('T2', 'S2 still removes >= 90 %'), ('T3', 'write-time calibration still reverses')):
                c = cT[rule]
                L.append(f"  CLAIM {rule} ({word}; teen_code): unqualified sentence (holds in CL2N and in L2 on both benchmarks): "
                         f"{fmt_claim(c['teen_calibrated_both_benchmarks'])}; holds in mean-centred CL2N on both benchmarks: "
                         f"{fmt_claim(c['centred_CL2N_both_benchmarks'])}; holds in TEEN's own geometry L2 on both benchmarks: "
                         f"{fmt_claim(c['native_L2_both_benchmarks'])}; all 16 evaluations: {fmt_claim(c['all_settings_both_variants'])} | primary: "
                         f"{', '.join(c['primary_outcomes'])} | native: {', '.join(c['native_outcomes'])}"
                         + (f" | exceptions: {'; '.join(c['exceptions'])}" if c['exceptions'] else ''))
        if cW:
            L.append(f"  CLAIM W1 (dynamic WA leaves a residual recency): both benchmarks, primary: {fmt_claim(cW['W1_both_benchmarks_primary'])}; "
                     f"all settings: {fmt_claim(cW['W1_all_settings'])}" + (f"; exceptions: {'; '.join(cW['W1_exceptions'])}" if cW['W1_exceptions'] else '')
                     + (f"; with over-correction as well in: {'; '.join(cW['W1_mixed'])}" if cW['W1_mixed'] else ''))
            L.append('  C1 (dynamic cosine normalization): ' + '; '.join(cW['C1']))
        if cO:
            m = cO['mini']
            L.append(f"  CLAIM O (miniImageNet): mismatch-sensitive at drift_scale {', '.join(f'{x:g}' for x in m['mismatch_sensitive_at']) or 'none'}; "
                     f"nominal open loop matches the closed loop (O1): {'yes' if m['nominal_matches_closed_loop'] else 'no'}; closed loop not worse (O3 "
                     f"everywhere): {'yes' if m['closed_loop_not_worse'] else 'no'}")
            if cO.get('both'):
                b = cO['both']
                L.append(f"  CLAIM O (both benchmarks): mismatch-sensitive at drift_scale {', '.join(f'{x:g}' for x in b['mismatch_sensitive_at']) or 'none'}; "
                         f"O1 on both: {'yes' if b['nominal_matches_closed_loop'] else 'no'}; O3 everywhere on both: {'yes' if b['closed_loop_not_worse'] else 'no'}")
            else:
                L.append(f"  CLAIM O (both benchmarks): {cO.get('note')}")
        if claims.get('note'):
            L.append(f"  note: {claims['note']}")
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def fmt_claim(x):
    return 'pending (other dataset missing)' if x is None else ('YES' if x else 'NO')


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None, help='default: ../e1_fscil/features/features_<dataset>_cec.npz')
    ap.add_argument('--parts', default=None, help='subset of the parts of the dataset (code tests only; no rule outcomes); default: all')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--e2_results_dir', default=os.path.join(e3s.E2_DIR, 'results'))
    ap.add_argument('--e3_results_dir', default=os.path.join(HERE, 'results'))
    args = ap.parse_args(argv)
    cfg = load_json(os.path.join(HERE, 'e32_config.json'))
    cfg_hash = canonical_sha256(cfg)
    cfg3 = load_json(os.path.join(HERE, 'e3_config.json'))
    cfg2 = load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))
    h3, h2 = canonical_sha256(cfg3), canonical_sha256(cfg2)
    h1 = canonical_sha256(load_json(os.path.join(e3s.E1_DIR, 'e1_config.json')))
    say(f'e32_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    say(f'e3_config.json {h3[:16]}... | e2_config.json {h2[:16]}... | e1_config.json {h1[:16]}... (canonical SHA-256)')
    dep = cfg['depends_on']
    if (h1, h2, h3) != (dep['e1_config_sha256'], dep['e2_config_sha256'], dep['e3_config_sha256']):
        raise SystemExit('e1/e2/e3_config.json is not the frozen pre-registration named in e32_config.json: stop')
    mism = [k for k, v in cfg['common']['must_equal_e2_config'].items() if dotted(cfg, k) != dotted(cfg2, v)]
    mism += [k for k, v in cfg['common']['must_equal_e3_config'].items() if dotted(cfg, k) != dotted(cfg3, v)]
    if mism:
        raise SystemExit(f'e32_config differs from e2/e3_config in {mism}: stop')
    code = {f'{os.path.basename(d)}/{f}': file_sha256(os.path.join(d, f)) for d, f in CODE_FILES}
    code_lf = code_hashes_lf()
    say('code SHA-256: ' + ', '.join(f'{k} {v[:12]}' for k, v in code.items()))
    pin = code_pin_mismatch(cfg, code_lf)
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e32_config.json (LF-normalized SHA-256): {pin}: stop')
    parts_all = cfg['datasets'][args.dataset]['parts']
    parts = parts_all if args.parts is None else [p for p in parts_all if p in args.parts.split(',')]
    fpath = args.features or os.path.join(e3s.E1_DIR, 'features', f'features_{args.dataset}_cec.npz')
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
    C = cfg['common']
    wt = [d * DAY for d in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    W = dict(wt=wt, dts=dts, dn=C['eval_offset_names'], seeds=C['seeds'], K=len(wt) - 1,
             j_dec=dts.index(float(C['decision_offset_s'])), e2_results_dir=args.e2_results_dir)
    assert cfg['calibration_delay_s'] == e3s.CAL_DELAY
    say(f"parts: {', '.join(p + ' (' + PART_TITLES[p] + ')' for p in parts)}" + ('' if parts == parts_all else '  [SUBSET: code test only, no rule outcomes]'))
    import e32_selftest
    t_q = time.time()
    quick = e32_selftest.quick_checks(wt, dts, cfg)
    say(f"engine identity checks on a synthetic task: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed ({time.time() - t_q:.0f} s)"
        + ''.join(f"\n  FAILED: {n} ({d})" for n, ok, d in quick if not ok))
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    sfx = '' if parts == parts_all else '_subset'          # a code test never overwrites the decision files of a full run
    D, problems, csv_blocks = {}, [], []
    if not all(ok for _, ok, _ in quick):
        problems.append('engine identity check failed')
    t_all = time.time()
    if 'T' in parts or 'W' in parts:
        D_T, arr, blocks = run_part_T(cfg, feat, args.dataset, W)
        np.savez_compressed(os.path.join(out_dir, f'e32_{args.dataset}_T{sfx}.npz'), meta_json=json.dumps(dict(
            dataset=args.dataset, settings=cfg['parts']['T']['settings'][args.dataset], variants=cfg['parts']['T']['variants'],
            policies=cfg['parts']['T']['policies'], read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=W['dn'],
            seeds=W['seeds'], config_sha256=cfg_hash, features_sha256=fh.hexdigest(),
            keys='<repr>_<model>_<variant>_<array>; <repr>_<variant>_P / _softmax_weights (TEEN variants)')), **arr)
        csv_blocks += blocks
        D['T'] = D_T
        if 'W' in parts:
            D['W'] = True
        for rec in D_T:
            tag = f"{rec['representation']} {rec['device_model']}"
            reg = rec['variants']['plain']['e2_regression']['status']
            if reg in ('FAILED', 'SKIPPED'):
                problems.append(f'E2 regression {reg} (T {tag})')
            for var, v in rec['variants'].items():
                if v['s0_s1_mismatch']:
                    problems.append(f'S0/S1 mismatch (T {tag} {var})')
                if not v['W0_ok']:
                    problems.append(f'static identity W0 failed (T {tag} {var})')
                if v['teen_checks'] is not None and not v['teen_checks']['ok']:
                    problems.append(f'TEEN check failed (T {tag} {var})')
    if 'O' in parts:
        D['O'], arr, blocks = run_part_O(cfg, cfg3, feat, W)
        np.savez_compressed(os.path.join(out_dir, f'e32_{args.dataset}_O{sfx}.npz'), meta_json=json.dumps(dict(
            dataset=args.dataset, grid_points=cfg['parts']['O']['grid_points'], policies=cfg['parts']['O']['policies'],
            read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=W['dn'], seeds=W['seeds'],
            config_sha256=cfg_hash, features_sha256=fh.hexdigest())), **arr)
        csv_blocks += blocks
        for p in D['O']:
            if p['s0_s1_mismatch']:
                problems.append(f"S0/S1 mismatch (O {p['id']})")
        ref = [p for p in D['O'] if p['id'] == 'ref'][0]
        if ref['e2_regression']['status'] in ('FAILED', 'SKIPPED'):
            problems.append(f"E2 regression {ref['e2_regression']['status']} (O ref)")
        if not ref['ol2_equals_ol2t']:
            problems.append('OL2 differs from OL2t without mismatch')
    e3sim.save_csv(os.path.join(out_dir, f'e32_{args.dataset}_summary{sfx}.csv'), csv_blocks, W['dn'])
    if not inputs_ok:
        problems.insert(0, 'input checks failed')
    subset = parts != parts_all
    allowed = inputs_ok and not problems and not subset
    label = 'INVALID-INPUT' if not inputs_ok else ('INVALID' if problems else ('CODE TEST (subset of parts)' if subset else 'valid'))
    validity = dict(summary=f"{label}: input checks {'passed' if inputs_ok else 'FAILED'}; problems: {'; '.join(problems) if problems else 'none'}",
                    verdicts_allowed=bool(allowed), problems=problems + (['subset of parts'] if subset else []), parts_run=parts)
    claims = None
    summary_v = None
    if allowed:
        rows_T, rows_W = summary_rows(D, args.dataset)
        summary_v = dict(T=rows_T, W=rows_W)
        other, note = other_dataset(out_dir, args.dataset, cfg_hash, code_lf)
        all_T = rows_T + (other.get('T', []) if other else [])
        all_W = rows_W + (other.get('W', []) if other else [])
        claims = dict(T=r32.claims_T(all_T), W=r32.claims_W(all_W), note=note)
        O_mini = D.get('O') or ((other or {}).get('O_points') if args.dataset == 'cifar100' else None)
        if 'O' in D:
            summary_v['O'] = {p['id']: dict(rule=p['rule'], outcome=p['outcome'], O3=p['O3_outcome']) for p in D['O']}
            summary_v['O_points'] = [dict(drift_scale=p['drift_scale'], rule=p['rule'], outcome=p['outcome'], O3_outcome=p['O3_outcome'])
                                     for p in D['O']]
        if O_mini:
            claims['O'] = r32.claims_O(O_mini, e3_part_O(args.e3_results_dir, dep['e3_config_sha256']))
        summary_v['claims'] = claims
    txt = decision_text(D, cfg, cfg_hash, args.dataset, validity, claims)
    say('\n' + txt)
    with open(os.path.join(out_dir, f'E32_decision_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt)
    numbers = jsonable({k: v for k, v in D.items() if k != 'W'})
    with open(os.path.join(out_dir, f'E32_decision_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(verdict_summary=jsonable(summary_v), results=(numbers if allowed else None),
                       numbers_without_verdict=(None if allowed else scrub(numbers)), validity=jsonable(validity), config_sha256=cfg_hash,
                       e3_config_sha256=h3, e2_config_sha256=h2, e1_config_sha256=h1, code_sha256=code, code_sha256_lf=code_lf,
                       features_sha256=fh.hexdigest(),
                       engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick], dataset=args.dataset),
                  f, indent=1, ensure_ascii=False)
    say(f'\nE3.2 finished ({time.time() - t_all:.0f} s).')
    return dict(allowed=allowed, validity=validity, text=txt)


if __name__ == '__main__':
    main()
