"""E8.5: the added age effect of the tile readout of E8.3, taken apart in a factorial design (plan frozen in
e85_config.json).

E8.3 found that the readout of aihwkit's time-domain tile adds a small age effect against the quantized ideal read
(T8_tile on the CIFAR-100 standard split: 5 of 28 tests outside +-1 pp, means +0.70 to +0.73 pp) and attributed it to
the oscillator ticks by elimination (P0, P0 v0.4 and P0 noADC against Q ideal; not factorial, no episode
decomposition). E8.5 runs the full 2 x 2 x 2 design of the three factors of that readout on the tile without wire:
the tick grid (ticks), the half tick toward zero of aihwkit's rounding (trunc) and the offset of the column voltage
(v_read 0.4005 / 0.4 V), on the standard split (part S) and on the 50 random episodes of E9 (part E), with the
readings fixed in the plan (statement T10: Yates effects of the recency index, labelled against a margin).

Engine: e85_sim.simulate_factorial (the loops, streams, gains and metrics of e83_sim.simulate_ir); I take the
summaries, comparisons and the label of T8 from e83_simulation (unchanged). Before the new numbers I compute the cells
of this plan that are cells of E8.3 with the device seeds 250 and 251 and compare them bit for bit with the arrays of
E8.3 (part S: S ideal, Q ideal, P0, P0 v0.4, P0 noADC; part E: S ideal, Q ideal, P0 on episode 1).

Usage:  python run_step.py --tag S_cifar100 e85_simulation.py --dataset cifar100 --part S
        python run_step.py --tag E_cifar100_b1 e85_simulation.py --dataset cifar100 --part E --block 1/2
        python run_step.py --tag E_cifar100_b2 e85_simulation.py --dataset cifar100 --part E --block 2/2
        python run_step.py --tag E_cifar100 e85_simulation.py --dataset cifar100 --part E --merge 2
        (miniImageNet in the same way; the plan runs part E of both data sets in 2 blocks)
Outputs (results/):  e85_<part>_<dataset>_runs.npz, E85_<part>_<dataset>.json/.txt; blocks e85_E_<dataset>_block<i>of<n>.npz
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

import e85_sim as s85               # I import it first: it sets up the import paths
import e83_simulation as m83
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
FACTORS = ('T', 'R', 'V')
EFFECTS = ('T', 'R', 'V', 'TR', 'TV', 'RV', 'TRV')
KEYS = list(s81.METRICS) + ['session_gain']
T10_LABELS = ('FULL EFFECT NOT PRESENT', 'SYSTEMATIC TRUNCATION', 'TRUNCATION AND OTHER FACTORS', 'TRUNCATION; OTHER FACTORS NOT EXCLUDED',
              'NOT THE TRUNCATION', 'UNRESOLVED')


def make_cells(cfg, names):
    return [dict(label=n, **cfg['cells'][n]) for n in names]


def codes_of(cfg):
    """The -1 / +1 codes (T, R, V) of the eight cells of the design."""
    return {lab: tuple(int(x) for x in v) for lab, v in cfg['factorial']['codes'].items()}


def age_index(R, labels, cell, ref, metric):
    """[(episode,) device]: mean over the offsets of (S2 - Hs on cell) - (S2 - Hs on ref), in pp."""
    v = lambda c, p: R[metric][..., labels.index(c), POL.index(p), :] * 100
    return (v(cell, 'S2') - v(cell, 'Hs') - v(ref, 'S2') + v(ref, 'Hs')).mean(-1)


def yates(values, code):
    """Effects of a 2 x 2 x 2 design: (1/4) * sum over the eight cells of the product of the codes of the factors of
    the effect times the value of the cell (main effect = mean with the factor on minus mean with it off)."""
    out = {}
    for name in EFFECTS:
        ix = [FACTORS.index(ch) for ch in name]
        out[name] = sum(float(np.prod([code[c][i] for i in ix])) * values[c] for c in code) / 4.0
    return out


def interval(x, cfg3):
    """I use the paired interval over the devices (standard split) or the two-way interval over episodes and devices."""
    return e9s.two_way(x) if x.ndim == 2 else e8m.stat(x, cfg3)


def effect_label(t, delta, negligible=True):
    """NEGLIGIBLE: the 90 % interval inside +-delta (only where the plan allows it: on the other parts I label such an
    interval UNRESOLVED); PRESENT: otherwise, if the 95 % interval excludes 0; UNRESOLVED."""
    if t['lo90'] > -delta and t['hi90'] < delta:
        return 'NEGLIGIBLE' if negligible else 'UNRESOLVED'
    if t['lo95'] > 0 or t['hi95'] < 0:
        return 'PRESENT'
    return 'UNRESOLVED'


def t10_label(full, eff, labs, cell_labs, systematic_cells):
    """The label of T10 from the full effect (cell T1 R1 V1 against the reference, with its label), the seven effects
    and the labels of the cells in systematic_cells (T0 R0 V0, the half step alone, and T1 R0 V1, rounding to the
    nearest tick): SYSTEMATIC TRUNCATION needs both of them NEGLIGIBLE as well. With R PRESENT with the sign of F, a
    PRESENT cell counts as a PRESENT effect (an effect that the truncation does not explain: TRUNCATION AND OTHER
    FACTORS); a cell that is only UNRESOLVED gives TRUNCATION; OTHER FACTORS NOT EXCLUDED."""
    if full['label'] != 'PRESENT':
        return 'FULL EFFECT NOT PRESENT'
    others = [k for k in EFFECTS if k != 'R']
    r_same = labs['R'] == 'PRESENT' and np.sign(eff['R']['mean']) == np.sign(full['mean'])
    if r_same and all(labs[k] == 'NEGLIGIBLE' for k in others) and all(cell_labs[c] == 'NEGLIGIBLE' for c in systematic_cells):
        return 'SYSTEMATIC TRUNCATION'
    if r_same and (any(labs[k] == 'PRESENT' for k in others) or any(cell_labs[c] == 'PRESENT' for c in systematic_cells)):
        return 'TRUNCATION AND OTHER FACTORS'
    if r_same:
        return 'TRUNCATION; OTHER FACTORS NOT EXCLUDED'
    if labs['R'] == 'NEGLIGIBLE':
        return 'NOT THE TRUNCATION'
    return 'UNRESOLVED'


def factorial_readings(R, labels, cfg, cfg3, part):
    """Statement T10 and the reported decomposition: the age index of every cell of the design against the reference
    with its label, for the primary metric and every Q1 metric; the Yates effects with their intervals and labels
    (NEGLIGIBLE only on the parts listed in factorial.negligible_parts, for the effects and the cells alike)."""
    F = cfg['factorial']
    code, ref, delta = codes_of(cfg), F['reference'], float(F['margin_pp'])
    neg = part in F['negligible_parts']
    out = {}
    for metric in r3.Q1_METRICS:
        vals = {c: age_index(R, labels, c, ref, metric) for c in code}
        cell_iv = {c: interval(vals[c], cfg3) for c in code}
        eff = {k: interval(x, cfg3) for k, x in yates(vals, code).items()}
        labs = {k: effect_label(t, delta, neg) for k, t in eff.items()}
        cell_labs = {c: effect_label(t, delta, neg) for c, t in cell_iv.items()}
        full_cell = F['full_cell']
        full = dict(cell_iv[full_cell], label=effect_label(cell_iv[full_cell], delta, neg))
        o = dict(cells=cell_iv, cell_labels=cell_labs, effects=eff, effect_labels=labs, full=full,
                 share_of_full={c: (float(cell_iv[c]['mean'] / full['mean']) if full['label'] == 'PRESENT' else None) for c in F['share_cells']})
        if metric == F['primary_metric']:
            o['T10'] = t10_label(full, eff, labs, cell_labs, F['systematic_cells'])
            assert o['T10'] in T10_LABELS
        out[metric] = o
    return out


def regression(cfg, cfg83, part, dataset, fhash, feat, novel, cfg9, model, wt, dts, rep, results_dir):
    """I compute the cells of this plan that are cells of E8.3 with the device seeds of the regression and compare them
    with the arrays of E8.3 (six metrics of every policy and offset, the session gain), bit for bit."""
    R = cfg['depends_on']['regression'][part]
    z = np.load(os.path.join(results_dir, R['file'].format(dataset=dataset)))
    m = json.loads(str(z['meta_json']))
    rec = e3sim.load_json(os.path.join(results_dir, R['record'].format(dataset=dataset)))
    if m['config_sha256'] != cfg['depends_on']['e83_config_sha256'] or rec['config_sha256'] != m['config_sha256'] or rec['features_sha256'] != fhash:
        raise SystemExit('the E8.3 result files do not belong to the frozen E8.3 plan or to these features: stop')
    pairs = R['cells']
    cells = make_cells(cfg, [a for a, _ in pairs])
    if part == 'S':
        task = e33s.build_task_general(feat, rep, 60, 5)
    else:
        fe, _ = e9s.episode_features(feat, novel, R['episode'], cfg9['common']['episode_base_seed'])
        task = e9s.build_task(fe, rep)
    r = s85.simulate_factorial(task, model, R['seeds'], wt, dts, cells, checks=False)
    idx = [m['cells'].index(b) for _, b in pairs]
    rows = [m['seeds'].index(s) for s in R['seeds']]
    if part == 'S':
        stored = lambda k: z[k][rows][:, idx]
    else:
        ei = cfg83['parts']['E']['episodes'].index(R['episode'])            # I index the arrays of E8.3 in the order of its episodes
        stored = lambda k: z[k][ei][rows][:, idx]
    bad = [k for k in KEYS if not np.array_equal(r[k], stored(k), equal_nan=True)]
    return dict(ok=not bad, mismatching=bad, cells=pairs, seeds=R['seeds'], episode=R.get('episode'))


def run_part(cfg, part, feat, novel, cfg9, model, wt, dts, rep, seeds, episodes, log):
    """Arrays of the cells of the part: [device, cell, policy, offset] (S) or [episode, device, cell, policy, offset] (E)."""
    PP = cfg['parts'][part]
    cells = make_cells(cfg, PP['cells'])
    if part == 'S':
        res = s85.simulate_factorial(e33s.build_task_general(feat, rep, 60, 5), model, seeds, wt, dts, cells, log=log)
        return {k: res[k] for k in KEYS}, [res['checks']], res['max_out']
    runs, checks, max_out = [], [], np.zeros(len(cells))
    t0 = time.time()
    for e in episodes:
        fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
        r = s85.simulate_factorial(e9s.build_task(fe, rep), model, seeds, wt, dts, cells)
        runs.append({k: r[k] for k in KEYS})
        checks.append(r['checks'])
        max_out = np.maximum(max_out, r['max_out'])
        if e % 10 == 0:
            log(f'  episode {e}: done ({time.time() - t0:.0f} s)')
    return {k: np.stack([x[k] for x in runs]) for k in KEYS}, checks, max_out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['S', 'E'])
    ap.add_argument('--block', default=None, help='part E: i/n, run the episodes e with (e - 1) %% n == i - 1 and save them')
    ap.add_argument('--merge', type=int, default=None, help='part E: n, put the n blocks together and write the outputs')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (uses the code-test device seeds)')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    if (args.block or args.merge) and args.part != 'E':
        raise SystemExit('blocks are for part E only')
    if args.block and args.merge:
        raise SystemExit('give --block or --merge, not both')
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e85_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    cfg81 = e3sim.load_json(os.path.join(HERE, 'e81_config.json'))
    cfg83 = e3sim.load_json(os.path.join(HERE, 'e83_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e85_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e81', cfg81), ('e83', cfg83), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e85_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e85_config.json: {pin}: stop')
    if (s85.ADC_FREQUENCY, s85.V_READ_DEFAULT) != (float(cfg['common']['adc_frequency_ghz']), float(cfg['common']['v_read_default'])):
        raise SystemExit('the constants of e83_irdrop.py are not those of the plan: stop')
    test = args.synthetic is not None
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    novel = None
    if args.part == 'E':
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][args.dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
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
    seeds = [int(s) for s in (cfg['common']['seeds_code_test'] if test else cfg['common']['seeds'])]
    PP = cfg['parts'][args.part]
    labels = list(PP['cells'])
    final = os.path.join(out_dir, f'e85_{args.part}_{args.dataset}_runs{sfx}.npz')
    block_file = lambda i, n: os.path.join(out_dir, f'e85_E_{args.dataset}_block{i}of{n}{sfx}.npz')
    if not test and not args.block and os.path.exists(final):
        raise SystemExit('this run has already written its results: it is not run again: stop')
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part, code_test=test, seeds=seeds)
    if not test:
        reg = regression(cfg, cfg83, args.part, args.dataset, fhash, feat, novel, cfg9, model, wt, dts, rep, os.path.join(HERE, 'results'))
        record['regression'] = reg
        say(f"regression (cells of E8.3 {[b for _, b in reg['cells']]}, device seeds {reg['seeds']}{', episode ' + str(reg['episode']) if reg['episode'] else ''}): "
            + ('IDENTICAL' if reg['ok'] else 'DIFFERENT ' + str(reg['mismatching'])))
        if not reg['ok']:
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E85_{args.part}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('E8.5 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    episodes = list(PP.get('episodes', []))
    if args.block:
        i, n = (int(x) for x in args.block.split('/'))
        if not 1 <= i <= n <= len(episodes):
            raise SystemExit('--block i/n needs 1 <= i <= n <= number of episodes')
        if os.path.exists(final):
            raise SystemExit('part E has already written its final results: no block is run again: stop')
        if os.path.exists(block_file(i, n)):
            raise SystemExit(f'block {i} of {n} has already written its results: it is not run again: stop')
        mine = [e for e in episodes if (e - 1) % n == i - 1]
        R, checks, max_out = run_part(cfg, 'E', feat, novel, cfg9, model, wt, dts, rep, seeds, mine, say)
        meta = dict(config_sha256=cfg_hash, features_sha256=fhash, block=[i, n], episodes=mine, seeds=seeds, cells=labels, checks=checks,
                    max_out=max_out.tolist(), wall_time_s=time.time() - t_all, regression=record.get('regression'))
        np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(meta)), **R)
        say(f'E8.5 part E, block {i} of {n} ({len(mine)} episodes) written ({time.time() - t_all:.0f} s).')
        return dict(valid=True)
    if args.merge:
        n = args.merge
        parts = [np.load(block_file(i, n)) for i in range(1, n + 1)]
        metas = [json.loads(str(p['meta_json'])) for p in parts]
        for i, mz in enumerate(metas, 1):
            want = [e for e in episodes if (e - 1) % n == i - 1]
            if (mz['config_sha256'], mz['features_sha256'], mz['block'], mz['episodes'], mz['seeds'], mz['cells']) != (cfg_hash, fhash, [i, n], want, seeds, labels):
                raise SystemExit(f'block {i} was not written under this plan, features, episodes, device seeds and cells: stop')
            if not test and not (mz['regression'] and mz['regression']['ok']):
                raise SystemExit(f'block {i} has no passed regression: stop')
        pos = {e: (b, metas[b]['episodes'].index(e)) for b in range(n) for e in metas[b]['episodes']}
        R = {k: np.stack([parts[pos[e][0]][k][pos[e][1]] for e in episodes]) for k in KEYS}
        checks = [c for mz in metas for c in mz['checks']]
        max_out = np.max([mz['max_out'] for mz in metas], axis=0)
        record['run_in_blocks'] = dict(n=n, wall_time_s=[mz['wall_time_s'] for mz in metas],
                                       block_files_sha256=[hashlib.sha256(open(block_file(i, n), 'rb').read()).hexdigest() for i in range(1, n + 1)])
    else:
        R, checks, max_out = run_part(cfg, args.part, feat, novel, cfg9, model, wt, dts, rep, seeds, episodes, say)
        max_out = np.asarray(max_out)
    if not all(c and c['ok'] for c in checks):
        raise SystemExit('identity checks of the tile failed: stop')
    # I take the summaries and comparisons of E8.3, the label of T8 of every cell against the reference, statement T10
    ref = cfg['factorial']['reference']
    thr = cfg3['parts']['S']['removal_threshold']
    S = {lab: m83.summary(R, labels, lab, cfg3, dn, j) for lab in labels}
    pairs = [[c, ref] for c in cfg['factorial']['codes']] + [p for p in cfg['comparisons'] if p[0] in labels and p[1] in labels]
    comps = {f'{a} vs {b}': m83.compare(R, labels, a, b, cfg3, dn, j) for a, b in pairs}
    t8 = {c: m83.t8_label(S, comps[f'{c} vs {ref}'], c, thr) for c in cfg['factorial']['codes']}
    FR = factorial_readings(R, labels, cfg, cfg3, args.part)
    prim = cfg['factorial']['primary_metric']
    role = 'reported with the rule, code test' if test else 'statement'
    sg = R['session_gain']
    ax = tuple(range(sg.ndim - 3))
    gains = {lab: np.nanmean(sg[..., i, j, :], axis=ax).tolist() for i, lab in enumerate(labels)}
    record.update(cells=S, comparisons=comps, labels_T8_rule_against_reference=t8, factorial=FR, T10=dict(label=FR[prim]['T10'], role=role, metric=prim),
                  session_gain_at_decision=gains, identity_checks=checks, largest_normalized_output=dict(zip(labels, max_out.tolist())), valid=True, problem=None)
    f2 = lambda t: f"{t['mean']:+.2f} [{t['lo95']:+.2f}, {t['hi95']:+.2f}]"
    f3 = lambda t: f"{t['mean']:+.3f} (90 % [{t['lo90']:+.3f}, {t['hi90']:+.3f}], 95 % [{t['lo95']:+.3f}, {t['hi95']:+.3f}])"
    L = [f'E8.5 {args.dataset}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
         f"{rep} + {mod}, device seeds {seeds[0]}-{seeds[-1]}" + (f", episodes {episodes[0]}-{episodes[-1]} (two-way intervals)" if args.part == 'E' else ', standard split (paired intervals)')
         + f'; tile without wire, readout factors T (ticks), R (half tick toward zero), V (v_read 0.4005 V); reference {ref}; exact calibration reads', '']
    for k, y in S.items():
        L.append(f"  {k:10s} bias {f2(y['bias'])} | S2 removal {y['removal_S2'] * 100:.1f} %, S2 - Hs {y['S2_inside']} of 28 inside | at {dn[j]} S2 all / base / newest "
                 f"{y['levels']['S2']['acc_all']:.2f} / {y['levels']['S2']['acc_base']:.2f} / {y['levels']['S2']['newest']:.2f}")
    for k, c in comps.items():
        L.append(f"  {k:24s} S2 accuracy {c['accuracy_inside']}/{c['of']} inside (widest [{c['accuracy_widest'][0]:+.2f}, {c['accuracy_widest'][1]:+.2f}]), all-class {f2(c['all_class_at_decision'])}; "
                 f"age effect {c['age_inside']}/{c['age_of']} inside (widest [{c['age_widest'][0]:+.2f}, {c['age_widest'][1]:+.2f}])")
    L.append(f'  rule of T8 against {ref} (reported): ' + '; '.join(f'{c}: {v}' for c, v in t8.items()))
    P = FR[prim]
    L.append(f"  age index ({prim}: mean over the 7 offsets of (S2 - Hs) - (S2 - Hs of {ref}), pp) per cell: " + '; '.join(f"{c} {f2(t)}" for c, t in P['cells'].items()))
    L.append(f"  Yates effects of the {prim} index (margin {cfg['factorial']['margin_pp']:g} pp; NEGLIGIBLE {'possible' if args.part in cfg['factorial']['negligible_parts'] else 'not assigned'} on part {args.part}): "
             + '; '.join(f"{k} {f3(P['effects'][k])} {P['effect_labels'][k]}" for k in EFFECTS))
    L.append(f"  T10 ({role}): {P['T10']} | full effect F = {cfg['factorial']['full_cell']} {f3(P['full'])} {P['full']['label']} | "
             + '; '.join(f"{c} {f3(P['cells'][c])} {P['cell_labels'][c]}" for c in cfg['factorial']['systematic_cells']) + ' | share of the full effect: '
             + ', '.join(f"{c} {v * 100:.0f} %" if v is not None else f'{c} n/a' for c, v in P['share_of_full'].items()))
    for metric in r3.Q1_METRICS:
        if metric != prim:
            Q_ = FR[metric]
            L.append(f"  (reported) {metric} index: full {f2(Q_['full'])}; effects " + ', '.join(f"{k} {Q_['effects'][k]['mean']:+.3f} {Q_['effect_labels'][k]}" for k in EFFECTS))
    L.append('  largest |tile output| for weights scaled to max |w| = 1 (aihwkit out_bound 12): ' + ', '.join(f"{k} {v_:.3f}" for k, v_ in zip(labels, max_out.tolist()) if v_ > 0))
    dc = [c['decomposition'] for c in checks]
    L.append(f"  identity checks of the tile: {'all passed' if all(c['ok'] for c in checks) else 'FAILED'} (largest: half step {max(c['half_step'] for c in checks):.1e}, "
             f"superposition {max(c['superposition'] for c in checks):.1e}, loop {max(c['loop'] for c in checks):.1e}); rounding toward zero = nearest tick after half a tick toward zero: "
             f"{sum(c['differing'] for c in dc)} of {sum(c['n'] for c in dc)} currents differ (ties), largest {max(c['largest_ticks'] for c in dc):.0f} tick; currents of zero "
             f"{sum(c['zero'] for c in dc)}, nonzero below one tick {sum(c['below_one_tick'] for c in dc)} ({100.0 * sum(c['below_one_tick'] for c in dc) / max(1, sum(c['n'] for c in dc)):.2f} %; "
             f"there the half-tick shift alone is not the expected error of the truncation)")
    txt = '\n'.join(L)
    meta = dict(dataset=args.dataset, part=args.part, cells=labels, policies=POL, metrics=list(s81.METRICS), dt_names=dn, seeds=seeds, episodes=episodes or None,
                config_sha256=cfg_hash, features_sha256=fhash,
                keys='<metric>[(episode,) seed, cell, policy, offset] (F is NaN on tile paths); session_gain[(episode,) seed, cell, offset, session]')
    np.savez_compressed(final, meta_json=json.dumps(meta), **R)
    with open(os.path.join(out_dir, f'E85_{args.part}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E85_{args.part}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.5 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
