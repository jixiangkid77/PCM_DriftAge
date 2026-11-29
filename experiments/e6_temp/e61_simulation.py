"""E6.1: the temperature rule as a whole on dense instants (plan frozen in e61_config.json): joint calibration, a
temperature trigger with threshold theta and one restart clock; session gains without read noise, model and budget of E6.

One call per data set and setting of the plan (0 = CL2N + PCMLike: statements; 1 = CL2N + Hermes: reported with the same
rules), standard split, the device seeds of the plan. The temperature histories can be run in blocks (--block i/n: the
histories number i, i + n, ... with every relaxation form and E_a0 variant; then --merge n); a scenario is computed in
one block with all devices, so the numbers do not depend on the number of blocks.
Before the new numbers the engine, with every readout through the read path of E6, reproduces noise-free gains of E6
bit for bit (device seeds 260, 261; recalibrated and joint clock at T0, after steps and after a cold excursion; the
rule with theta = 2 K and ratio 1.2 against 'jointrestart' of E6, the same schedule after one step).

Usage:  python run_step.py --tag S0_cifar100 e61_simulation.py --dataset cifar100 --setting 0
        python run_step.py --tag S0_mini_imagenet_block1of4 e61_simulation.py --dataset mini_imagenet --setting 0 --block 1/4
        python run_step.py --tag S0_mini_imagenet_merge e61_simulation.py --dataset mini_imagenet --setting 0 --merge 4
Outputs (results/):  e61_S<setting>_<dataset>_runs.npz, E61_S<setting>_<dataset>.json/.txt
"""
import argparse
import hashlib
import json
import os
import time
import numpy as np

import e6_simulation as m6          # first: it sets up the import paths
import e6_sim as s6
import e61_sim as s61
import e3_sim as e3s
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
say = e3sim.say
NQ = s61.NQ
DAY = e3s.DAY
SCOPES = ('all', 'after_60s')
ARRAYS = ('n', 'off', 'ex', 'sess', 'a', 'reads', 'triggers', 'left_out')


# ---------------------------------------------------------------- scenarios
def log_grid(g, anchors):
    """anchor + first * ratio^n up to anchor + last, for every anchor."""
    n = int(np.floor(np.log(g['last_s'] / g['first_s']) / np.log(g['ratio']) + 1e-9))
    return {float(a + g['first_s'] * g['ratio'] ** k) for a in anchors for k in range(n + 1)}


def make_scenarios(cfg, wt):
    """All scenarios in a fixed order, history by history (the scenarios of one history share its pieces and its
    common instants)."""
    G, C = cfg['cells'], cfg['common']
    K = len(wt) - 1
    span = float(G['grid']['last_s'])
    t_min = wt[K] + s61.CAL
    modes = lambda fam: [('joint', ('joint',))] + [(v, ('rule', float(G['variants'][v][0]), float(G['variants'][v][1]), bool(G['variants'][v][2]),
                                                            float(G['variants'][v][3]))) for v in G[fam]['modes']]
    hists = []                           # family, name, pieces, anchors of the log grid, base, listed changes, other instants (all modes, modes with a restart clock)
    steps = [(dT, float(C['onset_after_last_write_s'])) for dT in G['S']['dT_K']] + [(dT, float(on)) for dT, on in G['S']['extra_onsets']]
    for dT, on in steps:
        t_on = wt[K] + on
        name = f'{dT:+g}' + ('' if on == float(C['onset_after_last_write_s']) else f' onset {on / 60:g} min')
        hists.append(('S', name, s6.merged([(t_on, s6.T0 + dT)]), [t_on], t_on, [t_on], []))
    t_on = wt[K] + float(C['onset_after_last_write_s'])
    for dT, dur in G['R']['ramps']:
        hists.append(('R', f'{dT:+g} in {dur / 60:g} min', s6.merged(s61.ramp_history(t_on, float(dT), float(dur))), [t_on, t_on + dur], t_on, [], []))
    for dT, tau in G['E']['dT_tau']:
        t_ret = t_on + m6.TAU[tau]
        hists.append(('E', f'{dT:+g} {tau}', s6.merged([(t_on, s6.T0 + dT), (t_ret, s6.T0)]), [t_on, t_ret], t_on, [t_on, t_ret], []))
    g = G['G']
    step, within, late = float(g['uniform_grid_s']), float(g['pre_read_within_s']), float(g['restart_modes_uniform_grid_later_s'])
    uni = [wt[K] + step * (k + 1) for k in range(int(span // step))]
    uni_r = [t for t in uni if t <= wt[K] + within] + [wt[K] + within + late * (k + 1) for k in range(int((span - within) // late))]
    for a in g['amp_K']:
        for ph in g['phases_deg']:
            hists.append(('G', f'{a:g} phase {ph:g}', s6.merged(s61.sine_history(float(a), float(ph), wt[K] + span + DAY)), [wt[K]], wt[K], [], (uni, uni_r)))
    out = []
    for hi, (fam, name, pieces, anchors, t_base, changes, other) in enumerate(hists):
        t_hi = t_base + span
        base = log_grid(G['grid'], anchors) | {t_hi} | {c + float(C['after_change_s']) for c in changes}
        lists = [np.array(sorted(t for t in base | set(o) if t_min < t <= t_hi)) for o in (other or ([],))]
        pre = (wt[K] + float(G[fam]['pre_read_within_s']), float(G[fam]['pre_read_min_gap_s'])) if 'pre_read_within_s' in G[fam] else None
        md = modes(fam)
        for r in G['relax']:
            for e in G['ea0']:
                sc = dict(label=f'{fam} {r} {m6.vname(e)} {name}', family=fam, relax=r, ea0=tuple(e), pieces=pieces, common=lists[0], pre=pre,
                          modes=md, t_base=t_base, t_hi=t_hi, blind=changes, hist=hi)
                if len(lists) == 2:
                    sc['common_restart'] = lists[1]
                out.append(sc)
    assert len({s['label'] for s in out}) == len(out)
    return out


def regression_scenarios(cfg6, wt, dts):
    """Scenarios at the offsets of E6 whose gains must equal E6's noise-free gains: (scenario, {mode index: E6 label prefix}, E6 trig label)."""
    K = len(wt) - 1
    t_on = wt[K] + 3600.0
    J, RU = ('joint',), ('rule', 2.0, s6.CLOCK_R, True, s61.CAL)
    mk = lambda lab, pieces, t_base, ea0, relax, modes: dict(label=lab, pieces=pieces, instants=[t_base + x for x in dts], ea0=ea0, relax=relax,
                                                              modes=modes, window=(t_base, t_base + dts[-1]))
    return [
        (mk('T0', s6.merged([]), wt[K], ('none',), 'lg2018', [('joint', J)]), {0: 'T0 joint'}, 'T0 trig'),
        (mk('Ds +20', s6.merged([(t_on, s6.T0 + 20)]), t_on, ('flat', 0.21), 'lg2018', [('joint', J), ('th2', RU)]),
         {0: 'Ds lg2018 flat0.21 +20 joint', 1: 'Ds lg2018 flat0.21 +20 jointrestart'}, 'Ds lg2018 flat0.21 +20 trig'),
        (mk('Ds -20 ramp', s6.merged([(t_on, s6.T0 - 20)]), t_on, ('ramp', 0.30, 0.04), 'lg2018', [('joint', J), ('th2', RU)]),
         {0: 'Ds lg2018 ramp0.3-0.04 -20 joint', 1: 'Ds lg2018 ramp0.3-0.04 -20 jointrestart'}, 'Ds lg2018 ramp0.3-0.04 -20 trig'),
        (mk('Ds +40 kim', s6.merged([(t_on, s6.T0 + 40)]), t_on, ('flat', 0.21), 'kim', [('joint', J), ('th2', RU)]),
         {0: 'Ds kim flat0.21 +40 joint', 1: 'Ds kim flat0.21 +40 jointrestart'}, 'Ds kim flat0.21 +40 trig'),
        (mk('De -20 kim', s6.merged([(t_on, s6.T0 - 20), (t_on + DAY, s6.T0)]), t_on + DAY, ('flat', 0.21), 'kim', [('joint', J)]),
         {0: 'De kim flat0.21 -20 1 day joint'}, 'De kim flat0.21 -20 1 day trig')]


# ---------------------------------------------------------------- statements
def classify(x, band):
    return 'GAIN ADEQUATE' if x <= band[0] else ('BORDERLINE' if x <= band[1] else 'GAIN NOT ADEQUATE')


def cell_stats(sc, out, n_dev, cfg):
    """Per mode of one scenario, from the sums over the devices (float64): A = mean |e|, B = mean |b| (the joint clock at
    constant temperature at the same instants), excess = A - B elementwise over instants and sessions; its largest value
    per clock phase over all instants, over the instants later than 60 s after a listed change, and within those 60 s;
    the excess over the mode's own schedule at constant temperature; the worst elements; reads. Also the curves kept
    in the arrays (per instant the largest over the sessions). The instants are those of the mode and clock phase, so the
    numbers of two modes within the first 60 s are not taken at the same instants."""
    C = cfg['common']
    band = [float(x) for x in C['borderline_band_pct']]
    days = (sc['t_hi'] - sc['t_base']) / DAY
    st, cur = {}, {k: [] for k in ARRAYS[1:5]}
    n = np.zeros((len(sc['modes']), NQ), dtype=np.int64)
    for mi, (name, _) in enumerate(sc['modes']):
        x = dict(excess=[], excess_after_60s=[], excess_first_60s=[], excess_over_own_placebo=[], E=[], baseline_E=[], n_instants=[],
                 left_out=[int(v) for v in out['left_out'][mi]])
        worst = {s: dict(excess=-np.inf) for s in SCOPES}
        dev_worst = -np.inf
        for q in range(NQ):
            c = out['cells'][(mi, q)]
            inst = c['inst']
            A, B, Pm = c['sum_e'] / n_dev, c['sum_b'] / n_dev, c['sum_p'] / n_dev
            ex = A - B
            assert A.dtype == np.float64 and np.all(np.isfinite(ex)) and np.all(np.isfinite(Pm)) and np.all(np.isfinite(c['max_e'])), 'a gain error is not finite'
            first = np.zeros(len(inst), dtype=bool)
            for ch in sc['blind']:
                first |= (inst > ch) & (inst <= ch + float(C['first_scope_s']))
            assert (~first).any()
            x['excess'].append(float(ex.max()))
            x['excess_after_60s'].append(float(ex[~first].max()))
            x['excess_first_60s'].append(float(ex[first].max()) if first.any() else None)
            x['excess_over_own_placebo'].append(float((A - Pm).max()))
            x['E'].append(float(A.max()))
            x['baseline_E'].append(float(B.max()))
            x['n_instants'].append(int(len(inst)))
            for s, keep in (('all', np.ones(len(inst), dtype=bool)), ('after_60s', ~first)):
                sub = np.where(keep[:, None], ex, -np.inf)
                w = np.unravel_index(int(np.argmax(sub)), sub.shape)
                if sub[w] > worst[s]['excess']:
                    worst[s] = dict(phase=q, seconds_after_base=float(inst[w[0]] - sc['t_base']), session=int(w[1]) + 1, excess=float(sub[w]),
                                    seconds_since_read=float(inst[w[0]] - c['tc'][w[0]]))
            dev_worst = max(dev_worst, float((c['max_e'] - B).max()))
            n[mi, q] = len(inst)
            k = np.argmax(ex, axis=1)
            cur['off'].append(inst - sc['t_base'])
            cur['ex'].append(ex.max(1).astype(np.float32))
            cur['sess'].append((k + 1).astype(np.int8))
            cur['a'].append(A.max(1).astype(np.float32))
        x['label'] = classify(max(x['excess']), band)
        x['label_after_60s'] = classify(max(x['excess_after_60s']), band)
        x['worst'], x['worst_after_60s'] = worst['all'], worst['after_60s']
        x['worst_device_excess'] = dev_worst
        x['reads_per_day'] = float(out['reads'][mi].mean() / days)
        x['triggers_per_day'] = float(out['triggers'][mi].mean() / days)
        x['added_reads_per_day'] = float((out['reads'][mi].mean() - out['reads'][0].mean()) / days)
        st[name] = x
    arrays = dict(n=n, reads=np.asarray(out['reads']), triggers=np.asarray(out['triggers']), left_out=np.asarray(out['left_out']))
    arrays.update({k: np.concatenate(v) for k, v in cur.items()})
    return st, arrays


def statements(cells, scenarios, cfg):
    """cells: {scenario label: {mode: statistics of cell_stats}}."""
    G = cfg['cells']
    band = [float(x) for x in cfg['common']['borderline_band_pct']]
    fams = list(dict.fromkeys(s['family'] for s in scenarios))
    key = dict(all='excess', after_60s='excess_after_60s')
    val = lambda lab, v, scope: max(cells[lab][v][key[scope]])
    out = dict(counts={}, everywhere={}, theta={}, comparisons={}, first_minute={})
    for scope in SCOPES:
        cnt = {}
        for sc in scenarios:
            for name, x in cells[sc['label']].items():
                c = cnt.setdefault(f"{sc['family']} {sc['relax']} | {name}", dict(adequate=0, borderline=0, not_adequate=0, of=0, largest_excess=-np.inf, largest_in='',
                                                                                 not_adequate_cells=[], borderline_cells=[], reads_per_day=[], added_reads_per_day=[]))
                v = val(sc['label'], name, scope)
                lab = classify(v, band)
                c['of'] += 1
                c['adequate' if lab == 'GAIN ADEQUATE' else ('borderline' if lab == 'BORDERLINE' else 'not_adequate')] += 1
                if v > c['largest_excess']:
                    c['largest_excess'], c['largest_in'] = float(v), sc['label']
                c['reads_per_day'].append(x['reads_per_day'])
                c['added_reads_per_day'].append(x['added_reads_per_day'])
                if lab != 'GAIN ADEQUATE':
                    c['borderline_cells' if lab == 'BORDERLINE' else 'not_adequate_cells'].append(sc['label'])
        for c in cnt.values():
            c['reads_per_day'] = [float(min(c['reads_per_day'])), float(max(c['reads_per_day']))]
            c['added_reads_per_day'] = [float(min(c['added_reads_per_day'])), float(max(c['added_reads_per_day']))]
        out['counts'][scope] = cnt
        # T6.5: per mode over the families in which it runs, per relaxation form
        ev = {}
        for r in G['relax']:
            for v in ['joint'] + list(G['variants']):
                ks = [k for k in cnt if k.endswith(f'| {v}') and k.split(' ')[1] == r]
                assert ks, f'no cell for {v} under {r}'
                tot = {x: sum(cnt[k][x] for k in ks) for x in ('adequate', 'borderline', 'not_adequate', 'of')}
                big = max(ks, key=lambda k: cnt[k]['largest_excess'])
                ev[f'{r} | {v}'] = dict(label='GAIN ADEQUATE IN EVERY CELL' if tot['adequate'] == tot['of'] else
                                        ('NO CELL NOT ADEQUATE, SOME BORDERLINE' if tot['not_adequate'] == 0 else 'NOT IN EVERY CELL'), **tot,
                                        families={k.split(' ')[0]: f"{cnt[k]['adequate']}/{cnt[k]['borderline']}/{cnt[k]['not_adequate']}" for k in ks},
                                        largest_excess=cnt[big]['largest_excess'], largest_in=cnt[big]['largest_in'])
        out['everywhere'][scope] = ev
        # T6.6: per scan and relaxation form, per family and over all families
        th = {}
        for name, vs in G['theta_scans'].items():
            vs = sorted(vs, key=lambda x: G['variants'][x][0])
            thetas = [float(G['variants'][v][0]) for v in vs]
            for r in G['relax']:
                for fam in fams + ['all families']:
                    labs = [s['label'] for s in scenarios if s['relax'] == r and fam in (s['family'], 'all families')]
                    assert labs and all(v in cells[lab] for v in vs for lab in labs), f'theta scan {name}: a variant is not run in {fam}'

                    def upto(sub, lim):
                        """(largest theta such that it and every smaller one is <= lim in every cell of sub, first theta above lim)."""
                        best = None
                        for v, t in zip(vs, thetas):
                            if not all(val(lab, v, scope) <= lim for lab in sub):
                                return best, t
                            best = t
                        return best, None
                    sub = {lim: [lab for lab in labs if val(lab, vs[0], scope) <= lim] for lim in band}
                    th[f'{name} | {r} | {fam}'] = dict(
                        cells=len(labs), per_theta={f'{t:g}': [sum(classify(val(lab, v, scope), band) == c for lab in labs) for c in ('GAIN ADEQUATE', 'BORDERLINE', 'GAIN NOT ADEQUATE')]
                                                    + [float(max(val(lab, v, scope) for lab in labs))] for v, t in zip(vs, thetas)},
                        adequate_up_to=upto(labs, band[0])[0], first_not_adequate=upto(labs, band[0])[1],
                        none_failing_up_to=upto(labs, band[1])[0], first_failing=upto(labs, band[1])[1],
                        cells_where_smallest_adequate=len(sub[band[0]]), smallest_not_adequate_in=[lab for lab in labs if lab not in sub[band[0]]],
                        relative_adequate_up_to=upto(sub[band[0]], band[0])[0] if sub[band[0]] else None,
                        relative_first_not_adequate=upto(sub[band[0]], band[0])[1] if sub[band[0]] else None,
                        cells_where_smallest_not_failing=len(sub[band[1]]), smallest_failing_in=[lab for lab in labs if lab not in sub[band[1]]],
                        relative_none_failing_up_to=upto(sub[band[1]], band[1])[0] if sub[band[1]] else None,
                        relative_first_failing=upto(sub[band[1]], band[1])[1] if sub[band[1]] else None)
        out['theta'][scope] = th
        # T6.7: pairs of modes (b against a)
        cmp_ = {}
        for a, b in G['comparisons']:
            for r in G['relax']:
                labs = [s['label'] for s in scenarios if s['relax'] == r and a in cells[s['label']] and b in cells[s['label']]]
                assert labs, f'comparison {b} against {a}: no common cell'
                ca = {lab: classify(val(lab, a, scope), band) for lab in labs}
                cb = {lab: classify(val(lab, b, scope), band) for lab in labs}
                d = np.array([val(lab, b, scope) - val(lab, a, scope) for lab in labs])
                NA, AD = 'GAIN NOT ADEQUATE', 'GAIN ADEQUATE'
                cmp_[f'{b} against {a} | {r}'] = dict(
                    cells=len(labs), a_not_adequate=sum(ca[x] == NA for x in labs), b_adequate_where_a_not=sum(ca[x] == NA and cb[x] == AD for x in labs),
                    b_borderline_where_a_not=sum(ca[x] == NA and cb[x] == 'BORDERLINE' for x in labs), b_not_adequate=sum(cb[x] == NA for x in labs),
                    b_not_adequate_where_a_adequate=sum(cb[x] == NA and ca[x] == AD for x in labs),
                    excess_b_minus_a=dict(smallest=float(d.min()), median=float(np.median(d)), largest=float(d.max())))
        out['comparisons'][scope] = cmp_
    # the first 60 s after a listed change (S and E): the largest excess per family, relaxation form and mode
    for sc in scenarios:
        for name, x in cells[sc['label']].items():
            vals = [v for v in x['excess_first_60s'] if v is not None]
            if vals:
                c = out['first_minute'].setdefault(f"{sc['family']} {sc['relax']} | {name}", dict(largest_excess=-np.inf, largest_in='', cells=0, above_budget=0))
                c['cells'] += 1
                c['above_budget'] += max(vals) > float(cfg['common']['gain_budget_pct'])
                if max(vals) > c['largest_excess']:
                    c['largest_excess'], c['largest_in'] = float(max(vals)), sc['label']
    return out


def text_of(st, cells, scenarios):
    f2 = lambda v: ', '.join('-' if x is None else '%.2f' % x for x in v)
    L = ['  Cells: per mode the label [all instants | from 60 s after a listed change], the largest excess of the noise-free mean |error| over the joint clock at constant '
         'temperature per clock phase (%), the same from 60 s after a listed change, within those 60 s, the excess over the mode\'s own schedule at constant temperature, '
         'the worst element (clock phase, time after the base, session, time since the read in use), the worst device, reads per day:']
    for sc in scenarios:
        L.append(f"    {sc['label']}")
        for name, x in cells[sc['label']].items():
            w, w2 = x['worst'], x['worst_after_60s']
            L.append(f"      {name:14s} {x['label']:18s} | {x['label_after_60s']:18s} | {f2(x['excess'])} | from 60 s {f2(x['excess_after_60s'])} | first 60 s {f2(x['excess_first_60s'])}"
                     f" | over own {f2(x['excess_over_own_placebo'])} | worst: phase {w['phase']}, {w['seconds_after_base']:.1f} s, session {w['session']}, {w['seconds_since_read']:.1f} s after the read in use"
                     f" (from 60 s: phase {w2['phase']}, {w2['seconds_after_base']:.1f} s, session {w2['session']}, {w2['seconds_since_read']:.1f} s) | worst device {x['worst_device_excess']:.2f}"
                     f" | reads/day {x['reads_per_day']:.1f} (added {x['added_reads_per_day']:.1f}), triggers/day {x['triggers_per_day']:.1f} | instants {min(x['n_instants'])}-{max(x['n_instants'])}")
    for scope in SCOPES:
        sn = 'all instants' if scope == 'all' else 'from 60 s after a listed change'
        L.append(f'  Counts per family, relaxation form and mode [{sn}] (GAIN ADEQUATE / BORDERLINE / GAIN NOT ADEQUATE of cells; largest excess and its cell; reads per day, range; added reads per day, range):')
        for k, c in st['counts'][scope].items():
            L.append(f"    {k:28s} {c['adequate']}/{c['borderline']}/{c['not_adequate']} of {c['of']} | {c['largest_excess']:.2f} in {c['largest_in']} | {c['reads_per_day'][0]:.0f}-{c['reads_per_day'][1]:.0f} | {c['added_reads_per_day'][0]:.0f}-{c['added_reads_per_day'][1]:.0f}")
        L.append(f'  T6.5 [{sn}] (adequate / borderline / not adequate of cells; largest excess):')
        for k, v in st['everywhere'][scope].items():
            L.append(f"    {k:26s} {v['label']:38s} {v['adequate']}/{v['borderline']}/{v['not_adequate']} of {v['of']} | {v['largest_excess']:.2f} in {v['largest_in']} | per family {v['families']}")
        L.append(f'  T6.6 theta [{sn}] (cells; per theta adequate/borderline/not adequate and the largest excess; every cell: adequate up to | first above 0.45; none failing up to | first above 0.55; '
                 'relative to the smallest theta: cells where it is adequate: adequate up to | first above 0.45; cells where it does not fail: none failing up to | first above 0.55):')
        for k, v in st['theta'][scope].items():
            L.append(f"    {k:52s} {v['cells']} | " + '; '.join(f'{t} K: {x[0]}/{x[1]}/{x[2]} {x[3]:.2f}' for t, x in v['per_theta'].items())
                     + f" | {v['adequate_up_to']} | {v['first_not_adequate']}; {v['none_failing_up_to']} | {v['first_failing']}"
                     f" | {v['cells_where_smallest_adequate']}: {v['relative_adequate_up_to']} | {v['relative_first_not_adequate']}; {v['cells_where_smallest_not_failing']}: {v['relative_none_failing_up_to']} | {v['relative_first_failing']}")
        L.append(f'  T6.7 comparisons [{sn}] (cells; a not adequate; b adequate there; b borderline there; b not adequate; b not adequate where a is adequate; excess of b minus a: smallest, median, largest):')
        for k, v in st['comparisons'][scope].items():
            d = v['excess_b_minus_a']
            L.append(f"    {k:34s} {v['cells']}; {v['a_not_adequate']}; {v['b_adequate_where_a_not']}; {v['b_borderline_where_a_not']}; {v['b_not_adequate']}; {v['b_not_adequate_where_a_adequate']}; {d['smallest']:+.2f}, {d['median']:+.2f}, {d['largest']:+.2f}")
    L.append('  First 60 s after a listed change (S and E; cells; cells above the budget; largest excess and its cell):')
    for k, v in st['first_minute'].items():
        L.append(f"    {k:28s} {v['cells']}; {v['above_budget']}; {v['largest_excess']:.2f} in {v['largest_in']}")
    return '\n'.join(L)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--setting', type=int, default=0)
    ap.add_argument('--block', default=None, help='i/n: run the i-th of n blocks of temperature histories and save its results')
    ap.add_argument('--merge', type=int, default=None, help='n: put the n blocks together and write the outputs')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (uses the code-test device seeds)')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    if args.block and args.merge:
        raise SystemExit('give --block or --merge, not both')
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e61_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg6 = e3sim.load_json(os.path.join(HERE, 'e6_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
    say(f'e61_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e36', cfg36), ('e6', cfg6)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e61_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e61_config.json: {pin}: stop')
    C, C36 = cfg['common'], cfg36['common']
    if (float(C['pre_read_s']), float(C['near_read_s']), float(C['sine_piece_s']), float(C['ramp_step_K'])) != (s61.PRE_READ_S, s61.NEAR_S, s61.SINE_PIECE_S, s61.RAMP_STEP_K):
        raise SystemExit('the constants of e61_sim.py are not those of the plan: stop')
    test = args.synthetic is not None
    if not test and [args.dataset, args.setting] not in cfg['runs']:
        raise SystemExit(f'the plan has no run {args.dataset}, setting {args.setting}: stop')
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    tag = f'S{args.setting}'
    dts = [float(x) for x in C36['eval_offsets_s']]
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    rep, mod = cfg['settings'][args.setting]
    model = e3s.make_model(mod, C36['device_params'][mod])
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, setting=args.setting,
                  representation=rep, model=mod, code_test=test)
    task = e33s.build_task_general(feat, rep, 60, 5)
    scenarios = make_scenarios(cfg, wt)
    labels = [s['label'] for s in scenarios]
    n_hist = max(s['hist'] for s in scenarios) + 1
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    block_file = lambda i, n: os.path.join(out_dir, f'e61_{tag}_{args.dataset}_block{i}of{n}{sfx}.npz')
    if not test:
        z6 = np.load(os.path.join(HERE, 'results', f'e6_{tag}_{args.dataset}_runs.npz'))
        m6meta = json.loads(str(z6['meta_json']))
        if m6meta['config_sha256'] != dep['e6_config_sha256']:
            raise SystemExit('the E6 arrays were not written under the frozen E6 plan: stop')
        rows = [m6meta['seeds'].index(x) for x in C['seeds_regression_e6']]
        col = lambda lab: z6['gain_nf'][rows][:, m6meta['cells'].index(lab)]
        reg = regression_scenarios(cfg6, wt, dts)
        r = s61.simulate_gains(task, model, C['seeds_regression_e6'], wt, [s for s, _, _ in reg], exact=True, keep_gains=True)
        bad, n = [], 0
        for sc, mm, trig in reg:
            if not np.array_equal(r[sc['label']]['g_trig'], col(trig)):
                bad.append(trig)
            n += 1
            for mi, pre in mm.items():
                for q in range(NQ):
                    n += 1
                    if not np.array_equal(r[sc['label']]['g'][:, mi, q], col(f'{pre}{q}')):
                        bad.append(f'{pre}{q}')
        record['regression'] = dict(ok=not bad and r['checks']['ok'], mismatching=bad, e6_cells=n, seeds=C['seeds_regression_e6'], checks=r['checks'])
        say(f"regression (noise-free gains of {n} cells of E6, {rep} + {mod}, device seeds {C['seeds_regression_e6']}): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad[:5])}")
        if bad or not r['checks']['ok']:
            raise SystemExit('regression check failed: stop. No new number was written.')
    t0 = time.time()
    cells, checks, R = {}, {}, {}
    if args.merge:
        n = args.merge
        parts = [np.load(block_file(i, n)) for i in range(1, n + 1)]
        metas = [json.loads(str(p['meta_json'])) for p in parts]
        for i, mz in enumerate(metas, 1):
            want = [s['label'] for s in scenarios if s['hist'] % n == i - 1]
            if (mz['config_sha256'], mz['features_sha256'], mz['scenarios'], mz['block'], mz['setting'], mz['seeds']) != (cfg_hash, fhash, want, [i, n], args.setting, seeds):
                raise SystemExit(f'block {i} was not written under this plan, features, scenarios, device seeds and setting: stop')
            cells.update(mz['cells'])
            checks.update(mz['checks'])
        for lab in labels:
            p = parts[scenarios[labels.index(lab)]['hist'] % n]
            for k in ARRAYS:
                R[f'{lab}|{k}'] = p[f'{lab}|{k}']
        cells = {lab: cells[lab] for lab in labels}
        record['run_in_blocks'] = dict(n=n, histories=n_hist, wall_time_s=[mz['wall_time_s'] for mz in metas],
                                       block_files_sha256=[hashlib.sha256(open(block_file(i, n), 'rb').read()).hexdigest() for i in range(1, n + 1)])
        say(f'merged {n} blocks: {len(labels)} scenarios of {n_hist} temperature histories')
    else:
        todo = scenarios
        if not args.block and os.path.exists(os.path.join(out_dir, f'e61_{tag}_{args.dataset}_runs{sfx}.npz')):
            raise SystemExit('this run has already written its results: it is not run again: stop')
        if args.block:
            i, n = (int(x) for x in args.block.split('/'))
            if not 1 <= i <= n <= n_hist:
                raise SystemExit('--block i/n needs 1 <= i <= n <= number of temperature histories')
            todo = [s for s in scenarios if s['hist'] % n == i - 1]
            if os.path.exists(block_file(i, n)):
                raise SystemExit(f'block {i} of {n} has already written its results: it is not run again: stop')
            say(f'block {i} of {n}: {len(todo)} scenarios of {len({s["hist"] for s in todo})} temperature histories')
        for sc, out in s61.simulate_cells(task, model, seeds, wt, todo):
            if not out['checks']['ok']:
                raise SystemExit(f"identity checks failed in {sc['label']}: {out['checks']}: stop")
            cells[sc['label']], arrays = cell_stats(sc, out, len(seeds), cfg)
            checks[sc['label']] = out['checks']
            for k in ARRAYS:
                R[f"{sc['label']}|{k}"] = arrays[k]
            say(f"  {sc['label']}: done ({time.time() - t0:.0f} s)")
        if args.block:
            mz = dict(config_sha256=cfg_hash, features_sha256=fhash, scenarios=[s['label'] for s in todo], block=[i, n], setting=args.setting, seeds=seeds,
                      cells=cells, checks=checks, wall_time_s=time.time() - t0, regression=record.get('regression'))
            np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(mz)), **R)
            say(f'block {i} of {n} written; identity checks passed')
            say(f'\ntotal wall time {time.time() - t_all:.0f} s')
            return dict(valid=True)
    ck = list(checks.values())
    record['identity_checks'] = dict(ok=all(c['ok'] for c in ck), scenarios=len(ck), direct_readout_vs_read_path=max(c['direct_readout_vs_read_path'] for c in ck),
                                     cells_vs_e6_path_pct=max(c['cells_vs_e6_path_pct'] for c in ck), n_compared_with_e6_path=sum(c['n_bridged'] for c in ck),
                                     n_rule_times_checked=sum(c['n_rule_times_checked'] for c in ck))
    say(f"identity checks (direct readout against the read path of E6; weights against e6_sim; the cells against the path through the functions of E6, "
        f"{record['identity_checks']['n_compared_with_e6_path']} evaluations): {'all passed' if record['identity_checks']['ok'] else 'FAILED'}")
    st = statements(cells, scenarios, cfg)
    st['counts_as_statement'] = bool(args.setting == 0 and not test)
    record['cells'] = cells
    record['statements'] = st
    record['scenarios'] = labels
    record['wall_time_s'] = sum(record['run_in_blocks']['wall_time_s']) if args.merge else time.time() - t0
    text = [f'E6.1 {args.dataset}, {tag} ({rep} + {mod}){" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {seeds[0]}-{seeds[-1]}; {len(scenarios)} scenarios of {n_hist} temperature histories; reference temperature {s6.T0} K; budget {C["gain_budget_pct"]} %, '
            f'borderline band {C["borderline_band_pct"]} %.', '',
            'Statements (pre-specified, setting 0).' if st['counts_as_statement'] else 'Reported with the rules of the plan (not a statement).',
            text_of(st, cells, scenarios)]
    record['valid'] = True
    meta = dict(dataset=args.dataset, setting=args.setting, seeds=seeds, scenarios=labels, modes={s['label']: [n for n, _ in s['modes']] for s in scenarios},
                t_base={s['label']: s['t_base'] for s in scenarios}, t_hi={s['label']: s['t_hi'] for s in scenarios}, listed_changes={s['label']: list(s['blind']) for s in scenarios},
                clock_phases=list(s6.CLOCK_PHASES), write_times=wt, config_sha256=cfg_hash, features_sha256=fhash,
                arrays=('per scenario: <scenario>|n [mode, clock phase] = number of evaluation instants; |off, |ex, |sess, |a: the instants of every mode and clock phase one after '
                        'the other (mode by mode, phase by phase): seconds after the base, the largest excess over the sessions (%), its session, the largest mean |e| over the sessions (%); '
                        '|reads, |triggers, |left_out [mode, clock phase]'))
    np.savez_compressed(os.path.join(out_dir, f'e61_{tag}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **R)
    with open(os.path.join(out_dir, f'E61_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E61_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n'.join(text))
    say(f'\ntotal wall time {time.time() - t_all:.0f} s')
    return record


if __name__ == '__main__':
    main()
