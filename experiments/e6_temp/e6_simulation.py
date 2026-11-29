"""E6: first-order temperature sensitivity of the session-wise recalibration (plan frozen in e6_config.json).

Parts (one call per part, setting and data set; CEC CIFAR-100 and miniImageNet)
  S  standard split, device seeds of the plan; setting 0 = CL2N + PCMLike (statements), 1 = CL2N + Hermes (reported
     with the same rules). Cells: T0 (constant temperature), B (instantaneous step of the read temperature, gain
     recalibrated or held), C (daily ambient variation), Ds (sustained step after the last write), De (warm or cold
     excursion and return), each with the calibration modes of the plan
  E  the 50 random episodes of E9 crossed with the same device seeds, CL2N + PCMLike, the cells of the plan for episodes
Before the new numbers the constant-temperature cell reproduces 'S ideal' of E8.1 bit for bit (device seeds 50 and 51),
and on the first read the identities of the temperature model are asserted (e6_sim.identity_checks).

Usage:  python run_step.py --tag S0_cifar100 e6_simulation.py --dataset cifar100 --part S --setting 0
Outputs (results/):  e6_<part><setting>_<dataset>_runs.npz, E6_<part><setting>_<dataset>.json/.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

import e6_sim as s6                 # first: it sets up the import paths
import e81_sim as s81
import e81_simulation as m81
import e8_simulation as e8m
import e3_sim as e3s
import e3_rules as r3
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
E8_DIR = s6.E8_DIR
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

POL = list(s6.POLICIES)
JDEC = 2                            # index of the decision offset (1 h) in the offsets of E3.6; asserted in main
say = e3sim.say
DAY = s6.fs.DAY
TAU = {'1 h': 3600.0, '1 day': DAY, '7 days': 7 * DAY}


# ---------------------------------------------------------------- cells
def vname(v):
    if v[0] == 'none':
        return 'none'
    return f'flat{v[1]:g}' if v[0] == 'flat' else f'ramp{v[1]:g}-{v[2]:g}'


def cal_modes(names):
    out = []
    for n in names:
        if n in ('trig', 'hold'):
            out.append((n, n))
        else:
            assert n in s6.CLOCK_MODES, n
            out += [(f'{n}{q}', (n, q)) for q in range(len(s6.CLOCK_PHASES))]
    return out


def make_cells(cfg, part, wt):
    """All cells of a part (S or E), in a fixed order; labels as in the plan."""
    G = cfg['cells'] if part == 'S' else cfg['cells_episodes']
    K = len(wt) - 1
    t_on = wt[K] + float(cfg['common']['onset_after_last_write_s'])
    T0 = s6.T0
    cells = []

    def add(prefix, spec, modes, t_trig=None):
        for mlab, m in cal_modes(modes):
            c = dict(spec, label=f'{prefix} {mlab}', cal=m)
            if m != 'trig':
                c['policies'] = ('S2', 'Hs')                # held and clocked cells: only what the comparisons use
            if isinstance(m, tuple) and m[0] == 'clocktrig':
                c['t_trig'] = t_trig
            if not (isinstance(m, tuple) and m[0] in ('restart', 'jointrestart')):
                c.pop('changes', None)
            cells.append(c)

    add('T0', dict(), G['T0']['modes'])
    for v in G['B']['variants'] if G.get('B') else []:
        for dT in G['B']['dT_K']:
            add(f'B {vname(v)} {dT:+g}', dict(read_dT=float(dT), ea0=tuple(v)), G['B']['modes'])
    for r in G['C']['relax'] if G.get('C') else []:
        for v in G['C']['variants']:
            for a in G['C']['amp_K']:
                add(f'C {r} {vname(v)} {a:g}', dict(daily_amp=float(a), ea0=tuple(v), relax=r), G['C']['modes'])
    if G.get('Ds'):
        add('Ds0', dict(t_base=t_on, changes=[t_on]), G['Ds']['reference_modes'], t_trig=t_on)
        for r in G['Ds']['relax']:
            for v in G['Ds']['variants']:
                for dT in G['Ds']['dT_K']:
                    add(f'Ds {r} {vname(v)} {dT:+g}', dict(hist=[(t_on, T0 + dT)], t_base=t_on, ea0=tuple(v), relax=r, changes=[t_on]), G['Ds']['modes'], t_trig=t_on)
    if G.get('De'):
        taus = sorted({x[1] for x in G['De']['dT_tau']}, key=lambda n: TAU[n])
        for tau in taus:
            add(f'De0 {tau}', dict(t_base=t_on + TAU[tau], changes=[t_on, t_on + TAU[tau]]), G['De']['reference_modes'], t_trig=t_on + TAU[tau])
        for r in G['De']['relax']:
            for v in G['De']['variants']:
                for dT, tau in G['De']['dT_tau']:
                    if [r, dT, tau] in G['De'].get('skip', []):
                        continue
                    t_ret = t_on + TAU[tau]
                    add(f'De {r} {vname(v)} {dT:+g} {tau}', dict(hist=[(t_on, T0 + dT), (t_ret, T0)], t_base=t_ret, ea0=tuple(v), relax=r, changes=[t_on, t_ret]),
                        G['De']['modes'], t_trig=t_ret)
    assert len({c['label'] for c in cells}) == len(cells)
    return cells


# ---------------------------------------------------------------- statistics on the saved arrays
def st_of(x, cfg3):
    return e9s.two_way(x) if x.ndim == 2 else e8m.stat(x, cfg3)


def rule(R, labels, lab, cfg3, dn, j):
    """Bias and its removal by S2 within one cell (S2 - Hs, 28 tests)."""
    c = labels.index(lab)
    v = lambda p, m: R[m][..., c, POL.index(p), :] * 100
    margin = cfg3['rules']['equivalence_margin_pp']
    bias = st_of((v('H', 'acc_base') - v('S1', 'acc_base'))[..., j], cfg3)
    r1 = max(abs(float(np.mean((v('S1', m) - v('H', m))[..., jj]))) for m in r3.Q1_METRICS for jj in range(len(dn)))
    t2 = [st_of((v('S2', m) - v('Hs', m))[..., jj], cfg3) for m in r3.Q1_METRICS for jj in range(len(dn))]
    r2 = max(abs(t['mean']) for t in t2)
    ins = int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in t2))
    present = bool(bias['lo95'] > cfg3['rules']['effect_present']['min_effect_pp'])
    removal = float(1 - r2 / r1)
    ok = present and removal >= 0.9 and ins == len(t2)
    return dict(label='RULE HOLDS' if ok else ('BIAS NOT PRESENT' if not present else 'RULE DOES NOT HOLD'), bias=bias, present=present,
                removal_S2=removal, S2_inside=ins, of=len(t2),
                newest_S2_minus_Hs=st_of((v('S2', 'newest') - v('Hs', 'newest'))[..., j], cfg3),
                levels={p: {m: float(np.mean(v(p, m)[..., j])) for m in ('acc_all', 'acc_base', 'acc_novel', 'newest')} for p in POL})


def compare(R, labels, a, b, cfg3, dn, j):
    """Cell a against cell b: accuracy of S2 (4 metrics x 7 offsets) and the age effect (S2 - Hs of a) - (S2 - Hs of b)."""
    ca, cb = labels.index(a), labels.index(b)
    v = lambda c, p, m: R[m][..., c, POL.index(p), :] * 100
    margin = cfg3['rules']['equivalence_margin_pp']
    acc = [st_of((v(ca, 'S2', m) - v(cb, 'S2', m))[..., jj], cfg3) for m in m81.MET4 for jj in range(len(dn))]
    age = [st_of((v(ca, 'S2', m) - v(ca, 'Hs', m) - v(cb, 'S2', m) + v(cb, 'Hs', m))[..., jj], cfg3) for m in r3.Q1_METRICS for jj in range(len(dn))]
    ins = lambda ts: int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in ts))
    wid = lambda ts: max(ts, key=lambda t: max(abs(t['lo90']), abs(t['hi90'])))
    ai, gi = ins(acc), ins(age)
    fails = [f'{m} {dn[jj]}' for k, (m, jj) in enumerate((m, jj) for m in m81.MET4 for jj in range(len(dn)))
             if not (acc[k]['lo90'] > -margin and acc[k]['hi90'] < margin)]
    fails += [f'age {m} {dn[jj]}' for k, (m, jj) in enumerate((m, jj) for m in r3.Q1_METRICS for jj in range(len(dn)))
              if not (age[k]['lo90'] > -margin and age[k]['hi90'] < margin)]
    return dict(label='ADEQUATE' if ai == len(acc) and gi == len(age) else 'NOT ADEQUATE', accuracy_inside=ai, age_inside=gi,
                of=len(acc), age_of=len(age), accuracy_widest=[wid(acc)['lo90'], wid(acc)['hi90']], age_widest=[wid(age)['lo90'], wid(age)['hi90']],
                failing=fails, newest=st_of((v(ca, 'S2', 'newest') - v(cb, 'S2', 'newest'))[..., j], cfg3),
                all_class=st_of((v(ca, 'S2', 'acc_all') - v(cb, 'S2', 'acc_all'))[..., j], cfg3),
                base=st_of((v(ca, 'S2', 'acc_base') - v(cb, 'S2', 'acc_base'))[..., j], cfg3))


def gain_error(R, labels, a, b, cfg3, key='gain_nf'):
    """Session-gain error of cell a against cell b over all offsets: e = (g_k / g_0)_a / (g_k / g_0)_b - 1 for the
    sessions k = 1..K, in %. A[offset, session] = mean over the devices (and episodes) of |e|; E = max A (the label
    metric, from the noise-free gains); reported: E_mean = max |mean e| (signed errors averaged: smaller when the sign
    varies over devices, as in C), E_ub90 = max of mean |e| + q SE (t with 9 df over 10 devices; on episodes a normal
    quantile over the pooled cells, approximate: it ignores the clustering by device), and the newest-session error
    (signed mean) at every offset. For the noise-free key the same quantities from the noisy reads are attached."""
    ga, gb = R[key][..., labels.index(a), :, :], R[key][..., labels.index(b), :, :]
    e = ((ga / ga[..., :1]) / (gb / gb[..., :1]) - 1.0)[..., 1:] * 100        # [..., offset, session 1..K]
    flat = e.reshape((-1,) + e.shape[-2:])
    n = flat.shape[0]
    q90 = cfg3['rules']['t_quantiles_df9']['0.95'] if n == 10 else 1.645
    A = np.abs(flat).mean(0)
    se = np.abs(flat).std(0, ddof=1) / np.sqrt(n)
    out = dict(A=A, E=float(A.max()), E_mean=float(np.abs(flat.mean(0)).max()), E_ub90=float((A + q90 * se).max()),
               newest=[float(x) for x in flat.mean(0)[:, -1]])
    if key == 'gain_nf':
        w = gain_error(R, labels, a, b, cfg3, key='gain')
        out['with_read_noise'] = {k: w[k] for k in ('E', 'E_mean', 'E_ub90')}
    return out


def strip(g):
    return {k: v for k, v in g.items() if k != 'A'}


def predicted_B(model, task, wt, dts, j, dT):
    """First-order prediction of the newest-vs-base error of a held gain after a step of the read temperature:
    exp(-(T0/T - 1) mu_eff (L_K - L_0)) - 1, L = ln((a + t_0)/t_0), mu_eff the conductance-weighted mean exponent, in %."""
    mu = e3s.weighted_mean_mu(model, task)
    K = len(wt) - 1
    t = wt[K] + dts[j]
    Lk, L0 = (np.log((t - wt[x] + model.t_0) / model.t_0) for x in (K, 0))
    T = s6.T0 + dT
    return float(np.expm1(-(s6.T0 / T - 1.0) * mu * (Lk - L0)) * 100), float(mu)


def did(R, labels, a, b, a0, b0, cfg3, dn):
    """Accuracy difference-in-differences (a - b) - (a0 - b0) of S2 (4 metrics x 7 offsets): reported."""
    v = lambda c, m: R[m][..., labels.index(c), POL.index('S2'), :] * 100
    margin = cfg3['rules']['equivalence_margin_pp']
    ts = [st_of((v(a, m) - v(b, m) - v(a0, m) + v(b0, m))[..., jj], cfg3) for m in m81.MET4 for jj in range(len(dn))]
    return int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in ts))


BASE_MODE = {'clock': 'clock', 'clocktrig': 'clock', 'restart': 'clock', 'joint': 'joint', 'jointrestart': 'joint'}


def statements(R, labels, cells, cfg, cfg3, dn, j, model, task, wt, dts, part):
    G = cfg['cells'] if part == 'S' else cfg['cells_episodes']
    budget = float(cfg['common']['gain_budget_pct'])
    nq = len(s6.CLOCK_PHASES)
    has = lambda x: x in labels
    out = dict(rule={}, gain={}, accuracy={}, baseline={}, thresholds={}, analytic_B={}, families={})
    for c in cells:
        if c['label'].endswith(' trig'):
            out['rule'][c['label']] = rule(R, labels, c['label'], cfg3, dn, j)
    for pre in [x for x in ('T0', 'Ds0') + tuple(f'De0 {t}' for t in TAU) if has(f'{x} trig')]:
        for m in s6.CLOCK_MODES:
            if has(f'{pre} {m}0'):
                out['baseline'][f'{pre} {m}'] = [gain_error(R, labels, f'{pre} {m}{q}', f'{pre} trig', cfg3) for q in range(nq)]
    for c in cells:
        lab = c['label']
        pre, mode = lab.rsplit(' ', 1)
        if mode == 'hold':
            ge = gain_error(R, labels, lab, f'{pre} trig', cfg3)
            out['gain'][lab] = dict(strip(ge), label='GAIN ADEQUATE' if ge['E'] <= budget else 'GAIN NOT ADEQUATE')
            out['accuracy'][lab] = compare(R, labels, lab, f'{pre} trig', cfg3, dn, j)
        elif mode[-1] == '0' and mode[:-1] in s6.CLOCK_MODES and not pre.startswith(('T0', 'Ds0', 'De0')):
            m = mode[:-1]
            base = 'T0' if pre.startswith('C ') else ('Ds0' if pre.startswith('Ds ') else 'De0 ' + pre.split(' ', 4)[4])
            ges = [gain_error(R, labels, f'{pre} {m}{q}', f'{pre} trig', cfg3) for q in range(nq)]
            bl = out['baseline'][f'{base} {m}']                     # the same mode, the same read instants, constant temperature
            excess = [float((g['A'] - b['A']).max()) for g, b in zip(ges, bl)]     # elementwise: same offset and session
            ok = all(x <= budget for x in excess)
            bm = BASE_MODE[m]
            out['gain'][f'{pre} {m}'] = dict(
                label='GAIN ADEQUATE' if ok else 'GAIN NOT ADEQUATE', baseline=f'{base} {m}', excess=excess,
                E=[g['E'] for g in ges], baseline_E=[b['E'] for b in bl], E_mean=[g['E_mean'] for g in ges], E_ub90=[g['E_ub90'] for g in ges],
                with_read_noise=[g['with_read_noise'] for g in ges], baseline_with_read_noise=[b['with_read_noise'] for b in bl],
                worst_minus_worst=[g['E'] - b['E'] for g, b in zip(ges, bl)],
                excess_over_plain_clock=[float((g['A'] - b['A']).max()) for g, b in zip(ges, out['baseline'][f'{base} {bm}'])],
                newest=[g['newest'] for g in ges])
            out['accuracy'][f'{pre} {m}'] = dict(
                against_trig=[compare(R, labels, f'{pre} {m}{q}', f'{pre} trig', cfg3, dn, j) for q in range(nq)],
                did_inside=[did(R, labels, f'{pre} {m}{q}', f'{pre} trig', f'{base} {m}{q}', f'{base} trig', cfg3, dn) for q in range(nq)])
    out['baseline'] = {k: [strip(g) for g in v] for k, v in out['baseline'].items()}
    # T6.2: read-temperature threshold of a gain set measured jointly (part B, held through an instantaneous step)
    if G.get('B') and 'hold' in G['B']['modes']:
        for v in G['B']['variants']:
            for sign in (1, -1):
                grid = sorted([d for d in G['B']['dT_K'] if np.sign(d) == sign], key=abs)
                largest, nxt = 0.0, None
                for d in grid:
                    if out['gain'][f'B {vname(v)} {d:+g} hold']['label'] != 'GAIN ADEQUATE':
                        nxt = float(abs(d))
                        break
                    largest = float(abs(d))
                out['thresholds'][f'B {vname(v)} {"+" if sign > 0 else "-"}'] = dict(adequate_up_to=largest, first_failing=nxt)
            for d in G['B']['dT_K']:
                pred, mu = predicted_B(model, task, wt, dts, j, d)
                out['analytic_B'][f'{vname(v)} {d:+g}'] = dict(predicted_newest_pct_exponent_term_only=pred, simulated_newest_pct=out['gain'][f'B {vname(v)} {d:+g} hold']['newest'][j], mu_eff=mu)
        for sg in '+-':
            xs = [x for k, x in out['thresholds'].items() if k.startswith('B ramp') and k.endswith(' ' + sg)]
            if xs:
                out['thresholds'][f'B overall (ramps) {sg}'] = min(xs, key=lambda x: x['adequate_up_to'])
    # T6.3: largest daily amplitude for which a clock mode is GAIN ADEQUATE for every variant (per relaxation form)
    if G.get('C'):
        for r in G['C']['relax']:
            for m in [x for x in G['C']['modes'] if x in s6.CLOCK_MODES]:
                largest, nxt = 0.0, None
                for a in sorted(G['C']['amp_K']):
                    if not all(out['gain'][f'C {r} {vname(v)} {a:g} {m}']['label'] == 'GAIN ADEQUATE' for v in G['C']['variants']):
                        nxt = float(a)
                        break
                    largest = float(a)
                out['thresholds'][f'C {r} {m}'] = dict(adequate_up_to=largest, first_failing=nxt)
    # T6.4: per family, relaxation form and mode: in how many cells the mode is GAIN ADEQUATE
    for fam in ('Ds', 'De'):
        if not G.get(fam):
            continue
        for r in G[fam]['relax']:
            for m in [x for x in G[fam]['modes'] if x in s6.CLOCK_MODES]:
                ks = [k for k in out['gain'] if k.startswith(f'{fam} {r} ') and k.endswith(f' {m}')]
                n_ok = sum(out['gain'][k]['label'] == 'GAIN ADEQUATE' for k in ks)
                out['families'][f'{fam} {r} {m}'] = dict(adequate=n_ok, of=len(ks), label='GAIN ADEQUATE IN EVERY CELL' if n_ok == len(ks) else 'NOT IN EVERY CELL',
                                                       failing=[k for k in ks if out['gain'][k]['label'] != 'GAIN ADEQUATE'])
    return out


# ---------------------------------------------------------------- text
def fmt_rule(x):
    return (f"{x['label']}: bias {x['bias']['mean']:+.2f} [{x['bias']['lo95']:+.2f}, {x['bias']['hi95']:+.2f}], removal {x['removal_S2'] * 100:.1f} %, "
            f"{x['S2_inside']}/{x['of']} inside, newest S2 - Hs {x['newest_S2_minus_Hs']['mean']:+.2f}, S2 all-class {x['levels']['S2']['acc_all']:.2f}")


def fmt_cmp(x):
    return (f"{x['label']}: accuracy {x['accuracy_inside']}/{x['of']}, age {x['age_inside']}/{x['age_of']}, newest {x['newest']['mean']:+.2f} "
            f"[{x['newest']['lo90']:+.2f}, {x['newest']['hi90']:+.2f}], base {x['base']['mean']:+.2f}, all-class {x['all_class']['mean']:+.2f}"
            + (f", failing: {', '.join(x['failing'][:6])}{' ...' if len(x['failing']) > 6 else ''}" if x['failing'] else ''))


def text_of(st, labels):
    L = ['  T6.1 Rule within each recalibrated cell (S2 - Hs, 28 tests; bias = H - S1 base accuracy at the decision offset):']
    for k, x in st['rule'].items():
        L.append(f'    {k:36s} {fmt_rule(x)}')
    L.append('  Baselines at constant temperature (the same modes and read instants): noise-free gain error E of each clock mode against recalibration before every evaluation (%, per phase; with read noise in brackets):')
    for k, x in st['baseline'].items():
        L.append(f"    {k:36s} E " + ', '.join('%.2f (%.2f)' % (g['E'], g['with_read_noise']['E']) for g in x))
    L.append('  Gain labels (noise-free; B hold: E <= budget; clock modes: largest elementwise excess of mean |error| over the same mode at constant temperature <= budget in every phase) and accuracy (reported):')
    for k, x in st['gain'].items():
        a = st['accuracy'][k]
        if isinstance(x['E'], list):
            L.append(f"    {k:36s} {x['label']} | excess " + ', '.join('%.2f' % e for e in x['excess']) + ' | E ' + ', '.join('%.2f' % e for e in x['E'])
                     + ' (baseline ' + ', '.join('%.2f' % e for e in x['baseline_E']) + '; worst minus worst ' + ', '.join('%+.2f' % e for e in x['worst_minus_worst'])
                     + '; excess over the plain clock/joint ' + ', '.join('%.2f' % e for e in x['excess_over_plain_clock']) + '; with read noise E '
                     + ', '.join('%.2f' % w['E'] for w in x['with_read_noise']) + ') | newest at the decision offset ' + ', '.join('%+.2f' % n[JDEC] for n in x['newest'])
                     + ' | S2 against trig, accuracy/age inside per phase ' + ', '.join(f"{c['accuracy_inside']}/{c['age_inside']}" for c in a['against_trig'])
                     + ' | accuracy DiD against the baseline inside ' + ', '.join(str(d) for d in a['did_inside']) + '/28')
        else:
            L.append(f"    {k:36s} {x['label']} | E {x['E']:.2f} (90 % bound {x['E_ub90']:.2f}, |mean| {x['E_mean']:.2f}, with read noise {x['with_read_noise']['E']:.2f}), newest at the decision offset {x['newest'][JDEC]:+.2f} | {fmt_cmp(a)}")
    if st['thresholds']:
        L.append('  Thresholds (K; adequate up to | first failing grid value): ' + '; '.join(f"{k}: {v['adequate_up_to']:g} | {v['first_failing']}" for k, v in st['thresholds'].items()))
    if st['families']:
        L.append('  Families (Ds, De): ' + '; '.join(f"{k}: {v['adequate']}/{v['of']}" for k, v in st['families'].items()))
    if st['analytic_B']:
        L.append('  B hold, newest vs base gain error at the decision offset (%), first-order prediction (exponent term only) | simulated: '
                 + '; '.join(f"{k}: {x['predicted_newest_pct_exponent_term_only']:+.2f} | {x['simulated_newest_pct']:+.2f}" for k, x in st['analytic_B'].items()))
    return '\n'.join(L)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['S', 'E'])
    ap.add_argument('--setting', type=int, default=0)
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e6_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
    cfg81 = e3sim.load_json(os.path.join(E8_DIR, 'e81_config.json'))
    cfg9 = e3sim.load_json(os.path.join(E9_DIR, 'e9_config.json'))
    say(f'e6_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e81', cfg81), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e6_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e6_config.json: {pin}: stop')
    if args.part == 'E' and args.setting != 0:
        raise SystemExit('part E is run on setting 0 only')
    test = args.synthetic is not None
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    tag = f'{args.part}{args.setting}'
    C, C36 = cfg['common'], cfg36['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    assert j_dec == JDEC
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    rep, mod = cfg['parts']['S']['settings'][args.setting]
    model = e3s.make_model(mod, C36['device_params'][mod])
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part,
                  setting=args.setting, representation=rep, model=mod, code_test=test)
    task = e33s.build_task_general(feat, rep, 60, 5)
    # regression: the constant-temperature cell against 'S ideal' of E8.1, and its clock (phase 0) against S2r1.2_p0 of E3.6
    if not test:
        z = np.load(os.path.join(E8_DIR, 'results', f'e81_cells_{args.dataset}_runs.npz'))
        m = json.loads(str(z['meta_json']))
        lab81 = m['cells'][f'{rep}_{mod}']
        r = s6.simulate_temp(task, model, C['seeds_regression'], wt, dts, [dict(label='T0 trig', cal='trig')])
        rows = [m['seeds'].index(x) for x in C['seeds_regression']]
        ci = lab81.index('S ideal')
        bad = [x for x in s6.METRICS if not np.array_equal(r[x][:, 0], z[f'{rep}_{mod}_{x}'][rows][:, ci])]
        z6 = np.load(os.path.join(s6.e8s.E3_DIR, 'results', f'e36_{args.dataset}_runs.npz'))
        m6 = json.loads(str(z6['meta_json']))
        r2 = s6.simulate_temp(task, model, C['seeds_regression_clock'], wt, dts, [dict(label='T0 clock0', cal=('clock', 0))])
        rows6 = [m6['seeds'].index(x) for x in C['seeds_regression_clock']]
        pi6, ri6 = m6['policies'].index('S2r1.2_p0'), m6['read_models'].index('IND')
        bad2 = [x for x in ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger')
                if not np.array_equal(r2[x][:, 0, POL.index('S2')], z6[f'T_{rep}_{mod}_{x}'][rows6][:, ri6, pi6])]
        record['regression'] = dict(ok=not bad and not bad2, ideal_mismatching=bad, clock_mismatching=bad2,
                                    seeds=C['seeds_regression'], seeds_clock=C['seeds_regression_clock'])
        say(f"regression ('S ideal' of E8.1, {rep} + {mod}, device seeds {C['seeds_regression']}): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad)}; "
            f"clock phase 0 against S2r1.2_p0 of E3.6 (device seeds {C['seeds_regression_clock']}): {'IDENTICAL' if not bad2 else 'DIFFERENT ' + str(bad2)}")
        if bad or bad2:
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E6_{tag}_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('\nE6 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    cells = make_cells(cfg, args.part, wt)
    labels = [c['label'] for c in cells]
    seeds = C['seeds']
    text = [f'E6 {args.dataset}, part {tag} ({rep} + {mod}){" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {seeds[0]}-{seeds[-1]}; {len(cells)} cells; reference temperature {s6.T0} K.', '']
    t0 = time.time()
    if args.part == 'S':
        R = s6.simulate_temp(task, model, seeds, wt, dts, cells, log=say)
        checks = [R['checks']]
    else:
        PE = cfg['parts']['E']
        novel = np.load(os.path.join(E9_DIR, 'features', f'features_{args.dataset}_cec_novel_train.npz')) if not test else \
            np.load(os.path.join(args.synthetic, f'features_{args.dataset}_cec_novel_train.npz'))
        R, checks = None, []
        eps = PE['episodes'] if not test else PE['episodes'][:2]
        for ei, e in enumerate(eps):
            fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
            r = s6.simulate_temp(e9s.build_task(fe, rep), model, seeds, wt, dts, cells)
            checks.append(r['checks'])
            if R is None:
                R = {k: np.full((len(eps),) + r[k].shape, np.nan) for k in list(s6.METRICS) + ['gain', 'gain_nf']}
            for k in list(s6.METRICS) + ['gain', 'gain_nf']:
                R[k][ei] = r[k]
            if e % 10 == 0:
                say(f'  episode {e}: done')
    record['identity_checks'] = dict(ok=all(c['ok'] for c in checks), n=len(checks), largest_constant_temperature=max(c['constant_temperature'] for c in checks))
    say(f"identity checks of the temperature model: {'all passed' if record['identity_checks']['ok'] else 'FAILED'} ({len(checks)} tasks)")
    st = statements(R, labels, cells, cfg, cfg3, dn, j_dec, model, task, wt, dts, args.part)
    st['counts'] = bool(args.part == 'S' and args.setting == 0 and not test)
    record['statements'] = st
    record['cells'] = labels
    record['wall_time_s'] = time.time() - t0
    text.append(f"{'Statements (pre-specified, part S, setting 0)' if st['counts'] else 'Reported with the rules of the plan (not a statement)'}; decision offset {dn[j_dec]}.")
    text.append(text_of(st, labels))
    record['valid'] = True
    meta = dict(dataset=args.dataset, part=args.part, setting=args.setting, policies=POL, metrics=list(s6.METRICS), dt_names=dn, seeds=seeds,
                cells=labels, config_sha256=cfg_hash, features_sha256=fhash)
    arrays = {k: R[k] for k in list(s6.METRICS) + ['gain', 'gain_nf']}
    np.savez_compressed(os.path.join(out_dir, f'e6_{tag}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    with open(os.path.join(out_dir, f'E6_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E6_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n'.join(text))
    say(f'\ntotal wall time {time.time() - t_all:.0f} s')
    return record


if __name__ == '__main__':
    main()
