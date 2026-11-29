"""E3.7.2: what a designer gets over time from constants fixed once, and from a schedule on the clock, against the
uncompensated classifier (plan frozen in e372_config.json).

E3.7.1 matched, for every device, two constants on S2 (g on all novel columns, h on the newest session) to the base
and newest-session accuracy of S1. Here nothing is matched. The pairs are numbers written in the plan, taken from
the standard split of E3.7.1 (device seeds 70-79, primary setting):
  fixed     the mean matched pair at 1 h, used at every offset
  table     the mean matched pair of each offset, used at that offset (a table on the time since the last write,
            which S2 already measures with its clock)
in three variants: 'standard' (from the standard split), 'formula' (g constant, h = (t / tau) ** -nu fitted to the
standard table: three numbers instead of fourteen) and, in part E, 'episodes' (from episodes 1-25 of E3.7.1, judged
on episodes 26-50).
They are applied unchanged to new devices (seeds 80-89) on the standard split (part A) and on the 50 random
episodes of E9 (part E, CEC features), at all 7 offsets.
Statements K1-K3 are fixed in the plan. Before the new numbers the script reproduces published results.

Usage:  python run_step.py --tag 2A_cifar100_cec e372_simulation.py --features cifar100_cec --part A
        python run_step.py --tag 2E_cifar100_cec e372_simulation.py --features cifar100_cec --part E
        (features: cifar100_cec, mini_imagenet_cec, cifar100_cfscil; part E only for the two CEC sets)
Outputs (results/):  e372_<part>_<features>_runs.npz, E372_<part>_<features>.json, E372_<part>_<features>.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e371_sim as s371             # first: it sets up the import paths
import e37_sim as s37
import e3_sim as e3s
import e2_rules as er
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
E35_DIR = os.path.normpath(os.path.join(HERE, '..', 'e35_backbone'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

say = e3sim.say
KEYS = ('base', 'older', 'newest', 'novel', 'all')
THREE = ('base', 'older', 'newest')
r_ = lambda x: f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]"


def weights_of(task):
    qs = task['sess'][task['L']]
    return np.array([(qs == k).sum() for k in range(int(task['sess'].max()) + 1)])


def plan_pairs(features, dts):
    """The pairs of the plan recomputed from the E3.7.1 result files (rounded as in the plan)."""
    zA = np.load(os.path.join(HERE, 'results', f'e371_A_{features}_runs.npz'))
    mA = json.loads(str(zA['meta_json']))
    std = zA['CL2N_PCMLike_pair'][:, :, mA['s1_gains'].index(1.0), :].astype(np.float64).mean(0)           # [offset, (g, h)]
    out = dict(standard=[[round(float(a), 4), round(float(b), 4)] for a, b in std])
    x, y = np.log(np.asarray(dts, dtype=float)), np.log(std[:, 1])
    slope, icpt = np.polyfit(x, y, 1)
    out['formula'] = dict(g=round(float(std[:, 0].mean()), 4), nu=round(float(-slope), 5), tau_s=round(float(np.exp(icpt / -slope)), 0))
    fe = os.path.join(HERE, 'results', f'e371_E_{features}_runs.npz')
    if os.path.exists(fe):
        zE = np.load(fe)
        mE = json.loads(str(zE['meta_json']))
        pe = zE['pair'][:25, :, :, mE['s1_gains'].index(1.0), :].astype(np.float64).mean((0, 1))               # episodes 1-25: [offset(3), (g, h)]
        out['episodes'] = {name: [round(float(a), 4), round(float(b), 4)] for name, (a, b) in zip(mE['offsets'], pe)}
    return out


def variants_of(P, dts, dn, j_dec):
    """name -> (fixed pair, list of one pair or None per offset)."""
    f = P['formula']
    V = dict(standard=(tuple(P['standard'][j_dec]), [tuple(p) for p in P['standard']]),
             formula=(None, [(f['g'], float((t / f['tau_s']) ** (-f['nu']))) for t in dts]))
    if 'episodes' in P:
        V['episodes'] = (tuple(P['episodes'][dn[j_dec]]), [tuple(P['episodes'][n]) if n in P['episodes'] else None for n in dn])
    return V


def evaluate(R, V, near_g, near_h, n_off):
    """Per-session accuracies [seed, offset, session] of S1, S2, H and, for every variant, of S2 with its fixed pair
    and with its table (NaN where a variant has no pair); S2 on a small grid around the first fixed pair."""
    qs, K = R['qs'], R['K']
    nS = R['H0'].shape[0]
    o = {k: np.full((nS, n_off, K + 1), np.nan) for k in ['S1', 'S2'] + [f'{v}_{w}' for v in V for w in ('fixed', 'table')]}
    o['H'] = R['H0'][:, 0].copy()
    o['near'] = np.full((nS, n_off, len(near_g), len(near_h), K + 1), np.nan)
    for si in range(nS):
        for j in range(n_off):
            g2, g1 = R['grp'][(si, j)]['S2'], R['grp'][(si, j)]['S1']
            o['S1'][si, j] = s371.pair_acc(g1, 1.0, 1.0, qs, K)
            o['S2'][si, j] = s371.pair_acc(g2, 1.0, 1.0, qs, K)
            for v, (fx, tab) in V.items():
                if fx is not None:
                    o[f'{v}_fixed'][si, j] = s371.pair_acc(g2, fx[0], fx[1], qs, K)
                if tab[j] is not None:
                    o[f'{v}_table'][si, j] = s371.pair_acc(g2, tab[j][0], tab[j][1], qs, K)
            o['near'][si, j] = s371.grid_acc(g2, near_g, near_h, qs, K)
    return o


def statements(o, w, C, M, stat, j_dec, dn, variant, has_fixed, spread=None):
    """o: arrays [..., offset, session] with leading axes (seed) or (episode, seed). stat: mean and 95 % interval of
    an array over the leading axes. M: margins (pp) for base, older, newest. spread: optional function giving the SD
    of the episode means and the share of episodes whose mean is within 1 pp."""
    names = ['S1', 'S2', 'H'] + ([f'{variant}_fixed'] if has_fixed else []) + [f'{variant}_table']
    S = {k: {m: v * 100.0 for m, v in s371.summarise(o[k], w).items()} for k in names}                       # [..., offset]
    out = dict(trajectories={k: {m: [None if np.isnan(x) else round(float(x), 2) for x in S[k][m].reshape(-1, S[k][m].shape[-1]).mean(0)] for m in KEYS} for k in S})
    if has_fixed:
        F = S[f'{variant}_fixed']
        rng = lambda a: a.max(-1) - a.min(-1)
        K1 = {m: dict({k: stat(rng(S[k][m])) for k in ('S1', 'S2', 'H')}, fixed=stat(rng(F[m])), difference=stat(rng(S['S1'][m]) - rng(F[m])),
                      last_minus_first={k: stat(S[k][m][..., -1] - S[k][m][..., 0]) for k in ('S1', 'S2')} | dict(fixed=stat(F[m][..., -1] - F[m][..., 0]))) for m in THREE}
        out['K1'] = dict(ranges=K1, label='MORE STABLE' if all(K1[m]['difference']['lo95'] > 0 for m in ('base', 'newest')) else 'NOT SHOWN')
        d = {m: stat(F[m][..., j_dec] - S['S1'][m][..., j_dec]) for m in KEYS}
        low = all(d[m]['lo95'] > -1.0 for m in THREE)
        out['K2'] = dict(**d, label=('A FIXED PAIR IS AT LEAST AS GOOD' if any(d[m]['lo95'] > 0 for m in THREE) else 'WITHIN 1 PP OF S1') if low else 'NO FIXED PAIR SHOWN',
                         by_offset=[{m: float(np.mean(F[m][..., j] - S['S1'][m][..., j])) for m in THREE} for j in range(len(dn))])
    T = S[f'{variant}_table']
    rows = []
    for j in range(len(dn)):
        if np.isnan(T['base'][..., j]).all():
            continue
        e = {m: stat(T[m][..., j] - S['S1'][m][..., j]) for m in KEYS}
        tr = bool(all(e[m]['lo95'] > -M[m] and e[m]['hi95'] < M[m] for m in ('base', 'newest')) and e['older']['lo95'] > -M['older'])
        pt = bool(all(abs(e[m]['mean']) < 1.0 for m in ('base', 'newest')) and e['older']['mean'] > -1.0)
        row = dict(offset=dn[j], **e, tracks=tr, point_estimates_within_1pp=pt, older_better=bool(e['older']['lo95'] > 0))
        if spread is not None:
            row['newest_over_episodes'] = spread(T['newest'][..., j] - S['S1']['newest'][..., j])
        rows.append(row)
    out['K3'] = dict(by_offset=rows, offsets=len(rows), offsets_tracked=int(sum(r['tracks'] for r in rows)), offsets_within_1pp_on_average=int(sum(r['point_estimates_within_1pp'] for r in rows)),
                     label='TRACKS AT ALL OFFSETS' if all(r['tracks'] for r in rows) else 'DOES NOT TRACK AT ALL OFFSETS', margins_pp=M)
    return out


def near_pairs(o, w, C, stat, j_dec):
    """Description: pairs around the first fixed pair that meet the first label of K2 at the decision offset."""
    near = {m: v * 100.0 for m, v in s371.summarise(o['near'][..., j_dec, :, :, :], w).items()}                   # [..., g, h]
    s1 = {m: v[..., j_dec] * 100.0 for m, v in s371.summarise(o['S1'], w).items()}
    n_ok, best = 0, None
    for gi in range(o['near'].shape[-3]):
        for hi in range(o['near'].shape[-2]):
            st = {m: stat(near[m][..., gi, hi] - s1[m]) for m in THREE}
            if all(st[m]['lo95'] > -1.0 for m in THREE) and any(st[m]['lo95'] > 0 for m in THREE):
                n_ok += 1
                score = min(st[m]['lo95'] for m in THREE)
                if best is None or score > best[0]:
                    best = (score, gi, hi)
    return dict(n=int(o['near'].shape[-3] * o['near'].shape[-2]), meeting_the_rule=n_ok,
                best=None if best is None else dict(g=float(C['near_g_now'][best[1]]), h=float(C['near_h_now'][best[2]]), smallest_lower_end=float(best[0])),
                note='picked on these results: a description, not a statement')


def text_block(title, d, dn, j, pairs):
    T = d['trajectories']
    f = lambda x: '  --.-' if x is None else f'{x:6.1f}'
    L = [title, f"  pairs: fixed {pairs[0]}, table {pairs[1]}", f"  mean accuracy by offset ({', '.join(dn)}), %:"]
    for k in T:
        L.append(f"     {k.split('_')[-1] if '_' in k else k:6s} base" + ''.join(f(x) for x in T[k]['base']) + ' | older' + ''.join(f(x) for x in T[k]['older'])
                 + ' | newest' + ''.join(f(x) for x in T[k]['newest']) + ' | all' + ''.join(f(x) for x in T[k]['all']))
    if 'K1' in d:
        k1, k2 = d['K1'], d['K2']
        L.append('  K1 range over the 7 offsets (pp), S1 / S2 with the fixed pair / plain S2 / H, and S1 minus fixed: ' + '; '.join(
            f"{m} {k1['ranges'][m]['S1']['mean']:.2f} / {k1['ranges'][m]['fixed']['mean']:.2f} / {k1['ranges'][m]['S2']['mean']:.2f} / {k1['ranges'][m]['H']['mean']:.2f}, {r_(k1['ranges'][m]['difference'])}"
            for m in THREE) + f" -> {k1['label']}")
        L.append('     7 days minus 1 min (pp), S1 / fixed: ' + '; '.join(f"{m} {r_(k1['ranges'][m]['last_minus_first']['S1'])} / {r_(k1['ranges'][m]['last_minus_first']['fixed'])}" for m in THREE))
        L.append(f"  K2 S2 with the fixed pair minus S1 at {dn[j]}: base {r_(k2['base'])}, older novel {r_(k2['older'])}, newest {r_(k2['newest'])}, all-class {r_(k2['all'])} pp -> {k2['label']}")
    k3 = d['K3']
    L.append(f"  K3 S2 with the table minus S1 (base, older novel, newest; pp; margins {k3['margins_pp']}): {k3['offsets_tracked']} of {k3['offsets']} offsets track, "
             f"{k3['offsets_within_1pp_on_average']} within 1 pp on average -> {k3['label']}")
    for y in k3['by_offset']:
        L.append(f"     {y['offset']:7s} {r_(y['base'])}, {r_(y['older'])}{' (older better)' if y['older_better'] else ''}, {r_(y['newest'])} {'tracks' if y['tracks'] else 'no'}"
                 + (f" | newest over episodes: SD {y['newest_over_episodes']['sd']:.2f}, {y['newest_over_episodes']['share_within_1pp'] * 100:.0f} % of episode means within 1 pp" if 'newest_over_episodes' in y else ''))
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--features', required=True, choices=['cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil'])
    ap.add_argument('--part', required=True, choices=['A', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements, no regression')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e372_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e36_config.json'))
    cfg37 = e3sim.load_json(os.path.join(HERE, 'e37_config.json'))
    cfg371 = e3sim.load_json(os.path.join(HERE, 'e371_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e372_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e37', cfg37), ('e371', cfg371), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e372_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e372_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    dataset, backbone = args.features.rsplit('_', 1)
    if backbone == 'cfscil' and args.part == 'E':
        raise SystemExit('part E needs the features of all novel training images, which exist for the CEC backbones only: stop')
    fdir = args.synthetic or (os.path.join(e3s.E1_DIR, 'features') if backbone == 'cec' else os.path.join(E35_DIR, 'features'))
    feat = np.load(os.path.join(fdir, f'features_{dataset}_{backbone}.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg37['features_sha256'][args.features]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    C, C36 = dict(cfg['common']), cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    P = C['pairs'][args.features]
    V = variants_of(P, dts, dn, j_dec)
    if args.part == 'A':
        V.pop('episodes', None)
    fixed = V['standard'][0]
    M = {k: float(v) for k, v in C['margins_pp'][args.features].items()}
    C['near_g_now'] = [round(fixed[0] + x, 4) for x in C['near_g_steps']]
    C['near_h_now'] = [round(fixed[1] + x, 4) for x in C['near_h_steps']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, features=args.features, part=args.part, code_test=test,
                  pairs=P)
    rep0, mod0, _ = C36['settings'][0]
    model = e3s.make_model(mod0, C36['device_params'][mod0])
    task0 = e33s.build_task_general(feat, rep0, 60, 5)
    acc11 = lambda r, key, n_s: np.array([[s371.pair_acc(r['grp'][(si, p)][key], 1.0, 1.0, r['qs'], r['K']) for p in range(len(dts))] for si in range(n_s)])
    novel = None
    if args.part == 'E':
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
    if not test:
        reg = {}
        # the pairs written in the plan are those computed from the E3.7.1 result files
        z1 = np.load(os.path.join(HERE, 'results', f'e371_A_{args.features}_runs.npz'))
        m1 = json.loads(str(z1['meta_json']))
        okp = e3sim.jsonable(plan_pairs(args.features, dts)) == e3sim.jsonable(P)
        reg['pairs of the plan = pairs computed from the E3.7.1 result files'] = dict(ok=bool(okp), mismatching=[] if okp else ['pairs'])
        if backbone == 'cec':
            z, pre, rs = np.load(os.path.join(s37.E3_DIR, 'results', f'e36_{dataset}_runs.npz')), 'T_', C36['seeds']
        else:
            z, pre, rs = np.load(os.path.join(E35_DIR, 'results', 'e35_cifar100_runs.npz')), '', cfg37['common']['seeds_regression_cfscil']
        Pz = json.loads(str(z['meta_json']))['policies']
        r = s371.simulate(task0, model, rs, wt, dts, [])
        bad = [k for k in ('S2', 'S1') if not np.array_equal(acc11(r, k, len(rs)), z[f'{pre}{rep0}_{mod0}_acc_sess'][:, 0, Pz.index(k)])]
        if r['shortcut_mismatches']:
            bad.append('three-group rule against the full argmax')
        reg[f'{rep0} {mod0} against {"E3.6" if backbone == "cec" else "E3.5"}'] = dict(ok=not bad, mismatching=bad)
        # one pair of E3.7.1 on two of its devices
        sw = [float(x) for x in cfg371['common']['software_pair'][args.features]]
        r = s371.simulate(task0, model, m1['seeds'][:2], wt, dts, [])
        mine = np.array([[(s371.pair_acc(r['grp'][(si, p)]['S2'], sw[0], sw[1], r['qs'], r['K']) - s371.pair_acc(r['grp'][(si, p)]['S1'], 1.0, 1.0, r['qs'], r['K'])) * 100.0
                          for p in range(len(dts))] for si in range(2)])
        ok1 = bool(np.allclose(mine, z1[f'{rep0}_{mod0}_fixed_software'][:2], rtol=0, atol=1e-3))
        reg['a fixed pair of E3.7.1, two devices'] = dict(ok=ok1, mismatching=[] if ok1 else ['fixed_software'])
        if args.part == 'E':
            PE = cfg['parts']['E']
            z9 = np.load(os.path.join(E9_DIR, 'results', f'e9_{dataset}_runs.npz'))
            m9 = json.loads(str(z9['meta_json']))
            e = PE['regression_episode']
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            te = e9s.build_task(fe, rep0)
            r = s371.simulate(te, model, PE['regression_seeds'], wt, dts, [])
            rows = [m9['seeds'].index(x) for x in PE['regression_seeds']]
            w9 = weights_of(te)
            bad = [f'{p}/{m}' for p in ('S2', 'S1') for m, k in (('acc_base', 'base'), ('acc_novel', 'novel'), ('acc_all', 'all'))
                   if not np.allclose(s371.summarise(acc11(r, p, len(rows)), w9)[k], z9[f'{rep0}_{mod0}_{m}'][e][rows][:, 0, m9['policies'].index(p), :], rtol=0, atol=1e-12)]
            reg[f'episode {e} of E9'] = dict(ok=not bad, mismatching=bad)
        say('regression: ' + ', '.join(f"{k} {'OK' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E372_{args.part}_{args.features}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE3.7.2 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    text = [f'E3.7.2 {args.features}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}; {rep0} + {mod0}; intervals over the devices (part E: over episodes and devices).', '']
    meta = dict(features=args.features, part=args.part, dt_names=dn, seeds=C['seeds'], pairs=P,
                near_g=C['near_g_now'], near_h=C['near_h_now'], config_sha256=cfg_hash, features_sha256=fhash,
                keys='S1, S2, H, <variant>_fixed, <variant>_table [seed, offset, session] and near[seed, offset, g, h, session] (part E: a leading episode axis); accuracies are fractions')
    mismatches = 0
    res, blocks = {}, []
    show = lambda v: (None if V[v][0] is None else tuple(round(x, 4) for x in V[v][0]), [None if p is None else (round(p[0], 4), round(p[1], 4)) for p in V[v][1]])
    if args.part == 'A':
        R = s371.simulate(task0, model, C['seeds'], wt, dts, [])
        mismatches += R['shortcut_mismatches']
        o = evaluate(R, V, C['near_g_now'], C['near_h_now'], len(dts))
        w = weights_of(task0)

        def stat(y):
            s_ = er.paired(y, cfg3)
            return {k: float(s_[k]) for k in ('mean', 'lo95', 'hi95')}
        for v in V:
            res[v] = statements(o, w, C, M, stat, j_dec, dn, v, V[v][0] is not None)
            blocks.append(text_block(f'[A, pairs: {v}] standard split, new devices (interval over devices only)', res[v], dn, j_dec, show(v)))
        res['pairs_near_the_fixed_pair'] = near_pairs(o, w, C, stat, j_dec)
    else:
        PE = cfg['parts']['E']
        acc = None
        for e in PE['episodes']:
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            task = e9s.build_task(fe, rep0)
            R = s371.simulate(task, model, C['seeds'], wt, dts, [])
            mismatches += R['shortcut_mismatches']
            oe = evaluate(R, V, C['near_g_now'], C['near_h_now'], len(dts))
            if acc is None:
                acc, w = {k: [] for k in oe}, weights_of(task)
            assert np.array_equal(w, weights_of(task))
            for k in acc:
                acc[k].append(oe[k])
            say(f'  episode {e}: done')
        o = {k: np.array(v) for k, v in acc.items()}

        def stat(y):
            t = e9s.two_way(y)
            return {k: float(t[k]) for k in ('mean', 'lo95', 'hi95')}
        spread = lambda y: dict(sd=float(y.mean(1).std(ddof=1)), share_within_1pp=float((np.abs(y.mean(1)) < 1.0).mean()))
        hold = [i for i, e in enumerate(PE['episodes']) if e in PE['held_out_episodes']]
        for v in V:
            res[v] = statements(o, w, C, M, stat, j_dec, dn, v, V[v][0] is not None, spread)
            blocks.append(text_block(f"[E, pairs: {v}] random episodes {PE['episodes'][0]}-{PE['episodes'][-1]} of E9, two-way intervals", res[v], dn, j_dec, show(v)))
        if 'episodes' in V and len(hold) > 1:
            oh = {k: x[hold] for k, x in o.items()}
            res['episodes_held_out'] = statements(oh, w, C, M, stat, j_dec, dn, 'episodes', True, spread)
            blocks.append(text_block(f"[E, pairs: episodes, on the episodes they were not taken from ({PE['held_out_episodes'][0]}-{PE['held_out_episodes'][-1]})]",
                                     res['episodes_held_out'], dn, j_dec, show('episodes')))
        res['pairs_near_the_fixed_pair'] = near_pairs(o, w, C, stat, j_dec)
    if mismatches:
        raise SystemExit('the three-group rule differs from the full argmax: stop')
    record.update(shortcut_mismatches=int(mismatches), **{('results' if not test else 'results_code_test'): res})
    p = res['pairs_near_the_fixed_pair']
    text.append('\n\n'.join(blocks) + f"\n\n  description: {p['meeting_the_rule']} of {p['n']} pairs around the standard fixed pair meet the first label of K2 at {dn[j_dec]}"
                + (f"; the best is ({p['best']['g']:.3f}, {p['best']['h']:.4f}), smallest lower end {p['best']['smallest_lower_end']:+.2f} pp" if p['best'] else '')
                + f"\n  three-group rule against the full argmax: {mismatches} mismatches")
    np.savez_compressed(os.path.join(out_dir, f'e372_{args.part}_{args.features}_runs{sfx}.npz'), meta_json=json.dumps(meta), **{k: v.astype(np.float32) for k, v in o.items()})
    record.update(valid=True, problem=None)
    with open(os.path.join(out_dir, f'E372_{args.part}_{args.features}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E372_{args.part}_{args.features}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.7.2 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
