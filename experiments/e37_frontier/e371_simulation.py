"""E3.7.1: can a designer reproduce on purpose what the bias gives to the newest session, and is the bias still
dominated then? (plan frozen in e371_config.json)

E3.7 compared the uncompensated classifier S1 with S2 plus one constant gain on all novel columns, at equal base
accuracy. S1 kept a large advantage on the newest session, which one gain cannot give. Here S2 gets two constants:
g on all novel columns and h in addition on the newest session. For every device I look for the pair at which S2
has the base accuracy and the newest-session accuracy of S1, and compare what is left: the accuracy of the novel
sessions before the newest one.

Parts (device seeds 70-79, ideal periphery)
  A  standard split, the 4 settings, after the last write: the grid of (g, h), S1 with a gain, the family between
     S2 and S1; for the primary setting the same comparisons after sessions 2, 4 and 6 as well
  E  primary setting on the 50 random episodes of E9 (CEC features only) at 1 h, 1 day and 7 days; run after part
     A of the same feature set, whose matched pair at 1 h it applies unchanged
Statements G1-G6 are fixed in the plan. Before the new numbers the script reproduces published results bit for bit
(E3.6 or E3.5 at g = h = 1 and at s = 0 and 1, the E3.7 curve on two devices, one episode of E9).

Usage:  python run_step.py --tag 1A_cifar100_cec e371_simulation.py --features cifar100_cec --part A
        python run_step.py --tag 1E_cifar100_cec e371_simulation.py --features cifar100_cec --part E
        (features: cifar100_cec, mini_imagenet_cec, cifar100_cfscil; part E only for the two CEC sets)
Outputs (results/):  e371_<part>_<features>_runs.npz, E371_<part>_<features>.json, E371_<part>_<features>.txt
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
hm = lambda b, n: 2.0 * b * n / np.maximum(b + n, 1e-12)
KEYS = ('base', 'novel', 'older', 'newest', 'all')


STATUS = ('ok', 'below', 'not reached', 'base')
r_ = lambda x: f"{x['mean']:+.2f} [{x['lo95']:+.2f}, {x['hi95']:+.2f}]" if x.get('lo95') is not None else f"{x['mean']:+.2f} [no interval]"


def weights_of(task):
    qs = task['sess'][task['L']]
    return np.array([(qs == k).sum() for k in range(int(task['sess'].max()) + 1)])


def ci(d, cfg3):
    """Mean and 95 % interval over the 10 devices; without an interval if a device is missing."""
    d = np.asarray(d, dtype=float)
    if np.isnan(d).any():
        return dict(mean=float(np.nanmean(d)) if (~np.isnan(d)).any() else float('nan'), se=None, lo95=None, hi95=None)
    st = er.paired(d, cfg3)
    return {k: float(st[k]) for k in ('mean', 'se', 'lo95', 'hi95')}


def label_of(st, status):
    """Label of a matched comparison from the interval of its quantity and the matching status of every cell."""
    status = np.asarray(status)
    if (status == STATUS.index('not reached')).any():
        return 'NOT REACHED'
    if (status != 0).any():
        return 'OUT OF RANGE'
    lab = 'DOMINATED' if st['lo95'] > 0 else ('NOT DOMINATED' if st['hi95'] < 0 else 'UNDECIDED')
    return lab + (' (no difference larger than 0.5 pp)' if lab == 'UNDECIDED' and st['lo95'] > -0.5 and st['hi95'] < 0.5 else '')


def one_gain(curve, point, G):
    """curve[g, session] of S2 with one gain, point[session]: at the base accuracy of the point, per-session
    accuracies of the curve minus the point (pp), the gain, status (0 ok, 3 base not matched)."""
    ga = np.asarray(G, dtype=float)
    ge, inside, _ = s37.gain_at_base(curve[:, 0], ga, point[0])
    d = np.array([(np.interp(ge, ga, curve[:, k]) - point[k]) * 100.0 for k in range(curve.shape[-1])])
    return (d, ge, 0) if inside else (d * np.nan, np.nan, 3)


def two_gains(grid, grp, point, G, H, qs, K, mask=None):
    """grid[g, h, session] of S2, point[session] of the other classifier. Returns the per-session differences (pp)
    of the interpolated point and of the classifier evaluated exactly at the matched pair, the pair, the status."""
    m = s371.match_two(grid, G, H, point[0], point[-1])
    if m['status'] != 'ok':
        nan = np.full(len(point), np.nan)
        return nan, nan, (np.nan, np.nan), STATUS.index(m['status']), m['falls']
    exact = s371.pair_acc(grp, m['g'], m['h'], qs, K, mask)
    return (m['sess'] - point) * 100.0, (exact - point) * 100.0, (m['g'], m['h']), 0, m['falls']


def analyse(R, C, n_pos):
    """All matched comparisons of one simulated task, per device and offset position. Arrays [seed, position, ...]."""
    G, H, qs, K = C['g'], C['h'], R['qs'], R['K']
    h1 = H.index(1.0)
    nS = R['A'].shape[0]
    even = (np.arange(len(qs)) % 2) == 0
    X = C['s1_gains']
    o = dict(S1=np.full((nS, n_pos, len(X), K + 1), np.nan), S2=np.full((nS, n_pos, K + 1), np.nan), curve=np.full((nS, n_pos, len(G), K + 1), np.nan),
             two=np.full((nS, n_pos, len(X), K + 1), np.nan), two_exact=np.full((nS, n_pos, len(X), K + 1), np.nan), pair=np.full((nS, n_pos, len(X), 2), np.nan),
             two_status=np.zeros((nS, n_pos, len(X)), dtype=np.int64), falls=np.zeros((nS, n_pos), dtype=np.int64),
             one=np.full((nS, n_pos, len(X), K + 1), np.nan), one_gain=np.full((nS, n_pos, len(X)), np.nan), one_status=np.zeros((nS, n_pos, len(X)), dtype=np.int64),
             held=np.full((nS, n_pos, K + 1), np.nan), held_pair=np.full((nS, n_pos, 2), np.nan), held_status=np.zeros((nS, n_pos), dtype=np.int64),
             fixed={k: np.full((nS, n_pos, K + 1), np.nan) for k in C['fixed_pairs_now']}, grid=None)
    if C.get('keep_grid'):
        o['grid'] = np.full((nS, n_pos, len(G), len(H), K + 1), np.nan, dtype=np.float32)
    for si in range(nS):
        for p in range(n_pos):
            g2, g1 = R['grp'][(si, p)]['S2'], R['grp'][(si, p)]['S1']
            grid = s371.grid_acc(g2, G, H, qs, K)
            if o['grid'] is not None:
                o['grid'][si, p] = grid
            o['curve'][si, p] = grid[:, h1]
            o['S2'][si, p] = grid[G.index(1.0), h1]
            for xi, x in enumerate(X):
                pt = s371.pair_acc(g1, x, 1.0, qs, K)
                o['S1'][si, p, xi] = pt
                o['two'][si, p, xi], o['two_exact'][si, p, xi], o['pair'][si, p, xi], o['two_status'][si, p, xi], f = two_gains(grid, g2, pt, G, H, qs, K)
                o['one'][si, p, xi], o['one_gain'][si, p, xi], o['one_status'][si, p, xi] = one_gain(grid[:, h1], pt, G)
                if x == 1.0:
                    o['falls'][si, p] = f
            pt = o['S1'][si, p, X.index(1.0)]
            for k, (gf, hf) in C['fixed_pairs_now'].items():
                o['fixed'][k][si, p] = (grid[G.index(gf), H.index(hf)] - pt) * 100.0
            # held out: the pair is matched on the even-numbered test queries and evaluated on the odd-numbered ones
            ge = s371.grid_acc(g2, G, H, qs, K, even)
            m = s371.match_two(ge, G, H, *s371.pair_acc(g1, 1.0, 1.0, qs, K, even)[[0, -1]])
            o['held_status'][si, p] = STATUS.index(m['status'])
            if m['status'] == 'ok':
                o['held'][si, p] = (s371.pair_acc(g2, m['g'], m['h'], qs, K, ~even) - s371.pair_acc(g1, 1.0, 1.0, qs, K, ~even)) * 100.0
                o['held_pair'][si, p] = (m['g'], m['h'])
    return o


def newest_weight(q):
    """Weight of the newest session in the novel score above which the point wins against the one-gain curve."""
    a, b = q['older']['mean'], q['newest']['mean']
    return float(a / (a - b)) if (a > 0 > b) else float('nan')


def describe(o, R, w, C, cfg3, names, j_dec_pos):
    """Statements of one task on the standard split from the arrays of analyse(). names: offset names by position."""
    st = lambda x: ci(x, cfg3)
    X = C['s1_gains']
    x1 = X.index(1.0)
    K = R['K']
    stats = lambda d: {k: st(v) for k, v in s371.summarise(d, w).items()}
    lv = lambda a: {k: [round(float(v), 3) for v in (s371.summarise(a, w)[k] * 100).mean(0)] for k in KEYS}
    out = dict(levels=dict(S1=lv(o['S1'][:, :, x1]), S2=lv(o['S2']), H=lv(R['H0'][:, 0]), Hs=lv(R['H0'][:, 1])), uniform_newest_weight=1.0 / K)
    G1, G3, G6 = {f'{x:g}': [] for x in X}, {f'{x:g}': [] for x in X}, []
    for p, name in enumerate(names):
        for xi, x in enumerate(X):
            q, qe = stats(o['two'][:, p, xi]), stats(o['two_exact'][:, p, xi])
            s_ = o['two_status'][:, p, xi]
            G1[f'{x:g}'].append(dict(offset=name, older=q['older'], novel=q['novel'], all=q['all'], label=label_of(q['older'], s_), status_counts={n: int((s_ == i).sum()) for i, n in enumerate(STATUS)},
                                     g=float(np.nanmean(o['pair'][:, p, xi, 0])) if (s_ == 0).any() else None, h=float(np.nanmean(o['pair'][:, p, xi, 1])) if (s_ == 0).any() else None,
                                     exact=dict(older=qe['older'], base=qe['base'], newest=qe['newest'], label=label_of(qe['older'], s_),
                                                mean_abs_base=float(np.nanmean(np.abs(o['two_exact'][:, p, xi, 0]))) if (s_ == 0).any() else None,
                                                mean_abs_newest=float(np.nanmean(np.abs(o['two_exact'][:, p, xi, -1]))) if (s_ == 0).any() else None),
                                     per_session=[st(o['two'][:, p, xi, k]) for k in range(K + 1)], newest_falls=int(o['falls'][:, p].sum())))
            q1 = stats(o['one'][:, p, xi])
            s1 = o['one_status'][:, p, xi]
            G3[f'{x:g}'].append(dict(offset=name, novel=q1['novel'], newest=q1['newest'], older=q1['older'], label=label_of(q1['novel'], s1), devices_inside=int((s1 == 0).sum()),
                                     equivalent_gain=float(np.nanmean(o['one_gain'][:, p, xi])) if (s1 == 0).any() else None, newest_weight_at_which_it_wins=newest_weight(q1)))
        qh = stats(o['held'][:, p])
        sh = o['held_status'][:, p]
        conf = bool((sh == 0).all() and qh['older']['lo95'] > 0 and qh['base']['lo95'] > -C['margin_pp'] and qh['newest']['lo95'] > -C['margin_pp'])
        G6.append(dict(offset=name, base=qh['base'], older=qh['older'], newest=qh['newest'], all=qh['all'], devices_matched=int((sh == 0).sum()), confirms=conf))
    e = G1['1'][j_dec_pos]['exact']
    out.update(G1=G1['1'], G1_label=G1['1'][j_dec_pos]['label'], G1_against_S1_with_gain={k: v for k, v in G1.items() if k != '1'},
               G3_one_gain=G3['1'], G4_S1_with_gain={k: v for k, v in G3.items() if k != '1'}, G6_held_out=G6,
               interpolation_flag=bool(e['mean_abs_base'] is not None and (e['mean_abs_base'] > C['flag_base_pp'] or e['mean_abs_newest'] > C['flag_newest_pp'])),
               G5_fixed_pairs={k: dict(pair=list(C['fixed_pairs_now'][k]), by_offset=[dict(offset=name, **stats(o['fixed'][k][:, p])) for p, name in enumerate(names)]) for k in o['fixed']})
    if R['A'].shape[1]:
        fam = s371.summarise(R['A'], w)
        out['family'] = dict(strength=C['strengths'], at_decision={k: [round(float(v), 3) for v in (fam[k][:, :, j_dec_pos] * 100).mean(0)] for k in KEYS})
    return out


def text_block(title, d, names, j, C):
    L5 = lambda k: ' / '.join(f"{d['levels'][k][m][j]:.2f}" for m in KEYS)
    t, t3, e = d['G1'][j], d['G3_one_gain'][j], d['G1'][j]['exact']
    pr = lambda x: f"({x['g']:.2f}, {x['h']:.2f})" if x['g'] is not None else '(none)'
    sc = lambda x: ', '.join(f'{v} {k}' for k, v in x['status_counts'].items() if v)
    L = [title,
         f"  at {names[j]} (%; base / novel / older novel / newest / all-class): S1 {L5('S1')} | H {L5('H')} | S2 {L5('S2')}",
         f"  G1 S2 with (g, h) at the base and newest-session accuracy of S1, minus S1: older novel sessions {r_(t['older'])} pp, all-class {r_(t['all'])} pp, mean pair {pr(t)}, devices: {sc(t)} -> {t['label']}",
         f"     evaluated exactly at each device's pair: older {r_(e['older'])} -> {e['label']}; base {r_(e['base'])}, newest {r_(e['newest'])}; mean |mismatch| base {e['mean_abs_base'] if e['mean_abs_base'] is None else round(e['mean_abs_base'], 3)}, "
         f"newest {e['mean_abs_newest'] if e['mean_abs_newest'] is None else round(e['mean_abs_newest'], 3)} pp" + (' FLAGGED' if d['interpolation_flag'] else ''),
         '     by offset: ' + '; '.join(f"{x['offset']} {r_(x['older'])} {pr(x)} {x['label']}" for x in d['G1']),
         f"     session by session at {names[j]} (1 ... newest): " + '; '.join(f"{x['mean']:+.2f}" for x in t['per_session'][1:]) + f" | next-to-newest session: {r_(t['per_session'][-2])}",
         '     against S1 with a gain x on its novel columns (older novel, by offset): ' + ' | '.join(
             f"x = {k}: " + '; '.join(f"{y['offset']} {y['older']['mean']:+.2f} {y['label'][:9]}" for y in v) for k, v in d['G1_against_S1_with_gain'].items()),
         f"  G3 one gain (the quantity of E3.7) at {names[j]}: novel {r_(t3['novel'])} pp -> {t3['label']}; newest {r_(t3['newest'])}; S1 wins if the newest session weighs more than "
         f"{t3['newest_weight_at_which_it_wins']:.3f} of the novel score (uniform: {d['uniform_newest_weight']:.3f})",
         '     by offset: ' + '; '.join(f"{x['offset']} {r_(x['novel'])} {x['label']}" for x in d['G3_one_gain']),
         '  G4 one gain against S1 with a gain x (novel, by offset; label at ' + names[j] + ' counts, the others describe): ' + ' | '.join(
             f"x = {k}: " + '; '.join(f"{y['offset']} {y['novel']['mean']:+.2f} {y['label'][:9]}" for y in v) for k, v in d['G4_S1_with_gain'].items()),
         '  G5 S2 with a fixed pair minus S1 (base, older, newest; pp): ' + ' | '.join(
             f"{k} ({v['pair'][0]:g}, {v['pair'][1]:g}) at {names[j]}: {r_(v['by_offset'][j]['base'])}, {r_(v['by_offset'][j]['older'])}, {r_(v['by_offset'][j]['newest'])}" for k, v in d['G5_fixed_pairs'].items()),
         '  G6 pair matched on the even-numbered test queries, evaluated on the odd-numbered ones (base, older, newest; pp): ' + '; '.join(
             f"{x['offset']} {x['base']['mean']:+.2f}, {r_(x['older'])}, {x['newest']['mean']:+.2f} {'CONFIRMS' if x['confirms'] else 'does not confirm'} ({x['devices_matched']}/10)" for x in d['G6_held_out'])]
    if 'family' in d:
        f = d['family']
        L.append(f"  family between S2 (0) and S1 (1) at {names[j]}, strength: " + ', '.join(f'{x:g}' for x in f['strength'])
                 + ''.join(f"\n     {k + ':':10s} " + ', '.join(f'{x:.1f}' for x in f['at_decision'][k]) for k in ('base', 'older', 'newest', 'all')))
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--features', required=True, choices=['cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil'])
    ap.add_argument('--part', required=True, choices=['A', 'E'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files; suffix _synthetic, no statements, no regression')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e371_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s37.E3_DIR, 'e36_config.json'))
    cfg37 = e3sim.load_json(os.path.join(HERE, 'e37_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e371_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e37', cfg37), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e371_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e371_config.json (LF-normalized SHA-256): {pin}: stop')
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
    for k in ('g', 'h', 'strengths', 's1_gains'):
        C[k] = [float(x) for x in C[k]]
    sw = tuple(float(x) for x in C['software_pair'][args.features])
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, features=args.features, part=args.part, code_test=test)
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])
    settings = C36['settings']
    rep0, mod0, _ = settings[0]
    acc11 = lambda r, key, n_s, n_p: np.array([[s371.pair_acc(r['grp'][(si, p)][key], 1.0, 1.0, r['qs'], r['K']) for p in range(n_p)] for si in range(n_s)])
    novel = None
    if args.part == 'E':
        novel = np.load(os.path.join(args.synthetic or os.path.join(E9_DIR, 'features'), f'features_{dataset}_cec_novel_train.npz'))
        if not test and e33sim.arrays_sha256(novel) != cfg9['novel_features_sha256'][dataset]:
            raise SystemExit('the features of the novel training images are not those of E9: stop')
    if not test:
        reg = {}
        if backbone == 'cec':
            z, pre, rs = np.load(os.path.join(s37.E3_DIR, 'results', f'e36_{dataset}_runs.npz')), 'T_', C36['seeds']
        else:
            z, pre, rs = np.load(os.path.join(E35_DIR, 'results', 'e35_cifar100_runs.npz')), '', cfg37['common']['seeds_regression_cfscil']
        Pz = json.loads(str(z['meta_json']))['policies']
        for rep, mod, _ in (settings if args.part == 'A' else settings[:1]):
            r = s371.simulate(e33s.build_task_general(feat, rep, 60, 5), model_of(mod), rs, wt, dts, [0.0, 1.0])
            old = lambda p: z[f'{pre}{rep}_{mod}_acc_sess'][:, 0, Pz.index(p)]
            bad = [n for n, a, p in (('S2', acc11(r, 'S2', len(rs), len(dts)), 'S2'), ('S1', acc11(r, 'S1', len(rs), len(dts)), 'S1'), ('family 0', r['A'][:, 0], 'S2'),
                                     ('family 1', r['A'][:, 1], 'S1'), ('H', r['H0'][:, 0], 'H'), ('Hs', r['H0'][:, 1], 'Hs')) if not np.array_equal(a, old(p))]
            if r['shortcut_mismatches']:
                bad.append('three-group rule against the full argmax')
            reg[f'{rep} {mod}'] = dict(ok=not bad, mismatching=bad)
        z7 = np.load(os.path.join(HERE, 'results', f'e37_A_{args.features}_runs.npz'))
        m7 = json.loads(str(z7['meta_json']))
        r = s371.simulate(e33s.build_task_general(feat, rep0, 60, 5), model_of(mod0), m7['seeds'][:2], wt, dts, [])
        mine = np.array([[s371.grid_acc(r['grp'][(si, p)]['S2'], m7['gains'], [1.0], r['qs'], r['K'])[:, 0] for p in range(len(dts))] for si in range(2)])   # [seed, offset, gain, session]
        ok7 = np.array_equal(np.moveaxis(mine, 1, 2), z7[f'{rep0}_{mod0}_acc_sess'][:2, m7['policies'].index('S2')])
        reg['E3.7 curve of S2, two devices'] = dict(ok=bool(ok7), mismatching=[] if ok7 else ['S2 curve'])
        if args.part == 'E':
            PE = cfg['parts']['E']
            z9 = np.load(os.path.join(E9_DIR, 'results', f'e9_{dataset}_runs.npz'))
            m9 = json.loads(str(z9['meta_json']))
            e = PE['regression_episode']
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            te = e9s.build_task(fe, rep0)
            r = s371.simulate(te, model_of(mod0), PE['regression_seeds'], wt, dts, [])
            rows = [m9['seeds'].index(x) for x in PE['regression_seeds']]
            w9 = weights_of(te)
            bad = [f'{p}/{m}' for p in ('S2', 'S1') for m, k in (('acc_base', 'base'), ('acc_novel', 'novel'), ('acc_all', 'all'))
                   if not np.allclose(s371.summarise(acc11(r, p, len(rows), len(dts)), w9)[k], z9[f'{rep0}_{mod0}_{m}'][e][rows][:, 0, m9['policies'].index(p), :], rtol=0, atol=1e-12)]
            reg[f'episode {e} of E9'] = dict(ok=not bad, mismatching=bad)
        say('regression: ' + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items()))
        record['regression'] = reg
        if not all(v['ok'] for v in reg.values()):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E371_{args.part}_{args.features}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE3.7.1 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    arrays = {}
    text = [f'E3.7.1 {args.features}, part {args.part}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}; g {C["g"][0]:.2f} to {C["g"][-1]:.2f}, h {C["h"][0]:.3f} to {C["h"][-1]:.3f}; intervals over the devices (part E: over episodes and devices).', '']
    meta = dict(features=args.features, part=args.part, g=C['g'], h=C['h'], strengths=C['strengths'], s1_gains=C['s1_gains'], dt_names=dn, seeds=C['seeds'], status=list(STATUS),
                config_sha256=cfg_hash, features_sha256=fhash)

    def keep(prefix, o, R, full):
        for k in ('S1', 'S2', 'curve', 'two', 'two_exact', 'pair', 'one', 'one_gain', 'held', 'held_pair'):
            arrays[f'{prefix}_{k}'] = o[k].astype(np.float32)
        for k in ('two_status', 'one_status', 'held_status', 'falls'):
            arrays[f'{prefix}_{k}'] = o[k]
        for k, v in o['fixed'].items():
            arrays[f'{prefix}_fixed_{k}'] = v.astype(np.float32)
        arrays[f'{prefix}_A'], arrays[f'{prefix}_H0'] = R['A'].astype(np.float32), R['H0'].astype(np.float32)
        if full and o['grid'] is not None:
            arrays[f'{prefix}_grid'] = o['grid']

    if args.part == 'A':
        out = {}
        for rep, mod, role in settings:
            t0 = time.time()
            Cs = dict(C, fixed_pairs_now=dict(software=sw), keep_grid=(role == 'primary'))
            task = e33s.build_task_general(feat, rep, 60, 5)
            R = s371.simulate(task, model_of(mod), C['seeds'], wt, dts, C['strengths'])
            if R['shortcut_mismatches']:
                raise SystemExit('the three-group rule differs from the full argmax: stop')
            o = analyse(R, Cs, len(dts))
            d = describe(o, R, weights_of(task), Cs, cfg3, dn, j_dec)
            d.update(role=role, counts_as_statement=bool(role == 'primary' and not test))
            keep(f'{rep}_{mod}', o, R, True)
            blk = text_block(f'[{rep} + {mod}] ({role})', d, dn, j_dec, Cs)
            if role == 'primary':
                d['stages'] = []
                for k in C['stages']:
                    tk = s371.truncate(task, k)
                    Rk = s371.simulate(tk, model_of(mod), C['seeds'], wt[:k + 1], dts, [], only=[j_dec])
                    ok_ = analyse(Rk, dict(Cs, keep_grid=False), 1)
                    dk = describe(ok_, Rk, weights_of(tk), Cs, cfg3, [dn[j_dec]], 0)
                    d['stages'].append(dict(after_session=k, **{x: dk[x] for x in ('levels', 'G1', 'G1_label', 'G3_one_gain', 'G6_held_out', 'uniform_newest_weight')}))
                    keep(f'{rep}_{mod}_stage{k}', ok_, Rk, False)
                    say(f'  after session {k}: done')
                blk += f"\n  after earlier sessions at {dn[j_dec]} (devices drawn with the same seeds for the shorter task): " + '; '.join(
                    f"after session {s['after_session']}: G1 older {r_(s['G1'][0]['older'])} {s['G1'][0]['label']}, G3 novel {r_(s['G3_one_gain'][0]['novel'])} {s['G3_one_gain'][0]['label']}" for s in d['stages'])
            out[f'{rep}_{mod}'] = d
            text.append(blk + ('' if role == 'primary' else '\n  [reported only]'))
            say(f'{rep} + {mod}: done ({time.time() - t0:.0f} s)')
        record['settings'] = out
        meta['keys'] = ('<repr>_<model>[_stage<k>]_<array>, first axes [seed, offset]: S1[.., x, session], S2[.., session], curve[.., g, session] (S2 with one gain), two / two_exact[.., x, session] '
                        '(pp, S2 at the matched pair minus S1 with gain x; interpolated / exact), pair[.., x, (g, h)], two_status[.., x], one[.., x, session], one_gain[.., x], held[.., session], '
                        'fixed_<name>[.., session], A[seed, strength, offset, session], H0[seed, (H, Hs), offset, session], grid[.., g, h, session] (primary setting); accuracies are fractions')
    else:
        PE = cfg['parts']['E']
        jj = [dn.index(x) for x in PE['offsets']]
        names = PE['offsets']
        pd_ = names.index(dn[j_dec])
        fa = os.path.join(out_dir, f'E371_A_{args.features}{sfx}.json')
        if not os.path.exists(fa):
            raise SystemExit('part A of this feature set must be run first (part E applies its matched pair): stop')
        ga = e3sim.load_json(fa)
        if ga['config_sha256'] != cfg_hash:
            raise SystemExit('part A was run with another plan: stop')
        a1 = ga['settings'][f'{rep0}_{mod0}']['G1'][j_dec]
        snap = lambda v, grid: float(grid[int(np.argmin(np.abs(np.asarray(grid) - v)))])
        pairs = dict(software=sw)
        if a1['g'] is not None:
            pairs['from_part_A'] = (snap(a1['g'], C['g']), snap(a1['h'], C['h']))
        Cs = dict(C, fixed_pairs_now=pairs, keep_grid=False)
        acc = None
        for ei, e in enumerate(PE['episodes']):
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            task = e9s.build_task(fe, rep0)
            R = s371.simulate(task, model_of(mod0), C['seeds'], wt, dts, [], only=jj)
            if R['shortcut_mismatches']:
                raise SystemExit('the three-group rule differs from the full argmax: stop')
            o = analyse(R, Cs, len(jj))
            if acc is None:
                w = weights_of(task)
                acc = {k: [] for k in ('S1', 'S2', 'curve', 'two', 'two_exact', 'pair', 'two_status', 'one', 'one_gain', 'one_status', 'held', 'held_status')}
                accf = {k: [] for k in pairs}
            for k in acc:
                acc[k].append(o[k])
            for k in pairs:
                accf[k].append(o['fixed'][k])
            say(f'  episode {e}: done')
        A = {k: np.array(v) for k, v in acc.items()}                                  # [episode, device, offset, ...]
        F = {k: np.array(v) for k, v in accf.items()}
        for k, v in A.items():
            arrays[k] = v if v.dtype.kind == 'i' else v.astype(np.float32)
        for k, v in F.items():
            arrays[f'fixed_{k}'] = v.astype(np.float32)
        x1 = C['s1_gains'].index(1.0)

        def tw(y):
            """Two-way summary; without an interval if a cell is missing."""
            if np.isnan(y).any():
                return dict(mean=float(np.nanmean(y)) if (~np.isnan(y)).any() else float('nan'), lo95=None, hi95=None, share_of_episode_means_positive=None)
            t = e9s.two_way(y)
            t['share_of_episode_means_positive'] = float((y.mean(1) > 0).mean())
            return t
        sm = lambda d: {k: tw(v) for k, v in s371.summarise(d, w).items()}
        rows = []
        for p, name in enumerate(names):
            s2, s1 = A['two_status'][:, :, p, x1], A['one_status'][:, :, p, x1]
            q, qe, q1, qh = sm(A['two'][:, :, p, x1]), sm(A['two_exact'][:, :, p, x1]), sm(A['one'][:, :, p, x1]), sm(A['held'][:, :, p])
            fx = {k: sm(v[:, :, p]) for k, v in F.items()}
            for k, v in fx.items():
                v['at_least_as_good'] = bool(all(v[m]['lo95'] is not None and v[m]['lo95'] > -C['margin_pp'] for m in ('base', 'older', 'newest')) and any(v[m]['lo95'] > 0 for m in ('base', 'older', 'newest')))
            rows.append(dict(offset=name,
                             G2=dict(older=q['older'], all=q['all'], label=label_of(q['older'], s2), status_shares={n: float((s2 == i).mean()) for i, n in enumerate(STATUS)},
                                     g=float(np.nanmean(A['pair'][:, :, p, x1, 0])), h=float(np.nanmean(A['pair'][:, :, p, x1, 1])),
                                     exact=dict(older=qe['older'], base=qe['base'], newest=qe['newest'], label=label_of(qe['older'], s2)),
                                     per_session=[tw(A['two'][:, :, p, x1, k]) for k in range(A['two'].shape[-1])]),
                             G3=dict(novel=q1['novel'], newest=q1['newest'], older=q1['older'], label=label_of(q1['novel'], s1), share_inside=float((s1 == 0).mean()),
                                     gain=tw(A['one_gain'][:, :, p, x1]), newest_weight_at_which_S1_wins=newest_weight(q1)),
                             G5=fx,
                             G6=dict(base=qh['base'], older=qh['older'], newest=qh['newest'], share_matched=float((A['held_status'][:, :, p] == 0).mean()),
                                     confirms=bool((A['held_status'][:, :, p] == 0).all() and qh['older']['lo95'] > 0 and qh['base']['lo95'] > -C['margin_pp'] and qh['newest']['lo95'] > -C['margin_pp']))))
        g5 = rows[pd_]['G5'].get('from_part_A')
        record['episodes'] = dict(setting=f'{rep0} + {mod0}', fixed_pairs={k: list(v) for k, v in pairs.items()}, by_offset=rows,
                                  G2_label=None if test else rows[pd_]['G2']['label'],
                                  G5_statement=None if (test or g5 is None) else ('A FIXED PAIR IS AT LEAST AS GOOD' if g5['at_least_as_good'] else 'NO FIXED PAIR SHOWN'))
        L = [f"[E] {rep0} + {mod0}, random episodes {PE['episodes'][0]}-{PE['episodes'][-1]} of E9, two-way intervals; fixed pairs: " + ', '.join(f'{k} ({v[0]:g}, {v[1]:g})' for k, v in pairs.items())]
        for x in rows:
            a = x['G2']
            L.append(f"  {x['offset']}: G2 older novel sessions {r_(a['older'])} pp, all-class {r_(a['all'])} pp, mean pair ({a['g']:.3f}, {a['h']:.3f}), cells: "
                     + ', '.join(f'{v * 100:.1f} % {k}' for k, v in a['status_shares'].items() if v)
                     + (f", {a['older']['share_of_episode_means_positive'] * 100:.0f} % of the episode means positive" if a['older']['share_of_episode_means_positive'] is not None else '') + f" -> {a['label']}"
                     f"\n     evaluated exactly at each pair: older {r_(a['exact']['older'])} -> {a['exact']['label']}; base {r_(a['exact']['base'])}, newest {r_(a['exact']['newest'])}"
                     f"\n     session by session (1 ... newest): " + '; '.join(f"{y['mean']:+.2f}" for y in a['per_session'][1:]) + f" | next-to-newest session: {r_(a['per_session'][-2])}"
                     f"\n     G3 one gain: novel {r_(x['G3']['novel'])} pp -> {x['G3']['label']}; newest {r_(x['G3']['newest'])}; S1 wins above a newest-session weight of {x['G3']['newest_weight_at_which_S1_wins']:.3f} (uniform 0.125)"
                     + ''.join(f"\n     G5 fixed pair {k} minus S1: base {r_(v['base'])}, older novel {r_(v['older'])}, newest {r_(v['newest'])}, all-class {r_(v['all'])} pp"
                               f" -> {'at least as good' if v['at_least_as_good'] else 'not shown'}" for k, v in x['G5'].items())
                     + f"\n     G6 matched on the even-numbered queries, evaluated on the odd-numbered: base {r_(x['G6']['base'])}, older {r_(x['G6']['older'])}, newest {r_(x['G6']['newest'])} "
                       f"({x['G6']['share_matched'] * 100:.1f} % matched) -> {'CONFIRMS' if x['G6']['confirms'] else 'does not confirm'}")
        if not test:
            L.append(f"  G5 statement (pair from part A, {names[pd_]}): {record['episodes']['G5_statement']}")
        text.append('\n'.join(L))
        meta.update(episodes=PE['episodes'], offsets=names, fixed_pairs={k: list(v) for k, v in pairs.items()},
                    keys='arrays [episode, device, offset, ...] as in part A; fixed_<name>[episode, device, offset, session] (pp)')
    np.savez_compressed(os.path.join(out_dir, f'e371_{args.part}_{args.features}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    record.update(valid=True, problem=None)
    with open(os.path.join(out_dir, f'E371_{args.part}_{args.features}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E371_{args.part}_{args.features}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.7.1 part {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
