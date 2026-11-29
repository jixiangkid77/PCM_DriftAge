"""E8.1: what E8 left open on the peripheral circuits (plan frozen in e81_config.json).

Parts (device seeds 50-59, CL2N with both device models, CIFAR-100 and miniImageNet, after the last write):
  R  input range of converter B: 1.5 to 12 standard deviations with the output range matched to it, per-query
     scaling (Bmax), and clipping alone                                              (primary setting)
  M  static offset and gain error of every column of the score-path converter (paths M8 and A)   (primary setting)
  C  calibration reads around the threshold found in E8 (8, 9, 10 bits; the inference converter behind a gain
     of 12, with offsets; static offsets at 10 bits), judged with a two-sided criterion
  E  ideal, A and B on the 50 random episodes of E9 and two reads on the first 10 (primary setting), two-way
     intervals; the statement about a converter is made on its paired difference to the ideal path
Statements T1-T4 are fixed in the plan and evaluated on the primary setting; everything else is descriptive.
Before the new numbers: device seeds 40 and 41 must reproduce four cells of E8 bit for bit.

Usage:  python run_step.py --tag cells_cifar100 e81_simulation.py --dataset cifar100 --part cells
        python run_step.py --tag episodes_cifar100 e81_simulation.py --dataset cifar100 --part episodes
        (the same with mini_imagenet)
Outputs (results/):  e81_<part>_<dataset>_runs.npz, E81_<part>_<dataset>.json, E81_<part>_<dataset>.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e81_sim as s81               # first: it sets up the import paths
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
MET4 = ('acc_base', 'acc_novel', 'acc_all', 'newest')


def make_cells(cfg, setting_index=0):
    """Cells of one setting. Parts R and M are run on the primary setting only."""
    P = cfg['parts']
    cells = [dict(label=f'S {s}', part='S', score=s, cal='exact', ref=f'S {s}') for s in ('ideal', 'A', 'B', 'M8')]
    if setting_index == 0:
        cells += [dict(label=f'R B {k:g} sd', part='R', score='B', cal='exact', in_k=float(k), out_match=True, ref='S ideal') for k in P['R']['in_k']]
        cells += [dict(label='R Bmax', part='R', score='Bmax', cal='exact', ref='S ideal'),
                  dict(label=f"R clip {P['R']['clip_k']:g} sd", part='R', score='ideal', cal='exact', clip_k=P['R']['clip_k'], ref='S ideal')]
        for path in P['M']['score_paths']:
            cells += [dict(label=f'M {path} off {o:g}', part='M', score=path, cal='exact', col_off=o, ref=f'S {path}') for o in P['M']['col_off_steps']]
            cells += [dict(label=f'M {path} gain {g:g}', part='M', score=path, cal='exact', col_gain=g, ref=f'S {path}') for g in P['M']['col_gain_sd']]
            o, g = P['M']['both']
            cells += [dict(label=f'M {path} off {o:g} gain {g:g}', part='M', score=path, cal='exact', col_off=o, col_gain=g, ref=f'S {path}')]
    cells += [dict(label=f'C ideal {c}', part='C', score='ideal', cal=c, ref='S ideal') for c in P['C']['cal_reads']]
    cells += [dict(label=f'C A {c}', part='C', score='A', cal=c, ref='S A') for c in P['C']['cal_reads_with_score_A']]
    return cells


def against_reference(res, labels, label, ref, a, b, metrics, cfg3, margin):
    """Paired tests over the devices of (a - b in the cell) - (a - b in its reference cell), b may be None; every
    metric at every offset. Returns the tests and how many 90 % intervals lie inside +-margin."""
    ci, c0 = labels.index(label), labels.index(ref)
    v = lambda c, p, m: res[m][:, c, POL.index(p), :] * 100
    tests = []
    for m in metrics:
        d = v(ci, a, m) - v(c0, a, m) - ((v(ci, b, m) - v(c0, b, m)) if b else 0.0)
        tests += [dict(metric=m, offset=jj, **e8m.stat(d[:, jj], cfg3)) for jj in range(d.shape[1])]
    worst = max(tests, key=lambda t: max(abs(t['lo90']), abs(t['hi90'])))
    return dict(intervals_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in tests)), of=len(tests),
                widest_interval=[worst['lo90'], worst['hi90']], widest_at=f"{worst['metric']} offset {worst['offset']}",
                not_worse=bool(all(t['lo90'] > -margin for t in tests)))


def device_spread(res, labels, label, ref, j):
    """S2 of the cell minus S2 of its reference cell at the decision offset, device by device (pp)."""
    ci, c0, pi = labels.index(label), labels.index(ref), POL.index('S2')
    out = {}
    for m in MET4:
        d = (res[m][:, ci, pi, j] - res[m][:, c0, pi, j]) * 100
        out[m] = dict(mean=float(d.mean()), sd=float(d.std(ddof=1)), min=float(d.min()), max=float(d.max()))
    return out


def statements(D, res, cells, cfg, cfg3, j):
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    P = cfg['parts']
    labels = [c['label'] for c in cells]
    ref_of = {c['label']: c['ref'] for c in cells}

    def judge(label):
        acc = against_reference(res, labels, label, ref_of[label], 'S2', None, MET4, cfg3, margin)
        age = against_reference(res, labels, label, ref_of[label], 'S2', 'Hs', r3.Q1_METRICS, cfg3, margin)
        hs = against_reference(res, labels, label, ref_of[label], 'Hs', None, MET4, cfg3, margin)
        rem = bool(D[label]['removal_S2'] >= thr)
        return dict(S2_accuracy=acc, control_accuracy=hs, age_effect=age, removal=D[label]['removal_S2'], removal_ok=rem,
                    devices=device_spread(res, labels, label, ref_of[label], j),
                    accuracy_ok=bool(acc['intervals_inside'] == acc['of']), age_ok=bool(age['intervals_inside'] == age['of'] and rem),
                    one_sided_E8=bool(acc['not_worse'] and rem and D[label]['S2_tests_inside'] >= D[ref_of[label]]['S2_tests_inside']))

    T1 = {}
    for c in cells:
        if c['part'] == 'C' and c['score'] == 'ideal':
            x = judge(c['label'])
            x['ok'] = bool(x['accuracy_ok'] and x['age_ok'])
            lab_a = f"C A {c['cal']}"
            if lab_a in D:
                x['with_score_A'] = judge(lab_a)
                x['with_score_A']['ok'] = bool(x['with_score_A']['accuracy_ok'] and x['with_score_A']['age_ok'])
            else:
                x['with_score_A'] = None
            x['adequate'] = bool(x['ok'] and (x['with_score_A'] is None or x['with_score_A']['ok']))
            T1[c['cal']] = x
    smallest = {}
    for n in ('0', '0.5', '1'):
        ok_b = None
        for b in (10, 9, 8):
            better = [f'dev_{bb}_{nn}' for bb in (8, 9, 10) if bb >= b for nn in ('0', '0.5', '1') if float(nn) <= float(n)]
            if all(T1[k]['adequate'] for k in better):
                ok_b = b
            else:
                break
        smallest[n] = ok_b
    g12 = P['C']['gain_12_read']
    g12_off = {k: T1[k]['adequate'] for k in T1 if k.startswith(g12 + '_o')}
    out = dict(T1=dict(by_read=T1, adequate_reads=[k for k, x in T1.items() if x['adequate']], smallest_adequate_bits_by_noise=smallest,
                       gain_12_read=dict(adequate_without_offset=bool(T1[g12]['adequate']), with_offset=g12_off)))
    if any(c['part'] == 'R' for c in cells):
        T2 = {}
        for c in cells:
            if c['part'] == 'R' or c['label'] == 'S B':
                d = D[c['label']]
                present = bool(d['bias']['present'])
                T2[c['label']] = dict(bias=d['bias']['mean'], lo95=d['bias']['lo95'], hi95=d['bias']['hi95'], removal=d['removal_S2'],
                                      output_clipped=d['clipped_fraction'], counts=c.get('clip_k') is None,
                                      outcome=('PRESENT AND REMOVED' if d['removal_S2'] >= thr else 'PRESENT AND NOT REMOVED') if present
                                      else ('BELOW 2 PP, ABOVE 0' if d['bias']['lo95'] > 0 else 'BELOW 2 PP'))
        out['T2'] = dict(by_cell=T2, not_removed=[k for k, x in T2.items() if x['counts'] and x['outcome'] == 'PRESENT AND NOT REMOVED'],
                         below_2pp=[k for k, x in T2.items() if x['counts'] and x['outcome'].startswith('BELOW')])
        T3 = {}
        for path in P['M']['score_paths']:
            by = {}
            for c in cells:
                if c['part'] == 'M' and c['score'] == path:
                    x = judge(c['label'])
                    x['bias'] = D[c['label']]['bias']['mean']
                    x['single_chip_ok'] = bool(x['accuracy_ok'] and x['devices']['newest']['sd'] <= P['M']['single_chip_newest_sd_pp'])
                    by[c['label']] = x

            def largest(kind, levels, key):
                best = 0.0
                for v in levels:
                    if by[f'M {path} {kind} {v:g}'][key]:
                        best = v
                    else:
                        break
                return best
            T3[path] = dict(by_cell=by,
                            removal_unaffected_up_to=dict(offset_steps=largest('off', P['M']['col_off_steps'], 'age_ok'), gain_sd=largest('gain', P['M']['col_gain_sd'], 'age_ok')),
                            no_trimming_needed_up_to=dict(offset_steps=largest('off', P['M']['col_off_steps'], 'single_chip_ok'),
                                                          gain_sd=largest('gain', P['M']['col_gain_sd'], 'single_chip_ok')))
        out['T3'] = T3
    return out


def realization_spread(res, cells, j):
    """S2 with a calibration read minus S2 with exact reads on the same device, for every single noise stream."""
    labels = [c['label'] for c in cells]
    out = {}
    for ci, c in enumerate(cells):
        if c['part'] != 'C':
            continue
        ps = res['per_stream'][:, ci, :, j, :] * 100
        ps0 = res['per_stream'][:, labels.index(c['ref']), :, j, :] * 100
        ps0 = np.where(np.isnan(ps0), ps0[:, :1], ps0)                      # a noise-free reference has one pass
        dd = (ps - ps0).reshape(-1, 3)
        out[c['label']] = dict(n=int(len(dd)), newest_beyond_1pp=float((np.abs(dd[:, 2]) > 1.0).mean()), newest_min=float(dd[:, 2].min()),
                               newest_max=float(dd[:, 2].max()), base_min=float(dd[:, 1].min()), base_max=float(dd[:, 1].max()),
                               all_min=float(dd[:, 0].min()), all_max=float(dd[:, 0].max()))
    return out


def weights_in_steps(task):
    """Size of the programmed weights in steps of an 8-bit read whose range is one full-scale weight (from the targets)."""
    P, sess = task['P'], task['sess']
    w = np.abs(P / np.abs(P[sess == 0]).max()) * 127.0
    return dict(mean_base=float(w[sess == 0].mean()), median_base=float(np.median(w[sess == 0])),
                mean_novel=float(w[sess > 0].mean()), median_novel=float(np.median(w[sess > 0])))


def episodes_part(feat, novel, cfg, cfg3, cfg9, model, wt, dts, dn, j, in_std, log):
    """Part E. Returns the description, the statement T4 and the arrays [episode, device, cell, policy, offset]."""
    PE = cfg['parts']['E']
    all_cells = {c['label']: c for c in make_cells(cfg)}
    conv, reads = [all_cells[k] for k in PE['cells']], [all_cells[k] for k in PE['read_cells']]
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    R, RR = None, None
    for ei, e in enumerate(PE['episodes']):
        cells = conv + (reads if e in PE['read_episodes'] else [])
        fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
        res, _ = s81.simulate_periph81(e9s.build_task(fe, PE['representation']), model, cfg['common']['seeds'], wt, dts, cells,
                                       n_streams=PE['n_streams'], in_std=in_std)
        if R is None:
            shp = res[s81.METRICS[0]].shape
            R = {m: np.full((len(PE['episodes']), shp[0], len(conv)) + shp[2:], np.nan) for m in s81.METRICS}
            RR = {m: np.full((len(PE['read_episodes']), shp[0], len(reads) + 1) + shp[2:], np.nan) for m in s81.METRICS}
        for m in s81.METRICS:
            R[m][ei] = res[m][:, :len(conv)]
            if e in PE['read_episodes']:
                ri = PE['read_episodes'].index(e)
                RR[m][ri, :, 0] = res[m][:, 0]                                 # S ideal: the reference of the reads
                RR[m][ri, :, 1:] = res[m][:, len(conv):]
        log(f'  episode {e}: done')
    labels = [c['label'] for c in conv]
    v = lambda lab, p, m: R[m][:, :, labels.index(lab), POL.index(p), :] * 100          # [episode, device, offset]
    out = {}
    for lab in labels:
        bias = (v(lab, 'H', 'acc_base') - v(lab, 'S1', 'acc_base'))[:, :, j]
        b = e9s.two_way(bias)
        r1 = max(abs(e9s.two_way((v(lab, 'S1', m) - v(lab, 'H', m))[:, :, jj])['mean']) for m in r3.Q1_METRICS for jj in range(len(dn)))
        t2 = [e9s.two_way((v(lab, 'S2', m) - v(lab, 'Hs', m))[:, :, jj]) for m in r3.Q1_METRICS for jj in range(len(dn))]
        r2 = max(abs(t['mean']) for t in t2)
        out[lab] = dict(bias=b, present=bool(b['lo95'] > PE['threshold_pp']), removal_S2=float(1 - r2 / r1), removal_ok=bool(1 - r2 / r1 >= thr),
                        S2_intervals_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in t2)),
                        newest_S2_minus_Hs=e9s.two_way((v(lab, 'S2', 'newest') - v(lab, 'Hs', 'newest'))[:, :, j]))
        if lab != 'S ideal':
            ideal = (v('S ideal', 'H', 'acc_base') - v('S ideal', 'S1', 'acc_base'))[:, :, j]
            out[lab]['bias_minus_ideal'] = e9s.two_way(bias - ideal)
    T4 = dict(ideal_present=bool(out['S ideal']['present']), by_converter={})
    for lab in labels[1:]:
        d = out[lab]
        if not out['S ideal']['present']:
            lbl = 'NOT EVALUATED'
        elif d['present']:
            lbl = 'PERSISTS' + (' AND IS REMOVED' if d['removal_ok'] else ', NOT REMOVED')
        elif d['bias_minus_ideal']['hi95'] < 0:
            lbl = 'DOES NOT PERSIST'
        else:
            lbl = 'INCONCLUSIVE'
        T4['by_converter'][lab] = lbl
    rl = ['S ideal'] + [c['label'] for c in reads]
    w = lambda lab, m: RR[m][:, :, rl.index(lab), POL.index('S2'), :] * 100
    for lab in rl[1:]:
        tests = [e9s.two_way((w(lab, m) - w('S ideal', m))[:, :, jj]) for m in MET4 for jj in range(len(dn))]
        out[lab] = dict(intervals_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in tests)), of=len(tests),
                        newest_1h=e9s.two_way((w(lab, 'newest') - w('S ideal', 'newest'))[:, :, j]),
                        all_1h=e9s.two_way((w(lab, 'acc_all') - w('S ideal', 'acc_all'))[:, :, j]))
    T4['reads_all_intervals_inside'] = {lab: bool(out[lab]['intervals_inside'] == out[lab]['of']) for lab in rl[1:]}
    arrays = {f'E_{m}': R[m] for m in s81.METRICS}
    arrays.update({f'Eread_{m}': RR[m] for m in s81.METRICS})
    return out, T4, arrays, labels, rl


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['cells', 'episodes'], help='cells: parts R, M, C on the standard split; episodes: part E')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e81_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    cfg8 = e3sim.load_json(os.path.join(HERE, 'e8_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e81_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e8', cfg8), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e81_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e81_config.json (LF-normalized SHA-256): {pin}: stop')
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
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part, code_test=test)
    tasks = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep, _ in C['settings']}
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    in_std = {rep: e8m.input_range(feat, rep) / 3.0 for rep, _ in C['settings']}
    assert all(3.0 * in_std[rep] == e8m.input_range(feat, rep) for rep in in_std), 'input range differs from E8'
    record['input_sd'] = in_std
    if not test:
        z8 = np.load(os.path.join(HERE, 'results', f'e8_{args.dataset}_runs.npz'))
        m8 = json.loads(str(z8['meta_json']))
        reg_cells = [dict(label='S ideal', score='ideal', cal='exact'), dict(label='S A', score='A', cal='exact'),
                     dict(label='S B', score='B', cal='exact'), dict(label='C ideal dev_8_0.5', score='ideal', cal='dev_8_0.5')]
        reg = {}
        for rep, mod in C['settings']:
            r, ge = s81.simulate_periph81(tasks[rep], model_of(mod), C['seeds_regression'], wt, dts, reg_cells, n_streams=cfg8['common']['n_streams'], in_std=in_std[rep])
            idx = [m8['cells'].index(c['label']) for c in reg_cells]
            rows = [m8['seeds'].index(s) for s in C['seeds_regression']]
            bad = [m for m in s81.METRICS if not np.array_equal(r[m], z8[f'{rep}_{mod}_{m}'][rows][:, idx])]
            if not np.array_equal(ge, z8[f'{rep}_{mod}_gain_err'][rows][:, idx]):
                bad.append('gain_err')
            reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        say(f"regression (four cells of E8, device seeds {C['seeds_regression']}): "
            + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E81_{args.part}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE8.1 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    arrays = {}
    text = [f'E8.1 {args.dataset}, {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}; intervals over the devices (part E: over episodes and devices).', '']
    meta = dict(dataset=args.dataset, part=args.part, policies=POL, metrics=list(s81.METRICS), dt_names=dn, seeds=C['seeds'], config_sha256=cfg_hash, features_sha256=fhash)
    if args.part == 'cells':
        settings = {}
        for si_, (rep, mod) in enumerate(C['settings']):
            t0 = time.time()
            cells = make_cells(cfg, si_)
            labels = [c['label'] for c in cells]
            res, ge = s81.simulate_periph81(tasks[rep], model_of(mod), C['seeds'], wt, dts, cells, n_streams=C['n_streams'], in_std=in_std[rep])
            D = e8m.describe(res, ge, cells, cfg3, dn, j_dec)
            for m in list(s81.METRICS) + ['per_stream', 'clip']:
                arrays[f'{rep}_{mod}_{m}'] = res[m]
            arrays[f'{rep}_{mod}_gain_err'] = ge
            sr = realization_spread(res, cells, j_dec)
            s = dict(representation=rep, device_model=mod, primary=si_ == 0, cell_labels=labels, cells=D, single_realizations=sr,
                     weights_in_8_bit_steps=weights_in_steps(tasks[rep]),
                     inputs_clipped_fraction={f'{k:g}': float((np.abs(tasks[rep]['Q']) > k * in_std[rep]).mean()) for k in [3] + list(cfg['parts']['R']['in_k'])})
            text.append(e8m.text_block(f'[{rep} + {mod}]', D, dn[j_dec])
                        + '\n  (the per-realization columns subtract one stream of the reference; for cells on a converter score path read the table of single noise streams instead)')
            text.append('  single noise streams, S2 with the read minus S2 with exact reads at ' + dn[j_dec] + ' (newest session: share beyond +-1 pp, min, max | base min, max):\n'
                        + '\n'.join(f"    {k:26s} {x['newest_beyond_1pp'] * 100:5.1f} %  {x['newest_min']:+6.2f} {x['newest_max']:+6.2f} | {x['base_min']:+6.2f} {x['base_max']:+6.2f}" for k, x in sr.items()))
            if not test or os.environ.get('E81_TEST_STATEMENTS'):
                st = statements(D, res, cells, cfg, cfg3, j_dec)
                st['counts'] = bool(si_ == 0 and not test)
                s['statements'] = st
                text.append(statement_text(st, si_ == 0))
            settings[f'{rep}_{mod}'] = s
            say(f'{rep} + {mod}: done ({time.time() - t0:.0f} s)')
        record['settings'] = settings
        meta['keys'] = '<repr>_<model>_<metric>[seed, cell, policy, offset] (cell labels of each setting in the summary); _gain_err[seed, cell, offset, session]'
        meta['cells'] = {k: v['cell_labels'] for k, v in settings.items()}
    else:
        PE = cfg['parts']['E']
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
        E, T4, arrays, lab_e, lab_r = episodes_part(feat, novel, cfg, cfg3, cfg9, model_of(PE['device_model']), wt, dts, dn, j_dec, in_std[PE['representation']], say)
        record['episodes'] = dict(cells=E, labels=lab_e, read_labels=lab_r)
        L = [f"[E] {PE['representation']} + {PE['device_model']}, random episodes {PE['episodes'][0]}-{PE['episodes'][-1]} of E9 (reads: {PE['read_episodes'][0]}-{PE['read_episodes'][-1]}), "
             f"{PE['n_streams']} noise stream, two-way intervals over episodes and devices"]
        for k in lab_e:
            b, n = E[k]['bias'], E[k]['newest_S2_minus_Hs']
            L.append(f"  {k:22s} bias at {dn[j_dec]} {b['mean']:+.2f} [{b['lo95']:+.2f}, {b['hi95']:+.2f}] (episode means {b['episode_means']['min']:+.2f} to {b['episode_means']['max']:+.2f})"
                     + (f", minus ideal {E[k]['bias_minus_ideal']['mean']:+.2f} [{E[k]['bias_minus_ideal']['lo95']:+.2f}, {E[k]['bias_minus_ideal']['hi95']:+.2f}]" if k != 'S ideal' else '')
                     + f" | S2 removal {E[k]['removal_S2'] * 100:.1f} %, intervals inside {E[k]['S2_intervals_inside']} of 28, newest S2 - Hs {n['mean']:+.2f} [{n['lo90']:+.2f}, {n['hi90']:+.2f}]")
        for k in lab_r[1:]:
            n, a = E[k]['newest_1h'], E[k]['all_1h']
            L.append(f"  {k:22s} S2 with the read minus S2 with exact reads: intervals inside +-1 pp {E[k]['intervals_inside']} of {E[k]['of']}"
                     f" | newest {n['mean']:+.2f} [{n['lo90']:+.2f}, {n['hi90']:+.2f}], all-class {a['mean']:+.2f} [{a['lo90']:+.2f}, {a['hi90']:+.2f}]")
        if not test:
            record['episodes']['T4'] = T4
            L.append(f"  T4 bias on average over the episodes under the converters: {T4['by_converter']} (ideal on these devices present: {T4['ideal_present']})"
                     f" | reads with all intervals inside: {T4['reads_all_intervals_inside']}")
        text.append('\n'.join(L))
        meta.update(episodes=PE['episodes'], read_episodes=PE['read_episodes'], episode_cells=lab_e, read_cells=lab_r,
                    keys='E_<metric>[episode, seed, cell, policy, offset]; Eread_<metric>[read episode, seed, read cell (0 = S ideal), policy, offset]')
    np.savez_compressed(os.path.join(out_dir, f'e81_{args.part}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    record.update(valid=True, problem=None)
    with open(os.path.join(out_dir, f'E81_{args.part}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E81_{args.part}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.1 {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


def statement_text(st, primary):
    t1 = st['T1']
    A = lambda x: f"{x['S2_accuracy']['intervals_inside']}/{x['age_effect']['intervals_inside']}"
    L = [f"  T1 adequate reads (two-sided): {', '.join(t1['adequate_reads']) or 'none'} | smallest adequate bits by noise: {t1['smallest_adequate_bits_by_noise']}"
         f" | inference converter behind a gain of 12: {'ADEQUATE' if t1['gain_12_read']['adequate_without_offset'] else 'NOT ADEQUATE'} without offset, with offset {t1['gain_12_read']['with_offset']}",
         '     intervals inside (accuracy of 28 / age effect of 28), removal: ' + ', '.join(f"{k} {A(x)} {x['removal'] * 100:.0f} %" for k, x in t1['by_read'].items()),
         '     not adequate: ' + (', '.join(k + (' (adequate by the one-sided rule of E8)' if x['one_sided_E8'] and (x['with_score_A'] is None or x['with_score_A']['one_sided_E8']) else '')
                                            for k, x in t1['by_read'].items() if not x['adequate']) or 'none')]
    if 'T2' in st:
        t2 = st['T2']
        L.append(f"  T2 converter B over the input range: not removed at {t2['not_removed'] or 'no range'}; bias below 2 pp at {t2['below_2pp'] or 'no range'}\n     "
                 + '; '.join(f"{k[2:]}: {x['bias']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}], removal {x['removal'] * 100:.0f} %, output clipped {x['output_clipped']:.1e}, {x['outcome']}"
                             for k, x in t2['by_cell'].items()))
        for p, x in st['T3'].items():
            L.append(f"  T3 column mismatch on score path {p}: removal unaffected up to offset sd {x['removal_unaffected_up_to']['offset_steps']:g} steps and gain sd {x['removal_unaffected_up_to']['gain_sd']:g};"
                     f" no trimming needed up to offset sd {x['no_trimming_needed_up_to']['offset_steps']:g} steps and gain sd {x['no_trimming_needed_up_to']['gain_sd']:g}\n"
                     + '\n'.join(f"     {k:24s} bias {y['bias']:+.2f} | intervals inside: S2 accuracy {y['S2_accuracy']['intervals_inside']}/28, control accuracy {y['control_accuracy']['intervals_inside']}/28, "
                                 f"age effect {y['age_effect']['intervals_inside']}/28, removal {y['removal'] * 100:.0f} % | S2 change per device at the decision offset: "
                                 f"newest {y['devices']['newest']['mean']:+.2f} (sd {y['devices']['newest']['sd']:.2f}, {y['devices']['newest']['min']:+.2f} to {y['devices']['newest']['max']:+.2f}), "
                                 f"base {y['devices']['acc_base']['mean']:+.2f} (sd {y['devices']['acc_base']['sd']:.2f}), all-class {y['devices']['acc_all']['mean']:+.2f} (sd {y['devices']['acc_all']['sd']:.2f})"
                                 for k, y in x['by_cell'].items()))
    return '\n'.join(L) + ('' if primary else '\n  [reported only]')


if __name__ == '__main__':
    main()
