"""E7: the calibration read as an estimator. Why session-wise recalibration leaves a small age-dependent error,
and what other read-outs, one-level class vectors and other mappings do to it. (plan frozen in e7_config.json)

Parts (device seeds 90-99, after the last write)
  S  standard split, ideal periphery
       std      plain class vectors, largest weight -> g_max: all estimators, the 4 settings
       bin*     class vectors replaced by their signs, every active device at one level: the CL2N settings
       p*       percentile of the base weights -> g_max: the 4 settings
     with the gains that each weighting asks for, computed from the device model without random numbers
  P  standard split, plain class vectors, converters A and B of E8 on the score path, the CL2N settings
  E  primary setting on the 50 random episodes of E9 (CEC features only): std and the binary level of statement B1
Statement B1 is fixed in the plan; everything else is a description. Before the new numbers the script reproduces
published results bit for bit (E3.6 seeds 10-19, E3.5 seeds 30-39, E8 seeds 40-49, one episode of E9).

Usage:  python run_step.py --tag S_cifar100_cec e7_simulation.py --features cifar100_cec --part S
        (features: cifar100_cec, mini_imagenet_cec, cifar100_cfscil; parts P and E only for the two CEC sets)
Outputs (results/):  e7_<part>_<features>_runs.npz, E7_<part>_<features>.json, E7_<part>_<features>.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e7_sim as s7                 # first: it sets up the import paths
import e3_sim as e3s
import e2_rules as er
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim
import e8_simulation as e8sim

HERE = os.path.dirname(os.path.abspath(__file__))
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
E35_DIR = os.path.normpath(os.path.join(HERE, '..', 'e35_backbone'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

EST, SCEN, MET = list(s7.ESTIMATORS), list(s7.SCENARIOS), list(s7.METRICS)
TESTED = ('acc_base', 'acc_novel', 'capture', 'to_younger')
SHOWN = ('acc_base', 'old_novel', 'newest', 'acc_all')
say = e3sim.say
pp = lambda a: np.asarray(a) * 100.0
hm = lambda b, n: 2.0 * b * n / np.maximum(b + n, 1e-12)
# published policies that an estimator must reproduce at the standard mapping (scenario, estimator) -> name
SAME_AS = {('S', 'global'): 'S1', ('H', 'global'): 'H', ('S', 'abs'): 'S2', ('H', 'abs'): 'Hs', ('S', 'col'): 'S2c',
           ('H', 'col'): 'Hc', ('S', 'cns'): 'CNs', ('H', 'cns'): 'HCNs', ('S', 'cnd'): 'CNd', ('H', 'cnd'): 'HCNd'}


def variant_of(name, cfg):
    return dict(cfg['variants'][name])


def describe(R, stat, dn, j_dec, margin):
    """R: arrays with leading unit axes (device, or episode x device) as returned by stack(); stat: summary of one
    array over the units. Returns the description of one (variant, setting, score path)."""
    K = R['gain'].shape[-1] - 1
    lead = R['acc_base'].ndim - 3
    ax = (Ellipsis,)
    at = lambda m, s, e: R[m][ax + (SCEN.index(s), EST.index(e), slice(None))]         # [units..., offset]
    mean = lambda x: np.asarray(x).reshape((-1,) + x.shape[lead:]).mean(0)
    out = dict(estimators={})
    bias = [stat(pp(at('acc_base', 'H', 'global') - at('acc_base', 'S', 'global'))[..., j]) for j in range(len(dn))]
    out['bias_H_minus_S1_base'] = bias
    Fm = {m: R['F'][ax + (MET.index(m), slice(None))] for m in MET}
    ref = {'F': Fm, 'H': {m: at(m, 'H', 'global') for m in MET}, 'S1': {m: at(m, 'S', 'global') for m in MET}}
    out['references'] = {k: {**{m: pp(mean(v[m])).tolist() for m in SHOWN + ('acc_novel',)},
                             'hm': pp(mean(hm(v['acc_base'], v['acc_novel']))).tolist()} for k, v in ref.items()}
    gs = R['gain'][ax + (0, slice(None), slice(None), slice(None))]                    # staggered: [units..., est, offset, session]
    rel = gs[..., K] / gs[..., 0]                                                       # newest over base, [units..., est, offset]
    for e in EST:
        ei = EST.index(e)
        tests, fails = [], []
        for m in TESTED:
            for j in range(len(dn)):
                st = stat(pp(at(m, 'S', e) - at(m, 'H', e))[..., j])
                ok = er.equivalent(st, margin)
                tests.append(dict(metric=m, offset=dn[j], passed=ok, **st))
                if not ok:
                    fails.append(f'{m} {dn[j]}')
        d = dict(n_tests=len(tests), n_failing=len(fails), failing=fails, r_max=float(max(abs(t['mean']) for t in tests)), tests=tests,
                 newest_S_minus_H=[stat(pp(at('newest', 'S', e) - at('newest', 'H', e))[..., j]) for j in range(len(dn))],
                 levels={s: {**{m: pp(mean(at(m, s, e))).tolist() for m in SHOWN + ('acc_novel',)},
                             'hm': pp(mean(hm(at('acc_base', s, e), at('acc_novel', s, e)))).tolist()} for s in SCEN},
                 S_minus_abs={m: [stat(pp(at(m, 'S', e) - at(m, 'S', 'abs'))[..., j]) for j in range(len(dn))] for m in SHOWN},
                 S_minus_F={m: [stat(pp(at(m, 'S', e) - Fm[m])[..., j]) for j in range(len(dn))] for m in SHOWN},
                 gain_newest_over_base=mean(rel[..., ei, :]).tolist(),
                 gain_newest_over_base_vs_score_percent=[stat((rel[..., ei, j] / rel[..., EST.index('score'), j] - 1.0) * 100.0) for j in range(len(dn))],
                 gain_newest_over_base_vs_proj_percent=[stat((rel[..., ei, j] / rel[..., EST.index('proj'), j] - 1.0) * 100.0) for j in range(len(dn))],
                 gain_by_session_at_decision=mean(gs[..., ei, j_dec, :]).tolist())
        out['estimators'][e] = d
    return out


def b1_eval(R_std, R_bin, stat, dn, j_dec, rule):
    """Statement B1 (rule in e7_config.json) from the arrays of the plain (std) and the one-level (bin) variant on the
    same devices (and episodes). Per unit: r = newest-session accuracy of abs, staggered minus simultaneous (pp);
    delta = r_bin - r_std; c = gain newest/base of abs against that of proj (%), staggered, at the decision offset."""
    a, p_ = EST.index('abs'), EST.index('proj')
    at = lambda R, m, s, e: R[m][..., SCEN.index(s), EST.index(e), :]
    r = {k: pp(at(R, 'newest', 'S', 'abs') - at(R, 'newest', 'H', 'abs')) for k, R in (('std', R_std), ('bin', R_bin))}
    K = R_bin['gain'].shape[-1] - 1

    def c_of(R):
        g = R['gain'][..., 0, :, j_dec, :]
        rel = g[..., K] / g[..., 0]
        return (rel[..., a] / rel[..., p_] - 1.0) * 100.0
    q = dict(r_std=[stat(r['std'][..., j]) for j in range(len(dn))], r_bin=[stat(r['bin'][..., j]) for j in range(len(dn))],
             delta=stat(r['bin'][..., j_dec] - r['std'][..., j_dec]), c_std=stat(c_of(R_std)), c_bin=stat(c_of(R_bin)),
             bias_bin=stat(pp(at(R_bin, 'acc_base', 'H', 'global') - at(R_bin, 'acc_base', 'S', 'global'))[..., j_dec]),
             newest_Hs_bin=float(pp(at(R_bin, 'newest', 'H', 'abs')[..., j_dec]).mean()),
             newest_S1_minus_H_bin=float(pp(at(R_bin, 'newest', 'S', 'global') - at(R_bin, 'newest', 'H', 'global'))[..., j_dec].mean()))
    pre = dict(P1=bool(q['bias_bin']['mean'] >= rule['bias_min_pp'] and q['bias_bin']['mean'] > 2.0 * q['bias_bin']['se']),
               P2=bool(q['newest_Hs_bin'] >= rule['newest_floor_pct'] and q['newest_S1_minus_H_bin'] >= rule['newest_recency_min_pp']),
               P3=bool(q['r_std'][j_dec]['hi90'] < -rule['std_residual_min_pp'] and q['c_std']['hi90'] < -rule['std_gain_gap_min_pct']))
    inside = lambda x, m: bool(x['lo90'] > -m and x['hi90'] < m)
    sup = dict(c_bin=inside(q['c_bin'], rule['gain_margin_pct']),
               r_bin_decision=inside(q['r_bin'][j_dec], rule['tight_margin_pp']),
               r_bin_all=all(inside(x, rule['margin_pp']) for x in q['r_bin']),
               delta=bool(q['delta']['lo90'] > rule['delta_min_pp']))
    # a residual of either sign refutes the prediction: an interval entirely outside the margin on either side
    out_of = lambda x, m: bool(x['hi90'] < -m or x['lo90'] > m)
    con = dict(c_bin=out_of(q['c_bin'], rule['contradict_gain_pct']),
               r_bin_decision=out_of(q['r_bin'][j_dec], rule['tight_margin_pp']),
               delta=bool(q['delta']['hi90'] < rule['contradict_delta_pp']))
    if not all(pre.values()):
        lab = 'NOT EVALUATED (' + ', '.join(k for k, v in pre.items() if not v) + ' not met)'
    elif all(sup.values()):
        lab = 'SUPPORTED'
    elif any(con.values()):
        lab = 'CONTRADICTED'
    else:
        lab = 'INCONCLUSIVE'
    return dict(label=lab, preconditions=pre, supported_parts=sup, contradicted_parts=con, **q)


def b1_text(x, dn, j):
    f9 = lambda v: f"{v['mean']:+.2f} [{v['lo90']:+.2f}, {v['hi90']:+.2f}]"
    return (f"  B1 (90 % intervals): r_std at {dn[j]} {f9(x['r_std'][j])} pp, r_bin {f9(x['r_bin'][j])} pp (by offset "
            + ', '.join(f"{v['mean']:+.2f}" for v in x['r_bin']) + f"), delta {f9(x['delta'])} pp, c_std {f9(x['c_std'])} %, c_bin {f9(x['c_bin'])} %; "
            f"bias under bin {f9(x['bias_bin'])} pp, Hs newest under bin {x['newest_Hs_bin']:.2f} %, newest S1 - H under bin {x['newest_S1_minus_H_bin']:+.2f} pp; "
            f"preconditions {x['preconditions']}, supported parts {x['supported_parts']}, contradicted parts {x['contradicted_parts']} -> {x['label']}")


def fmt(x, key95=True):
    return f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]" if key95 else f"{x['mean']:+.2f} [{x['lo90']:+.2f}, {x['hi90']:+.2f}]"


def text_block(title, d, dn, j, sw, tg, analytic=None):
    b = d['bias_H_minus_S1_base'][j]
    L = [title,
         f"  targets: mean {tg['mean']:.3f} g_max, median {tg['median']:.3f}, {tg['share_below_0p2045'] * 100:.1f} % below 0.2045 g_max, "
         f"{tg['share_clipped'] * 100:.2f} % clipped, {tg['share_zero'] * 100:.2f} % zero",
         '  software (written vectors, no device): ' + ', '.join(f"{m} {sw[m] * 100:.2f}" for m in SHOWN) + f", hm {hm(sw['acc_base'], sw['acc_novel']) * 100:.2f}",
         f"  bias H - S1 base accuracy at {dn[j]}: {fmt(b)} pp; by offset " + ', '.join(f"{x['mean']:+.2f}" for x in d['bias_H_minus_S1_base']),
         f"  references at {dn[j]} (base / older novel / newest / all / hm): " + '; '.join(
             f"{k} " + ' / '.join(f"{v[m][j]:.2f}" for m in SHOWN) + f" / {v['hm'][j]:.2f}" for k, v in d['references'].items()),
         f"  {'estimator':>9} | fail/28 | r_max | newest S - H: {dn[0]}, {dn[j]} [90 %], {dn[-1]}        | staggered at {dn[j]}: base / older / newest / all / hm | "
         f"all-class minus abs [95 %]   | gain newest/base vs score, % ({dn[0]}, {dn[j]}, {dn[-1]}) | vs proj, %"]
    for e in EST:
        x = d['estimators'][e]
        nw, lv, gv, gp = x['newest_S_minus_H'], x['levels']['S'], x['gain_newest_over_base_vs_score_percent'], x['gain_newest_over_base_vs_proj_percent']
        L.append(f"  {e:>9} | {x['n_failing']:7d} | {x['r_max']:5.2f} | {nw[0]['mean']:+6.2f}, {fmt(nw[j], False):>24}, {nw[-1]['mean']:+6.2f} | "
                 + ' / '.join(f"{lv[m][j]:6.2f}" for m in SHOWN) + f" / {lv['hm'][j]:6.2f}" + f" | {fmt(x['S_minus_abs']['acc_all'][j]):>24} | "
                 + ', '.join(f"{gv[jj]['mean']:+.2f}" for jj in (0, j, len(dn) - 1)) + ' | ' + ', '.join(f"{gp[jj]['mean']:+.2f}" for jj in (0, j, len(dn) - 1)))
    if analytic is not None:
        K = analytic['abs'].shape[-1] - 1
        r = {k: analytic[k][0, :, K] / analytic[k][0, :, 0] for k in analytic}
        L.append('  from the device model alone (no random numbers), gain newest/base against the w**2-weighted one, %: '
                 + '; '.join(f"{k} " + ', '.join(f"{(r[k][jj] / r['sq'][jj] - 1) * 100:+.2f}" for jj in range(len(dn))) for k in ('abs', 'rms')))
    return '\n'.join(L)


def stack(runs):
    """List of engine results (one per episode) -> arrays [episode, device, ...]; one result -> [device, ...]."""
    keys = MET + ['F', 'gain', 'acc_sess', 'split_gains']
    if isinstance(runs, dict):
        return {k: runs[k] for k in keys}
    return {k: np.stack([r[k] for r in runs]) for k in keys}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--features', required=True, choices=['cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil'])
    ap.add_argument('--part', required=True, choices=['S', 'P', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements, no regression')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e7_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s7.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s7.E3_DIR, 'e36_config.json'))
    cfg8 = e3sim.load_json(os.path.join(s7.E8_DIR, 'e8_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e7_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e8', cfg8), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e7_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e7_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    dataset, backbone = args.features.rsplit('_', 1)
    if backbone == 'cfscil' and args.part != 'S':
        raise SystemExit('parts P and E are defined for the CEC features only: stop')
    fdir = args.synthetic or (os.path.join(e3s.E1_DIR, 'features') if backbone == 'cec' else os.path.join(E35_DIR, 'features'))
    feat = np.load(os.path.join(fdir, f'features_{dataset}_{backbone}.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg['features_sha256'][args.features]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C, C36 = cfg['common'], cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    margin = float(C['margin_pp'])
    seeds = C['seeds']
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, features=args.features, part=args.part, code_test=test)
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    settings = C36['settings']
    stat1 = lambda x: er.paired(x, cfg3)
    task_of = lambda rep: e33s.build_task_general(feat, rep, 60, 5)
    PP = cfg['parts'][args.part]

    # ------------------------------------------------------------ regression on published numbers
    if not test:
        reg = {}
        if args.part in ('S', 'E'):
            if backbone == 'cec':
                z, pre, rs = np.load(os.path.join(s7.E3_DIR, 'results', f'e36_{dataset}_runs.npz')), 'T_', C36['seeds']
            else:
                z, pre, rs = np.load(os.path.join(E35_DIR, 'results', 'e35_cifar100_runs.npz')), '', C['seeds_regression_cfscil']
            Pz = json.loads(str(z['meta_json']))['policies']
            for rep, mod, _ in (settings if args.part == 'S' else settings[:1]):
                r = s7.simulate(task_of(rep), model_of(mod), rs, wt, dts)
                bad = []
                for (s, e), p in list(SAME_AS.items()) + [(('F', None), 'F')]:
                    for m in ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger', 'newest'):
                        old = z[f'{pre}{rep}_{mod}_acc_sess'][:, 0, Pz.index(p), :, -1] if m == 'newest' else z[f'{pre}{rep}_{mod}_{m}'][:, 0, Pz.index(p), :]
                        new = r['F'][:, MET.index(m), :] if s == 'F' else r[m][:, SCEN.index(s), EST.index(e), :]
                        if not np.array_equal(new, old):
                            bad.append(f'{p}/{m}')
                reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        if args.part == 'P':
            z = np.load(os.path.join(s7.E8_DIR, 'results', f'e8_{dataset}_runs.npz'))
            m8 = json.loads(str(z['meta_json']))
            for rep, mod in PP['settings']:
                for path in PP['score_paths']:
                    r = s7.simulate(task_of(rep), model_of(mod), cfg8['common']['seeds'], wt, dts, path=path, n_streams=cfg8['common']['n_streams'],
                                    in_range=e8sim.input_range(feat, rep))
                    ci, bad = m8['cells'].index(f'S {path}'), []
                    for p in m8['policies']:
                        s, e = ('F', None) if p == 'F' else next(k for k, v in SAME_AS.items() if v == p)
                        for m in m8['metrics']:
                            new = r['F'][:, MET.index(m), :] if s == 'F' else r[m][:, SCEN.index(s), EST.index(e), :]
                            if not np.array_equal(new, z[f'{rep}_{mod}_{m}'][:, ci, m8['policies'].index(p), :]):
                                bad.append(f'{p}/{m}')
                    reg[f'{rep} {mod} path {path}'] = dict(ok=not bad, mismatching=bad)
        if args.part == 'E':
            novel = np.load(os.path.join(E9_DIR, 'features', f'features_{dataset}_cec_novel_train.npz'))
            if e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][dataset]:
                raise SystemExit('the features of the novel training images are not those of E9: stop')
            z9 = np.load(os.path.join(E9_DIR, 'results', f'e9_{dataset}_runs.npz'))
            m9 = json.loads(str(z9['meta_json']))
            rep, mod, _ = settings[0]
            e0 = PP['regression_episode']
            fe, _ = e9s.episode_features(feat, novel, e0, cfg9['common']['episode_base_seed'])
            r = s7.simulate(e9s.build_task(fe, rep), model_of(mod), PP['regression_seeds'], wt, dts)
            rows = [m9['seeds'].index(x) for x in PP['regression_seeds']]
            bad = []
            for (s, e), p in SAME_AS.items():
                if p in m9['policies']:
                    for m in ('acc_base', 'acc_novel', 'acc_all'):
                        if not np.array_equal(r[m][:, SCEN.index(s), EST.index(e), :], z9[f'{rep}_{mod}_{m}'][e0][rows][:, 0, m9['policies'].index(p), :]):
                            bad.append(f'{p}/{m}')
            reg[f'episode {e0} {rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        say('regression against the published result files: '
            + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not reg or not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E7_{args.part}_{args.features}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE7 stopped: regression check failed. No new number was written.')
            return dict(valid=False)

    # ------------------------------------------------------------ new numbers
    arrays, blocks = {}, {}
    text = [f'E7 {args.features}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {seeds[0]}-{seeds[-1]}; S - H: staggered minus simultaneous writing with the same estimator; tests: 90 % interval inside +-{margin:g} pp; '
            'intervals over the devices (part E: over episodes and devices). The estimator "score" is not realizable.', '']
    meta = dict(features=args.features, part=args.part, estimators=EST, scenarios=SCEN, metrics=MET, dt_names=dn, seeds=seeds,
                config_sha256=cfg_hash, features_sha256=fhash)
    statements = {}

    def save_arrays(key, res):
        for m in MET + ['F', 'gain', 'acc_sess', 'split_gains']:
            arrays[f'{key}_{m}'] = res[m]

    if args.part == 'S':
        keep = {}
        assert PP['variants'][0] == 'std', 'std must come first: B1 compares every one-level variant with it'
        for vname in PP['variants']:
            var = variant_of(vname, cfg)
            for rep, mod, role in settings:
                if var.get('binary') is not None and rep != 'CL2N':
                    continue                         # the signs of non-negative vectors carry no class information
                t0 = time.time()
                task, model = task_of(rep), model_of(mod)
                res = s7.simulate(task, model, seeds, wt, dts, variant=var)
                d = describe(stack(res), stat1, dn, j_dec, margin)
                an = s7.analytic_gains(task, model, wt, dts, variant=var)
                d.update(role=role, variant=var, software=res['software'], targets=res['targets'], n_clipped=res['n_clipped'],
                         analytic_gain=an)
                key = f'{vname}_{rep}_{mod}'
                if vname == 'std':
                    keep[(rep, mod)] = stack(res)
                extra = ''
                if vname in cfg['statements']['B1']['variants']:
                    d['B1'] = b1_eval(keep[(rep, mod)], stack(res), stat1, dn, j_dec, cfg['statements']['B1'])
                    if not test:
                        statements[key] = dict(d['B1'], role='reported with the rule of B1 (standard split, 10 devices)')
                    extra = '\n' + b1_text(d['B1'], dn, j_dec)
                blocks[key] = d
                save_arrays(key, res)
                text.append(text_block(f'[{vname}] [{rep} + {mod}] ({role})', d, dn, j_dec, res['software'], res['targets'], an) + extra)
                say(f'{vname} {rep} + {mod}: done ({time.time() - t0:.0f} s)')
        meta['keys'] = ('<variant>_<repr>_<model>_<metric>[seed, scenario, estimator, offset]; _F[seed, metric, offset]; '
                        '_gain and _acc_sess[seed, scenario, estimator, offset, session]')
    elif args.part == 'P':
        for rep, mod in PP['settings']:
            for path in PP['score_paths']:
                t0 = time.time()
                res = s7.simulate(task_of(rep), model_of(mod), seeds, wt, dts, path=path, n_streams=PP['n_streams'], in_range=e8sim.input_range(feat, rep))
                d = describe(stack(res), stat1, dn, j_dec, margin)
                d.update(software=res['software'], targets=res['targets'], score_path=path)
                key = f'path{path}_{rep}_{mod}'
                blocks[key] = d
                save_arrays(key, res)
                text.append(text_block(f'[score path {path}] [{rep} + {mod}]', d, dn, j_dec, res['software'], res['targets']))
                say(f'path {path} {rep} + {mod}: done ({time.time() - t0:.0f} s)')
        meta['keys'] = 'path<A|B>_<repr>_<model>_<metric>[seed, scenario, estimator, offset] (means over the converter-noise streams); others as in part S'
    else:
        rep, mod, _ = settings[0]
        if test:
            novel = np.load(os.path.join(args.synthetic, f'features_{dataset}_cec_novel_train.npz'))
        stat2 = lambda x: e9s.two_way(x)
        assert PP['variants'][0] == 'std', 'std must come first: B1 compares the one-level variant with it'
        for vname in PP['variants']:
            var = variant_of(vname, cfg)
            runs, sw = [], []
            for e in PP['episodes']:
                fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
                r = s7.simulate(e9s.build_task(fe, rep), model_of(mod), seeds, wt, dts, variant=var)
                runs.append(r)
                sw.append([r['software'][m] for m in MET])
                if e % 10 == 0:
                    say(f'  {vname}: episode {e} done ({time.time() - t_all:.0f} s)')
            R = stack(runs)
            d = describe(R, stat2, dn, j_dec, margin)
            sw_mean = dict(zip(MET, np.mean(sw, 0)))
            tg = runs[0]['targets']
            d.update(variant=var, software_mean_over_episodes=sw_mean, targets_episode_1=tg)
            key = f'{vname}_{rep}_{mod}'
            if vname == 'std':
                R_std = R
            extra = ''
            if vname in cfg['statements']['B1']['variants']:
                d['B1'] = b1_eval(R_std, R, stat2, dn, j_dec, cfg['statements']['B1'])
                if not test:
                    statements[key] = dict(d['B1'], role='statement B1' if vname == cfg['statements']['B1']['headline_variant'] else 'reported with the rule of B1')
                extra = '\n' + b1_text(d['B1'], dn, j_dec)
            blocks[key] = d
            for m in MET + ['F', 'gain', 'split_gains']:
                arrays[f'{key}_{m}'] = R[m]
            text.append(text_block(f"[{vname}] [{rep} + {mod}] random episodes {PP['episodes'][0]}-{PP['episodes'][-1]} of E9 (targets: episode {PP['episodes'][0]}; software: mean over episodes)",
                                   d, dn, j_dec, sw_mean, tg) + extra)
        meta.update(episodes=PP['episodes'], keys='<variant>_<repr>_<model>_<metric>[episode, seed, scenario, estimator, offset]; _F[episode, seed, metric, offset]; _gain[episode, seed, scenario, estimator, offset, session]')
    record.update(blocks=blocks, statements=None if test else statements, valid=True, problem=None)
    np.savez_compressed(os.path.join(out_dir, f'e7_{args.part}_{args.features}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    with open(os.path.join(out_dir, f'E7_{args.part}_{args.features}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E7_{args.part}_{args.features}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE7 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
