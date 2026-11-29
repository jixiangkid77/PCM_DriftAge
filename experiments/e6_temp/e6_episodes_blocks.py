"""E6, part E in blocks of episodes: the same computation as `e6_simulation.py --part E`, split so that one call stays
short. I wrote this file after the plan was frozen, when the miniImageNet run of part E turned out to take longer than
one job may run on my machine. It changes nothing of the frozen plan or code: it imports e6_simulation.py and
e6_sim.py as they are (their hashes are checked against the pins of e6_config.json, as in e6_simulation.main) and
calls their functions; only the loop over the episodes is cut into blocks and the arrays are put together again.

  --block i/n   runs the i-th of n contiguous blocks of the 50 episodes of the plan (numpy.array_split of the episode
                list) with all checks of e6_simulation.main (configuration hashes, code pins, features, the two
                regressions) and saves the arrays of the block: results/e6_E0_<dataset>_block<i>of<n>.npz
  --merge n     repeats the checks, verifies that the n block files belong to this plan and cover the episodes in
                order, concatenates them along the episode axis and writes exactly the outputs of e6_simulation.main:
                results/e6_E0_<dataset>_runs.npz, E6_E0_<dataset>.json/.txt (the record names the blocks and this file)

Every episode is simulated by e6_sim.simulate_temp from its own random streams, so a block gives the same numbers as
the same episodes inside one long run. I checked this on CIFAR-100, where the long run exists: block 2 of 5
(episodes 11-20) equals rows 10-19 of results/e6_E0_cifar100_runs.npz bit for bit (logs/e6_episodes_blocks_check_cifar100.log).

Usage:  python run_step.py --tag E0_mini_imagenet_block1of4 e6_episodes_blocks.py --dataset mini_imagenet --block 1/4
        python run_step.py --tag E0_mini_imagenet_merge e6_episodes_blocks.py --dataset mini_imagenet --merge 4
        python run_step.py --tag check_cifar100 e6_episodes_blocks.py --dataset cifar100 --block 2/5 --results_dir <scratch> --compare results/e6_E0_cifar100_runs.npz
"""
import argparse
import json
import os
import time
import numpy as np

import e6_simulation as m           # first: it sets up the import paths
import e6_sim as s6
import e3_sim as e3s
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim
import e9_sim as e9s

HERE = os.path.dirname(os.path.abspath(__file__))
say = e3sim.say
KEYS = list(s6.METRICS) + ['gain', 'gain_nf']


def block_file(out_dir, dataset, i, n, sfx):
    return os.path.join(out_dir, f'e6_E0_{dataset}_block{i}of{n}{sfx}.npz')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--block', default=None, help='i/n: run the i-th of n blocks of episodes')
    ap.add_argument('--merge', type=int, default=None, help='n: put the n blocks together and write the outputs of part E')
    ap.add_argument('--compare', default=None, help='with --block: a runs file of the long run; the block must equal its rows bit for bit')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    if (args.block is None) == (args.merge is None):
        raise SystemExit('give --block i/n or --merge n')
    t_all = time.time()
    # ---- the checks of e6_simulation.main, in the same order
    cfg = e3sim.load_json(os.path.join(HERE, 'e6_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
    cfg81 = e3sim.load_json(os.path.join(m.E8_DIR, 'e81_config.json'))
    cfg9 = e3sim.load_json(os.path.join(m.E9_DIR, 'e9_config.json'))
    say(f'e6_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e81', cfg81), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e6_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e6_config.json: {pin}: stop')
    this_lf = e33sim.sha256_lf(os.path.abspath(__file__))
    say(f'e6_episodes_blocks.py (not part of the frozen plan): SHA-256 (LF) {this_lf}')
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C, C36 = cfg['common'], cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    assert j_dec == m.JDEC
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    rep, mod = cfg['parts']['S']['settings'][0]
    model = e3s.make_model(mod, C36['device_params'][mod])
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part='E',
                  setting=0, representation=rep, model=mod, code_test=test)
    task = e33s.build_task_general(feat, rep, 60, 5)
    if not test:
        z = np.load(os.path.join(m.E8_DIR, 'results', f'e81_cells_{args.dataset}_runs.npz'))
        m81 = json.loads(str(z['meta_json']))
        lab81 = m81['cells'][f'{rep}_{mod}']
        r = s6.simulate_temp(task, model, C['seeds_regression'], wt, dts, [dict(label='T0 trig', cal='trig')])
        rows = [m81['seeds'].index(x) for x in C['seeds_regression']]
        ci = lab81.index('S ideal')
        bad = [x for x in s6.METRICS if not np.array_equal(r[x][:, 0], z[f'{rep}_{mod}_{x}'][rows][:, ci])]
        z6 = np.load(os.path.join(s6.e8s.E3_DIR, 'results', f'e36_{args.dataset}_runs.npz'))
        m6 = json.loads(str(z6['meta_json']))
        r2 = s6.simulate_temp(task, model, C['seeds_regression_clock'], wt, dts, [dict(label='T0 clock0', cal=('clock', 0))])
        rows6 = [m6['seeds'].index(x) for x in C['seeds_regression_clock']]
        pi6, ri6 = m6['policies'].index('S2r1.2_p0'), m6['read_models'].index('IND')
        bad2 = [x for x in ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger')
                if not np.array_equal(r2[x][:, 0, m.POL.index('S2')], z6[f'T_{rep}_{mod}_{x}'][rows6][:, ri6, pi6])]
        record['regression'] = dict(ok=not bad and not bad2, ideal_mismatching=bad, clock_mismatching=bad2,
                                    seeds=C['seeds_regression'], seeds_clock=C['seeds_regression_clock'])
        say(f"regression ('S ideal' of E8.1, {rep} + {mod}, device seeds {C['seeds_regression']}): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad)}; "
            f"clock phase 0 against S2r1.2_p0 of E3.6 (device seeds {C['seeds_regression_clock']}): {'IDENTICAL' if not bad2 else 'DIFFERENT ' + str(bad2)}")
        if bad or bad2:
            raise SystemExit('regression check failed: stop. No new number was written.')
    cells = m.make_cells(cfg, 'E', wt)
    labels = [c['label'] for c in cells]
    seeds = C['seeds']
    eps_all = [int(e) for e in (cfg['parts']['E']['episodes'] if not test else cfg['parts']['E']['episodes'][:2])]

    # ---- one block
    if args.block:
        i, n = (int(x) for x in args.block.split('/'))
        assert 1 <= i <= n <= len(eps_all)
        eps = [int(e) for e in np.array_split(np.array(eps_all), n)[i - 1]]
        novel = np.load(os.path.join(m.E9_DIR, 'features', f'features_{args.dataset}_cec_novel_train.npz')) if not test else \
            np.load(os.path.join(args.synthetic, f'features_{args.dataset}_cec_novel_train.npz'))
        say(f'block {i} of {n}: episodes {eps[0]}-{eps[-1]}; device seeds {seeds[0]}-{seeds[-1]}; {len(cells)} cells')
        t0 = time.time()
        R, checks = None, []
        for ei, e in enumerate(eps):
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            r = s6.simulate_temp(e9s.build_task(fe, rep), model, seeds, wt, dts, cells)
            checks.append(r['checks'])
            if R is None:
                R = {k: np.full((len(eps),) + r[k].shape, np.nan) for k in KEYS}
            for k in KEYS:
                R[k][ei] = r[k]
            say(f'  episode {e}: done')
        ok = all(c['ok'] for c in checks)
        say(f"identity checks of the temperature model: {'all passed' if ok else 'FAILED'} ({len(checks)} tasks)")
        if not ok:
            raise SystemExit('identity checks failed: stop. The block was not written.')
        meta = dict(config_sha256=cfg_hash, features_sha256=fhash, dataset=args.dataset, cells=labels, seeds=seeds, episodes=eps, block=[i, n],
                    checks=checks, wall_time_s=time.time() - t0, blocks_file_sha256_lf=this_lf)
        np.savez_compressed(block_file(out_dir, args.dataset, i, n, sfx), meta_json=json.dumps(e3sim.jsonable(meta)), **R)
        say(f'block {i} of {n} written')
        if args.compare:
            zl = np.load(args.compare if os.path.isabs(args.compare) else os.path.join(HERE, args.compare))
            ml = json.loads(str(zl['meta_json']))
            if ml['config_sha256'] != cfg_hash or ml['cells'] != labels:
                raise SystemExit('the file to compare with was written under another plan: stop')
            rows_l = [eps_all.index(e) for e in eps]
            diff = [k for k in KEYS if not np.array_equal(R[k], zl[k][rows_l], equal_nan=True)]
            say(f"comparison with {os.path.basename(args.compare)}, rows {rows_l[0]}-{rows_l[-1]} (episodes {eps[0]}-{eps[-1]}), "
                f"{len(KEYS)} arrays: {'IDENTICAL bit for bit' if not diff else 'DIFFERENT ' + str(diff)}")
            if diff:
                raise SystemExit('a block differs from the long run: stop')
        say(f'\ntotal wall time {time.time() - t_all:.0f} s')
        return dict(valid=True)

    # ---- merge
    n = args.merge
    parts = [np.load(block_file(out_dir, args.dataset, i, n, sfx)) for i in range(1, n + 1)]
    metas = [json.loads(str(p['meta_json'])) for p in parts]
    for i, mz in enumerate(metas, 1):
        if (mz['config_sha256'], mz['features_sha256'], mz['cells'], mz['seeds'], mz['block']) != (cfg_hash, fhash, labels, seeds, [i, n]):
            raise SystemExit(f'block {i} was not written under this plan, features, cells and seeds: stop')
        if mz['blocks_file_sha256_lf'] != this_lf:
            raise SystemExit(f'block {i} was written by another version of this file: stop')
    if [e for mz in metas for e in mz['episodes']] != eps_all:
        raise SystemExit('the blocks do not cover the episodes of the plan in order: stop')
    R = {k: np.concatenate([p[k] for p in parts]) for k in KEYS}
    assert all(R[k].shape[0] == len(eps_all) and not np.isnan(R[k]).all() for k in KEYS)
    checks = [c for mz in metas for c in mz['checks']]
    say(f'merged {n} blocks: {len(eps_all)} episodes')
    tag = 'E0'
    text = [f'E6 {args.dataset}, part {tag} ({rep} + {mod}){" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {seeds[0]}-{seeds[-1]}; {len(cells)} cells; reference temperature {s6.T0} K.',
            f'Run in {n} blocks of episodes by e6_episodes_blocks.py (written after the freeze; SHA-256 (LF) {this_lf}).', '']
    record['identity_checks'] = dict(ok=all(c['ok'] for c in checks), n=len(checks), largest_constant_temperature=max(c['constant_temperature'] for c in checks))
    say(f"identity checks of the temperature model: {'all passed' if record['identity_checks']['ok'] else 'FAILED'} ({len(checks)} tasks)")
    st = m.statements(R, labels, cells, cfg, cfg3, dn, j_dec, model, task, wt, dts, 'E')
    st['counts'] = False
    record['statements'] = st
    record['cells'] = labels
    record['wall_time_s'] = float(sum(mz['wall_time_s'] for mz in metas))
    record['run_in_blocks'] = dict(n=n, episodes=[mz['episodes'] for mz in metas], wall_time_s=[mz['wall_time_s'] for mz in metas],
                                   file='e6_episodes_blocks.py', file_sha256_lf=this_lf,
                                   note='written after the freeze; it calls the frozen code and only splits the loop over the episodes')
    text.append(f'Reported with the rules of the plan (not a statement); decision offset {dn[j_dec]}.')
    text.append(m.text_of(st, labels))
    record['valid'] = True
    meta = dict(dataset=args.dataset, part='E', setting=0, policies=m.POL, metrics=list(s6.METRICS), dt_names=dn, seeds=seeds,
                cells=labels, config_sha256=cfg_hash, features_sha256=fhash)
    np.savez_compressed(os.path.join(out_dir, f'e6_{tag}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **R)
    with open(os.path.join(out_dir, f'E6_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E6_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n'.join(text))
    say(f'\ntotal wall time {time.time() - t_all:.0f} s')
    return record


if __name__ == '__main__':
    main()
