"""E3.6R, pre-specified part SW (plan e36r_config.json, items.SW): where the software classifier (the class vectors without
phase change memory) puts the test queries of the novel classes, and how far they are from the base classes and from
the newest session. Deterministic: no device, no random number.

For one data set I build the class vectors and queries of the representation CL2N exactly as the earlier experiments
did (e33_sim.build_task_general; ImageNet through e34_data.imagenet_split with the split of e34_config.json), compute
the scores Y = Q P^T and the predicted classes, and check first (regression) that the features are the pinned ones and
that the software base, novel and all-class accuracy equal the published ones bit for bit (stored in the plan from
the result files of E3.4, E3.5 and E3.6; ImageNet also: the split SHA-256 of E3.4). If not, I stop and write nothing.
The statistics are defined in the plan (items.SW.definitions).

Usage (after the freeze):
    python run_step.py --tag <dataset> e36r_software.py --dataset <dataset>             cifar100, mini_imagenet, cub200, cifar100_cfscil
    python run_step.py --tag imagenet e36r_software.py --dataset imagenet --features <path of features_imagenet_val_r18.npz>
        (on the computer that holds the ImageNet feature file: the script, the plan and the code files of the tree are
        all it needs; it writes results/E36R_software_imagenet.json with the SHA-256 of every input and the numpy version)
Before the freeze:  python run_step.py --tag regression_<dataset> e36r_software.py --dataset <dataset> --regression-only
                    (ImageNet: on that computer, with --features)
Check of a returned file:  python e36r_software.py --dataset imagenet --verify results/E36R_software_imagenet.json
Code test:          python e36r_software.py --dataset <dataset> --synthetic <feature file> --results_dir <folder>
Outputs: results/E36R_software_<dataset>.json and .txt
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e3_simulation as e3sim      # canonical SHA-256, JSON helpers (E3 code, unchanged)
import e33_simulation as e33sim    # array hash and LF-normalized file hash (E3.3 code, unchanged)
import e33_sim as e33s             # build_task_general (E3.3 code, unchanged)
import e34_data as ed              # imagenet_split, imagenet_arrays_sha256 (E3.4 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
say = e3sim.say


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def quantiles(x, q):
    x = np.asarray(x, dtype=float)
    return [float(v) for v in np.percentile(x, q)] if x.size else None


def software_accuracy(task):
    """base, novel and all-class accuracy of the class vectors without PCM, with the expressions of e36_sim / e33_sim."""
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    qs = sess[L]
    pred = (Q @ P.T).argmax(1)
    ok = pred == L
    return [float(ok[qs == 0].mean()), float(ok[qs >= 1].mean()), float(ok.mean())]


def software_stats(task, S):
    """the statistics of items.SW.definitions for one task; S = items.SW (quantiles, bands, limits)."""
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    K = int(sess.max())
    qs = sess[L]
    Y = Q @ P.T
    pred = Y.argmax(1)
    ok = pred == L
    sp = sess[pred]
    best_base, best_novel = Y[:, sess == 0].max(1), Y[:, sess >= 1].max(1)
    best_newest, best_rest = Y[:, sess == K].max(1), Y[:, sess < K].max(1)
    margin = best_novel - best_base
    qq, edges = S['quantiles_pct'], S['flip_gain_edges']
    out = {}
    for g, m in (('older', (qs >= 1) & (qs < K)), ('newest', qs == K), ('novel', qs >= 1)):
        pos = m & (best_base > 0) & (best_novel > 0)
        gs = best_base[pos] / best_novel[pos]
        bins = np.concatenate([[-np.inf], edges, [np.inf]])
        counts = np.histogram(gs, bins=bins)[0] if gs.size else np.zeros(len(bins) - 1)
        out[g] = dict(n=int(m.sum()), correct=float(ok[m].mean()), assigned_to_base=float((sp[m] == 0).mean()),
                      assigned_to_older_novel=float(((sp[m] >= 1) & (sp[m] < K)).mean()), assigned_to_newest=float((sp[m] == K).mean()),
                      margin_quantiles=quantiles(margin[m], qq), share_margin_above_0=float((margin[m] > 0).mean()),
                      flip_gain=dict(n_defined=int(pos.sum()), quantiles=quantiles(gs, qq),
                                     shares={f'[{bins[i]:g}, {bins[i + 1]:g})': float(counts[i] / max(gs.size, 1)) for i in range(len(bins) - 1)}))
    om = (qs >= 1) & (qs < K)
    pos = om & (best_rest > 0) & (best_newest > 0)
    gn = best_rest[pos] / best_newest[pos]
    out['older_vs_newest'] = dict(n=int(om.sum()), n_defined=int(pos.sum()), assigned_to_newest=float((sp[om] == K).mean()),
                                  newest_gain_quantiles=quantiles(gn, qq),
                                  share_at_or_below={f'{x:g}': float((gn <= x).mean()) if gn.size else None for x in S['newest_gain_limits']})
    bm = qs == 0
    out['base'] = dict(n=int(bm.sum()), correct=float(ok[bm].mean()), assigned_to_novel=float((sp[bm] >= 1).mean()),
                       assigned_to_newest=float((sp[bm] == K).mean()))
    out['per_session'] = [dict(session=s, n=int((qs == s).sum()), correct=float(ok[qs == s].mean()), assigned_to_base=float((sp[qs == s] == 0).mean()),
                               margin_median=float(np.median(margin[qs == s]))) for s in range(1, K + 1)]
    return out


def load_task(ds, D, fpath, test):
    """features -> (task, hashes). ImageNet: the split of E3.4 (e34_data.imagenet_split); in a code test the split
    parameters come from <file>.split.json next to the synthetic file."""
    hashes = dict(features_file=os.path.basename(fpath), features_file_sha256=file_sha256(fpath))
    if ds == 'imagenet':
        hashes['features_sha256_of_arrays'] = ed.imagenet_arrays_sha256(fpath)
        sp = e3sim.load_json(fpath + '.split.json') if test else D['split']
        with np.load(fpath, allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files}
        split = ed.imagenet_split(arrays, sp)
        hashes['split_sha256'] = split['info']['split_sha256']
        feat = split['feat']
        n_base, way = sp['n_base'], sp['way']
    else:
        feat = np.load(fpath)
        hashes['features_sha256_of_arrays'] = e33sim.arrays_sha256(feat)
        n_base, way = D['n_base'], D['way']
    return e33s.build_task_general(feat, D['representation'], n_base, way), hashes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet', 'cub200', 'cifar100_cfscil', 'imagenet'])
    ap.add_argument('--features', default=None, help='the feature file (default: the path of the plan, relative to the tree)')
    ap.add_argument('--regression-only', action='store_true')
    ap.add_argument('--synthetic', default=None, help='code test only: a synthetic feature file (ImageNet: with <file>.split.json)')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--verify', default=None, help='check a result file written on another computer (plan, pins, inputs, regression); writes nothing')
    args = ap.parse_args(argv)
    cfg = e3sim.load_json(os.path.join(HERE, 'e36r_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e36r_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"][:60]}')
    S = cfg['items']['SW']
    D = dict(S['datasets'][args.dataset], representation=S['representation'])
    if args.verify:
        rec = e3sim.load_json(args.verify)
        pins = cfg['depends_on']['code_sha256_lf']
        checks = dict(plan=rec.get('config_sha256') == cfg_hash, dataset=rec.get('dataset') == args.dataset, not_a_code_test=rec.get('code_test') is False,
                      code=bool(rec.get('code_sha256_lf')) and 'e3_sens/e36r_software.py' in rec['code_sha256_lf']
                      and all(pins.get(k) == v for k, v in rec['code_sha256_lf'].items()),
                      features=rec.get('inputs', {}).get('features_sha256_of_arrays') == D['features_sha256_of_arrays'],
                      split=(rec.get('inputs', {}).get('split_sha256') == D['split_sha256']) if args.dataset == 'imagenet' else True,
                      regression=(bool(rec.get('regression', {}).get('accuracy')) and rec.get('regression', {}).get('split') is not False
                                  and rec.get('regression', {}).get('recomputed') == D['expected_software_accuracy']
                                  and [rec.get('software_accuracy', {}).get(k) for k in ('base', 'novel', 'all')] == D['expected_software_accuracy']),
                      statistics='statistics' in rec, numpy=bool(rec.get('numpy')))
        say('verification of ' + os.path.basename(args.verify) + ': ' + ', '.join(f"{k} {'OK' if v else 'DIFFERENT'}" for k, v in checks.items())
            + f" | numpy {rec.get('numpy')}")
        if not all(checks.values()):
            raise SystemExit('the returned file does not belong to this plan, these pins and inputs, or failed its regression: stop')
        return checks
    test = args.synthetic is not None
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    if test and os.path.abspath(out_dir).startswith(EXP + os.sep):
        raise SystemExit('a code test writes outside the experiment tree: give --results_dir: stop')
    if not test and not args.regression_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no statistic on the real features (use --regression-only): stop')
    dep = cfg['depends_on']
    loaded = sorted({os.path.relpath(m.__file__, EXP).replace(os.sep, '/') for m in list(sys.modules.values())
                     if getattr(m, '__file__', None) and os.path.abspath(m.__file__).startswith(EXP + os.sep)})
    fpath = args.synthetic if test else (args.features or os.path.join(EXP, *D['features'].split('/')))
    if not os.path.exists(fpath):
        raise SystemExit(f'feature file not found: {os.path.basename(fpath)}: stop')
    task, hashes = load_task(args.dataset, D, fpath, test)
    loaded = sorted(set(loaded) | {os.path.relpath(m.__file__, EXP).replace(os.sep, '/') for m in list(sys.modules.values())
                                   if getattr(m, '__file__', None) and os.path.abspath(m.__file__).startswith(EXP + os.sep)})
    code = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in loaded}
    bad = [k for k in loaded if dep['code_sha256_lf'].get(k) != code[k]]
    if bad:
        raise SystemExit(f'code files not pinned in the plan or different from the pinned versions: {bad}: stop')
    real = hashes['features_sha256_of_arrays'] == D['features_sha256_of_arrays']
    if test and real:
        raise SystemExit('a code test must not use the real features: stop')
    if not test and not real:
        raise SystemExit('the feature file is not the one of the plan (the SHA-256 of its arrays differs): stop')
    say(f"features: {hashes['features_file']} | SHA-256 of arrays {hashes['features_sha256_of_arrays']}" + (f" | split {hashes['split_sha256']}" if 'split_sha256' in hashes else ''))
    record = dict(config_sha256=cfg_hash, dataset=args.dataset, code_test=test, inputs=hashes, code_sha256_lf=code, numpy=np.__version__)
    acc = software_accuracy(task)
    if not test:
        reg = dict(features=True, split=(hashes.get('split_sha256') == D['split_sha256']) if args.dataset == 'imagenet' else None,
                   accuracy=acc == D['expected_software_accuracy'], recomputed=acc, published=D['expected_software_accuracy'], published_in=D['expected_from'])
        ok = reg['accuracy'] and reg['split'] is not False
        say(f"regression: software base / novel / all-class accuracy {'IDENTICAL to' if reg['accuracy'] else 'DIFFERENT from'} the published values ({D['expected_from']})"
            + ('' if reg['split'] is None else f"; split {'IDENTICAL' if reg['split'] else 'DIFFERENT'}"))
        record['regression'] = reg
        if not ok:
            raise SystemExit('regression check failed: stop. Nothing was written.')
        if args.regression_only:
            say('regression only: no statistic computed, nothing written.')
            return record
    record['software_accuracy'] = dict(base=acc[0], novel=acc[1], all=acc[2])
    record['statistics'] = software_stats(task, S)
    os.makedirs(out_dir, exist_ok=True)
    sfx = '_synthetic' if test else ''
    with open(os.path.join(out_dir, f'E36R_software_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    st = record['statistics']
    txt = [f"E3.6R SW {args.dataset}{' (SYNTHETIC FEATURES: code test)' if test else ''} | config {cfg_hash} | arrays {hashes['features_sha256_of_arrays']}",
           f"software accuracy base / novel / all {acc[0] * 100:.2f} / {acc[1] * 100:.2f} / {acc[2] * 100:.2f} %"]
    for g, gname in (('older', 'older novel'), ('newest', 'newest-session'), ('novel', 'all novel')):
        v = st[g]
        txt.append(f"  {gname} queries ({v['n']}): correct {v['correct'] * 100:.1f} %, to base {v['assigned_to_base'] * 100:.1f} %, to older novel "
                   f"{v['assigned_to_older_novel'] * 100:.1f} %, to newest {v['assigned_to_newest'] * 100:.1f} %; margin quantiles "
                   + ', '.join(f'{x:+.3f}' for x in v['margin_quantiles']) + f"; flip gain quantiles " + (', '.join(f'{x:.3f}' for x in v['flip_gain']['quantiles']) if v['flip_gain']['quantiles'] else 'n/a'))
    o = st['older_vs_newest']
    txt.append(f"  older novel queries against the newest session: into the newest {o['assigned_to_newest'] * 100:.1f} %; newest gain quantiles "
               + (', '.join(f'{x:.3f}' for x in o['newest_gain_quantiles']) if o['newest_gain_quantiles'] else 'n/a') + f"; at or below {o['share_at_or_below']}")
    txt.append(f"  base queries ({st['base']['n']}): to novel classes {st['base']['assigned_to_novel'] * 100:.1f} %, to the newest {st['base']['assigned_to_newest'] * 100:.1f} %")
    with open(os.path.join(out_dir, f'E36R_software_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(txt) + '\n')
    say('\n'.join(txt))
    return record


if __name__ == '__main__':
    main()
