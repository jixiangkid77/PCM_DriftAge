"""E8.2: what E8.1 left open on the peripheral circuits (plan frozen in e82_config.json).

Parts (device seeds 240-249, after the last write, CEC CIFAR-100 and miniImageNet)
  K  errors of the calibration read (static column offset and gain, an offset of every current read relative to the
     references, random offset and gain of every read event, offsets at 10-12 bits, non-ideal transfer) and two
     combined cells (score-path converter with column mismatch and a calibration read with several errors);
     standard split, CL2N + PCMLike (primary), CL2N + Hermes and L2 + PCMLike, one setting per call (--setting)
  H  the cells of E8.1 (parts R, M, C) with the Hermes model (CL2N), standard split
  E  CL2N + PCMLike on the 50 random episodes of E9: dev_9_0.5 with the ideal path and with converter B, and the
     combined cell with converter A
  EH CL2N + Hermes on the 50 episodes: ideal path, converters A and B
Statements T5-T7 are fixed in the plan (primary setting); everything else is a description. Before the new numbers
four cells of E8.1 are reproduced bit for bit (device seeds 50 and 51).

Usage:  python run_step.py --tag K0_cifar100 e82_simulation.py --dataset cifar100 --part K --setting 0
Outputs (results/):  e82_<part>[<setting>]_<dataset>_runs.npz, E82_<part>[<setting>]_<dataset>.json/.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e82_sim as s82               # first: it sets up the import paths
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
MET4 = m81.MET4
say = e3sim.say


SIGNED = ('cal_shift', 'offset', 'cal_trend_off', 'cal_trend_gain', 'inl')


def k_cells(cfg):
    """Cells of part K (standard split)."""
    PK = cfg['parts']['K']
    cells = [dict(label='S ideal', part='S', score='ideal', cal='exact', ref='S ideal'),
             dict(label='S A', part='S', score='A', cal='exact', ref='S A'), dict(label='S B', part='S', score='B', cal='exact', ref='S B')]
    for name, spec in PK['score_references'].items():
        cells.append(dict(label=name, part='S', cal='exact', ref=name, **spec))
    cells += [dict(label=f'C {r}', part='C', score='ideal', cal=r, ref='S ideal', family='base', level=0.0) for r in PK['base_reads']]
    ext = PK['identity_cell']
    cells.append(dict(label=ext['label'], part='I', score='ideal', cal=ext['cal'], ref='S ideal', cal_col_off=0.0))
    for fam, spec in PK['families'].items():
        for r in spec['reads']:
            for lv in spec['levels']:
                kw = {spec['key']: float(lv)} if spec['key'] != 'offset' else {}
                cal = r if spec['key'] != 'offset' else f'{r}_o{float(lv):+g}'
                cells.append(dict(label=f'C {fam} {r} {float(lv):+g}' if spec['key'] in SIGNED else f'C {fam} {r} {float(lv):g}',
                                  part='C', score='ideal', cal=cal, ref='S ideal', family=fam, read=r, level=float(lv), **kw))
    for name, spec in PK['combined'].items():
        cells.append(dict(label=f'X {name}', part='X', **spec))
    return cells


def judge(D, res, labels, ref_of, label, cfg3, j, newest_margin, a='S2', b='Hs', rem_key='removal_S2'):
    """The rule of T1 of E8.1 for policy a (control b), with the margin of the newest-session accuracy as a
    parameter (1 pp = the rule). If the reference cell itself has a removal below the threshold, the label is
    REFERENCE NOT REMOVED and the read is judged by the interval conditions alone."""
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    ref = ref_of[label]
    acc = m81.against_reference(res, labels, label, ref, a, None, ('acc_base', 'acc_novel', 'acc_all'), cfg3, margin)
    new = m81.against_reference(res, labels, label, ref, a, None, ('newest',), cfg3, newest_margin)
    age = m81.against_reference(res, labels, label, ref, a, b, r3.Q1_METRICS, cfg3, margin)
    intervals = bool(acc['intervals_inside'] == acc['of'] and new['intervals_inside'] == new['of'] and age['intervals_inside'] == age['of'])
    ref_ok = bool(D[ref][rem_key] >= thr)
    if not ref_ok:
        lab = 'REFERENCE NOT REMOVED, ' + ('INTERVALS INSIDE' if intervals else 'INTERVALS NOT INSIDE')
    else:
        lab = 'ADEQUATE' if (intervals and D[label][rem_key] >= thr) else 'NOT ADEQUATE'
    # with a failed reference a read counts as adequate when its intervals are inside and its removal is within 1 pp
    # of the removal of the reference (the second reading of part H)
    return dict(label=lab, adequate=bool(lab == 'ADEQUATE' or (lab == 'REFERENCE NOT REMOVED, INTERVALS INSIDE' and D[label][rem_key] >= D[ref][rem_key] - 0.01)),
                accuracy_inside=acc['intervals_inside'] + new['intervals_inside'], age_inside=age['intervals_inside'],
                removal=D[label][rem_key], reference_removal=D[ref][rem_key], removal_relative_ok=bool(D[label][rem_key] >= D[ref][rem_key] - 0.01),
                widest_accuracy=acc['widest_interval'], widest_newest=new['widest_interval'], devices=m81.device_spread(res, labels, label, ref, j))


def k_statements(D, res, cells, cfg, cfg3, j):
    labels = [c['label'] for c in cells]
    ref_of = {c['label']: c['ref'] for c in cells}
    relaxed = cfg['statements']['T5']['relaxed_newest_margin_pp']
    by = {}
    for c in cells:
        if c['part'] in ('C', 'X'):
            by[c['label']] = dict(rule=judge(D, res, labels, ref_of, c['label'], cfg3, j, 1.0),
                                  relaxed=judge(D, res, labels, ref_of, c['label'], cfg3, j, relaxed),
                                  CNd=judge(D, res, labels, ref_of, c['label'], cfg3, j, 1.0, 'CNd', 'HCNd', 'removal_CNd'),
                                  CNd_relaxed=judge(D, res, labels, ref_of, c['label'], cfg3, j, relaxed, 'CNd', 'HCNd', 'removal_CNd'),
                                  bias=D[c['label']]['bias'])
    fam = {}
    for f, spec in cfg['parts']['K']['families'].items():
        for r in spec['reads']:
            out = {}
            for reading in ('rule', 'relaxed', 'CNd', 'CNd_relaxed'):
                lv_ok = {}
                for c in cells:
                    if c.get('family') == f and c.get('read') == r:
                        lv_ok.setdefault(abs(c['level']), []).append(by[c['label']][reading]['adequate'])
                best = 0.0
                for lv in sorted(lv_ok):
                    if all(lv_ok[lv]):
                        best = lv
                    else:
                        break
                base_ok = by[f'C {r}'][reading]['adequate']
                out[reading] = dict(largest_adequate_level=best if base_ok else None, base_read_adequate=bool(base_ok),
                                    reference_removed=not by[f'C {r}'][reading]['label'].startswith('REFERENCE'))
            fam[f'{f} {r}'] = out
    X = {k: dict(label=v['rule']['label'], relaxed=v['relaxed']['label'], bias=v['bias'],
                 outcome=('PRESENT AND REMOVED' if v['rule']['removal'] >= cfg3['parts']['S']['removal_threshold'] else 'PRESENT AND NOT REMOVED')
                 if v['bias']['present'] else 'BELOW 2 PP') for k, v in by.items() if k.startswith('X ')}
    return dict(by_cell=by, families=fam, combined=X)


def episodes(feat, novel, cfg, cfg3, cfg9, model, wt, dts, dn, j, in_std, cell_names, rep, log):
    """Parts E, EH. Arrays [episode, device, cell, policy, offset] and the description with two-way intervals."""
    PE = cfg['parts']['E']
    all_cells = {c['label']: c for c in k_cells(cfg)}
    cells = [all_cells[k] if k in all_cells else dict(label=k, part='C', score=k.split()[1], cal=k.split()[2], ref=f'S {k.split()[1]}') for k in cell_names]
    assert all(c['ref'] in cell_names for c in cells), 'every reference must be run in the same call'
    R = None
    for ei, e in enumerate(PE['episodes']):
        fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
        res, _ = s82.simulate_periph82(e9s.build_task(fe, rep), model, cfg['common']['seeds'], wt, dts, cells, n_streams=PE['n_streams'], in_std=in_std)
        if R is None:
            R = {m: np.full((len(PE['episodes']),) + res[m].shape, np.nan) for m in s81.METRICS}
        for m in s81.METRICS:
            R[m][ei] = res[m]
        if e % 10 == 0:
            log(f'  episode {e}: done')
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    labels = [c['label'] for c in cells]
    v = lambda lab, p, m: R[m][:, :, labels.index(lab), POL.index(p), :] * 100
    out = {}
    for c in cells:
        lab = c['label']
        b = e9s.two_way((v(lab, 'H', 'acc_base') - v(lab, 'S1', 'acc_base'))[:, :, j])
        r1 = max(abs(e9s.two_way((v(lab, 'S1', m) - v(lab, 'H', m))[:, :, jj])['mean']) for m in r3.Q1_METRICS for jj in range(len(dn)))
        t2 = [e9s.two_way((v(lab, 'S2', m) - v(lab, 'Hs', m))[:, :, jj]) for m in r3.Q1_METRICS for jj in range(len(dn))]
        r2 = max(abs(t['mean']) for t in t2)
        d = dict(bias=b, present=bool(b['lo95'] > PE['threshold_pp']), removal_S2=float(1 - r2 / r1), removal_ok=bool(1 - r2 / r1 >= thr),
                 S2_intervals_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in t2)),
                 newest_S2_minus_Hs=e9s.two_way((v(lab, 'S2', 'newest') - v(lab, 'Hs', 'newest'))[:, :, j]),
                 levels={p: {m: float(v(lab, p, m)[:, :, j].mean()) for m in ('acc_all', 'acc_base', 'acc_novel', 'newest')} for p in POL})
        if c['ref'] != lab:
            tests = [e9s.two_way((v(lab, 'S2', m) - v(c['ref'], 'S2', m))[:, :, jj]) for m in MET4 for jj in range(len(dn))]
            did = [e9s.two_way((v(lab, 'S2', m) - v(lab, 'Hs', m) - v(c['ref'], 'S2', m) + v(c['ref'], 'Hs', m))[:, :, jj]) for m in r3.Q1_METRICS for jj in range(len(dn))]
            d.update(accuracy_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in tests)), of=len(tests),
                     age_vs_reference_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in did)), age_of=len(did),
                     newest_vs_reference=e9s.two_way((v(lab, 'S2', 'newest') - v(c['ref'], 'S2', 'newest'))[:, :, j]),
                     all_vs_reference=e9s.two_way((v(lab, 'S2', 'acc_all') - v(c['ref'], 'S2', 'acc_all'))[:, :, j]),
                     bias_vs_reference=e9s.two_way((v(lab, 'H', 'acc_base') - v(lab, 'S1', 'acc_base') - v(c['ref'], 'H', 'acc_base') + v(c['ref'], 'S1', 'acc_base'))[:, :, j]))
        if lab != 'S ideal' and 'S ideal' in labels:
            d['bias_minus_ideal'] = e9s.two_way((v(lab, 'H', 'acc_base') - v(lab, 'S1', 'acc_base') - v('S ideal', 'H', 'acc_base') + v('S ideal', 'S1', 'acc_base'))[:, :, j])
        out[lab] = d
    return out, R, labels


def cells_ref(cfg, label):
    """Reference of a cell of the episode parts."""
    all_cells = {c['label']: c for c in k_cells(cfg)}
    return all_cells[label]['ref'] if label in all_cells else f"S {label.split()[1]}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['K', 'H', 'E1', 'E2', 'EH'])
    ap.add_argument('--setting', type=int, default=None, help='part K: index of the setting (0 primary)')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e82_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    cfg8 = e3sim.load_json(os.path.join(HERE, 'e8_config.json'))
    cfg81 = e3sim.load_json(os.path.join(HERE, 'e81_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e82_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e8', cfg8), ('e81', cfg81), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e82_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e82_config.json: {pin}: stop')
    if args.part == 'K' and args.setting is None:
        raise SystemExit('part K needs --setting')
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    tag = f"{args.part}{args.setting if args.part == 'K' else ''}"
    C, C36 = cfg['common'], cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part, setting=args.setting, code_test=test)
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    in_std_of = lambda rep: e8m.input_range(feat, rep) / 3.0
    if not test:
        z = np.load(os.path.join(HERE, 'results', f'e81_cells_{args.dataset}_runs.npz'))
        m = json.loads(str(z['meta_json']))
        reg = {}
        for rep, mod in (('CL2N', 'PCMLike'), ('CL2N', 'Hermes')):
            labels81 = m['cells'][f'{rep}_{mod}']
            cells81 = {c['label']: c for c in m81.make_cells(cfg81, 0 if mod == 'PCMLike' else 1)}
            want = [k for k in C['regression_cells'] if k in labels81]
            r, ge = s82.simulate_periph82(e33s.build_task_general(feat, rep, 60, 5), model_of(mod), C['seeds_regression'], wt, dts,
                                          [cells81[k] for k in want], n_streams=cfg81['common']['n_streams'], in_std=in_std_of(rep))
            idx = [labels81.index(k) for k in want]
            rows = [m['seeds'].index(s) for s in C['seeds_regression']]
            bad = [x for x in s81.METRICS if not np.array_equal(r[x], z[f'{rep}_{mod}_{x}'][rows][:, idx])]
            if not np.array_equal(ge, z[f'{rep}_{mod}_gain_err'][rows][:, idx]):
                bad.append('gain_err')
            reg[f'{rep} {mod} ({len(want)} cells)'] = dict(ok=not bad, mismatching=bad)
        say(f"regression (cells of E8.1, device seeds {C['seeds_regression']}): " + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E82_{tag}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE8.2 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    arrays, text = {}, [f'E8.2 {args.dataset}, part {tag}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
                        f"Device seeds {C['seeds'][0]}-{C['seeds'][-1]}.", '']
    meta = dict(dataset=args.dataset, part=args.part, setting=args.setting, policies=POL, metrics=list(s81.METRICS), dt_names=dn, seeds=C['seeds'], config_sha256=cfg_hash, features_sha256=fhash)
    if args.part in ('K', 'H'):
        if args.part == 'K':
            rep, mod = cfg['parts']['K']['settings'][args.setting]
            cells = k_cells(cfg)
        else:
            rep, mod = cfg['parts']['H']['setting']
            cells = m81.make_cells(cfg81, 0)
        labels = [c['label'] for c in cells]
        task = e33s.build_task_general(feat, rep, 60, 5)
        res, ge = s82.simulate_periph82(task, model_of(mod), C['seeds'], wt, dts, cells, n_streams=C['n_streams'], in_std=in_std_of(rep))
        D = e8m.describe(res, ge, cells, cfg3, dn, j_dec)
        if args.part == 'K':
            ext = cfg['parts']['K']['identity_cell']
            i0_, i1_ = labels.index(ext['label']), labels.index(f"C {ext['cal']}")
            same = all(np.array_equal(res[x][:, i0_], res[x][:, i1_]) for x in s81.METRICS) and np.array_equal(ge[:, i0_], ge[:, i1_])
            record['identity_extended_path'] = bool(same)
            say(f"identity of the extended calibration path (zero errors) with {ext['cal']}: {'IDENTICAL' if same else 'DIFFERENT'}")
            if not same:
                record.update(valid=False, problem='extended path differs from the plain read')
                with open(os.path.join(out_dir, f'E82_{tag}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                    json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
                say('E8.2 stopped: identity check failed. No new number was written.')
                return dict(valid=False)
        for x in list(s81.METRICS) + ['per_stream', 'clip']:
            arrays[f'{rep}_{mod}_{x}'] = res[x]
        arrays[f'{rep}_{mod}_gain_err'] = ge
        record['cells'] = D
        record['cell_labels'] = labels
        text.append(e8m.text_block(f'[{rep} + {mod}]', D, dn[j_dec]))
        if args.part == 'K':
            st = k_statements(D, res, cells, cfg, cfg3, j_dec)
            st['counts'] = bool(args.setting == 0 and not test)
            lab = lambda y: y['label']
            record['statements'] = st
            L = [f"  T5 ({'statement' if st['counts'] else 'reported with the rule'}): adequate (rule | newest within {cfg['statements']['T5']['relaxed_newest_margin_pp']:g} pp)"]
            for k, x in st['by_cell'].items():
                y = x['rule']
                L.append(f"     {k:34s} {lab(y):12s} | {lab(x['relaxed']):12s} | CNd {lab(x['CNd'])} / {lab(x['CNd_relaxed'])} "
                         f"| accuracy {y['accuracy_inside']}/28, age {y['age_inside']}/28, removal {y['removal'] * 100:.1f} %, newest widest [{y['widest_newest'][0]:+.2f}, {y['widest_newest'][1]:+.2f}], "
                         f"newest per device {y['devices']['newest']['mean']:+.2f} (sd {y['devices']['newest']['sd']:.2f}), all-class {y['devices']['acc_all']['mean']:+.2f} | bias {x['bias']['mean']:+.2f}, CNd removal {x['CNd']['removal'] * 100:.1f} %")
            L.append('     largest adequate level by family (S2 rule | S2 relaxed | CNd rule | CNd relaxed; 0 = only the error-free read, None = the error-free read is not adequate): '
                     + '; '.join(f"{k}: " + ' | '.join(f"{v[rd]['largest_adequate_level']}{'' if v[rd]['reference_removed'] else ' (reference not removed)'}" for rd in ('rule', 'relaxed', 'CNd', 'CNd_relaxed'))
                                 for k, v in st['families'].items()))
            L.append('     combined cells (against the same converter with its column mismatch and exact reads): ' + '; '.join(f"{k}: {v['label']} (relaxed {v['relaxed']}), bias {v['bias']['mean']:+.2f}, {v['outcome']}" for k, v in st['combined'].items()))
            text.append('\n'.join(L))
        else:
            st = m81.statements(D, res, cells, cfg81, cfg3, j_dec)
            record['statements_E81_rules_on_Hermes'] = st
            text.append(m81.statement_text(st, False).replace('[reported only]', '[E8.1 rules on the Hermes model: reported only]'))
            ref_of = {c['label']: c['ref'] for c in cells}
            rel = {c['label']: judge(D, res, labels, ref_of, c['label'], cfg3, j_dec, 1.0) for c in cells if c['part'] in ('C', 'M')}
            rel_R = {c['label']: dict(removal=D[c['label']]['removal_S2'], reference_removal=D['S B']['removal_S2'],
                                      removal_relative_ok=bool(D[c['label']]['removal_S2'] >= D['S B']['removal_S2'] - 0.01)) for c in cells if c['part'] == 'R'}
            record['second_reading_relative_removal'] = dict(C_and_M=rel, R_removal_only_against_S_B=rel_R)
            text.append('  second reading, R cells (removal only, against converter B with exact reads): '
                        + '; '.join(f"{k}: removal {v['removal'] * 100:.1f} % (S B {v['reference_removal'] * 100:.1f} %, {'within 1 pp' if v['removal_relative_ok'] else 'more than 1 pp lower'})" for k, v in rel_R.items()))
            text.append('  second reading (removal relative to the reference cell instead of >= 0.9; intervals as the rule): '
                        + '; '.join(f"{k}: intervals {'inside' if (v['accuracy_inside'] == 28 and v['age_inside'] == 28) else 'not inside'}, removal {v['removal'] * 100:.1f} % "
                                    f"(reference {v['reference_removal'] * 100:.1f} %, {'within 1 pp' if v['removal_relative_ok'] else 'more than 1 pp lower'})" for k, v in rel.items()))
        meta['cells'] = labels
        meta['keys'] = '<repr>_<model>_<metric>[seed, cell, policy, offset]; _gain_err[seed, cell, offset, session]'
    else:
        rep, mod = cfg['parts'][args.part]['setting']
        names = cfg['parts'][args.part]['cells']
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][args.dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
        E, R, labels = episodes(feat, novel, cfg, cfg3, cfg9, model_of(mod), wt, dts, dn, j_dec, in_std_of(rep), names, rep, say)
        record['episodes'] = E
        f2 = lambda x: f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]"
        L = [f'[{args.part}] {rep} + {mod}, random episodes of E9, one noise stream, two-way intervals']
        for k, x in E.items():
            L.append(f"  {k:24s} bias {f2(x['bias'])} | S2 removal {x['removal_S2'] * 100:.1f} %, {x['S2_intervals_inside']} of 28 inside, newest S2 - Hs {f2(x['newest_S2_minus_Hs'])}"
                     + (f" | S2 against its reference: accuracy {x['accuracy_inside']}/28, age effect {x['age_vs_reference_inside']}/28, newest {f2(x['newest_vs_reference'])}, all-class {f2(x['all_vs_reference'])}, bias {f2(x['bias_vs_reference'])}" if 'accuracy_inside' in x else ''))
        if not test or os.environ.get('E82_TEST_STATEMENTS'):
            thr = cfg3['parts']['S']['removal_threshold']
            st = {}
            if args.part in ('E1', 'E2'):
                for k in cfg['statements']['T7']['cells']:
                    if k not in E:
                        continue
                    x = E[k]
                    inside = bool(x['accuracy_inside'] == x['of'] and x['age_vs_reference_inside'] == x['age_of'])
                    if E[cells_ref(cfg, k)]['removal_S2'] < thr:
                        st[f'T7 {k}'] = 'REFERENCE NOT REMOVED, ' + ('INTERVALS INSIDE' if inside else 'INTERVALS NOT INSIDE')
                    else:
                        st[f'T7 {k}'] = 'ADEQUATE' if (inside and x['removal_S2'] >= thr) else 'NOT ADEQUATE'
                k = cfg['statements']['T6']['cell']
                if k in E:
                    x = E[k]
                    st[f'T6 {k}'] = ('PERSISTS AND IS REMOVED' if x['removal_ok'] else 'PERSISTS, NOT REMOVED') if x['present'] else 'BELOW 2 PP'
                    st[f'T6 {k}: age effect against its reference (reported)'] = f"{x['age_vs_reference_inside']} of {x['age_of']} inside"
            else:
                ideal = E['S ideal']
                st['ideal on Hermes'] = (('PRESENT AND REMOVED' if ideal['removal_ok'] else 'PRESENT, NOT REMOVED') if ideal['present'] else 'BELOW 2 PP') + f" (removal {ideal['removal_S2'] * 100:.1f} %)"
                for k in labels[1:]:                                        # the T4 rule of E8.1 (e81_simulation.episodes_part)
                    d = E[k]
                    if not ideal['present']:
                        lbl = 'NOT EVALUATED'
                    elif d['present']:
                        lbl = 'PERSISTS' + (' AND IS REMOVED' if d['removal_ok'] else ', NOT REMOVED')
                    elif d['bias_minus_ideal']['hi95'] < 0:
                        lbl = 'DOES NOT PERSIST'
                    else:
                        lbl = 'INCONCLUSIVE'
                    st[f'T4 on Hermes {k}'] = lbl + f" (removal {d['removal_S2'] * 100:.1f} % against {ideal['removal_S2'] * 100:.1f} % on the ideal path)"
            record['statements'] = st
            L.append('  labels: ' + '; '.join(f'{k}: {v}' for k, v in st.items()))
        text.append('\n'.join(L))
        for x in s81.METRICS:
            arrays[f'E_{x}'] = R[x]
        meta.update(episodes=cfg['parts']['E']['episodes'], cells=labels, keys='E_<metric>[episode, seed, cell, policy, offset]')
    np.savez_compressed(os.path.join(out_dir, f'e82_{tag}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    record.update(valid=True, problem=None)
    with open(os.path.join(out_dir, f'E82_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E82_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.2 part {tag} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
