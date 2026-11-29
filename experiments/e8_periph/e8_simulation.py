"""E8: peripheral circuits on the score path and on the calibration path, and the gain-error budget
(plan frozen in e8_config.json).

Parts (device seeds 40-49, CL2N with both device models, CIFAR-100 and miniImageNet, after the last write):
  S  score path: ideal, converters A and B, range-matched rounding to 6, 8, 10 bits; exact calibration reads
  C  calibration path: per-weight reads through converter A (1, 16, 64 conversions) and through a path matched
     to one full-scale weight (4-10 bits, noise 0-1 step); score path ideal, and a subset with score path A
  G  gain-error budget: random errors of the session gains and a systematic error of the newest session
  N  control with its own calibration read noise (how much of the paired precision comes from a shared read)
  I  static gain gradient across the columns
Statements P1-P3 are fixed in the plan and evaluated on the primary setting; everything else is descriptive.
Before the new numbers: with the ideal score path and exact calibration, device seeds 10-19 must reproduce the
E3.6 run T bit for bit (S1, H, S2, Hs, CNd, HCNd, F).

Usage:  python run_step.py --tag cifar100 e8_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e8_simulation.py --dataset mini_imagenet
Outputs (results/):  e8_<dataset>_runs.npz, E8_summary_<dataset>.json, E8_summary_<dataset>.txt
"""
import argparse
import json
import os
import time
import numpy as np

import e8_sim as e8s                # first: it sets up the import paths
import e3_sim as e3s
import e2_rules as er
import e3_rules as r3
import e33_sim as e33s
import e3_simulation as e3sim       # helpers (E3 code, unchanged)
import e33_simulation as e33sim     # file and array hashes (E3.3 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
POL = list(e8s.POLICIES)
say = e3sim.say


def make_cells(cfg):
    P = cfg['parts']
    cells = [dict(label=f'S {s}', part='S', score=s, cal='exact') for s in P['S']['score_paths']]
    cells += [dict(label=f'C ideal {c}', part='C', score='ideal', cal=c) for c in P['C']['cal_reads']]
    cells += [dict(label=f'C A {c}', part='C', score='A', cal=c) for c in P['C']['cal_reads_with_score_A']]
    cells += [dict(label=f'G sd {v:g}', part='G', score='ideal', cal='exact', gain_sd=v) for v in P['G']['random_sd']]
    cells += [dict(label=f'G newest {v:+g}', part='G', score='ideal', cal='exact', gain_newest=v) for v in P['G']['newest_error']]
    cells += [dict(label='N independent control read', part='N', score='ideal', cal='exact', cal_h_independent=True)]
    for c in cells:
        c['ref'] = 'S A' if (c['part'] == 'C' and c['score'] == 'A') else 'S ideal'      # exact reads on the same score path
    return cells


def as_res(res, ci):
    """Arrays of one cell in the layout the rules of E2/E3 expect: [seed, read model, policy, offset]."""
    return {m: np.repeat(res[m][:, ci][:, None], 2, axis=1) for m in e8s.METRICS}


def stat(d, cfg3):
    st = er.paired(d, cfg3)
    return {k: round(float(st[k]), 4) for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}


def input_range(feat, rep):
    """3 standard deviations of the base-class training inputs in the given representation (converter B)."""
    import e1_2_g0_simulation as e12
    Fb = feat['train_base_feats'].astype(np.float64)
    X = e12.l2n(Fb - Fb.mean(0)) if rep == 'CL2N' else e12.l2n(Fb)
    return float(3.0 * X.std())


def describe(res, gain_err, cells, cfg3, dn, j):
    out = {}
    labels = [c['label'] for c in cells]
    v = lambda ci, p, m: res[m][:, ci, POL.index(p), :] * 100
    for ci, cell in enumerate(cells):
        R = as_res(res, ci)
        g0 = r3.g0_effect(R, POL, cfg3, j)
        s1, s2, cn = (r3.q1_block(R, POL, cfg3, a, b, dn) for a, b in (('S1', 'H'), ('S2', 'Hs'), ('CNd', 'HCNd')))
        ci0 = labels.index(cell.get('ref', 'S ideal'))
        ps = res['per_stream'][:, ci, :, j, :] * 100                       # [seed, stream, (all, base, newest)]
        ps0 = res['per_stream'][:, ci0, :1, j, :] * 100
        real = (ps - ps0)[~np.isnan(ps[:, :, 0])].reshape(-1, 3) if not np.isnan(ps[:, 0, 0]).any() else np.zeros((1, 3))
        d = dict(part=cell['part'], reference=cell.get('ref', 'S ideal'),
                 clipped_fraction=float(res['clip'][ci][0] / res['clip'][ci][1]) if res['clip'][ci][1] else 0.0,
                 S2_per_realization_minus_reference={k: dict(mean=float(real[:, i].mean()), p05=float(np.percentile(real[:, i], 5)),
                                                             min=float(real[:, i].min()), n=int(len(real)))
                                                     for i, k in enumerate(('acc_all', 'acc_base', 'newest'))},
                 bias=dict(mean=g0['mean'], se=g0['se'], lo95=g0['lo95'], hi95=g0['hi95'], present=bool(g0['effect_present'])),
                 removal_S2=float(1 - s2['r_max'] / s1['r_max']) if s1['r_max'] > 0 else float('nan'),
                 removal_CNd=float(1 - cn['r_max'] / s1['r_max']) if s1['r_max'] > 0 else float('nan'),
                 S2_tests_inside=28 - s2['n_failing'], S2_r_max=s2['r_max'], CNd_tests_inside=28 - cn['n_failing'], CNd_r_max=cn['r_max'],
                 newest_S2_minus_Hs=stat((v(ci, 'S2', 'newest') - v(ci, 'Hs', 'newest'))[:, j], cfg3),
                 newest_CNd_minus_HCNd=stat((v(ci, 'CNd', 'newest') - v(ci, 'HCNd', 'newest'))[:, j], cfg3),
                 levels={p: {m: round(float(v(ci, p, m)[:, j].mean()), 3) for m in ('acc_all', 'acc_base', 'acc_novel', 'newest')} for p in POL},
                 gain_error_pct=dict(sd_base=float(gain_err[:, ci, :, 0].std() * 100), sd_newest=float(gain_err[:, ci, :, -1].std() * 100),
                                     mean_base=float(gain_err[:, ci, :, 0].mean() * 100), mean_newest=float(gain_err[:, ci, :, -1].mean() * 100)))
        for p in ('S2', 'CNd'):                    # against the same policy with the ideal score path and exact reads
            d[f'{p}_minus_ideal'] = {m: [stat((v(ci, p, m) - v(ci0, p, m))[:, jj], cfg3) for jj in range(len(dn))]
                                     for m in ('acc_base', 'acc_novel', 'acc_all', 'newest')}
        out[cell['label']] = d
    return out


def statements(D, cells, cfg, cfg3):
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    P1 = {p: bool(D[f'S {p}']['bias']['present']) for p in ('A', 'B')}
    P2 = {p: bool(D[f'S {p}']['removal_S2'] >= thr) for p in ('A', 'B')}

    def adequate(label):
        d, r = D[label], D[D[label]['reference']]
        a = all(t['lo90'] > -margin for m in ('acc_base', 'acc_novel', 'acc_all') for t in d['S2_minus_ideal'][m])
        b = bool(d['removal_S2'] >= thr and d['S2_tests_inside'] >= r['S2_tests_inside'])
        c = all(t['lo90'] > -margin for t in d['S2_minus_ideal']['newest'])
        return dict(accuracy=bool(a), age_effect=b, newest=bool(c), all=bool(a and b and c))
    P3 = {}
    for c in cells:
        if c['part'] == 'C' and c['score'] == 'ideal':
            x = adequate(c['label'])
            lab_a = f"C A {c['cal']}"
            x['with_score_A'] = adequate(lab_a) if lab_a in D else None
            x['adequate'] = bool(x['all'] and (x['with_score_A'] is None or x['with_score_A']['all']))
            P3[c['cal']] = x
    smallest = {}
    for n in ('0', '0.5', '1'):                 # smallest b such that this read and every read with more bits and no more noise pass
        ok_b = None
        for b in (10, 8, 6, 4):
            better = [f'dev_{bb}_{nn}' for bb in (4, 6, 8, 10) if bb >= b for nn in ('0', '0.5', '1') if float(nn) <= float(n)]
            if all(P3[k]['adequate'] for k in better):
                ok_b = b
            else:
                break
        smallest[n] = ok_b
    return dict(P1=dict(persists=bool(all(P1.values())), by_converter=P1), P2=dict(holds=bool(all(P2.values())), by_converter=P2),
                P3=dict(by_read=P3, adequate_reads=[k for k, x in P3.items() if x['adequate']], smallest_adequate_bits_by_noise=smallest))


def text_block(title, D, name):
    L = [title, f"  at {name}: bias H - S1 base [95 %] | S2: removal, intervals inside (of 28), newest - control | CNd: same | all-class S2 / CNd | "
                "S2 gain error sd base / newest, mean base / newest (%) | S2 - reference per realization: all-class mean / 5th pct, newest mean / 5th pct | clipped"]
    for label, d in D.items():
        b, n2, nc, ge, pr = d['bias'], d['newest_S2_minus_Hs'], d['newest_CNd_minus_HCNd'], d['gain_error_pct'], d['S2_per_realization_minus_reference']
        L.append(f"  {label:28s} {b['mean']:+6.2f} [{b['lo95']:+.2f}, {b['hi95']:+.2f}] | {d['removal_S2'] * 100:5.1f} % {d['S2_tests_inside']:2d} {n2['mean']:+6.2f} | "
                 f"{d['removal_CNd'] * 100:5.1f} % {d['CNd_tests_inside']:2d} {nc['mean']:+6.2f} | {d['levels']['S2']['acc_all']:.2f} / {d['levels']['CNd']['acc_all']:.2f} | "
                 f"{ge['sd_base']:.2f} / {ge['sd_newest']:.2f}, {ge['mean_base']:+.2f} / {ge['mean_newest']:+.2f} | "
                 f"{pr['acc_all']['mean']:+.2f} / {pr['acc_all']['p05']:+.2f}, {pr['newest']['mean']:+.2f} / {pr['newest']['p05']:+.2f} | {d['clipped_fraction']:.1e}")
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with a synthetic feature file; suffix _synthetic, no statements')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e8_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    say(f'e8_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    if e3sim.canonical_sha256(cfg3) != dep['e3_config_sha256'] or e3sim.canonical_sha256(cfg36) != dep['e36_config_sha256']:
        raise SystemExit('e3/e36_config.json is not the frozen file named in e8_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e8_config.json (LF-normalized SHA-256): {pin}: stop')
    if {k: dict(v) for k, v in e8s.CONV.items()} != cfg['converters']:
        raise SystemExit('converter parameters in e8_sim.py differ from e8_config.json: stop')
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
    cells = make_cells(cfg)
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, code_test=test,
                  cells=[c['label'] for c in cells])
    tasks = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep, _ in C['settings']}
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    reg = {}
    if not test:
        z36 = np.load(os.path.join(e8s.E3_DIR, 'results', f'e36_{args.dataset}_runs.npz'))
        P36 = json.loads(str(z36['meta_json']))['policies']
        for rep, mod in C['settings']:
            r, _ = e8s.simulate_periph(tasks[rep], model_of(mod), C36['seeds'], wt, dts, [cells[0]], n_streams=1)
            bad = []
            for pi, p in enumerate(POL):
                for m in e8s.METRICS:
                    old = (z36[f'T_{rep}_{mod}_acc_sess'][:, 0, P36.index(p), :, -1] if m == 'newest' else z36[f'T_{rep}_{mod}_{m}'][:, 0, P36.index(p), :])
                    if not np.array_equal(r[m][:, 0, pi, :], old):
                        bad.append(f'{p}/{m}')
            reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        say('regression (ideal score path, exact calibration, seeds 10-19, against E3.6): '
            + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed', settings=None)
            with open(os.path.join(out_dir, f'E8_summary_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE8 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    in_ranges = {rep: input_range(feat, rep) for rep, _ in C['settings']}
    record['converter_B_input_range'] = in_ranges
    arrays, settings = {}, {}
    text = [f'E8 {args.dataset}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}, {C["n_streams"]} converter-noise streams per device; intervals over the devices.', '']
    for si_, (rep, mod) in enumerate(C['settings']):
        t0 = time.time()
        res, ge = e8s.simulate_periph(tasks[rep], model_of(mod), C['seeds'], wt, dts, cells, n_streams=C['n_streams'], in_range=in_ranges[rep])
        D = describe(res, ge, cells, cfg3, dn, j_dec)
        grad = {}
        for a in cfg['parts']['I']['gradient']:
            rg, gg = e8s.simulate_periph(tasks[rep], model_of(mod), C['seeds'], wt, dts, [cells[0]], n_streams=1, gradient=a)
            d1 = describe(rg, gg, [cells[0]], cfg3, dn, j_dec)['S ideal']
            d1['part'] = 'I'
            for p in ('S1', 'S2', 'CNd'):
                for m in ('acc_all', 'acc_base', 'newest'):
                    d1[f'{p}_{m}_minus_no_gradient'] = stat((rg[m][:, 0, POL.index(p), j_dec] - res[m][:, 0, POL.index(p), j_dec]) * 100, cfg3)
            del d1['S2_minus_ideal'], d1['CNd_minus_ideal'], d1['S2_per_realization_minus_reference']
            d1['S2_per_realization_minus_reference'] = {k: dict(mean=d1[f'S2_{k}_minus_no_gradient']['mean'], p05=float('nan'), min=float('nan'), n=0)
                                                        for k in ('acc_all', 'acc_base', 'newest')}
            grad[f'I gradient {a:+g}'] = d1
            for m in e8s.METRICS:
                arrays[f'{rep}_{mod}_I{a:+g}_{m}'] = rg[m][:, 0]
        for m in list(e8s.METRICS) + ['per_stream', 'clip']:
            arrays[f'{rep}_{mod}_{m}'] = res[m]
        arrays[f'{rep}_{mod}_gain_err'] = ge
        s = dict(representation=rep, device_model=mod, primary=si_ == 0, cells=D, gradient=grad)
        text.append(text_block(f'[{rep} + {mod}]', {**D, **grad}, dn[j_dec]))
        if not test:
            s['statements'] = statements(D, cells, cfg, cfg3)
            s['statements']['counts'] = si_ == 0
            st = s['statements']
            text.append(f"  P1 bias under converters A and B: {'PERSISTS' if st['P1']['persists'] else 'DOES NOT PERSIST'} {st['P1']['by_converter']}"
                        f" | P2 S2 removes >= 90 %: {'HOLDS' if st['P2']['holds'] else 'DOES NOT HOLD'} {st['P2']['by_converter']}"
                        f"\n  P3 adequate calibration reads: {', '.join(st['P3']['adequate_reads']) or 'none'} | smallest adequate bits by noise: {st['P3']['smallest_adequate_bits_by_noise']}"
                        f"\n     not adequate: {', '.join(k for k, x in st['P3']['by_read'].items() if not x['adequate']) or 'none'}"
                        + ('' if si_ == 0 else '  [reported only]'))
        settings[f'{rep}_{mod}'] = s
        say(f'{rep} + {mod}: done ({time.time() - t0:.0f} s)')
    np.savez_compressed(os.path.join(out_dir, f'e8_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset=args.dataset, cells=[c['label'] for c in cells], policies=POL, metrics=list(e8s.METRICS), dt_names=dn, seeds=C['seeds'],
        n_streams=C['n_streams'], config_sha256=cfg_hash, features_sha256=fhash,
        keys='<repr>_<model>_<metric>[seed, cell, policy, offset]; _gain_err[seed, cell, offset, session]; _I<gradient>_<metric>[seed, policy, offset]')), **arrays)
    record.update(valid=True, problem=None, settings=settings)
    with open(os.path.join(out_dir, f'E8_summary_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E8_summary_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, settings=settings)


if __name__ == '__main__':
    main()
