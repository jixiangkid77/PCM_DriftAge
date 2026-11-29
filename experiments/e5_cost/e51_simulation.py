"""E5.1: what refreshing old columns buys on top of read-time compensation, and what it costs in programming
(plan frozen in e51_config.json). Descriptive, no verdict.

Runs: CIFAR-100 and miniImageNet, CL2N with both device models, device seeds 10-19, the 6 refresh schedules x 2
compensations of e51_sim, evaluated at the 7 offsets after every write. Before the new numbers, one check that
must hold bit for bit: after the last write the rows none/S2, none/CNd, control/S2, control/CNd and full/global
equal S2, CNd, Hs, HCNd and F of the E3.6 run T.

Usage:  python run_step.py --tag cifar100 e51_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e51_simulation.py --dataset mini_imagenet
Outputs (results/):  e51_<dataset>_runs.npz, E51_summary_<dataset>.json, E51_summary_<dataset>.txt
"""
import argparse
import json
import os
import time
import numpy as np

import e51_sim as e51s              # first: it sets up the import paths
import e3_sim as e3s
import e2_rules as er
import e33_sim as e33s
import e3_simulation as e3sim       # helpers (E3 code, unchanged)
import e33_simulation as e33sim     # file and array hashes (E3.3 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = e51s.ROWS
say = e3sim.say
REG = ((('none', 'S2'), 'S2'), (('none', 'CNd'), 'CNd'), (('control', 'S2'), 'Hs'), (('control', 'CNd'), 'HCNd'), (('full', 'global'), 'F'))


def stat(d, cfg3):
    st = er.paired(d, cfg3)
    return {k: round(float(st[k]), 4) for k in ('mean', 'se', 'lo95', 'hi95')}


def describe(res, counts, cfg3, j):
    """Numbers at offset j (pp). 'writes' = mean over the writes 2..9 of the per-seed values; 'last' = after the 9th write."""
    out = {}
    v = lambda row, m: res[m][:, ROWS.index(row), :, j] * 100            # [seed, write]
    for sched, comp in ROWS:
        if sched == 'control':
            continue
        row, ctrl, base = (sched, comp), ('control', 'S2' if comp == 'global' else comp), ('none', 'S2' if comp == 'global' else comp)
        d = dict(programmed_weights=counts[sched][-1], programmed_relative_to_none=round(counts[sched][-1] / counts['none'][-1], 3))
        for m in e51s.METRICS:
            d[m] = dict(writes=round(float(v(row, m).mean()), 3), last=round(float(v(row, m)[:, -1].mean()), 3))
        d['newest_minus_control'] = dict(writes=stat((v(row, 'newest') - v(ctrl, 'newest')).mean(1), cfg3),
                                         last=stat((v(row, 'newest') - v(ctrl, 'newest'))[:, -1], cfg3))
        for m in ('acc_all', 'acc_base'):
            d[f'{m}_minus_no_refresh'] = dict(writes=stat((v(row, m) - v(base, m)).mean(1), cfg3), last=stat((v(row, m) - v(base, m))[:, -1], cfg3))
        out[f'{sched}/{comp}'] = d
    for comp in ('S2', 'CNd'):
        out[f'control/{comp}'] = {m: dict(writes=round(float(v(('control', comp), m).mean()), 3),
                                          last=round(float(v(('control', comp), m)[:, -1].mean()), 3)) for m in e51s.METRICS}
    return out


def text_block(title, d, name):
    L = [title, f'  at {name}; "writes" = mean over the writes 2 to 9, "last" = after the 9th write; differences with 95 % intervals over the 10 devices',
         f"  {'row':13s} {'programmed':>10s}  all-class writes/last   base writes/last   newest - control: writes, last            all-class - no refresh: writes, last"]
    for key, r in d.items():
        if key.startswith('control'):
            L.append(f"  {key:13s} {'-':>10s}  {r['acc_all']['writes']:6.2f} / {r['acc_all']['last']:6.2f}        {r['acc_base']['writes']:6.2f} / {r['acc_base']['last']:6.2f}")
            continue
        n, a = r['newest_minus_control'], r['acc_all_minus_no_refresh']
        L.append(f"  {key:13s} {r['programmed_relative_to_none']:9.2f}x  {r['acc_all']['writes']:6.2f} / {r['acc_all']['last']:6.2f}        "
                 f"{r['acc_base']['writes']:6.2f} / {r['acc_base']['last']:6.2f}    {n['writes']['mean']:+.2f} [{n['writes']['lo95']:+.2f}, {n['writes']['hi95']:+.2f}], "
                 f"{n['last']['mean']:+.2f} [{n['last']['lo95']:+.2f}, {n['last']['hi95']:+.2f}]   "
                 f"{a['writes']['mean']:+.2f} [{a['writes']['lo95']:+.2f}, {a['writes']['hi95']:+.2f}], {a['last']['mean']:+.2f} [{a['last']['lo95']:+.2f}, {a['last']['hi95']:+.2f}]")
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with a synthetic feature file; suffix _synthetic, no regression')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e51_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e51s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e51s.E3_DIR, 'e36_config.json'))
    say(f'e51_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    if e3sim.canonical_sha256(cfg3) != dep['e3_config_sha256'] or e3sim.canonical_sha256(cfg36) != dep['e36_config_sha256']:
        raise SystemExit('e3/e36_config.json is not the frozen file named in e51_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e51_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    real = fhash == cfg36['features_sha256'][args.dataset]
    if test == real:
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C36 = cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, code_test=test)
    z36 = None if test else np.load(os.path.join(e51s.E3_DIR, 'results', f'e36_{args.dataset}_runs.npz'))
    P36 = None if test else json.loads(str(z36['meta_json']))['policies']
    arrays, settings, reg = {}, {}, {}
    text = [f'E5.1 {args.dataset}{" (SYNTHETIC FEATURES: code test)" if test else ""} | config {cfg_hash}',
            'Descriptive results, no verdict. Device seeds 10-19. A refresh restarts the age of a column and keeps its conductances.', '']
    for rep, mod in cfg['common']['settings']:
        t0 = time.time()
        task = e33s.build_task_general(feat, rep, 60, 5)
        res = e51s.simulate_refresh(task, e3s.make_model(mod, C36['device_params'][mod]), C36['seeds'], wt, dts)
        n_cols = np.bincount(task['sess'])
        counts = {s: [int(c) * task['P'].shape[1] for c in e51s.programmed_columns(s, wt, n_cols)] for s in e51s.SCHEDULES}
        if not test:
            bad = []
            for row, pol in REG:
                for m in e51s.METRICS:
                    old = (z36[f'T_{rep}_{mod}_acc_sess'][:, 0, P36.index(pol), :, -1] if m == 'newest'
                           else z36[f'T_{rep}_{mod}_{m}'][:, 0, P36.index(pol), :])
                    if not np.array_equal(res[m][:, ROWS.index(row), -1, :], old):
                        bad.append(f'{pol}/{m}')
            reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
            say(f"regression {rep} + {mod}: {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad)} ({time.time() - t0:.0f} s)")
        for m in e51s.METRICS:
            arrays[f'{rep}_{mod}_{m}'] = res[m]
        settings[f'{rep}_{mod}'] = dict(representation=rep, device_model=mod, programmed_weights_by_write=counts,
                                        rows=describe(res, counts, cfg3, j_dec))
        text.append(text_block(f'[{rep} + {mod}]', settings[f'{rep}_{mod}']['rows'], dn[j_dec]))
    record['regression'] = reg
    if not test and not all(v['ok'] for v in reg.values()):
        record.update(valid=False, problem='regression check failed', settings=None)
        with open(os.path.join(out_dir, f'E51_summary_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say('\nE5.1 stopped: regression check failed. No new number was written.')
        return dict(valid=False)
    np.savez_compressed(os.path.join(out_dir, f'e51_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, rows=[f'{s}/{c}' for s, c in ROWS], metrics=list(e51s.METRICS), dt_names=dn, seeds=C36['seeds'],
        config_sha256=cfg_hash, features_sha256=fhash, keys='<repr>_<model>_<metric>[seed, row, write 2..9, offset]')), **arrays)
    record.update(valid=True, problem=None, settings=settings)
    with open(os.path.join(out_dir, f'E51_summary_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E51_summary_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE5.1 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, settings=settings)


if __name__ == '__main__':
    main()
