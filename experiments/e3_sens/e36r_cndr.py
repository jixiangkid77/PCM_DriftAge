"""E3.6R, pre-specified part CNdr_run (plan e36r_config.json, items.CNdr_run): the two log-clock policies, CNdr1.2_p0 and
S2r1.2_p0, against the same rule applied to the simultaneous-write array (HCNdr1.2_p0, Hsr1.2_p0: every session on the
clock of the first write, the factors held as in the policy), on new device seeds (300-309).

Before any new number I check the engine on a synthetic task (my pass reproduces Hs and HCNd of e36_sim; with equal
write times the simultaneous array is the staggered one, so Hsr1.2_p0 = S2r1.2_p0 and HCNdr1.2_p0 = CNdr1.2_p0; without
drift and read noise Hsr1.2_p0 = Hs and HCNdr1.2_p0 = HCNd; with one drift exponent for all devices and no read noise
the holding error of the control is common to all columns, so Hsr1.2_p0 and HCNdr1.2_p0 give the predictions of Hs and
HCNd) and run the regression: device seeds 10-19, the 19 policies
of E3.6 equal e36_<dataset>_runs.npz run T bit for bit in the 4 settings, and my Hs and HCNd equal them. The
regression computes no new policy. If anything differs I stop and write nothing.

Usage:  python run_step.py --tag regression_<dataset> e36r_cndr.py --dataset <dataset> --regression-only  (before the freeze)
        python run_step.py --tag <dataset> e36r_cndr.py --dataset <dataset>            (after the freeze: device seeds 300-309)
        python run_step.py --tag statement e36r_cndr.py --combine                      (after both data sets)
        python e36r_cndr.py --dataset <dataset> --synthetic <folder> --results_dir <folder>   (code test: seeds 900-909)
Outputs (results/): e36r_cndr_<dataset>_runs.npz, E36R_cndr_<dataset>.json/.txt; with --combine E36R_cndr_statement.json/.txt
"""
import argparse
import hashlib
import json
import os
import sys
import time

import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_rules as er
import e3_rules as r3
import e3_simulation as e3sim      # canonical SHA-256, JSON helpers (E3 code, unchanged)
import e33_simulation as e33sim    # file and array hashes (E3.3 code, unchanged)
import e33_sim as e33s
import e36_sim as e36s
import e36r_sim as s36r

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
DAY = e3s.DAY
POL = list(s36r.POLICIES_RUN)
P19 = list(e36s.E36_POLICIES)
KEYS = list(e3s.METRICS) + ['acc_sess']
SAVE = KEYS + ['gain_group', 'clock_gain_error', 'acc_nodrift', 'n_clipped']
say = e3sim.say
IND = 0


def st(d, cfg3):
    s = er.paired(np.asarray(d, dtype=float), cfg3)
    return {k: float(s[k]) for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}


def label(blk):
    n = 28 - blk['n_failing']
    return 'ALL 28 INSIDE' if n == 28 else f'{n} OF 28 INSIDE'


def quick_checks(wt, dts, device_params):
    """engine identities on a synthetic task (no real data)."""
    out = []
    task = s36r.synthetic_task(60, 5, len(wt) - 1, d=16, n_test=10, seed=909)
    model = e3s.make_model('PCMLike', device_params['PCMLike'])
    r, chk = s36r.simulate_last36r(task, model, [900], wt, dts, POL)
    r19 = e36s.simulate_last36(task, model, [900], wt, dts, P19)
    bad = [m for m in KEYS if not np.array_equal(r[m][:, :, :len(P19)], r19[m], equal_nan=True)]
    out.append(('the 19 E3.6 policies equal e36_sim.simulate_last36; my Hs and HCNd equal those of e36_sim', chk['ok'] and not bad, ', '.join(chk['mismatching'] + bad)))
    r0, chk0 = s36r.simulate_last36r(task, model, [901], [0.0] * len(wt), dts, POL)
    pairs = (('Hsr1.2_p0', 'S2r1.2_p0'), ('HCNdr1.2_p0', 'CNdr1.2_p0'), ('Hs', 'S2'), ('HCNd', 'CNd'))
    bad = [f'{a}/{b} {m}' for a, b in pairs for m in KEYS if not np.array_equal(r0[m][:, :, POL.index(a)], r0[m][:, :, POL.index(b)], equal_nan=True)]
    out.append(('equal write times: the simultaneous array is the staggered one (Hsr1.2_p0 = S2r1.2_p0, HCNdr1.2_p0 = CNdr1.2_p0)', chk0['ok'] and not bad, ', '.join(bad[:4])))
    still = e3s.make_model('PCMLike', device_params['PCMLike'], drift_scale=0.0, read_noise_scale=0.0)
    r1, chk1 = s36r.simulate_last36r(task, still, [902], wt, dts, POL)
    pairs = (('Hsr1.2_p0', 'Hs'), ('HCNdr1.2_p0', 'HCNd'))
    bad = [f'{a}/{b} {m}' for a, b in pairs for m in KEYS if not np.array_equal(r1[m][:, :, POL.index(a)], r1[m][:, :, POL.index(b)], equal_nan=True)]
    out.append(('no drift, no read noise: a factor held on the clock equals the fresh one (Hsr1.2_p0 = Hs, HCNdr1.2_p0 = HCNd)', chk1['ok'] and not bad, ', '.join(bad[:4])))
    for name, mu, seed in (('PCMLike', 0.0573, 903), ('Hermes', 0.073, 904)):        # the constant exponents of E3 (mu_const)
        one = e3s.make_model(name, device_params[name], mu=mu, sig=0.0, read_noise_scale=0.0)
        r2, chk2 = s36r.simulate_last36r(task, one, [seed], wt, dts, POL)
        bad = [f'{a}/{b} {m}' for a, b in pairs for m in KEYS if not np.array_equal(r2[m][:, :, POL.index(a)], r2[m][:, :, POL.index(b)], equal_nan=True)]
        moved = any(not np.array_equal(r2[m][:, :, POL.index('CNdr1.2_p0')], r2[m][:, :, POL.index('CNd')], equal_nan=True) for m in KEYS)
        out.append((f'one drift exponent ({name}), no read noise: the control holds a factor common to all columns, so Hsr1.2_p0 and HCNdr1.2_p0 give '
                    'the predictions of Hs and HCNd (while the staggered CNdr1.2_p0 differs from CNd)', chk2['ok'] and not bad and moved,
                    ', '.join(bad[:4]) + ('' if moved else ' staggered policy did not move')))
    return out


def describe(res, R, cfg3, dn, j_dec):
    """labels and numbers of one setting (devices of the run, IND)."""
    out = dict(pairs={}, levels_1h_pct={})
    for group, pairs in R['pairs'].items():
        for a, b in pairs:
            blk = r3.q1_block(res, POL, cfg3, a, b, dn)
            nw = [st((res['acc_sess'][:, IND, POL.index(a), j, -1] - res['acc_sess'][:, IND, POL.index(b), j, -1]) * 100, cfg3) for j in range(len(dn))]
            out['pairs'][f'{a} - {b}'] = dict(group=group, label=label(blk), tests_inside_margin=28 - blk['n_failing'],
                                             reading=blk['reading'], r_max=blk['r_max'], r_max_test=blk['r_max_test'],
                                             failing=[f"{t['metric']} {t['offset']} ({t['mean']:+.2f})" for t in blk['failing']],
                                             newest=nw, tests=[{k: t[k] for k in ('metric', 'offset', 'mean', 'se', 'lo90', 'hi90', 'equivalent')} for t in blk['tests']])
    for p in R['level_policies']:
        i = POL.index(p)
        out['levels_1h_pct'][p] = dict(all=float(res['acc_all'][:, IND, i, j_dec].mean() * 100), base=float(res['acc_base'][:, IND, i, j_dec].mean() * 100),
                                        novel=float(res['acc_novel'][:, IND, i, j_dec].mean() * 100), newest=float(res['acc_sess'][:, IND, i, j_dec, -1].mean() * 100))
    return out


def branch_of(n_fair, n_e36, n_ref):
    """the branch of the pre-specified statement from the counts of tests inside (dicts data set -> count)."""
    if all(n == 28 for n in n_fair.values()):
        return 'B' if all(n == 28 for n in n_e36.values()) else 'A'
    return 'C' if all(n_fair[ds] >= n_ref[ds] for ds in n_fair if n_fair[ds] < 28) else 'D'


def statement(recs, R):
    """the pre-specified statement from the runs of both data sets (primary setting)."""
    prim = '_'.join(R['primary_setting'])
    out = {}
    for x, cf, ce, (xr, cr) in R['statement']['policies']:
        pr = {name: {ds: recs[ds]['settings'][prim]['pairs'][name] for ds in recs} for name in (f'{x} - {cf}', f'{x} - {ce}', f'{xr} - {cr}')}
        n = {name: {ds: v['tests_inside_margin'] for ds, v in d.items()} for name, d in pr.items()}
        branch = branch_of(n[f'{x} - {cf}'], n[f'{x} - {ce}'], n[f'{xr} - {cr}'])
        out[x] = dict(branch=branch, wording=R['statement']['branches'][branch].format(x=x, cf=cf, ce=ce, xr=xr, cr=cr),
                      fair_control=cf, e36_control=ce, reference=f'{xr} - {cr}',
                      counts={name: {ds: dict(label=v['label'], reading=v['reading'], failing=v['failing']) for ds, v in d.items()} for name, d in pr.items()})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--regression-only', action='store_true')
    ap.add_argument('--combine', action='store_true', help='the statement from the result files of both data sets')
    ap.add_argument('--synthetic', default=None, help='code test only: a folder with synthetic features_<dataset>_cec.npz')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e36r_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e36r_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"][:60]}')
    R = cfg['items']['CNdr_run']
    test = args.synthetic is not None
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    if test and os.path.abspath(out_dir).startswith(EXP + os.sep):
        raise SystemExit('a code test writes outside the experiment tree: give --results_dir: stop')
    if not test and not args.regression_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run with the device seeds of the plan (use --regression-only): stop')
    dep = cfg['depends_on']
    for name in R['configs']:
        c = dep['configs'][name]
        if e3sim.canonical_sha256(e3sim.load_json(os.path.join(EXP, *c['path'].split('/')))) != c['canonical_sha256']:
            raise SystemExit(f'{c["path"]} is not the frozen file named in the plan: stop')
    code = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    bad = [k for k, v in dep['code_sha256_lf'].items() if code[k] != v]
    loaded = sorted({os.path.relpath(m.__file__, EXP).replace(os.sep, '/') for m in list(sys.modules.values())
                     if getattr(m, '__file__', None) and os.path.abspath(m.__file__).startswith(EXP + os.sep)})
    bad += [f'not pinned: {k}' for k in loaded if k not in dep['code_sha256_lf']]
    if bad:
        raise SystemExit(f'code files differ from the versions pinned in the plan: {bad}: stop')
    sfx = '_synthetic' if test else ''
    if args.combine:
        recs = {}
        for ds in R['datasets']:
            p = os.path.join(out_dir, f'E36R_cndr_{ds}{sfx}.json')
            if not os.path.exists(p):
                raise SystemExit(f'the run of {ds} is missing: stop')
            recs[ds] = e3sim.load_json(p)
            if recs[ds]['config_sha256'] != cfg_hash or recs[ds]['code_test'] != test:
                raise SystemExit(f'the run of {ds} was not written under this plan: stop')
        stt = statement(recs, R)
        rec = dict(config_sha256=cfg_hash, code_test=test, statement=stt)
        with open(os.path.join(out_dir, f'E36R_cndr_statement{sfx}.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(rec), f, indent=1, ensure_ascii=False)
        txt = [f'E3.6R CNdr_run statement{" (SYNTHETIC: code test, no statement)" if test else ""} | config {cfg_hash}']
        for x, s in stt.items():
            txt.append(f"  {x}: branch {s['branch']}: " + '; '.join(f"{name}: " + ', '.join(f"{ds} {v['label']}" for ds, v in d.items()) for name, d in s['counts'].items())
                       + f" | {s['wording']}")
        with open(os.path.join(out_dir, f'E36R_cndr_statement{sfx}.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(txt) + '\n')
        say('\n'.join(txt))
        return rec
    if args.dataset is None:
        raise SystemExit('give --dataset or --combine')
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(HERE, 'e36_config.json'))
    C36 = cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    fpath = os.path.join(args.synthetic, f'features_{args.dataset}_cec.npz') if test else os.path.join(e3s.E1_DIR, 'features', f'features_{args.dataset}_cec.npz')
    feat = np.load(fpath)
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    say(f"features: {os.path.basename(fpath)} | SHA-256 of arrays {fhash} | {'synthetic (code test)' if test else 'the published features'}")
    quick = quick_checks(wt, dts, C36['device_params'])
    say(f'engine identity checks on a synthetic task: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed' + ''.join(f'\n  FAILED: {n} ({d})' for n, ok, d in quick if not ok))
    if not all(ok for _, ok, _ in quick):
        raise SystemExit('engine identity check failed: stop. No new number was written.')
    tasks = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep in C36['representations']}
    model_of = lambda mod: e3s.make_model(mod, C36['device_params'][mod])
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code, features_sha256=fhash, dataset=args.dataset, code_test=test,
                  engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick])
    if not test:
        ip = dep['inputs'][f'e36_{args.dataset}_npz']
        zp = os.path.join(EXP, *ip['path'].split('/'))
        with open(zp, 'rb') as f:
            if hashlib.sha256(f.read()).hexdigest() != ip['sha256']:
                raise SystemExit('the E3.6 result file is not the pinned one: stop')
        z36 = np.load(zp)
        m36 = json.loads(str(z36['meta_json']))
        if m36['policies'] != P19 or m36['seeds'] != R['seeds_regression'] or m36['features_sha256'] != fhash:
            raise SystemExit('the E3.6 result file does not match (policies, seeds, features): stop')
        ij = dep['inputs'][f'e36_{args.dataset}_json']                     # the published E3.6 counts, quoted next to the new ones
        jp = os.path.join(EXP, *ij['path'].split('/'))
        with open(jp, 'rb') as f:
            if hashlib.sha256(f.read()).hexdigest() != ij['sha256']:
                raise SystemExit('the E3.6 summary is not the pinned one: stop')
        s36 = e3sim.load_json(jp)
        record['e36_published_counts'] = dict(
            devices=R['seeds_regression'], note='published counts of E3.6 (other devices): quoted next to the new counts, never pooled with them',
            counts={f'{rep}_{mod}': {pair: int(s36['runs'][f'T_{rep}_{mod}']['against_control'][pair]['tests_inside_margin'])
                                     for pair in R['e36_pairs_quoted']} for rep, mod, _ in R['settings']})
        reg = {}
        for rep, mod, _ in R['settings']:
            t0 = time.time()
            r, chk = s36r.simulate_last36r(tasks[rep], model_of(mod), R['seeds_regression'], wt, dts, P19)
            bad = [m for m in KEYS if not np.array_equal(r[m], z36[f'T_{rep}_{mod}_{m}'], equal_nan=True)]
            reg[f'{rep} {mod}'] = dict(ok=bool(chk['ok'] and not bad), mismatching=bad + chk['mismatching'])
            say(f"regression {rep} + {mod}: the 19 E3.6 policies, seeds {R['seeds_regression'][0]}-{R['seeds_regression'][-1]}, against the E3.6 file, and my Hs, HCNd: "
                f"{'IDENTICAL' if reg[f'{rep} {mod}']['ok'] else 'DIFFERENT ' + str(reg[f'{rep} {mod}']['mismatching'])} ({time.time() - t0:.0f} s)")
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            raise SystemExit('regression check failed: stop. No new number was written.')
        if args.regression_only:
            say(f'regression only: no new policy computed, nothing written ({time.time() - t_all:.0f} s).')
            return record
    seeds = R['seeds_code_test'] if test else R['seeds']
    arrays, sets, text = {}, {}, [f"E3.6R CNdr_run {args.dataset}{' (SYNTHETIC FEATURES: code test, no statement)' if test else ''} | config {cfg_hash}",
                                  f'device seeds {seeds[0]}-{seeds[-1]}; 28 tests of the E2 Q1 form (IND, 90 % intervals inside +-1 pp); newest session at 1 h with 90 % interval', '']
    for rep, mod, role in R['settings']:
        t0 = time.time()
        res, chk = s36r.simulate_last36r(tasks[rep], model_of(mod), seeds, wt, dts, POL)
        if not chk['ok']:
            raise SystemExit(f'my Hs and HCNd differ from e36_sim ({rep} + {mod}): {chk["mismatching"]}: stop')
        sid = f'{rep}_{mod}'
        for k in SAVE:
            arrays[f'{sid}_{k}'] = res[k]
        sets[sid] = dict(role=role, **describe(res, R, cfg3, dn, j_dec))
        text.append(f'[{rep} + {mod}] ({role})')
        if 'e36_published_counts' in record:
            text.append('  E3.6 (devices 10-19, published, not pooled): ' + ', '.join(f'{pair} {n} of 28 inside' for pair, n in record['e36_published_counts']['counts'][sid].items()))
        for name, v in sets[sid]['pairs'].items():
            n = v['newest'][j_dec]
            text.append(f"  {name}: {v['label']}" + (f" ({v['reading']})" if v['reading'] else '') + f", largest |mean| {v['r_max']:.2f} ({v['r_max_test']}); "
                        f"newest at 1 h {n['mean']:+.2f} [{n['lo90']:+.2f}, {n['hi90']:+.2f}]" + (f"; outside: {', '.join(v['failing'][:6])}" if v['failing'] else ''))
        say(f'{sid}: done ({time.time() - t0:.0f} s)')
    os.makedirs(out_dir, exist_ok=True)
    np.savez_compressed(os.path.join(out_dir, f'e36r_cndr_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=dn, seeds=seeds,
        config_sha256=cfg_hash, features_sha256=fhash, keys='<repr>_<model>_<array>')), **arrays)
    record.update(seeds=seeds, settings=sets)
    with open(os.path.join(out_dir, f'E36R_cndr_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E36R_cndr_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n' + '\n'.join(text))
    say(f'\nE3.6R CNdr_run {args.dataset} finished ({time.time() - t_all:.0f} s).')
    return record


if __name__ == '__main__':
    main()
