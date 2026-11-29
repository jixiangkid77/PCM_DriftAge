"""E7.1: the part of the newest-session error that one gain per session cannot correct (plan frozen in e71_config.json).

Parts (after the last write, ideal periphery, plain class vectors, largest weight -> g_max)
  S  standard split, 100 devices (seeds 140-239): the 4 settings of CEC CIFAR-100, CEC miniImageNet and C-FSCIL,
     device-model variants of the plan
  E  CEC CIFAR-100, CL2N + Hermes, the 50 random episodes of E9, 10 devices (seeds 140-149), the same variants
Statements C1 and C2 are fixed in the plan (on part S); everything else is a description. Before the new numbers the
script reproduces the E7 result files bit for bit (seeds 90-99, model as is).

Usage:  python run_step.py --tag S_cifar100_cec e71_simulation.py --features cifar100_cec --part S
Outputs (results/):  e71_<part>_<features>_runs.npz, E71_<part>_<features>.json, E71_<part>_<features>.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e71_sim as s71               # first: it sets up the import paths
import e7_sim as s7
import e3_sim as e3s
import e2_rules as er
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
E35_DIR = os.path.normpath(os.path.join(HERE, '..', 'e35_backbone'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

EST, SCEN, MET = list(s71.ESTIMATORS), list(s71.SCENARIOS), list(s71.METRICS)
TESTED = ('acc_base', 'acc_novel', 'capture', 'to_younger')
say = e3sim.say
pp = lambda a: np.asarray(a) * 100.0


def paired_n(x, tq):
    """mean, SE, 90 % and 95 % intervals over the devices (the t quantiles of the plan for n - 1 degrees of freedom)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    t = tq[str(n - 1)]
    m, se = float(x.mean()), float(x.std(ddof=1) / np.sqrt(n))
    return dict(mean=m, se=se, lo90=m - t['0.95'] * se, hi90=m + t['0.95'] * se, lo95=m - t['0.975'] * se, hi95=m + t['0.975'] * se, n=n)


def describe(R, stat, dn, j_dec, margin):
    """R: engine arrays with leading unit axes (device) or (episode, device)."""
    at = lambda m, s, e: R[m][..., SCEN.index(s), EST.index(e), :]
    lead = R['acc_base'].ndim - 3
    mean = lambda x: np.asarray(x).reshape((-1,) + np.asarray(x).shape[lead:]).mean(0)
    out = dict(estimators={})
    for e in EST:
        tests, fails = [], []
        for m in TESTED:
            for j in range(len(dn)):
                st = stat(pp(at(m, 'S', e) - at(m, 'H', e))[..., j])
                ok = er.equivalent(st, margin)
                tests.append(dict(metric=m, offset=dn[j], passed=ok, **st))
                if not ok:
                    fails.append(f'{m} {dn[j]}')
        out['estimators'][e] = dict(n_failing=len(fails), failing=fails, tests=tests,
                                    newest=[stat(pp(at('newest', 'S', e) - at('newest', 'H', e))[..., j]) for j in range(len(dn))],
                                    levels={s: {m: pp(mean(at(m, s, e))).tolist() for m in ('acc_base', 'old_novel', 'newest', 'acc_all')} for s in SCEN})
    K = R['spread'].shape[-1] - 1
    out['diagnostics'] = dict(
        spread_percent={s: (mean(R['spread'][..., SCEN.index(s), :, :]) * 100).tolist() for s in SCEN},
        spread0_percent={s: (mean(R['spread0'][..., SCEN.index(s), :, :]) * 100).tolist() for s in SCEN},
        spread_newest_S_minus_H_percent=[stat((R['spread'][..., 0, j, K] - R['spread'][..., 1, j, K]) * 100) for j in range(len(dn))],
        spread0_newest_S_minus_H_percent=[stat((R['spread0'][..., 0, j, K] - R['spread0'][..., 1, j, K]) * 100) for j in range(len(dn))],
        spread0_oldest_novel_S_minus_H_percent=[stat((R['spread0'][..., 0, j, 1] - R['spread0'][..., 1, j, 1]) * 100) for j in range(len(dn))],
        impostor_S_minus_H=[stat(R['impostor'][..., 0, j] - R['impostor'][..., 1, j]) for j in range(len(dn))],
        cosine={s: mean(R['cosine'][..., SCEN.index(s), :, :]).tolist() for s in SCEN},
        margin_S_minus_H={g: [stat(R['margin'][..., 0, gi, j] - R['margin'][..., 1, gi, j]) for j in range(len(dn))] for gi, g in enumerate(s71.DIAG_GAINS)},
        errors_percent={g: {s: (mean(R['errors'][..., SCEN.index(s), gi, :, :]) * 100).tolist() for s in SCEN} for gi, g in enumerate(s71.DIAG_GAINS)})
    nw = lambda e: pp(at('newest', 'S', e) - at('newest', 'H', e))
    out['contrasts_newest'] = {f'{a} - {b}': [stat((nw(a) - nw(b))[..., j]) for j in range(len(dn))]
                               for a, b in (('colscore0', 'score0'), ('colrms', 'score0'), ('colscore', 'score'), ('score0', 'score'))}
    return out


def fails(x, j_dec, rule):
    """The error is there: at least score_failing_min failing tests, or the newest interval at 1 h entirely outside the margin."""
    nw = x['newest'][j_dec]
    return bool(x['n_failing'] >= rule['score_failing_min'] or nw['hi90'] < -rule['margin_pp'] or nw['lo90'] > rule['margin_pp'])


def statement(d_target, d_score, j_dec, rule, reference):
    """One label: is the newest-session error of the target estimator gone where the reference estimator (under the
    model as is, the same devices) has it?"""
    t = d_target
    nw = t['newest'][j_dec]
    pre = fails(d_score['estimators'][reference], j_dec, rule)
    inside = bool(nw['lo90'] > -rule['margin_pp'] and nw['hi90'] < rule['margin_pp'])
    outside = bool(nw['hi90'] < -rule['margin_pp'] or nw['lo90'] > rule['margin_pp'])
    nf = t['n_failing']
    if not pre:
        lab = f'NOT EVALUATED ({reference} under the model does not fail here)'
    elif inside and nf <= rule['failing_max']:
        lab = 'SUPPORTED'
    elif outside or nf >= rule['score_failing_min']:
        lab = 'CONTRADICTED'
    else:
        lab = 'INCONCLUSIVE'
    return dict(label=lab, newest_at_decision=nw, n_failing=nf, reference=reference,
                reference_failing=d_score['estimators'][reference]['n_failing'], reference_newest=d_score['estimators'][reference]['newest'][j_dec])


def text_block(title, d, dn, j, colexp):
    f9 = lambda v: f"{v['mean']:+.2f} [{v['lo90']:+.2f}, {v['hi90']:+.2f}]"
    K = len(d['diagnostics']['spread_percent']['S'][0]) - 1
    L = [title, f"  per-column mean exponent (model, no random numbers), spread over the columns of a session (sd, x1e3): "
         f"w**2-weighted {colexp['sq_sd_within_session_mean'] * 1e3:.2f}, |w|-weighted {colexp['abs_sd_within_session_mean'] * 1e3:.2f}",
         f"  {'estimator':>9} | fail/28 | newest S - H [90 %] at {dn[0]}, {dn[j]}, {dn[-1]}              | staggered {dn[j]}: base / older / newest / all"]
    for e in EST:
        x = d['estimators'][e]
        nw, lv = x['newest'], x['levels']['S']
        L.append(f"  {e:>9} | {x['n_failing']:7d} | {nw[0]['mean']:+6.2f}, {f9(nw[j]):>24}, {nw[-1]['mean']:+6.2f} | "
                 + ' / '.join(f"{lv[m][j]:6.2f}" for m in ('acc_base', 'old_novel', 'newest', 'acc_all')))
    g = d['diagnostics']
    L.append(f"  spread of the per-column score gain within a session at {dn[j]} (%, S | H), sessions 0..{K}: "
             + ' '.join(f"{v:.2f}" for v in g['spread_percent']['S'][j]) + ' | ' + ' '.join(f"{v:.2f}" for v in g['spread_percent']['H'][j]))
    L.append(f"  the same without read noise (colscore0 / score0): " + ' '.join(f"{v:.2f}" for v in g['spread0_percent']['S'][j]) + ' | ' + ' '.join(f"{v:.2f}" for v in g['spread0_percent']['H'][j]))
    L.append(f"  newest-session spread S - H (%): with read noise " + ', '.join(f"{dn[jj]} {f9(g['spread_newest_S_minus_H_percent'][jj])}" for jj in (0, j, len(dn) - 1))
             + f"; without {f9(g['spread0_newest_S_minus_H_percent'][j])}; oldest novel session without {f9(g['spread0_oldest_novel_S_minus_H_percent'][j])}")
    L.append(f"  impostor sd of the newest columns S - H at {dn[j]} (% of the true score): {f9(g['impostor_S_minus_H'][j])}")
    L.append('  contrasts of the newest-session difference at ' + f"{dn[j]} (pp): " + '; '.join(f"{k} {f9(v[j])}" for k, v in d['contrasts_newest'].items()))
    L.append(f"  cosine(calibration read, reference read) at {dn[j]}, S: " + ' '.join(f"{v:.4f}" for v in g['cosine']['S'][j]))
    L.append('  newest-query margin S - H at ' + f"{dn[j]} (% of the true score): " + ', '.join(f"{k} {f9(v[j])}" for k, v in g['margin_S_minus_H'].items()))
    for gname in s71.DIAG_GAINS:
        e = g['errors_percent'][gname]
        L.append(f"  wrong newest-session queries at {dn[j]} with {gname} (% of the queries: into base / older novel / newest), S {', '.join(f'{v:.2f}' for v in e['S'][j])} | H {', '.join(f'{v:.2f}' for v in e['H'][j])}")
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--features', required=True, choices=['cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil'])
    ap.add_argument('--part', required=True, choices=['S', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e71_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s7.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s7.E3_DIR, 'e36_config.json'))
    cfg7 = e3sim.load_json(os.path.join(HERE, 'e7_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e71_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e7', cfg7), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e71_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e71_config.json: {pin}: stop')
    test = args.synthetic is not None
    dataset, backbone = args.features.rsplit('_', 1)
    PP = cfg['parts'][args.part]
    if args.features not in PP['settings']:
        raise SystemExit(f'part {args.part} is not defined for {args.features}: stop')
    fdir = args.synthetic or (os.path.join(e3s.E1_DIR, 'features') if backbone == 'cec' else os.path.join(E35_DIR, 'features'))
    feat = np.load(os.path.join(fdir, f'features_{dataset}_{backbone}.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg['features_sha256'][args.features]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C36 = cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    margin = float(cfg['common']['margin_pp'])
    PP0 = cfg['parts'][args.part]
    seeds = PP0['seeds']
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, features=args.features, part=args.part, code_test=test)
    params = C36['device_params']
    settings = [tuple(x) for x in PP['settings'][args.features]]
    variants = PP['variants']
    task_of = lambda rep: e33s.build_task_general(feat, rep, 60, 5)
    stat1 = lambda x: paired_n(x, cfg['common']['t_quantiles'])

    if not test:
        REG = ('abs', 'proj', 'score', 'col', 'rms', 'cnd')
        reg = {}
        if args.part == 'S':
            z = np.load(os.path.join(HERE, 'results', f'e7_S_{args.features}_runs.npz'))
            for rep, mod in settings:
                m0, _ = s71.model_variant(mod, params[mod], 'model', None)
                r = s71.simulate(task_of(rep), m0, cfg7['common']['seeds'], wt, dts)
                bad = [f'{e}/{m}' for e in REG for m in MET
                       if not np.array_equal(r[m][:, :, EST.index(e)], z[f'std_{rep}_{mod}_{m}'][:, :, s7.ESTIMATORS.index(e)])]
                reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        else:
            z = np.load(os.path.join(HERE, 'results', f'e7_E_{args.features}_runs.npz'))
            m7 = json.loads(str(z['meta_json']))
            novel0 = np.load(os.path.join(E9_DIR, 'features', f'features_{dataset}_cec_novel_train.npz'))
            if e33sim.arrays_sha256(novel0) != cfg9['novel_features_sha256'][dataset]:
                raise SystemExit('the features of the novel training images are not those of E9: stop')
            for e in PP0['regression_episodes']:
                fe, _ = e9s.episode_features(feat, novel0, e, cfg9['common']['episode_base_seed'])
                m0, _ = s71.model_variant('PCMLike', params['PCMLike'], 'model', None)
                r = s71.simulate(e9s.build_task(fe, 'CL2N'), m0, cfg7['common']['seeds'], wt, dts)
                ie = m7['episodes'].index(e)
                bad = [f'{x}/{m}' for x in REG for m in MET
                       if not np.array_equal(r[m][:, :, EST.index(x)], z[f'std_CL2N_PCMLike_{m}'][ie][:, :, s7.ESTIMATORS.index(x)])]
                reg[f'episode {e} CL2N PCMLike'] = dict(ok=not bad, mismatching=bad)
        say('regression against the E7 result file (seeds 90-99): ' + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E71_{args.part}_{args.features}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE7.1 stopped: regression check failed. No new number was written.')
            return dict(valid=False)

    arrays, blocks, text, statements = {}, {}, [], {}
    text.append(f'E7.1 {args.features}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}')
    text.append(f'Device seeds {seeds[0]}-{seeds[-1]}; S - H: staggered minus simultaneous with the same estimator; tests: 90 % interval inside +-{margin:g} pp. '
                'score and colscore are not realizable.\n')
    keys = MET + ['acc_sess', 'spread', 'spread0', 'impostor', 'cosine', 'margin', 'errors']
    if args.part == 'E':
        novel = np.load(os.path.join(args.synthetic, f'features_{dataset}_cec_novel_train.npz')) if test else \
            np.load(os.path.join(E9_DIR, 'features', f'features_{dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
    for rep, mod in settings:
        for v in variants:
            t0 = time.time()
            if args.part == 'S':
                task = task_of(rep)
                model, consts = s71.model_variant(mod, params[mod], v, task)
                R = {k: x for k, x in s71.simulate(task, model, seeds, wt, dts).items() if k in keys}
                ce = s71.column_exponents(model, task)
                stat = stat1
            else:
                runs, ces, consts = [], [], []
                for e in PP['episodes']:
                    fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
                    task = e9s.build_task(fe, rep)
                    model, c_ = s71.model_variant(mod, params[mod], v, task)
                    consts.append(c_)
                    runs.append(s71.simulate(task, model, seeds, wt, dts))
                    ces.append(s71.column_exponents(model, task))
                R = {k: np.stack([r[k] for r in runs]) for k in keys}
                ce = ces[0]
                stat = lambda x: e9s.two_way(x)
            sess = task['sess']
            K = int(sess.max())
            colexp = {f'{w}_sd_within_session_mean': float(np.mean([ce[w][sess == k].std(ddof=1) for k in range(1, K + 1)])) for w in ('sq', 'abs')}
            colexp['note'] = 'novel sessions 1..K only (5 columns each), ddof 1' + ('; part E: episode 1' if args.part == 'E' else '')
            d = describe(R, stat, dn, j_dec, margin)
            d.update(variant=v, constants=consts, column_exponents=colexp)
            key = f'{v}_{rep}_{mod}'
            blocks[key] = d
            for k in keys:
                arrays[f'{key}_{k}'] = R[k]
            text.append(text_block(f'[{v}] [{rep} + {mod}]' + (f" random episodes {PP['episodes'][0]}-{PP['episodes'][-1]} of E9 (column exponents: episode 1)" if args.part == 'E' else ''),
                                   d, dn, j_dec, colexp))
            say(f'{v} {rep} + {mod}: done ({time.time() - t0:.0f} s)')
    for sname in ('C1', 'C2'):
        rule = cfg['statements'][sname]
        for rep, mod in settings:
            for tgt_est, variant, ref_est, role_extra in rule['labels']:
                where = rule['settings']
                if f'{rep} {mod}' not in where.get(args.part, {}).get(args.features, []):
                    continue
                ref = blocks[f'model_{rep}_{mod}']
                x = statement(blocks[f'{variant}_{rep}_{mod}']['estimators'][tgt_est], ref, j_dec, rule, ref_est)
                if sname == 'C2' and x['label'] == 'SUPPORTED':
                    ctl = blocks[f"{rule['control_variant']}_{rep}_{mod}"]['estimators'][tgt_est]
                    x['control'] = dict(variant=rule['control_variant'], n_failing=ctl['n_failing'], newest_at_decision=ctl['newest'][j_dec], fails=fails(ctl, j_dec, rule))
                    if not x['control']['fails']:
                        x['label'] = 'INCONCLUSIVE (the control variant does not fail either)'
                headline = (args.part == rule['statement_part'] and args.features == rule['statement_feature_set']
                            and f'{rep} {mod}' in rule['statement_settings'] and role_extra == 'headline')
                x['role'] = 'statement' if headline else 'reported with the same rule'
                statements[f'{sname} {tgt_est} under {variant} vs {ref_est} [{rep} {mod}]'] = x
                nw, rn = x['newest_at_decision'], x['reference_newest']
                text.append(f"{sname} [{rep} + {mod}] ({x['role']}): {tgt_est} under {variant}: newest S - H at {dn[j_dec]} {nw['mean']:+.2f} [{nw['lo90']:+.2f}, {nw['hi90']:+.2f}] pp, "
                            f"{x['n_failing']} of 28 failing; {ref_est} under the model {rn['mean']:+.2f} [{rn['lo90']:+.2f}, {rn['hi90']:+.2f}] pp, {x['reference_failing']} failing"
                            + (f"; {tgt_est} under {x['control']['variant']} fails {x['control']['n_failing']}" if 'control' in x else '') + f" -> {x['label']}")
    record.update(blocks=blocks, statements=None if test else statements, valid=True, problem=None)
    meta = dict(features=args.features, part=args.part, estimators=EST, scenarios=SCEN, metrics=MET, dt_names=dn, seeds=seeds, variants=variants, diag_gains=list(s71.DIAG_GAINS),
                config_sha256=cfg_hash, features_sha256=fhash,
                keys='<variant>_<repr>_<model>_<metric>[(episode,) seed, scenario, estimator, offset]; _spread/_spread0/_cosine[..., scenario, offset, session]; _impostor[..., scenario, offset]; '
                     '_margin[..., scenario, diag gain, offset]; _errors[..., scenario, diag gain, offset, (base, older, newest)]')
    np.savez_compressed(os.path.join(out_dir, f'e71_{args.part}_{args.features}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    with open(os.path.join(out_dir, f'E71_{args.part}_{args.features}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E71_{args.part}_{args.features}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE7.1 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
