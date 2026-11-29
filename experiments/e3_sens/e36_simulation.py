"""E3.6: descriptive additions to E2-E3.3 after the last write (plan frozen in e36_config.json).

Runs (all on device seeds 10-19, the 19 policies of e36_sim; CIFAR-100 and miniImageNet):
  T  the E3.3 conditions (4 settings, weekly writes) with the two log-clock policies added
  D  drift exponents scaled down (drift_scale 0.05, 0.1, 0.25, 0.5)
  I  shorter write intervals (1 hour, 1 day)
  W  columns of a session written one after another (1, 6, 60 s per column)
Before any of them, two regression checks that must hold bit for bit, otherwise I stop without new numbers:
  R1  seeds 0-9: S2r1.2_p0 equals the E2 result files at the last session (4 settings)
  R2  seeds 10-19, run T: the 17 policies of E3.3 equal the E3.3 result file (4 settings)
E3.6 gives no verdict: every number is reported with its interval, and the 28 tests of the E2 Q1 form are only
counted (how many 90 % intervals lie inside +-1 pp).

Usage:  python run_step.py --tag cifar100 e36_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e36_simulation.py --dataset mini_imagenet
Outputs (results/):  e36_<dataset>_runs.npz, E36_summary_<dataset>.json, E36_summary_<dataset>.txt
A features file other than the published one (code tests) gets the suffix _synthetic and skips R1 and R2.
"""
import argparse
import json
import os
import time
import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_rules as er
import e3_rules as r3
import e33_sim as e33s
import e36_sim as e36s
import e3_simulation as e3sim      # helpers (E3 code, unchanged)
import e33_simulation as e33sim    # LF-normalized file hash, array hash (E3.3 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = e3s.DAY
POL = list(e36s.E36_POLICIES)
P17 = list(e33s.E33_POLICIES)
KEYS = list(e3s.METRICS) + ['acc_sess']
SAVE_KEYS = KEYS + ['gain_group', 'clock_gain_error', 'acc_nodrift', 'n_clipped']
say = e3sim.say


def code_hashes_lf(cfg):
    out = {}
    for rel in cfg['depends_on']['code_sha256_lf']:
        out[rel] = e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel)))
    return out


def stat(d, cfg3):
    st = er.paired(d, cfg3)
    return {k: round(float(st[k]), 4) for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}


def newest(res, pol, rm):
    return res['acc_sess'][:, rm, POL.index(pol), :, -1]


def metric(res, pol, m, rm):
    return newest(res, pol, rm) if m == 'newest' else res[m][:, rm, POL.index(pol), :]


def describe(res, cfg, cfg3, dn):
    """Fixed set of descriptive numbers of one run (pp). IND unless stated."""
    R = cfg['reported']
    out = {'software_pct': [round(float(v), 3) for v in res['acc_nodrift'].mean(0) * 100],
           'n_clipped': [int(v) for v in res['n_clipped']]}
    out['policy_means_pct'] = {p: {m: [round(float(v), 3) for v in metric(res, p, m, 0).mean(0) * 100]
                                   for m in R['level_metrics']} for p in R['level_policies']}
    out['bias_H_minus_S1_base'] = {rm_name: [stat((metric(res, 'H', 'acc_base', rm) - metric(res, 'S1', 'acc_base', rm))[:, j] * 100, cfg3)
                                             for j in range(len(dn))] for rm, rm_name in enumerate(e3s.READ_MODELS)}
    out['against_control'] = {}
    for a, b in R['control_pairs']:
        blk = r3.q1_block(res, POL, cfg3, a, b, dn)
        out['against_control'][f'{a} - {b}'] = dict(
            tests_inside_margin=28 - blk['n_failing'], r_max=round(blk['r_max'], 4), r_max_test=blk['r_max_test'],
            tests=[dict(metric=t['metric'], offset=t['offset'], **{k: round(float(t[k]), 4) for k in ('mean', 'se', 'lo90', 'hi90')})
                   for t in blk['tests']],
            newest=[stat((newest(res, a, 0) - newest(res, b, 0))[:, j] * 100, cfg3) for j in range(len(dn))])
    out['between_policies'] = {f'{a} - {b}': {m: [stat((metric(res, a, m, 0) - metric(res, b, m, 0))[:, j] * 100, cfg3)
                                                  for j in range(len(dn))] for m in R['level_metrics']}
                               for a, b in R['policy_pairs']}
    err = np.abs(res['clock_gain_error']) * 100
    out['clock_gain_error_pct'] = dict(mean_abs=round(float(np.nanmean(err)), 4), max_abs=round(float(np.nanmax(err)), 4))
    return out


def against_run(res, ref, cfg, cfg3, dn):
    """Paired differences to the run T of the same setting (same devices and draws): run - T, pp, IND."""
    R = cfg['reported']
    return {p: {m: [stat((metric(res, p, m, 0) - metric(ref, p, m, 0))[:, j] * 100, cfg3) for j in range(len(dn))]
                for m in R['level_metrics']} for p in R['level_policies']}


def text_block(title, d, dn, j):
    L = [title, f"  software (no PCM): base {d['software_pct'][0]:.2f}, novel {d['software_pct'][1]:.2f}, all {d['software_pct'][2]:.2f} %"]
    b = d['bias_H_minus_S1_base']
    L.append(f"  H - S1 base accuracy at {dn[j]}: IND {b['IND'][j]['mean']:+.2f} [{b['IND'][j]['lo95']:+.2f}, {b['IND'][j]['hi95']:+.2f}], "
             f"SAME {b['SAME'][j]['mean']:+.2f} pp; largest over the offsets (IND) {max(x['mean'] for x in b['IND']):+.2f} pp")
    L.append(f"  at {dn[j]} (IND, %):  " + '  '.join(f"{p} all {v['acc_all'][j]:.2f} base {v['acc_base'][j]:.2f} newest {v['newest'][j]:.2f};"
                                                  for p, v in d['policy_means_pct'].items()))
    for name, c in d['against_control'].items():
        n = c['newest'][j]
        L.append(f"  {name}: {c['tests_inside_margin']} of 28 intervals inside +-1 pp, largest |mean| {c['r_max']:.2f} pp ({c['r_max_test']}); "
                 f"newest session at {dn[j]} {n['mean']:+.2f} [{n['lo90']:+.2f}, {n['hi90']:+.2f}]")
    for name, c in d['between_policies'].items():
        a = c['acc_all'][j]
        L.append(f"  {name}: all-class accuracy at {dn[j]} {a['mean']:+.2f} [{a['lo95']:+.2f}, {a['hi95']:+.2f}] pp")
    L.append(f"  held clock gain against a fresh gain: mean |error| {d['clock_gain_error_pct']['mean_abs']:.2f} %, largest {d['clock_gain_error_pct']['max_abs']:.2f} %")
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None, help='default: ../e1_fscil/features/features_<dataset>_cec.npz')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e36_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    cfg33 = e3sim.load_json(os.path.join(HERE, 'e33_config.json'))
    say(f'e36_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    got = dict(e2_config_sha256=e3sim.canonical_sha256(e3sim.load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))),
               e3_config_sha256=e3sim.canonical_sha256(cfg3), e33_config_sha256=e3sim.canonical_sha256(cfg33))
    if any(got[k] != dep[k] for k in got):
        raise SystemExit('e2/e3/e33_config.json is not the frozen file named in e36_config.json: stop')
    C = cfg['common']
    same = [k for k in ('eval_offsets_s', 'eval_offset_names', 'device_params', 'settings') if C[k] != cfg33['common'][k]]
    if same or C['seeds'] != cfg33['common']['seeds_confirmation'] or C['seeds_regression'] != cfg33['common']['seeds_regression']:
        raise SystemExit(f'e36_config differs from e33_config in {same or "seeds"}: stop')
    code_lf = code_hashes_lf(cfg)
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e36_config.json (LF-normalized SHA-256): {pin}: stop')
    default_features = os.path.join(e3s.E1_DIR, 'features', f'features_{args.dataset}_cec.npz')
    fpath = args.features or default_features
    feat = np.load(fpath)
    fhash = e33sim.arrays_sha256(feat)
    real = fhash == cfg['features_sha256'][args.dataset]
    sfx = '' if real else '_synthetic'
    say(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fhash} | ' + ('the published features' if real else 'NOT the published features: code test, regression checks skipped'))
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    j_dec = dts.index(float(C['decision_offset_s']))
    RT = cfg['runs']['T']
    wt = [d * DAY for d in RT['write_days']]
    import e36_selftest
    quick = e36_selftest.quick_checks(wt, dts, C['device_params'])
    say(f'engine identity checks on a synthetic task: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed'
        + ''.join(f'\n  FAILED: {n} ({d})' for n, ok, d in quick if not ok))
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, published_features=bool(real), dataset=args.dataset,
                  engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick])

    def stop(why):
        record.update(valid=False, problem=why, runs=None)
        with open(os.path.join(out_dir, f'E36_summary_{args.dataset}{sfx}_invalid.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say(f'\nE3.6 stopped: {why}. No new number was written.')
        return dict(valid=False, problem=why)

    if not all(ok for _, ok, _ in quick):
        return stop('engine identity check failed')
    tasks = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep in C['representations']}

    def model_of(name, **over):
        return e3s.make_model(name, C['device_params'][name], **over)

    # ---------------------------------------------------------------- R1: seeds 0-9 against E2
    arrays, reg = {}, {}
    for rep, mod, _ in C['settings']:
        t0 = time.time()
        r0 = e36s.simulate_last36(tasks[rep], model_of(mod), C['seeds_regression'], wt, dts, POL)
        for k in SAVE_KEYS:
            arrays[f'R0_{rep}_{mod}_{k}'] = r0[k]
        if real:
            z2 = np.load(os.path.join(e3s.E2_DIR, 'results', f'e2_{args.dataset}_{rep}_{mod}.npz'))
            meta2 = json.loads(str(z2['meta_json']))
            names2 = [p[0] if isinstance(p, list) else p for p in meta2['policies']]
            ok_meta = (meta2['features_sha256'] == fhash and meta2['config_sha256'] == dep['e2_config_sha256']
                       and meta2['seeds'] == C['seeds_regression'])
            bad = [m for m in KEYS if not np.array_equal(r0[m][:, :, POL.index('S2r1.2_p0')],
                                                         z2[m][:, :, names2.index('S2r1.2_p0'), -1], equal_nan=True)]
            reg[f'R1 {rep} {mod}'] = dict(ok=bool(ok_meta and not bad), mismatching=bad, file_matches=bool(ok_meta),
                                          values=int(sum(r0[m][:, :, 0].size for m in KEYS)))
            say(f"R1 {rep} + {mod}: S2r1.2_p0, seeds 0-9, against the E2 file: {'IDENTICAL' if reg[f'R1 {rep} {mod}']['ok'] else 'DIFFERENT ' + str(bad)} ({time.time() - t0:.0f} s)")
    # ---------------------------------------------------------------- run T and R2: seeds 10-19 against E3.3
    runs, res_T = {}, {}
    z33 = np.load(os.path.join(HERE, 'results', f'e33_{args.dataset}_runs.npz')) if real else None
    for rep, mod, role in C['settings']:
        t0 = time.time()
        r = e36s.simulate_last36(tasks[rep], model_of(mod), C['seeds'], wt, dts, POL)
        res_T[(rep, mod)] = r
        if real:
            meta33 = json.loads(str(z33['meta_json']))
            ok_meta = (meta33['features_sha256'] == fhash and meta33['config_sha256'] == dep['e33_config_sha256']
                       and meta33['seeds'] == C['seeds'] and meta33['policies'] == P17)
            bad = [m for m in KEYS if not np.array_equal(r[m][:, :, :len(P17)], z33[f'{rep}_{mod}_plain_{m}'], equal_nan=True)]
            reg[f'R2 {rep} {mod}'] = dict(ok=bool(ok_meta and not bad), mismatching=bad, file_matches=bool(ok_meta),
                                          values=int(sum(r[m][:, :, :len(P17)].size for m in KEYS)))
            say(f"R2 {rep} + {mod}: 17 policies, seeds 10-19, against the E3.3 file: {'IDENTICAL' if reg[f'R2 {rep} {mod}']['ok'] else 'DIFFERENT ' + str(bad)} ({time.time() - t0:.0f} s)")
    record['regression'] = reg
    if real and not all(v['ok'] for v in reg.values()):
        return stop('regression check failed: ' + ', '.join(k for k, v in reg.items() if not v['ok']))
    text = [f'E3.6 {args.dataset}{" (SYNTHETIC FEATURES: code test)" if not real else ""} | config {cfg_hash}',
            'Descriptive results, no verdict. Device seeds 10-19; intervals over the device seeds only.',
            f"Regression: {'all ' + str(len(reg)) + ' checks identical' if real else 'skipped'}", '']
    for rep, mod, role in C['settings']:
        rid = f'T_{rep}_{mod}'
        for k in SAVE_KEYS:
            arrays[f'{rid}_{k}'] = res_T[(rep, mod)][k]
        runs[rid] = dict(run='T', representation=rep, device_model=mod, role=role, **describe(res_T[(rep, mod)], cfg, cfg3, dn))
        text.append(text_block(f'[T] {rep} + {mod} ({role}), weekly writes', runs[rid], dn, j_dec))
    # ---------------------------------------------------------------- runs D, I, W
    grid = ([('D', f'd{s:g}', dict(drift_scale=s), wt, 0.0, f'drift_scale {s:g}') for s in cfg['runs']['D']['drift_scales']]
            + [('I', f'i{h:g}h', {}, [s * h * 3600.0 for s in range(len(wt))], 0.0, f'writes every {h:g} h') for h in cfg['runs']['I']['interval_hours']]
            + [('W', f'w{c:g}s', {}, wt, float(c), f'{c:g} s per column') for c in cfg['runs']['W']['col_step_s']])
    for run, tag, over, wts, step, label in grid:
        for rep, mod in cfg['runs'][run]['settings']:
            t0 = time.time()
            r = e36s.simulate_last36(tasks[rep], model_of(mod, **over), C['seeds'], wts, dts, POL, col_step_s=step)
            rid = f'{run}_{tag}_{rep}_{mod}'
            for k in SAVE_KEYS:
                arrays[f'{rid}_{k}'] = r[k]
            runs[rid] = dict(run=run, point=label, representation=rep, device_model=mod, **describe(r, cfg, cfg3, dn))
            runs[rid]['minus_run_T'] = against_run(r, res_T[(rep, mod)], cfg, cfg3, dn)
            text.append(text_block(f'[{run}] {rep} + {mod}, {label}', runs[rid], dn, j_dec))
            say(f'{rid}: done ({time.time() - t0:.0f} s)')
    np.savez_compressed(os.path.join(out_dir, f'e36_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=dn,
        seeds=C['seeds'], seeds_R0=C['seeds_regression'], config_sha256=cfg_hash, features_sha256=fhash,
        keys='<run id>_<array>; run ids as in the summary file; R0_<repr>_<model> = regression run on seeds 0-9')), **arrays)
    record.update(valid=True, problem=None, runs=runs)
    with open(os.path.join(out_dir, f'E36_summary_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E36_summary_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.6 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, runs=runs)


if __name__ == '__main__':
    main()
