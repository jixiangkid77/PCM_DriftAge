"""E9: how much the reported effects depend on which classes and which support images the split happens to fix
(plan frozen in e9_config.json).

For each of the 4 settings: the standard split (episode 0, reference only) and n_episodes random episodes x device seeds 20-29,
the 19 policies of e36_sim, evaluated after the last write at the 7 offsets. Before that, two checks that must hold
bit for bit, otherwise I stop without new numbers:
  R1  episode 0 on device seeds 10-19 equals the E3.6 result file (run T, all 19 policies)
  R2  the episode builder gives, for episode 0, the class vectors of e1_2_g0_simulation.build_task
The pre-specified statements V1-V4 (e9_config.json) are evaluated on the two primary settings only; the earlier
verdicts of E2 and E3.3 are not changed by anything here.

Usage:  python run_step.py --tag cifar100 e9_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e9_simulation.py --dataset mini_imagenet
Outputs (results/):  e9_<dataset>_runs.npz, E9_summary_<dataset>.json, E9_summary_<dataset>.txt
"""
import argparse
import json
import os
import time
import numpy as np

import e9_sim as e9s                # first: it sets up the import paths
import e3_sim as e3s
import e3_rules as r3
import e36_sim as e36s
import e3_simulation as e3sim       # helpers (E3 code, unchanged)
import e33_simulation as e33sim     # LF-normalized file hash, array hash (E3.3 code, unchanged)
import e1_2_g0_simulation as e12

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = e3s.DAY
POL = list(e36s.E36_POLICIES)
KEYS = list(e3s.METRICS) + ['acc_sess']
say = e3sim.say
Q1_METRICS = ('acc_base', 'acc_novel', 'capture', 'to_younger')


def pp(a):
    return np.asarray(a) * 100


def contrast(R, a, b, metric, rm, j):
    """y[episode, device] of policy a minus policy b (pp) at offset j; metric 'newest' = accuracy of the last session."""
    if metric == 'newest':
        A, B = R['acc_sess'][:, :, rm, POL.index(a), j, -1], R['acc_sess'][:, :, rm, POL.index(b), j, -1]
    else:
        A, B = R[metric][:, :, rm, POL.index(a), j], R[metric][:, :, rm, POL.index(b), j]
    return pp(A - B)


def evaluate(R, cfg, cfg3, dn, j_dec, primary):
    """R[k][0] is the standard split (reference only); R[k][1:] are the random episodes."""
    V, margin = cfg['statements'], cfg3['rules']['equivalence_margin_pp']
    IND, SAME = e3s.READ_MODELS.index('IND'), e3s.READ_MODELS.index('SAME')
    E = R['acc_all'].shape[0] - 1
    tw = lambda y: e9s.two_way(y[1:], y[0])
    out = {}
    # V1: the bias (H - S1 base accuracy at 1 h). H and S1 each use one positive gain for the whole array, so the
    # predictions, and with them this difference, do not depend on the calibration-read model.
    assert np.array_equal(contrast(R, 'H', 'S1', 'acc_base', SAME, j_dec), contrast(R, 'H', 'S1', 'acc_base', IND, j_dec))
    y = contrast(R, 'H', 'S1', 'acc_base', SAME, j_dec)
    b = tw(y)
    thr = V['V1']['threshold_pp']
    b['outcome'] = ('PRESENT ON AVERAGE' if b['lo95'] > thr else ('BELOW THE THRESHOLD ON AVERAGE' if b['hi95'] < thr else 'NOT DECIDED'))
    b['share_of_episode_means_at_or_above_threshold'] = float((y[1:].mean(1) >= thr).mean())
    out['V1_bias_1h'] = b
    out['bias_by_offset'] = [tw(contrast(R, 'H', 'S1', 'acc_base', SAME, j)) for j in range(len(dn))]
    # V2: per-episode G0-type effect (rule of E3, unchanged, on the 10 devices of each episode)
    per_ep = [bool(r3.g0_effect({k: R[k][e] for k in KEYS}, POL, cfg3, j_dec)['effect_present']) for e in range(E + 1)]
    out['V2_episodes_with_effect'] = dict(count=int(sum(per_ep[1:])), of=E, standard_split=per_ep[0])
    # V3: residual of session-wise recalibration against its simultaneous-write control, 28 two-way intervals
    out['V3'] = {}
    for a, c in V['V3']['pairs']:
        tests = []
        for m in Q1_METRICS:
            for j, name in enumerate(dn):
                y = contrast(R, a, c, m, IND, j)
                st = tw(y)
                inside = bool(st['lo90'] > -margin and st['hi90'] < margin)
                outside = bool(st['lo90'] >= margin or st['hi90'] <= -margin)
                tests.append(dict(metric=m, offset=name, label='INSIDE' if inside else ('OUTSIDE' if outside else 'INCONCLUSIVE'),
                                  share_of_episode_means_inside_margin=float((np.abs(y[1:].mean(1)) < margin).mean()), **st))
        n_in = sum(t['label'] == 'INSIDE' for t in tests)
        n_out = sum(t['label'] == 'OUTSIDE' for t in tests)
        eq_ep = [r3.q1_block({k: R[k][e] for k in KEYS}, POL, cfg3, a, c, dn)['n_failing'] == 0 for e in range(E + 1)]
        out['V3'][f'{a} - {c}'] = dict(
            outcome=('EQUIVALENT ON AVERAGE' if n_in == 28 else ('NOT EQUIVALENT ON AVERAGE' if n_out else 'EQUIVALENCE NOT SHOWN')),
            tests_inside=n_in, tests_outside=n_out, tests_inconclusive=28 - n_in - n_out,
            largest_abs_mean=float(max(abs(t['mean']) for t in tests)),
            not_inside=[f"{t['metric']} {t['offset']} ({t['label']})" for t in tests if t['label'] != 'INSIDE'], tests=tests,
            newest_1h=tw(contrast(R, a, c, 'newest', IND, j_dec)),
            episodes_equivalent=dict(count=int(sum(eq_ep[1:])), of=E, standard_split=bool(eq_ep[0])))
    # V4: all-class accuracy of per-column normalization against session-wise recalibration
    out['V4'] = {}
    for a, c in V['V4']['pairs']:
        st = tw(contrast(R, a, c, 'acc_all', IND, j_dec))
        st['outcome'] = 'HIGHER ON AVERAGE' if st['lo95'] > 0 else ('LOWER ON AVERAGE' if st['hi95'] < 0 else 'NO CLEAR DIFFERENCE')
        out['V4'][f'{a} - {c}'] = st
    # descriptive levels
    out['levels_1h_IND_pct'] = {p: {m: tw(pp(R['acc_sess'][:, :, IND, POL.index(p), j_dec, -1] if m == 'newest'
                                                  else R[m][:, :, IND, POL.index(p), j_dec]))
                                    for m in ('acc_all', 'acc_base', 'acc_novel', 'newest')} for p in cfg['reported']['level_policies']}
    out['software_pct'] = dict(base=tw(pp(R['acc_nodrift'][:, :, 0])), novel=tw(pp(R['acc_nodrift'][:, :, 1])), all=tw(pp(R['acc_nodrift'][:, :, 2])))
    out['counts_as_statement'] = bool(primary)
    return out


def text_block(title, d, dn, j):
    b, e2 = d['V1_bias_1h'], d['V2_episodes_with_effect']
    L = [title,
         f"  V1 bias H - S1, base accuracy at {dn[j]}: {b['mean']:+.2f} [{b['lo95']:+.2f}, {b['hi95']:+.2f}] pp (df {b['df_used']}"
         f"{', fallback' if b['fallback'] else ''}) -> {b['outcome']}"
         f" | episodes: min {b['episode_means']['min']:+.2f}, median {b['episode_means']['median']:+.2f}, max {b['episode_means']['max']:+.2f};"
         f" {b['share_of_episode_means_at_or_above_threshold'] * 100:.0f} % at or above 2 pp | sd episode {b['sd_episode']:.2f}, device {b['sd_device']:.2f},"
         f" residual {b['sd_residual']:.2f} | standard split {b['standard_split']:+.2f} (above {b['standard_split_percentile']:.0f} % of the episodes)",
         f"  V2 episodes with the G0-type effect: {e2['count']} of {e2['of']} (standard split: {'yes' if e2['standard_split'] else 'no'})"]
    for name, c in d['V3'].items():
        n = c['newest_1h']
        L.append(f"  V3 {name}: {c['outcome']} (28 two-way intervals: {c['tests_inside']} inside +-1 pp, {c['tests_inconclusive']} inconclusive, "
                 f"{c['tests_outside']} outside; largest |mean| {c['largest_abs_mean']:.2f} pp); newest session at {dn[j]} {n['mean']:+.2f} "
                 f"[{n['lo90']:+.2f}, {n['hi90']:+.2f}] (df {n['df_used']}), sd episode {n['sd_episode']:.2f}; per-episode test equivalent in "
                 f"{c['episodes_equivalent']['count']} of {c['episodes_equivalent']['of']} episodes")
        if c['not_inside']:
            L.append('     not inside: ' + ', '.join(c['not_inside']))
    for name, c in d['V4'].items():
        L.append(f"  V4 {name}, all-class accuracy at {dn[j]}: {c['mean']:+.2f} [{c['lo95']:+.2f}, {c['hi95']:+.2f}] pp (df {c['df_used']}) -> {c['outcome']}"
                 f" | standard split {c['standard_split']:+.2f}")
    lv = d['levels_1h_IND_pct']
    L.append(f"  levels at {dn[j]} (IND, %, all classes): software {d['software_pct']['all']['mean']:.2f}; "
             + '; '.join(f"{p} {v['acc_all']['mean']:.2f}" for p, v in lv.items()))
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements')
    ap.add_argument('--test_episodes', type=int, default=4, help='number of episodes of a code test (used only with --synthetic)')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e9_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e9s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e9s.E3_DIR, 'e36_config.json'))
    say(f'e9_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    if e3sim.canonical_sha256(cfg3) != dep['e3_config_sha256'] or e3sim.canonical_sha256(cfg36) != dep['e36_config_sha256']:
        raise SystemExit('e3/e36_config.json is not the frozen file named in e9_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e9_config.json (LF-normalized SHA-256): {pin}: stop')
    C, C36 = cfg['common'], cfg36['common']
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    novel = np.load(os.path.join(args.synthetic or os.path.join(HERE, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
    fhash, nhash = e33sim.arrays_sha256(feat), e33sim.arrays_sha256(novel)
    real = fhash == cfg['features_sha256'][args.dataset] and nhash == cfg['novel_features_sha256'][args.dataset]
    if test and (fhash == cfg['features_sha256'][args.dataset] or nhash == cfg['novel_features_sha256'][args.dataset]):
        raise SystemExit('a code test must not use the real feature files: stop')
    if not test and not real:
        raise SystemExit(f'feature files are not those named in e9_config.json ({fhash[:12]}, {nhash[:12]}): stop')
    say(f'features {fhash[:16]}..., novel-class training features {nhash[:16]}... ({novel["novel_train_feats"].shape})')
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    n_ep = args.test_episodes if test else C['n_episodes']
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, novel_features_sha256=nhash,
                  dataset=args.dataset, n_episodes=n_ep, code_test=test)

    def stop(why):
        record.update(valid=False, problem=why, settings=None)
        with open(os.path.join(out_dir, f'E9_summary_{args.dataset}{sfx}_invalid.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say(f'\nE9 stopped: {why}. No new number was written.')
        return dict(valid=False, problem=why)

    def model_of(name):
        return e3s.make_model(name, C36['device_params'][name])

    # ---------------------------------------------------------------- R2 and R1
    f0, _ = e9s.episode_features(feat, novel, 0, C['episode_base_seed'])
    bad = [f'{rep}/{k}' for rep in C36['representations'] for k in ('P', 'sess', 'Q', 'L')
           if not np.array_equal(e9s.build_task(f0, rep)[k], e12.build_task(feat, rep)[k])]
    reg = {'R2': dict(ok=not bad, mismatching=bad)}
    z36 = None if test else np.load(os.path.join(e9s.E3_DIR, 'results', f'e36_{args.dataset}_runs.npz'))
    m36 = None if test else json.loads(str(z36['meta_json']))
    for rep, mod, _ in ([] if test else C36['settings']):
        r = e36s.simulate_last36(e9s.build_task(f0, rep), model_of(mod), C36['seeds'], wt, dts, POL)
        bad = [k for k in KEYS if not np.array_equal(r[k], z36[f'T_{rep}_{mod}_{k}'], equal_nan=True)]
        reg[f'R1 {rep} {mod}'] = dict(ok=bool(not bad and m36['config_sha256'] == dep['e36_config_sha256'] and m36['features_sha256'] == fhash),
                                      mismatching=bad)
    say('regression: ' + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
    record['regression'] = reg
    if not all(v['ok'] for v in reg.values()):
        return stop('regression check failed: ' + ', '.join(k for k, v in reg.items() if not v['ok']))
    # ---------------------------------------------------------------- episodes x devices
    draws, arrays, settings = [], {}, {}
    text = [f'E9 {args.dataset}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'{n_ep} random episodes (the standard split is a reference and not part of any mean, interval or count) x device seeds {C["seeds"][0]}-{C["seeds"][-1]}; intervals cover episodes and devices.', '']
    feats_ep = []
    for e in range(n_ep + 1):
        fe, rec = e9s.episode_features(feat, novel, e, C['episode_base_seed'])
        feats_ep.append(fe)
        draws.append(rec)
    for rep, mod, role in C36['settings']:
        t0 = time.time()
        R = None
        for e in range(n_ep + 1):
            r = e36s.simulate_last36(e9s.build_task(feats_ep[e], rep), model_of(mod), C['seeds'], wt, dts, POL)
            if R is None:
                R = {k: np.empty((n_ep + 1,) + r[k].shape) for k in KEYS + ['acc_nodrift', 'n_clipped']}
            for k in R:
                R[k][e] = r[k]
        for k, v in R.items():
            arrays[f'{rep}_{mod}_{k}'] = v
        primary = role == 'primary'
        d = evaluate(R, cfg, cfg3, dn, j_dec, primary and not test)
        settings[f'{rep}_{mod}'] = dict(representation=rep, device_model=mod, role=role, **d)
        text.append(text_block(f'[{rep} + {mod}] ({role}{"; statements count" if primary and not test else "; reported only"})', d, dn, j_dec))
        say(f'{rep} + {mod}: {n_ep} episodes done ({time.time() - t0:.0f} s)')
    # the standard split with re-extracted support features (size of the re-extraction difference; descriptive)
    fs_ = e9s.standard_split_from_novel(feat, novel)
    rep, mod, _ = C36['settings'][0]
    ra = e36s.simulate_last36(e9s.build_task(f0, rep), model_of(mod), C['seeds'], wt, dts, POL)
    rb = e36s.simulate_last36(e9s.build_task(fs_, rep), model_of(mod), C['seeds'], wt, dts, POL)
    record['reextraction_check'] = dict(setting=f'{rep} + {mod}', largest_abs_difference_pp={
        k: float(np.nanmax(np.abs(pp(ra[k] - rb[k]).mean(0)))) for k in ('acc_all', 'acc_base', 'acc_novel')},
        note='mean over the devices of (published support features - re-extracted ones), largest over policies, read models and offsets')
    np.savez_compressed(os.path.join(out_dir, f'e9_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=dn, seeds=C['seeds'],
        n_episodes=n_ep, episode_base_seed=C['episode_base_seed'], config_sha256=cfg_hash, features_sha256=fhash, novel_features_sha256=nhash,
        draws=draws, keys='<repr>_<model>_<array>, first two axes: episode (0 = standard split, then the random episodes), device seed')), **arrays)
    record.update(valid=True, problem=None, settings=settings)
    with open(os.path.join(out_dir, f'E9_summary_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text) + f"\n\nRe-extraction check ({record['reextraction_check']['setting']}): largest mean difference "
    txt += ', '.join(f'{k} {v:.3f} pp' for k, v in record['reextraction_check']['largest_abs_difference_pp'].items())
    with open(os.path.join(out_dir, f'E9_summary_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE9 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, settings=settings)


if __name__ == '__main__':
    main()
