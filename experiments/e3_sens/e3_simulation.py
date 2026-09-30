"""E3 (CPU, NumPy only): pre-registered mechanism confirmation, sensitivity analysis, open- vs closed-loop
compensation and the floor-mapping remedy, on the features extracted by E1.1.

Usage (PC: conda env pcm_sim, from D:\\Project\\PCM_DriftAge\\e3_sens; Linux or Colab the same):
    python run_step.py e3_selftest.py
    python run_step.py --tag cifar100 e3_simulation.py --dataset cifar100
    python run_step.py --tag mini_imagenet e3_simulation.py --dataset mini_imagenet     (after E1.1/E1.2/E2 on miniImageNet)
Inputs : ../e1_fscil/features/features_<dataset>_cec.npz and e1_1_manifest_<dataset>.json   (E1.1)
         ../e1_fscil/e1_config.json        E1 pre-registration (its SHA-256 must match e3_config.json)
         ../e2_comp/e2_config.json         E2 pre-registration (its SHA-256 must match e3_config.json)
         ../e2_comp/results/e2_<dataset>_<repr>_<model>.npz (or _summary.csv)   E2 results (regression check)
         ../e2_comp/results/e21_mechanism_results.json                          E2.1 (CIFAR-100 regression check)
         e3_config.json                    frozen pre-registration of E3 (its SHA-256 is printed)
Outputs (folder results/, or --results_dir):
         E3_decision_<dataset>.txt / .json     verdicts of every part run for the dataset
         e3_<dataset>_<part>.npz               every metric per seed / read model / policy / offset, per run
         e3_<dataset>_summary.csv              mean and standard error per cell
         e3_<dataset>_E3-{A,B,C,D}_*.png        figures (A mechanism, B sensitivity, C open loop, D floor mapping)
Rule outcomes are printed only in the final decision text of a valid run with all parts of the dataset.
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, e3s.E1_DIR)
sys.path.insert(0, e3s.E2_DIR)
import e1_2_g0_simulation as e12   # noqa: E402  build_task, check_inputs (E1 code, unchanged)
import e2_rules as er              # noqa: E402  R2 rule (E2 code, unchanged)
import e2_sim as es                # noqa: E402

DAY = e3s.DAY
PART_TITLES = {'M': 'mechanism', 'S': 'sensitivity', 'O': 'open vs closed loop', 'F': 'floor mapping'}
CODE_FILES = [(e3s.E1_DIR, 'pcm_model.py'), (e3s.E1_DIR, 'fscil_sim.py'), (e3s.E1_DIR, 'e1_2_g0_simulation.py'),
              (e3s.E2_DIR, 'e2_sim.py'), (e3s.E2_DIR, 'e2_rules.py'), (HERE, 'e3_sim.py'), (HERE, 'e3_rules.py'),
              (HERE, 'e3_simulation.py'), (HERE, 'e3_figures.py')]


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def file_sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def say(*a):
    print(*a, flush=True)


def dotted(obj, path):
    for key in path.split('.'):
        obj = obj[key]
    return obj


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


def fmt_ci(st, lo='lo90', hi='hi90'):
    return f"{st['mean']:+.2f} [{st[lo]:+.2f}, {st[hi]:+.2f}]"


# ---------------------------------------------------------------- regression checks
def e2_regression(res, names, e2_dir, dataset, rep, mname, K, dt_names, tol_pp):
    """Policies shared with E2 at the last session against the E2 npz (per seed) or summary csv (4 decimals)."""
    shared = [p for p in names if p in e3s.E2_SHARED]
    base = os.path.join(e2_dir, 'results', f'e2_{dataset}_{rep}_{mname}')
    if os.path.exists(base + '.npz'):
        with np.load(base + '.npz') as z:
            pol2 = json.loads(str(z['meta_json']))['policies']
            arrays = {m: z[m] for m in list(e3s.METRICS) + ['acc_sess']}
        exact, dmax, n = True, 0.0, 0
        for m in list(e3s.METRICS) + ['acc_sess']:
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
    return dict(status='SKIPPED', source=None, note=f'no E2 result file e2_{dataset}_{rep}_{mname}.npz / _summary.csv in {os.path.join(e2_dir, "results")}')


def e21_regression(stats, e2_dir, mu_const, tol, seeds, features_sha256):
    path = os.path.join(e2_dir, 'results', 'e21_mechanism_results.json')
    if not os.path.exists(path):
        return dict(status='SKIPPED', note='e21_mechanism_results.json not found')
    J = load_json(path)
    ids = sorted(v['id'] for v in J.get('variants', []))
    if ids != sorted(stats):
        return dict(status='FAILED', note=f'variants in the E2.1 file {ids}, expected {sorted(stats)}')
    if list(J.get('seeds', [])) != list(seeds) or J.get('features_sha256') != features_sha256:
        return dict(status='FAILED', note='seeds or features of the E2.1 file differ from this run')
    if abs(J['mu_const'] - mu_const) > 1e-12:
        return dict(status='FAILED', note=f"mu_const {mu_const} differs from E2.1 {J['mu_const']}")
    dmax, n, r2d, mud = 0.0, 0, 0.0, 0.0
    exact = True
    for v in J['variants']:
        st = stats[v['id']]
        if len(v['tests']) != 2 * len(st['q1']['tests']):
            return dict(status='FAILED', note=f"variant {v['id']}: {len(v['tests'])} tests in the E2.1 file")
        for key, t in v['tests'].items():
            rm, metric, off = key.split('|')
            mine = next(x for x in (st['q1'] if rm == 'IND' else st['q1_same'])['tests'] if x['metric'] == metric and x['offset'] == off)
            for q in ('mean', 'se', 'lo90', 'hi90'):
                dd = abs(mine[q] - t[q])
                exact = exact and dd == 0
                dmax = max(dmax, dd)
                n += 1
        for off, t in v['session8_IND'].items():
            dd = abs(st['session8_IND'][off]['mean'] - t['mean'])
            exact = exact and dd == 0
            dmax, n = max(dmax, dd), n + 1
        r2d = max(r2d, abs(st['r2']['max_abs_resid'] - v['R2']['max_abs_resid']))
        mud = max(mud, abs(st['r2']['mu_eff'] - v['R2']['mu_eff']))
        exact = exact and r2d == 0 and mud == 0
    ok = dmax <= tol['e21_mean_pp'] and r2d <= tol['e21_r2_error'] and mud <= tol['e21_mu_eff']
    return dict(status='EXACT' if exact else ('WITHIN TOLERANCE' if ok else 'FAILED'), values=n, max_abs_diff_pp=dmax,
                r2_error_diff=r2d, mu_eff_diff=mud)


# ---------------------------------------------------------------- parts
def variant_kwargs(spec, mu_const):
    assert set(spec) <= {'mu', 'sig', 'read_noise_scale'} and spec.get('mu') in (None, 'mu_const'), f'unknown variant spec {spec}'
    kw = dict(mu=(mu_const if spec.get('mu') == 'mu_const' else None), sig=spec.get('sig'))
    if 'read_noise_scale' in spec:
        kw['read_noise_scale'] = spec['read_noise_scale']
    return kw


def run_part_M(cfg, cfg2, feat, dataset, W):
    Mc = cfg['parts']['M']
    params = cfg['common']['device_params']
    wt, dts, dn, seeds, K, j_dec = W['wt'], W['dts'], W['dn'], W['seeds'], W['K'], W['j_dec']
    out, arrays = [], {}
    for rep, mname, role in Mc['settings'][dataset]:
        assert role in Mc['roles'], role
        task = e12.build_task(feat, rep)
        base_model = e3s.make_model(mname, params[mname])
        mu_const = round(e3s.weighted_mean_mu(base_model, task), 4)
        say(f'\n--- part M | {dataset} | {rep} | {base_model.describe()} | role: {role} | mu_const {mu_const}')
        stats = {}
        for vid, label, spec in Mc['variants']:
            t0 = time.time()
            model = e3s.make_model(mname, params[mname], **variant_kwargs(spec, mu_const))
            res = e3s.simulate_last(task, model, seeds, wt, dts, Mc['policies'])
            names = list(Mc['policies'])
            q1 = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn, 'IND')
            q1s = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn, 'SAME')
            s8 = {dn[j]: er.paired((res['acc_sess'][:, 0, names.index('S2'), j, K] - res['acc_sess'][:, 0, names.index('Hs'), j, K]) * 100, cfg)
                  for j in (0, 2, 6)}
            t1 = time.time()
            gr = es.gain_ratios(model, task, list(range(Mc['r2']['device_seeds'])), wt, dts)
            r2 = er.r2(gr, cfg2, model, task, wt, dts, dn)
            consistent = bool(np.array_equal(gr[:len(seeds), K - 1, :], e3s.gain_ratios_last(res)[:, :, K - 1]))
            stats[vid] = dict(label=label, q1=q1, q1_same=q1s, session8_IND=s8, g0=r3.g0_effect(res, names, cfg, j_dec),
                              r2=dict(max_abs_resid=float(r2['max_abs_resid']), mu_eff=float(r2['mu_eff']),
                                      max_abs_semi_dev=float(r2['max_abs_semi_dev']), max_rel_se=float(r2['max_rel_se'])),
                              gains_consistent=consistent, s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()),
                              n_clipped=int(res['n_clipped'][0]), describe=model.describe(), mu_const=mu_const)
            if vid == '1':
                stats[vid]['e2_regression'] = e2_regression(res, names, W['e2_dir'], dataset, rep, mname, K, dn,
                                                            cfg['validity']['tolerances']['e2_regression_pp'])
            for m in list(e3s.METRICS) + ['acc_sess', 'gain_group']:
                arrays[f'{rep}_{mname}_v{vid}_{m}'] = res[m]
            arrays[f'{rep}_{mname}_v{vid}_r2_gain_ratios'] = gr
            say(f"  variant {vid} ({label}): S2 - Hs r_max {q1['r_max']:.3f} ({q1['r_max_test']}, {q1['n_failing']} of 28 tests outside "
                f"+-1 pp) | SAME r_max {q1s['r_max']:.3f} | session-8 accuracy 1 h {s8['1 h']['mean']:+.2f} | R2 max error "
                f"{r2['max_abs_resid'] * 100:.2f} % (mu_eff {r2['mu_eff']:.4f}) | gains consistent {consistent} | {t1 - t0:.0f} + {time.time() - t1:.0f} s"
                + (f" | E2 regression {stats[vid]['e2_regression']['status']}" if vid == '1' else ''))
        verdict = r3.mechanism_setting(stats, cfg, role)
        rec = dict(dataset=dataset, representation=rep, device_model=mname, mu_const=mu_const, variants=stats, **verdict)
        if dataset == 'cifar100' and role == 'derivation':
            rec['e21_regression'] = e21_regression(stats, W['e2_dir'], mu_const, cfg['validity']['tolerances'], seeds, W['features_sha256'])
            say(f"  E2.1 regression: {rec['e21_regression']['status']}")
        say('  ratios of r_max to variant 1: ' + ', '.join(f"{k} {v:.2f}" for k, v in verdict['ratios'].items()) +
            f" | R2 error ratio 4/1 {verdict['r2_ratio_4']:.2f}")
        out.append(rec)
    return out, arrays


def open_loop_model_error(res, ol):
    """Largest |OL-implied gain ratio / simulated gain ratio - 1| over sessions 1..K and the offsets (mean over seeds);
    gain = current / programmed mean |w| of the session (E1 definition, evaluation read)."""
    g = res['gain_group']
    sim = (g[:, :, 1:] / g[:, :, :1]).mean(0)
    return {name: float(np.abs((ol[name][:, :1] / ol[name][:, 1:]) / sim - 1).max()) for name in ('OL2', 'OL2t')}


def run_part_S(cfg, feat, W):
    Sc = cfg['parts']['S']
    params = cfg['common']['device_params']['PCMLike']
    dts, dn, seeds, j_dec = W['dts'], W['dn'], W['seeds'], W['j_dec']
    wd = cfg['common']['write_days']
    interval0 = wd[1] - wd[0]
    assert all(b - a == interval0 for a, b in zip(wd, wd[1:])), 'write days must be equally spaced'
    policies = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']
    base_task = e12.build_task(feat, 'CL2N')
    nominal = e3s.make_model('PCMLike', params)
    out, arrays, runs = [], {}, {}
    for gid, label, spec in Sc['grid']:
        assert set(spec) <= {'drift_scale', 'interval_days', 'classes_per_session'}, spec
        t0 = time.time()
        task = e3s.regroup_sessions(base_task, spec['classes_per_session']) if 'classes_per_session' in spec else base_task
        n_sess = int(task['sess'].max())
        wt = e3s.write_times_for(n_sess, spec.get('interval_days', interval0))
        K = len(wt) - 1
        model = e3s.make_model('PCMLike', params, **({'drift_scale': spec['drift_scale']} if 'drift_scale' in spec else {}))
        mu_nom = round(e3s.weighted_mean_mu(nominal, task), 4)
        ol = e3s.open_loop_tables(nominal, model, task, wt, dts, mu_nom)
        res = e3s.simulate_last(task, model, seeds, wt, dts, policies, ol=ol)
        pt = r3.sensitivity_point(res, policies, cfg, dn, j_dec)
        pt.update(id=gid, label=label, spec=spec, n_sessions=n_sess, last_write_day=wt[-1] / DAY, mu_nom=mu_nom,
                  describe=model.describe(), s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()), n_clipped=int(res['n_clipped'][0]),
                  open_loop_model_error=open_loop_model_error(res, ol),
                  capture_1min={p: float(np.mean(res['capture'][:, 0, policies.index(p), 0]) * 100) for p in policies},
                  acc_all_1h={p: float(np.mean(res['acc_all'][:, 0, policies.index(p), j_dec]) * 100) for p in policies})
        if gid == 'ref':
            assert not spec
            pt['e2_regression'] = e2_regression(res, policies, W['e2_dir'], 'cifar100', 'CL2N', 'PCMLike', K, dn,
                                                cfg['validity']['tolerances']['e2_regression_pp'])
            pt['ol2_equals_ol2t'] = bool(all(np.array_equal(res[m][:, :, policies.index('OL2')], res[m][:, :, policies.index('OL2t')], equal_nan=True)
                                             for m in e3s.METRICS))
        for m in list(e3s.METRICS) + ['acc_sess', 'gain_group']:
            arrays[f'{gid}_{m}'] = res[m]
        for n_ol, tab in ol.items():
            arrays[f'{gid}_table_{n_ol}'] = tab
        runs[gid] = res
        say(f"  S {gid:<6} ({label}): H - S1 base 1 h {fmt_ci(pt['g0'])} | r_max S1 - H {pt['S1_H']['r_max']:.2f}, S2 - Hs "
            f"{pt['S2_Hs']['r_max']:.3f} ({pt['S2_Hs']['r_max_test']}) -> share removed {pt['removal'] * 100:.1f} % | "
            f"open-loop model error OL2 {pt['open_loop_model_error']['OL2'] * 100:.2f} %, OL2t {pt['open_loop_model_error']['OL2t'] * 100:.2f} % | "
            f"{time.time() - t0:.0f} s" + (f" | E2 regression {pt['e2_regression']['status']}" if gid == 'ref' else ''))
        out.append(pt)
    return out, arrays, runs, policies


def run_part_O(cfg, S_points, runs, policies, W):
    Oc = cfg['parts']['O']
    grid = {g[0]: g[2] for g in cfg['parts']['S']['grid']}
    out = []
    for gid in Oc['grid_points']:
        assert Oc['true_drift_scale'][gid] == grid[gid].get('drift_scale', 1.0) and set(grid[gid]) <= {'drift_scale'}, gid
        pt = r3.open_loop_point(runs[gid], policies, cfg, W['dn'], Oc['true_drift_scale'][gid])
        pt['id'] = gid
        pt['open_loop_model_error'] = [p for p in S_points if p['id'] == gid][0]['open_loop_model_error']
        say(f"  O {gid:<6} drift_scale {pt['drift_scale']:<4g}: r_max OL2 - S2 {pt['OL2_S2']['r_max']:.2f} ({pt['OL2_S2']['r_max_test']}), "
            f"OL2 - OL2t {pt['OL2_OL2t']['r_max']:.2f}, OL1 - S2 {pt['OL1_S2']['r_max']:.2f} | largest upper bound OL2t - S2 "
            f"{pt['O3']['worst']['hi90']:+.2f} ({pt['O3']['worst']['metric']} {pt['O3']['worst']['offset']}) | static: S0 - H base 1 h "
            f"{fmt_ci(pt['static']['S0_minus_H_base_1h'])}, S3 - S2 novel 7 days {fmt_ci(pt['static']['S3_minus_S2_novel_7days'])}")
        out.append(pt)
    return out


def run_part_F(cfg, feat, dataset, W):
    Fc = cfg['parts']['F']
    params = cfg['common']['device_params']['PCMLike']
    wt, dts, dn, seeds, K, j_dec = W['wt'], W['dts'], W['dn'], W['seeds'], W['K'], W['j_dec']
    policies = list(Fc['policies'])
    out, arrays = [], {}
    for rep, mname, role in Fc['settings'][dataset]:
        assert mname == 'PCMLike'
        t0 = time.time()
        task = e12.build_task(feat, rep)
        model = e3s.make_model(mname, params)
        res_d = e3s.simulate_last(task, model, seeds, wt, dts, policies)
        res_f = e3s.simulate_last(task, model, seeds, wt, dts, policies, floor_rel=Fc['floor_rel'])
        rec = r3.floor_setting(res_d, res_f, policies, cfg, dn, j_dec)
        g_b = Fc['floor_rel'] * model.g_max
        rec.update(dataset=dataset, representation=rep, device_model=mname, role=role, g_b=g_b,
                   floor_targets_ok=bool(np.nanmin(res_f['min_target']) >= g_b * (1 - 1e-12)),
                   floor_mu_ok=bool(np.nanmax(res_f['max_target_mu_dev']) <= cfg['validity']['tolerances']['floor_mu_dev']),
                   s0_s1_mismatch=int(res_d['s0_s1_pred_mismatch'].sum() + res_f['s0_s1_pred_mismatch'].sum()),
                   n_clipped=[int(res_d['n_clipped'][0]), int(res_f['n_clipped'][0])],
                   e2_regression=e2_regression(res_d, policies, W['e2_dir'], dataset, rep, mname, K, dn,
                                               cfg['validity']['tolerances']['e2_regression_pp']),
                   accuracy_1h={mp: {p: float(np.mean(r['acc_all'][:, 0, policies.index(p), j_dec]) * 100) for p in ('S0', 'S2', 'H', 'Hs')}
                                for mp, r in (('default', res_d), ('floor', res_f))})
        for m in list(e3s.METRICS) + ['acc_sess']:
            arrays[f'{rep}_{mname}_default_{m}'] = res_d[m]
            arrays[f'{rep}_{mname}_floor_{m}'] = res_f[m]
        w = rec['F2_tests']['worst']
        say(f"  F {rep} {mname} ({role}): S2 - Hs r_max default {rec['S2_Hs_default']['r_max']:.3f} -> floor {rec['S2_Hs_floor']['r_max']:.3f} | "
            f"largest upper bound of S2 default - floor {w['hi90']:+.2f} ({w['metric']} {w['offset']}) | all-class accuracy 1 h S2 "
            f"{rec['accuracy_1h']['default']['S2']:.1f} -> {rec['accuracy_1h']['floor']['S2']:.1f} | {time.time() - t0:.0f} s | "
            f"E2 regression {rec['e2_regression']['status']}")
        out.append(rec)
    return out, arrays


# ---------------------------------------------------------------- report
def claims_M(D, dataset, results_dir, allowed):
    """claims_allowed.M: the miniImageNet run combines its settings with the CIFAR-100 decision file."""
    if not allowed or 'M' not in D:
        return None
    rows = [(dataset, s['representation'], s['device_model'], s['role'], s['verdict']) for s in D['M'] if s['role'] != 'derivation']
    note = ''
    if dataset == 'mini_imagenet':
        p = os.path.join(results_dir, 'E3_decision_cifar100.json')
        J = load_json(p) if os.path.exists(p) else None
        if J and J.get('verdict_summary') and 'M' in J['verdict_summary']:
            for key, v in J['verdict_summary']['M'].items():
                rep, mname, role = key.split(' | ')
                if role != 'derivation':
                    rows.append(('cifar100', rep, mname, role, v))
        else:
            note = ' (CIFAR-100 decision file missing or without valid verdicts: this dataset only)'
    ev = [r for r in rows if r[4] != 'NOT EVALUATED']
    prim = [r for r in rows if r[3] == 'primary confirmation']
    return dict(independent=(prim[0][4] if prim else None),
                all_confirmed=bool(ev and all(r[4] == 'CONFIRMED' for r in ev)), n_confirmed=sum(r[4] == 'CONFIRMED' for r in ev),
                n_evaluated=len(ev), n_not_evaluated=len(rows) - len(ev), datasets=sorted({r[0] for r in rows}), note=note)


def decision_text(D, cfg, cfg_hash, dataset, validity, claims):
    allowed = validity['verdicts_allowed']

    def V(x):
        return x if allowed else 'withheld'
    L = [f'E3 DECISION (pre-registered rules in e3_config.json) | dataset {dataset}',
         f"  validity       : {validity['summary']}"]
    if not allowed:
        L.append('  RULE OUTCOMES  : withheld (' + '; '.join(validity['problems']) + '); numbers below are for diagnosis only')
    if 'M' in D:
        L.append('  PART M  mechanism: S2 - Hs, r_max = largest |mean| of the 28 Q1-form tests (IND); variants 1 as is, 2 mean exponent '
                 'independent of conductance, 3 spread 0, 4 one exponent, 5 no read noise, 6 one exponent without read noise')
        for s in D['M']:
            r = s['r_max']
            L.append(f"    {s['representation']:<4} {s['device_model']:<7} ({s['role']}): {V(s['verdict'])} | precondition "
                     f"{V('met' if s['precondition'] else 'NOT met')} | mu_const {s['mu_const']}")
            L.append('        r_max: ' + ', '.join(f'{v} {r[v]:.3f}' for v in sorted(r)) + ' | ratio to 1: ' +
                     ', '.join(f"{v} {x:.2f}" for v, x in s['ratios'].items()))
            L.append('        R2 max error: ' + ', '.join(f"{v} {x * 100:.2f} %" for v, x in s['r2_error'].items()) +
                     ' | predictions: ' + ', '.join(f'{k} {V(v)}' for k, v in s['predictions'].items()))
            v4 = s['variants']['4']['q1']
            L.append(f"        variant 4: {v4['n_failing']} of 28 tests outside +-1 pp (largest |90 % bound| "
                     f"{max(max(abs(t['lo90']), abs(t['hi90'])) for t in v4['tests']):.3f}) | variant 6 identity "
                     f"{'ok' if s['identity_variant6_ok'] else 'FAILED'} | E2 regression {s['variants']['1']['e2_regression']['status']}"
                     + (f" | E2.1 regression {s['e21_regression']['status']}" if 'e21_regression' in s else ''))
    if 'S' in D:
        L.append('  PART S  sensitivity (CIFAR-100, CL2N + PCMLike): SE1 G0-type effect present; SE2 S2 removes >= 90 % of the bias')
        for p in D['S']:
            L.append(f"    {p['id']:<6} {p['label']:<62}: G0 {fmt_ci(p['g0'])} SE1 {V('yes' if p['SE1'] else 'NO')} | r_max S1-H "
                     f"{p['S1_H']['r_max']:5.2f}, S2-Hs {p['S2_Hs']['r_max']:.3f} -> removal {p['removal'] * 100:5.1f} % SE2 "
                     f"{V('yes' if p['SE2'] else 'NO')} | S2 - Hs: {p['S2_Hs']['n_failing']} of 28 tests outside +-1 pp")
        if allowed:
            se1 = [p['id'] for p in D['S'] if not p['SE1']]
            se2 = [p['id'] for p in D['S'] if not p['SE2']]
            L.append(f"    statements: effect present in all tested conditions: {'yes' if not se1 else 'no (not at ' + ', '.join(se1) + ')'}; "
                     f"S2 removes >= 90 % in all tested conditions: {'yes' if not se2 else 'no (not at ' + ', '.join(se2) + ')'}")
    if 'O' in D:
        L.append('  PART O  open vs closed loop (OL1/OL2 nominal model, OL2t true drift_scale; S2 read model IND; O1 OL2 - S2, O2 OL2 - OL2t, O3 OL2t - S2)')
        for p in D['O']:
            w = p['O3']['worst']
            me = p['open_loop_model_error']
            L.append(f"    drift_scale {p['drift_scale']:<4g}: {p['rule']} {V(p['outcome'])} | r_max OL2 - S2 {p['OL2_S2']['r_max']:.2f}, "
                     f"OL2 - OL2t {p['OL2_OL2t']['r_max']:.2f}, OL1 - S2 {p['OL1_S2']['r_max']:.2f} | O3 {V(p['O3_outcome'])} (largest upper bound "
                     f"OL2t - S2 {w['hi90']:+.2f}, {w['metric']} {w['offset']}) | model error OL2 {me['OL2'] * 100:.2f} %, OL2t {me['OL2t'] * 100:.2f} %")
        if allowed:
            sens = [f"{p['drift_scale']:g}" for p in D['O'] if p['rule'] == 'O2' and p['outcome'] == 'MISMATCH-SENSITIVE']
            o1 = [p for p in D['O'] if p['rule'] == 'O1'][0]['outcome']
            L.append(f"    statements: open loop mismatch-sensitive at drift_scale {', '.join(sens) if sens else 'none'}; nominal open loop matches the "
                     f"closed loop (O1): {'yes' if o1 == 'EQUIVALENT' else 'no'}; closed loop needs no model (O3 at every point): "
                     f"{'yes' if all(p['O3_outcome'] == 'HOLDS' for p in D['O']) else 'no'}")
    if 'F' in D:
        L.append(f"  PART F  floor mapping (both devices >= {cfg['parts']['F']['floor_rel']} g_max, PCMLike)")
        for s in D['F']:
            w = s['F2_tests']['worst']
            L.append(f"    {s['representation']:<4} {s['device_model']} ({s['role']}): {V(s['verdict'])} | S2 - Hs r_max {s['S2_Hs_default']['r_max']:.3f} -> "
                     f"{s['S2_Hs_floor']['r_max']:.3f} (F1 {V('holds' if s['F1'] else 'fails')}) | largest upper bound S2 default - floor "
                     f"{w['hi90']:+.2f} ({w['metric']} {w['offset']}; F2 {V('holds' if s['F2'] else 'fails')}) | all-class accuracy 1 h S0/S2/H: "
                     f"default {s['accuracy_1h']['default']['S0']:.1f}/{s['accuracy_1h']['default']['S2']:.1f}/{s['accuracy_1h']['default']['H']:.1f}, "
                     f"floor {s['accuracy_1h']['floor']['S0']:.1f}/{s['accuracy_1h']['floor']['S2']:.1f}/{s['accuracy_1h']['floor']['H']:.1f}")
    if claims is not None:
        L.append('  CLAIMS (claims_allowed.M): ' +
                 (f"independent-data confirmation: {'YES' if claims['independent'] == 'CONFIRMED' else 'NO'} ({claims['independent']}); "
                  if claims['independent'] is not None else '') +
                 f"confirmed in all evaluated confirmation settings ({', '.join(claims['datasets'])}): {'YES' if claims['all_confirmed'] else 'NO'} "
                 f"({claims['n_confirmed']} of {claims['n_evaluated']} evaluated, {claims['n_not_evaluated']} not evaluated){claims['note']}")
    L.append(f'  config SHA-256 : {cfg_hash}')
    return '\n'.join(L) + '\n'


def save_csv(path, blocks, dt_names):
    """blocks: list of (part, setting, run, res, policies)."""
    with open(path, 'w', encoding='utf-8') as f:
        f.write('part,setting,run,read_model,policy,offset,metric,mean_pct,se_pct,n_seeds\n')
        for part, setting, run, res, pols in blocks:
            n = res['acc_base'].shape[0]
            for ri, rm in enumerate(e3s.READ_MODELS):
                for pi, p in enumerate(pols):
                    for j, dn in enumerate(dt_names):
                        for m in e3s.METRICS:
                            v = res[m][:, ri, pi, j] * 100
                            f.write(f'{part},{setting},{run},{rm},{p},{dn},{m},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(n):.4f},{n}\n')


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None, help='default: ../e1_fscil/features/features_<dataset>_cec.npz')
    ap.add_argument('--parts', default=None, help='subset of the parts of the dataset (code tests only; no rule outcomes); default: all')
    ap.add_argument('--no_figures', action='store_true')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args()
    cfg = load_json(os.path.join(HERE, 'e3_config.json'))
    cfg_hash = canonical_sha256(cfg)
    cfg2 = load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))
    h2 = canonical_sha256(cfg2)
    h1 = canonical_sha256(load_json(os.path.join(e3s.E1_DIR, 'e1_config.json')))
    say(f'e3_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    say(f'e2_config.json: SHA-256 (canonical) {h2} | e1_config.json: SHA-256 (canonical) {h1}')
    if h2 != cfg['depends_on']['e2_config_sha256'] or h1 != cfg['depends_on']['e1_config_sha256']:
        raise SystemExit('e1_config.json or e2_config.json is not the frozen pre-registration named in e3_config.json: stop')
    mism = [k for k, v in cfg['common']['must_equal_e2_config'].items() if dotted(cfg, k) != dotted(cfg2, v)]
    if mism:
        raise SystemExit(f'e3_config differs from e2_config in {mism}: stop')
    code = {f'{os.path.basename(d)}/{f}': file_sha256(os.path.join(d, f)) for d, f in CODE_FILES}
    say('code SHA-256: ' + ', '.join(f'{k} {v[:12]}' for k, v in code.items()))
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
             j_dec=dts.index(float(C['decision_offset_s'])), e2_dir=e3s.E2_DIR, features_sha256=fh.hexdigest())
    assert cfg['calibration_delay_s'] == e3s.CAL_DELAY
    say(f"parts: {', '.join(p + ' (' + PART_TITLES[p] + ')' for p in parts)}" + ('' if parts == parts_all else '  [SUBSET: code test only, no rule outcomes]'))
    out_dir = os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    D, problems, csv_blocks = {}, [], []
    t_all = time.time()
    if 'M' in parts:
        D['M'], arr = run_part_M(cfg, cfg2, feat, args.dataset, W)
        np.savez_compressed(os.path.join(out_dir, f'e3_{args.dataset}_M.npz'), **arr)
        for s in D['M']:
            for vid, st in s['variants'].items():
                if st['s0_s1_mismatch']:
                    problems.append(f"S0/S1 mismatch (M {s['representation']} {s['device_model']} variant {vid})")
                if not st['gains_consistent']:
                    problems.append(f"R2 gains inconsistent (M {s['representation']} {s['device_model']} variant {vid})")
            if not s['identity_variant6_ok']:
                problems.append(f"variant 6 identity failed (M {s['representation']} {s['device_model']})")
            reg = s['variants']['1']['e2_regression']['status']
            if reg in ('FAILED', 'SKIPPED'):
                problems.append(f"E2 regression {reg} (M {s['representation']} {s['device_model']})")
            if s.get('e21_regression', {}).get('status') == 'FAILED':
                problems.append('E2.1 regression FAILED')
            for vid in s['variants']:
                key = f"{s['representation']}_{s['device_model']}_v{vid}_"
                csv_blocks.append(('M', f"{s['representation']}_{s['device_model']}", f'v{vid}', {m: arr[key + m] for m in e3s.METRICS},
                                   cfg['parts']['M']['policies']))
    if 'S' in parts or 'O' in parts:
        say('\n--- part S')
        D_S, arr, runs, pol_S = run_part_S(cfg, feat, W)
        np.savez_compressed(os.path.join(out_dir, f'e3_{args.dataset}_S.npz'), **arr)
        if 'S' in parts:
            D['S'] = D_S
        for p in D_S:
            if p['s0_s1_mismatch']:
                problems.append(f"S0/S1 mismatch (S {p['id']})")
        ref = [p for p in D_S if p['id'] == 'ref'][0]
        if ref['e2_regression']['status'] in ('FAILED', 'SKIPPED'):
            problems.append(f"E2 regression {ref['e2_regression']['status']} (S ref)")
        if not ref['ol2_equals_ol2t']:
            problems.append('OL2 differs from OL2t without mismatch')
        for gid, res in runs.items():
            csv_blocks.append(('S', 'CL2N_PCMLike', gid, res, pol_S))
        if 'O' in parts:
            say('\n--- part O (runs of part S)')
            D['O'] = run_part_O(cfg, D_S, runs, pol_S, W)
    if 'F' in parts:
        say('\n--- part F')
        D['F'], arr = run_part_F(cfg, feat, args.dataset, W)
        np.savez_compressed(os.path.join(out_dir, f'e3_{args.dataset}_F.npz'), **arr)
        for s in D['F']:
            if s['s0_s1_mismatch']:
                problems.append(f"S0/S1 mismatch (F {s['representation']})")
            if not (s['floor_targets_ok'] and s['floor_mu_ok']):
                problems.append(f"floor mapping check failed (F {s['representation']})")
            if s['e2_regression']['status'] in ('FAILED', 'SKIPPED'):
                problems.append(f"E2 regression {s['e2_regression']['status']} (F {s['representation']})")
            for mp in ('default', 'floor'):
                key = f"{s['representation']}_{s['device_model']}_{mp}_"
                csv_blocks.append(('F', f"{s['representation']}_{s['device_model']}", mp, {m: arr[key + m] for m in e3s.METRICS},
                                   cfg['parts']['F']['policies']))
    save_csv(os.path.join(out_dir, f'e3_{args.dataset}_summary.csv'), csv_blocks, W['dn'])
    if not inputs_ok:
        problems.insert(0, 'input checks failed')
    subset = parts != parts_all
    allowed = inputs_ok and not problems and not subset
    label = 'INVALID-INPUT' if not inputs_ok else ('INVALID' if problems else ('CODE TEST (subset of parts)' if subset else 'valid'))
    validity = dict(summary=f"{label}: input checks {'passed' if inputs_ok else 'FAILED'}; problems: {'; '.join(problems) if problems else 'none'}",
                    verdicts_allowed=bool(allowed), problems=problems + (['subset of parts'] if subset else []), parts_run=parts)
    claims = claims_M(D, args.dataset, out_dir, allowed)
    txt = decision_text(D, cfg, cfg_hash, args.dataset, validity, claims)
    say('\n' + txt)
    with open(os.path.join(out_dir, f'E3_decision_{args.dataset}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt)
    numbers = jsonable(D)
    summary_v = None
    if allowed:
        summary_v = {}
        if 'M' in D:
            summary_v['M'] = {f"{s['representation']} | {s['device_model']} | {s['role']}": s['verdict'] for s in D['M']}
            summary_v['M_claims'] = claims
        if 'S' in D:
            summary_v['S'] = {p['id']: dict(SE1=p['SE1'], SE2=p['SE2']) for p in D['S']}
        if 'O' in D:
            summary_v['O'] = {p['id']: dict(rule=p['rule'], outcome=p['outcome'], O3=p['O3_outcome']) for p in D['O']}
        if 'F' in D:
            summary_v['F'] = {f"{s['representation']} | {s['device_model']} | {s['role']}": s['verdict'] for s in D['F']}
    with open(os.path.join(out_dir, f'E3_decision_{args.dataset}.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(verdict_summary=summary_v, results=(numbers if allowed else None),
                       numbers_without_verdict=(None if allowed else numbers), validity=jsonable(validity), config_sha256=cfg_hash,
                       e2_config_sha256=h2, e1_config_sha256=h1, code_sha256=code, features_sha256=fh.hexdigest(),
                       dataset=args.dataset), f, indent=1, ensure_ascii=False)
    if not args.no_figures:
        import e3_figures
        paths = e3_figures.make_all(D, cfg, W, os.path.join(out_dir, f'e3_{args.dataset}'), allowed)
        say('figures: ' + ', '.join(os.path.basename(p) for p in paths))
    say(f'\nE3 finished ({time.time() - t_all:.0f} s).')


if __name__ == '__main__':
    main()
