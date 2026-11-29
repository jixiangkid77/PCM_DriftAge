"""E8.3: the score path through aihwkit's time-domain IR-drop tile (plan frozen in e83_config.json).

Parts (CL2N + PCMLike, CEC CIFAR-100 and miniImageNet, one call per part and data set)
  S  standard split, device seeds 250-259: the cells of the plan (ideal path, the tile's quantized inputs, the tile
     without wire with and without its offset and oscillator ticks, the tile with 0.15 and 0.6 Ohm per cell)
  E  the 50 random episodes of E9, devices 250-259 crossed, the cells of the plan for episodes
Statement T8 (part S) is fixed in the plan; the comparisons that decompose the tile are reported with the same rule.
Before the new numbers the ideal path reproduces 'S ideal' of E8.1 bit for bit (device seeds 50 and 51), and on the
first read of every task three identities of the tile are asserted (e83_sim.identity_checks).

Usage:  python run_step.py --tag S_cifar100 e83_simulation.py --dataset cifar100 --part S
Outputs (results/):  e83_<part>_<dataset>_runs.npz, E83_<part>_<dataset>.json/.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e83_sim as s83               # first: it sets up the import paths
import e81_sim as s81
import e81_simulation as m81
import e8_sim as e8s
import e8_simulation as e8m
import e3_sim as e3s
import e3_rules as r3
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

POL = list(s81.POLICIES)
say = e3sim.say


def make_cells(names, spec):
    return [dict(label=n, **spec[n]) for n in names]


def two_way_or_paired(x, cfg3):
    return e9s.two_way(x) if x.ndim == 2 else e8m.stat(x, cfg3)


def summary(R, labels, label, cfg3, dn, j):
    """Bias, removal and levels of one cell; R[metric] has leading axes (device) or (episode, device)."""
    c = labels.index(label)
    v = lambda p, m: R[m][..., c, POL.index(p), :] * 100
    st = lambda x: two_way_or_paired(x, cfg3)
    bias = st((v('H', 'acc_base') - v('S1', 'acc_base'))[..., j])
    r1 = max(abs(float(np.mean((v('S1', m) - v('H', m))[..., jj]))) for m in r3.Q1_METRICS for jj in range(len(dn)))
    t2 = [st((v('S2', m) - v('Hs', m))[..., jj]) for m in r3.Q1_METRICS for jj in range(len(dn))]
    r2 = max(abs(t['mean']) for t in t2)
    margin = cfg3['rules']['equivalence_margin_pp']
    lv = lambda x: float(np.mean(x)) if np.all(np.isfinite(x)) else None
    return dict(bias=bias, present=bool(bias['lo95'] > 2.0), r_max_S1_H=r1, r_max_S2_Hs=r2, removal_S2=float(1 - r2 / r1),
                S2_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in t2)),
                levels={p: {m: lv(v(p, m)[..., j]) for m in ('acc_all', 'acc_base', 'acc_novel', 'newest')} for p in POL})


def compare(R, labels, a, b, cfg3, dn, j):
    """S2 of cell a against cell b (accuracy, 28 tests) and the age effect (S2 - Hs of a) - (S2 - Hs of b)."""
    ca, cb = labels.index(a), labels.index(b)
    v = lambda c, p, m: R[m][..., c, POL.index(p), :] * 100
    st = lambda x: two_way_or_paired(x, cfg3)
    margin = cfg3['rules']['equivalence_margin_pp']
    acc = [st((v(ca, 'S2', m) - v(cb, 'S2', m))[..., jj]) for m in m81.MET4 for jj in range(len(dn))]
    age = [st((v(ca, 'S2', m) - v(ca, 'Hs', m) - v(cb, 'S2', m) + v(cb, 'Hs', m))[..., jj]) for m in r3.Q1_METRICS for jj in range(len(dn))]
    ins = lambda ts: int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in ts))
    wid = lambda ts: max(ts, key=lambda t: max(abs(t['lo90']), abs(t['hi90'])))
    return dict(accuracy_inside=ins(acc), age_inside=ins(age), of=len(acc), age_of=len(age),
                accuracy_widest=[wid(acc)['lo90'], wid(acc)['hi90']], age_widest=[wid(age)['lo90'], wid(age)['hi90']],
                all_class_at_decision=st((v(ca, 'S2', 'acc_all') - v(cb, 'S2', 'acc_all'))[..., j]))


def t8_label(S, comp, cell, thr):
    x = S[cell]
    if not x['present']:
        return 'BELOW 2 PP'
    return 'PRESENT, ' + ('REMOVED' if x['removal_S2'] >= thr else 'NOT REMOVED') + ', ' + \
           ('NO ADDED AGE EFFECT' if comp['age_inside'] == comp['age_of'] else 'ADDED AGE EFFECT')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['S', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e83_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    cfg81 = e3sim.load_json(os.path.join(HERE, 'e81_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e83_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e81', cfg81), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e83_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e83_config.json: {pin}: stop')
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C36 = cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    rep, mod = cfg['common']['setting']
    model = e3s.make_model(mod, C36['device_params'][mod])
    seeds = cfg['common']['seeds']
    thr = cfg3['parts']['S']['removal_threshold']
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part, code_test=test)
    if not test:
        z = np.load(os.path.join(HERE, 'results', f'e81_cells_{args.dataset}_runs.npz'))
        m = json.loads(str(z['meta_json']))
        if m['config_sha256'] != dep['e81_config_sha256'] or m['features_sha256'] != fhash:
            raise SystemExit('the E8.1 result file does not belong to the frozen E8.1 plan or to these features: stop')
        lab81 = m['cells'][f'{rep}_{mod}']
        rows = [m['seeds'].index(s) for s in cfg['common']['seeds_regression']]
        r = s83.simulate_ir(e33s.build_task_general(feat, rep, 60, 5), model, cfg['common']['seeds_regression'], wt, dts,
                            [dict(label='S ideal', score='ideal')], checks=False)
        bad = [x for x in s81.METRICS if not np.array_equal(r[x][:, 0], z[f'{rep}_{mod}_{x}'][rows][:, lab81.index('S ideal')])]
        record['regression'] = dict(ok=not bad, mismatching=bad)
        say(f"regression (S ideal of E8.1, device seeds {cfg['common']['seeds_regression']}): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad)}")
        if bad:
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E83_{args.part}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('E8.3 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    PP = cfg['parts'][args.part]
    cells = make_cells(PP['cells'], cfg['cells'])
    labels = [c['label'] for c in cells]
    keys = list(s81.METRICS) + ['session_gain']
    if args.part == 'S':
        res = s83.simulate_ir(e33s.build_task_general(feat, rep, 60, 5), model, seeds, wt, dts, cells, log=say)
        R = {k: res[k] for k in keys}
        checks, max_out = [res['checks']], res['max_out'].tolist()
    else:
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][args.dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
        runs, checks, max_out = [], [], np.zeros(len(cells))
        for e in PP['episodes']:
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            r = s83.simulate_ir(e9s.build_task(fe, rep), model, seeds, wt, dts, cells)
            runs.append({k: r[k] for k in keys})
            checks.append(r['checks'])
            max_out = np.maximum(max_out, r['max_out'])
            if e % 10 == 0:
                say(f'  episode {e}: done ({time.time() - t_all:.0f} s)')
        R = {k: np.stack([x[k] for x in runs]) for k in keys}
        max_out = max_out.tolist()
    S = {lab: summary(R, labels, lab, cfg3, dn, j) for lab in labels}
    comps = {f'{a} vs {b}': compare(R, labels, a, b, cfg3, dn, j) for a, b in cfg['comparisons'] if a in labels and b in labels}
    st = {}
    for name, rule in cfg['statements'].items():
        if not isinstance(rule, dict) or 'cell' not in rule or rule['cell'] not in labels or rule['reference'] not in labels:
            continue
        comp = comps[f"{rule['cell']} vs {rule['reference']}"]
        role = 'statement' if (rule.get('is_statement') and args.part == 'S' and not test) else 'reported with the rule'
        st[name] = dict(label=t8_label(S, comp, rule['cell'], thr), role=role, cell=rule['cell'], reference=rule['reference'])
    sg = R['session_gain']
    ax = tuple(range(sg.ndim - 3))
    gains = {lab: np.nanmean(sg[..., i, j, :], axis=ax).tolist() for i, lab in enumerate(labels)}
    wire = {f'{a} / {b}': (np.nanmean(sg[..., labels.index(a), j, :] / sg[..., labels.index(b), j, :], axis=ax)).tolist()
            for a, b in cfg['wire_gain_pairs'] if a in labels and b in labels}
    record.update(cells=S, comparisons=comps, statements=st, session_gain_at_decision=gains, wire_gain_at_decision=wire,
                  identity_checks=checks, largest_normalized_output=dict(zip(labels, max_out)), valid=True, problem=None)
    f2 = lambda t: f"{t['mean']:+.2f} [{t['lo95']:+.2f}, {t['hi95']:+.2f}]"
    L = [f'E8.3 {args.dataset}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
         f"{rep} + {mod}, device seeds {seeds[0]}-{seeds[-1]}" + (f", episodes {PP['episodes'][0]}-{PP['episodes'][-1]} (two-way intervals)" if args.part == 'E' else ', standard split (paired intervals)')
         + '; exact calibration reads', '']
    for k, y in S.items():
        L.append(f"  {k:12s} bias {f2(y['bias'])} | S2 removal {y['removal_S2'] * 100:.1f} %, S2 - Hs {y['S2_inside']} of 28 inside | at {dn[j]} S2 all / base / newest "
                 f"{y['levels']['S2']['acc_all']:.2f} / {y['levels']['S2']['acc_base']:.2f} / {y['levels']['S2']['newest']:.2f}")
    for k, c in comps.items():
        L.append(f"  {k:26s} S2 accuracy {c['accuracy_inside']}/{c['of']} inside (widest [{c['accuracy_widest'][0]:+.2f}, {c['accuracy_widest'][1]:+.2f}]), all-class {f2(c['all_class_at_decision'])}; "
                 f"age effect {c['age_inside']}/{c['age_of']} inside (widest [{c['age_widest'][0]:+.2f}, {c['age_widest'][1]:+.2f}])")
    L.append(f"  age-dependent gain of the wire at {dn[j]} (true-class score per session, staggered), sessions 0..8: "
             + ' | '.join(f"{k} " + ' '.join(f"{v_:.4f}" for v_ in g_) for k, g_ in wire.items()))
    L.append(f"  largest |tile output| for weights scaled to max |w| = 1 (aihwkit out_bound 12): " + ', '.join(f"{k} {v_:.3f}" for k, v_ in zip(labels, max_out) if v_ > 0))
    L.append(f"  identity checks of the tile: {'all passed' if all(c and c['ok'] for c in checks) else 'FAILED'} (largest: half step {max(c['half_step'] for c in checks):.1e}, "
             f"superposition {max(c['superposition'] for c in checks):.1e}, loop {max(c['loop'] for c in checks):.1e})")
    for k, v_ in st.items():
        L.append(f"  {k} ({v_['role']}): {v_['cell']} against {v_['reference']}: {v_['label']}")
    txt = '\n'.join(L)
    meta = dict(dataset=args.dataset, part=args.part, cells=labels, policies=POL, metrics=list(s81.METRICS), dt_names=dn, seeds=seeds, config_sha256=cfg_hash,
                keys='<metric>[(episode,) seed, cell, policy, offset] (F is NaN on tile paths); session_gain[(episode,) seed, cell, offset, session]')
    np.savez_compressed(os.path.join(out_dir, f'e83_{args.part}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **R)
    with open(os.path.join(out_dir, f'E83_{args.part}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E83_{args.part}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.3 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
