"""E3.7: is the bias toward recent sessions a useful trade of base against novel accuracy, or is it dominated by a
deliberate one? (plan frozen in e37_config.json)

The bias moves accuracy from the base classes to the novel classes. A designer who wants that trade can have it on
purpose: one constant gain on all novel columns, on top of the session-wise recalibration (S2). The curve of S2
over that gain is the trade available without the bias. E3.7 places the uncompensated classifier (S1) against it.

Parts (device seeds 60-69, after the last write, ideal periphery)
  A  standard split, the 4 settings: S1, H, S2, Hs, F with novel gains 0.80 ... 1.60
  E  primary setting on the 50 random episodes of E9 (CEC features only), two-way intervals
Statements D1-D5 are fixed in the plan. Before the new numbers the script reproduces a published result bit for
bit at a novel gain of 1 (E3.6 seeds 10-19, or E3.5 seeds 30-39 for the C-FSCIL features).

Usage:  python run_step.py --tag cifar100_cec e37_simulation.py --features cifar100_cec --part A
        python run_step.py --tag episodes_cifar100_cec e37_simulation.py --features cifar100_cec --part E
        (features: cifar100_cec, mini_imagenet_cec, cifar100_cfscil; part E only for the two CEC sets)
Outputs (results/):  e37_<part>_<features>_runs.npz, E37_<part>_<features>.json, E37_<part>_<features>.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e37_sim as s37               # first: it sets up the import paths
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

POL = list(s37.POLICIES)
say = e3sim.say
pp = lambda a: np.asarray(a) * 100.0
hm = lambda b, n: 2.0 * b * n / np.maximum(b + n, 1e-12)


def matched(res, j, gains, curve='S2', point='S1'):
    """Per device at offset j: the point of the curve policy that has the base accuracy of the point policy (its
    novel gain found by interpolation, every accuracy read at that gain by interpolation along the gains).
    Returns dict of arrays over the devices: gain, inside, rises, and curve minus point (pp) for novel, all-class
    and base accuracy and for every session."""
    ci, pi, g1 = POL.index(curve), POL.index(point), gains.index(1.0)
    ga = np.asarray(gains, dtype=float)
    out = dict(gain=[], inside=[], rises=[], novel=[], all=[], base=[], sess=[])
    for s in range(res['acc_base'].shape[0]):
        ge, inside, rises = s37.gain_at_base(res['acc_base'][s, ci, :, j], ga, res['acc_base'][s, pi, g1, j])
        at = lambda m: float(np.interp(ge, ga, res[m][s, ci, :, j]))
        out['gain'].append(ge); out['inside'].append(inside); out['rises'].append(rises)
        out['novel'].append((at('acc_novel') - res['acc_novel'][s, pi, g1, j]) * 100.0)
        out['all'].append((at('acc_all') - res['acc_all'][s, pi, g1, j]) * 100.0)
        out['base'].append((at('acc_base') - res['acc_base'][s, pi, g1, j]) * 100.0)
        out['sess'].append([(np.interp(ge, ga, res['acc_sess'][s, ci, :, j, k]) - res['acc_sess'][s, pi, g1, j, k]) * 100.0
                            for k in range(res['acc_sess'].shape[-1])])
    return {k: np.array(v) for k, v in out.items()}


def label_of(st, all_inside):
    if not all_inside:
        return 'OUT OF RANGE'
    return 'DOMINATED' if st['lo95'] > 0 else ('NOT DOMINATED' if st['hi95'] < 0 else 'UNDECIDED')


def ci(d, cfg3):
    st = er.paired(d, cfg3)
    return {k: float(st[k]) for k in ('mean', 'se', 'lo95', 'hi95')}


def describe(res, gains, fixed_gain, cfg3, dn, j_dec):
    g1 = gains.index(1.0)
    lv = lambda p, m, gi=g1: pp(res[m][:, POL.index(p), gi, :]).mean(0)            # [offset]
    out = dict(levels={p: {m: [round(float(x), 3) for x in lv(p, m)] for m in s37.METRICS} for p in POL})
    tests, control, sess = [], [], []
    for j in range(len(dn)):
        M = matched(res, j, gains)
        st = ci(M['novel'], cfg3)
        tests.append(dict(offset=dn[j], **st, devices_inside=int(M['inside'].sum()), label=label_of(st, bool(M['inside'].all())),
                          equivalent_novel_gain=float(M['gain'].mean()), equivalent_novel_gain_sd=float(M['gain'].std(ddof=1)),
                          all_class=ci(M['all'], cfg3), base_check=float(np.abs(M['base']).max()), curve_rises=int(M['rises'].sum())))
        sess.append([dict(session=k, **ci(M['sess'][:, k], cfg3)) for k in range(M['sess'].shape[1])])
        H = matched(res, j, gains, curve='Hs', point='H')
        control.append(dict(offset=dn[j], **ci(H['novel'], cfg3), devices_inside=int(H['inside'].sum()), equivalent_novel_gain=float(H['gain'].mean())))
    out['S1_against_S2_curve'] = tests
    out['D1'] = tests[j_dec]['label']
    eq = [t['equivalent_novel_gain'] for t in tests]
    out['D3_equivalent_gain'] = dict(by_offset=eq, largest=max(eq), smallest=min(eq))
    out['D4_per_session'] = dict(at_decision=sess[j_dec], by_offset=sess,
                                 sessions_where_S1_is_higher=[x['session'] for x in sess[j_dec] if x['hi95'] < 0],
                                 sessions_where_S2_curve_is_higher=[x['session'] for x in sess[j_dec] if x['lo95'] > 0])
    out['control_H_against_Hs_curve'] = control
    # D5: one gain fixed in the plan, no matching on the test queries
    gf, i1, i2 = gains.index(fixed_gain), POL.index('S1'), POL.index('S2')
    out['D5_fixed_gain'] = dict(gain=fixed_gain, by_offset=[dict(offset=dn[j], **{m: ci(pp(res[m][:, i2, gf, j] - res[m][:, i1, g1, j]), cfg3)
                                                                                 for m in s37.METRICS}) for j in range(len(dn))])
    b = lambda p, gi: {m: float(pp(res[m][:, POL.index(p), gi, j_dec]).mean()) for m in s37.METRICS}
    L = {'S1': b('S1', g1), 'H': b('H', g1), 'S2': b('S2', g1), f'S2 x {fixed_gain:g}': b('S2', gf)}
    for v in L.values():
        v['hm'] = float(hm(v['acc_base'], v['acc_novel']))
    b2, n2, a2 = (pp(res[m][:, i2, :, j_dec]).mean(0) for m in ('acc_base', 'acc_novel', 'acc_all'))
    out['at_decision'] = dict(levels=L,
        S2_best_all_class=dict(gain=float(gains[int(a2.argmax())]), all=float(a2.max())),
        S2_best_hm=dict(gain=float(gains[int(hm(b2, n2).argmax())]), hm=float(hm(b2, n2).max())),
        best_note='the best gains are picked on the test queries: upper bounds, not part of a statement',
        S2_curve=dict(gain=[float(g) for g in gains], base=[round(float(x), 2) for x in b2], novel=[round(float(x), 2) for x in n2], all=[round(float(x), 2) for x in a2]))
    return out


def text_block(title, d, dn, j):
    a, t, f = d['at_decision'], d['S1_against_S2_curve'][j], d['D5_fixed_gain']
    fj = f['by_offset'][j]
    r = lambda x: f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]"
    L = [title,
         f"  at {dn[j]} (%; base / novel / all-class / harmonic mean / newest): " + ' | '.join(
             f"{k} {v['acc_base']:.2f} / {v['acc_novel']:.2f} / {v['acc_all']:.2f} / {v['hm']:.2f} / {v['newest']:.2f}" for k, v in a['levels'].items()),
         f"  D1 S2 with the novel gain that gives the base accuracy of S1, minus S1: novel {r(t)} pp, all-class {r(t['all_class'])} pp, {t['devices_inside']} of 10 devices inside the curve -> {t['label']}",
         '     by offset: ' + '; '.join(f"{x['offset']} {r(x)} {x['label']}" for x in d['S1_against_S2_curve']),
         '  D3 that novel gain, by offset: ' + ', '.join(f"{x['offset']} {x['equivalent_novel_gain']:.3f}" for x in d['S1_against_S2_curve'])
         + f" | places where a device curve rises with the gain: {sum(x['curve_rises'] for x in d['S1_against_S2_curve'])}; largest base mismatch after interpolation {max(x['base_check'] for x in d['S1_against_S2_curve']):.3f} pp",
         f"  D4 the same difference session by session at {dn[j]} (session 0 = base): " + '; '.join(f"{x['session']} {r(x)}" for x in d['D4_per_session']['at_decision'])
         + f" | S1 higher in sessions {d['D4_per_session']['sessions_where_S1_is_higher'] or 'none'}",
         f"  D5 S2 with the fixed novel gain {f['gain']:g} minus S1 at {dn[j]}: base {r(fj['acc_base'])}, novel {r(fj['acc_novel'])}, all-class {r(fj['acc_all'])}, newest {r(fj['newest'])} pp",
         '     by offset (base, novel): ' + '; '.join(f"{x['offset']} {x['acc_base']['mean']:+.2f}, {x['acc_novel']['mean']:+.2f}" for x in f['by_offset']),
         '  control, H against the curve of Hs (novel difference, devices inside, gain): ' + '; '.join(
             f"{x['offset']} {r(x)} {x['devices_inside']}/10 {x['equivalent_novel_gain']:.3f}" for x in d['control_H_against_Hs_curve']),
         f"  upper bounds (gain picked on the test queries): S2 best all-class {a['S2_best_all_class']['all']:.2f} at gain {a['S2_best_all_class']['gain']:.2f}; best harmonic mean {a['S2_best_hm']['hm']:.2f} at gain {a['S2_best_hm']['gain']:.2f}"]
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--features', required=True, choices=['cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil'])
    ap.add_argument('--part', required=True, choices=['A', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements, no regression')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e37_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e36_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e37_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e37_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e37_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    dataset, backbone = args.features.rsplit('_', 1)
    if backbone == 'cfscil' and args.part == 'E':
        raise SystemExit('part E needs the features of all novel training images, which exist for the CEC backbones only: stop')
    fdir = args.synthetic or (os.path.join(e3s.E1_DIR, 'features') if backbone == 'cec' else os.path.join(E35_DIR, 'features'))
    feat = np.load(os.path.join(fdir, f'features_{dataset}_{backbone}.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg['features_sha256'][args.features]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C, C36 = cfg['common'], cfg36['common']
    gains = [float(g) for g in C['novel_gains']]
    g1 = gains.index(1.0)
    fixed_gain = float(C['fixed_gain'][args.features])
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, features=args.features, part=args.part, code_test=test)
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    settings = C36['settings']
    if not test:
        if backbone == 'cec':
            z, pre, rs = np.load(os.path.join(s37.E3_DIR, 'results', f'e36_{dataset}_runs.npz')), 'T_', C36['seeds']
        else:
            z, pre, rs = np.load(os.path.join(E35_DIR, 'results', 'e35_cifar100_runs.npz')), '', cfg['common']['seeds_regression_cfscil']
        Pz = json.loads(str(z['meta_json']))['policies']
        reg = {}
        for rep, mod, _ in (settings if args.part == 'A' else settings[:1]):
            r = s37.simulate_frontier(e33s.build_task_general(feat, rep, 60, 5), model_of(mod), rs, wt, dts, [1.0])
            bad = []
            for pi, p in enumerate(POL):
                for m in s37.METRICS:
                    old = z[f'{pre}{rep}_{mod}_acc_sess'][:, 0, Pz.index(p), :, -1] if m == 'newest' else z[f'{pre}{rep}_{mod}_{m}'][:, 0, Pz.index(p), :]
                    if not np.array_equal(r[m][:, pi, 0, :], old):
                        bad.append(f'{p}/{m}')
            reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        if args.part == 'E':
            PE = cfg['parts']['E']
            novel = np.load(os.path.join(E9_DIR, 'features', f'features_{dataset}_cec_novel_train.npz'))
            if e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][dataset]:
                raise SystemExit('the features of the novel training images are not those of E9: stop')
            z9 = np.load(os.path.join(E9_DIR, 'results', f'e9_{dataset}_runs.npz'))
            m9 = json.loads(str(z9['meta_json']))
            rep, mod, _ = settings[0]
            e = PE['regression_episode']
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            r = s37.simulate_frontier(e9s.build_task(fe, rep), model_of(mod), PE['regression_seeds'], wt, dts, [1.0])
            rows = [m9['seeds'].index(x) for x in PE['regression_seeds']]
            bad = [f'{p}/{m}' for pi, p in enumerate(POL) for m in ('acc_base', 'acc_novel', 'acc_all')
                   if not np.array_equal(r[m][:, pi, 0, :], z9[f'{rep}_{mod}_{m}'][e][rows][:, 0, m9['policies'].index(p), :])]
            reg[f'episode {e} {rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        say(f"regression (novel gain 1, device seeds {rs[0]}-{rs[-1]}, against the {'E3.6' if backbone == 'cec' else 'E3.5'} result file; in part E also one random episode against the E9 result file): "
            + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E37_{args.part}_{args.features}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE3.7 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    arrays = {}
    text = [f'E3.7 {args.features}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}; novel gains {gains[0]:.2f} to {gains[-1]:.2f}; intervals over the devices (part E: over episodes and devices).', '']
    meta = dict(features=args.features, part=args.part, policies=POL, metrics=list(s37.METRICS), gains=gains, dt_names=dn, seeds=C['seeds'], config_sha256=cfg_hash, features_sha256=fhash)
    if args.part == 'A':
        out = {}
        for rep, mod, role in settings:
            t0 = time.time()
            res = s37.simulate_frontier(e33s.build_task_general(feat, rep, 60, 5), model_of(mod), C['seeds'], wt, dts, gains)
            d = describe(res, gains, fixed_gain, cfg3, dn, j_dec)
            d.update(role=role, counts_as_statement=bool(role == 'primary' and not test))
            out[f'{rep}_{mod}'] = d
            for m in list(s37.METRICS) + ['acc_sess']:
                arrays[f'{rep}_{mod}_{m}'] = res[m]
            text.append(text_block(f'[{rep} + {mod}] ({role})', d, dn, j_dec) + ('' if role == 'primary' else '\n  [reported only]'))
            say(f'{rep} + {mod}: done ({time.time() - t0:.0f} s)')
        record['settings'] = out
        meta['keys'] = '<repr>_<model>_<metric>[seed, policy, gain, offset]; _acc_sess[seed, policy, gain, offset, session]'
    else:
        PE = cfg['parts']['E']
        rep, mod, _ = settings[0]
        if test:
            novel = np.load(os.path.join(args.synthetic, f'features_{dataset}_cec_novel_train.npz'))
        D, A, G, OK, SE, FX, LV = [], [], [], [], [], [], []
        gf, i1, i2 = gains.index(fixed_gain), POL.index('S1'), POL.index('S2')
        for e in PE['episodes']:
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            res = s37.simulate_frontier(e9s.build_task(fe, rep), model_of(mod), C['seeds'], wt, dts, gains)
            M = [matched(res, j, gains) for j in range(len(dn))]
            D.append([x['novel'] for x in M]); A.append([x['all'] for x in M]); G.append([x['gain'] for x in M]); OK.append([x['inside'] for x in M])
            SE.append(M[j_dec]['sess'])
            FX.append(np.stack([pp(res[m][:, i2, gf, :] - res[m][:, i1, g1, :]) for m in s37.METRICS]))
            LV.append(np.stack([res[m][:, :, g1, :] for m in s37.METRICS]))
            say(f'  episode {e}: done')
        D, A, G, OK, SE, FX, LV = (np.array(x) for x in (D, A, G, OK, SE, FX, LV))    # D, A, G, OK: [episode, offset, device]
        arrays.update(novel_difference=D, all_class_difference=A, equivalent_gain=G, inside=OK, session_difference_at_decision=SE, fixed_gain_difference=FX, levels_gain_1=LV)
        tests = []
        for j in range(len(dn)):
            tw = e9s.two_way(D[:, j, :])
            lab = label_of(tw, bool(OK[:, j, :].all()))
            tests.append(dict(offset=dn[j], label=lab, share_inside=float(OK[:, j, :].mean()), share_of_episode_means_positive=float((D[:, j, :].mean(1) > 0).mean()),
                              equivalent_novel_gain=e9s.two_way(G[:, j, :]), all_class=e9s.two_way(A[:, j, :]), **tw))
        sess = [dict(session=k, **e9s.two_way(SE[:, :, k])) for k in range(SE.shape[2])]
        fixed = [{m: e9s.two_way(FX[:, mi, :, j]) for mi, m in enumerate(s37.METRICS)} for j in range(len(dn))]
        record['episodes'] = dict(setting=f'{rep} + {mod}', tests=tests, D2=None if test else tests[j_dec]['label'], D4_per_session_at_decision=sess,
                                  D5_fixed_gain=dict(gain=fixed_gain, by_offset=fixed))
        t = tests[j_dec]
        r = lambda x: f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]"
        text.append(f"[E] {rep} + {mod}, random episodes {PE['episodes'][0]}-{PE['episodes'][-1]} of E9, two-way intervals\n"
                    f"  D2 S2 with the novel gain that gives the base accuracy of S1, minus S1, at {dn[j_dec]}: novel {r(t)} pp, all-class {r(t['all_class'])} pp "
                    f"(episode means {t['episode_means']['min']:+.2f} to {t['episode_means']['max']:+.2f}, {t['share_of_episode_means_positive'] * 100:.0f} % positive; "
                    f"{t['share_inside'] * 100:.1f} % of the cells inside the curve) -> {t['label']}\n"
                    '     by offset: ' + '; '.join(f"{x['offset']} {r(x)} {x['label']}" for x in tests) + '\n'
                    '  D3 that novel gain, by offset: ' + ', '.join(f"{x['offset']} {x['equivalent_novel_gain']['mean']:.3f}" for x in tests) + '\n'
                    f"  D4 session by session at {dn[j_dec]} (session 0 = base): " + '; '.join(f"{x['session']} {r(x)}" for x in sess) + '\n'
                    f"  D5 S2 with the fixed novel gain {fixed_gain:g} minus S1 at {dn[j_dec]}: base {r(fixed[j_dec]['acc_base'])}, novel {r(fixed[j_dec]['acc_novel'])}, "
                    f"all-class {r(fixed[j_dec]['acc_all'])}, newest {r(fixed[j_dec]['newest'])} pp\n"
                    '     by offset (base, novel): ' + '; '.join(f"{dn[jj]} {fixed[jj]['acc_base']['mean']:+.2f}, {fixed[jj]['acc_novel']['mean']:+.2f}" for jj in range(len(dn))))
        meta.update(episodes=PE['episodes'], keys='novel_difference, all_class_difference, equivalent_gain, inside [episode, offset, device]; session_difference_at_decision[episode, device, session]; fixed_gain_difference[episode, metric, device, offset]; levels_gain_1[episode, metric, seed, policy, offset]')
    np.savez_compressed(os.path.join(out_dir, f'e37_{args.part}_{args.features}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    record.update(valid=True, problem=None)
    with open(os.path.join(out_dir, f'E37_{args.part}_{args.features}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E37_{args.part}_{args.features}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.7 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
