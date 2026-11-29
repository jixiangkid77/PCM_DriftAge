"""E6.3: accuracy with read noise (plan frozen in e63_config.json).

Parts (one call per part, setting and data set; CEC CIFAR-100 and miniImageNet)
  J   constant temperature, standard split, settings 0 (CL2N + PCMLike) and 1 (CL2N + Hermes), 30 devices: the joint
      clock (every clock event of any session reads all sessions) against the per-session clock of the manuscript and
      against recalibration before every evaluation, at the 7 offsets of E3.6 after the last write
  JE  the same on the 50 random episodes of E9 crossed with 10 devices (setting 0)
  A   standard split, settings 0 and 1, 30 devices: the temperature rule of E6.1 (joint calibration, a trigger above
      theta, one restart clock), the joint clock without a trigger and the per-session clock, each under a temperature
      history and at constant temperature at the same instants (paired devices and score-read noise). The primary
      contrast of a cell is the accuracy cost of its held gains under the history beyond that of the same clock at
      constant temperature: (mode - recalibration) under the history minus (baseline clock - recalibration) at T0, the
      accuracy analogue of the excess of E6.1. Recalibration under the history against recalibration at T0 (the
      direct effect of the temperature on the array, which no calibration removes) and the total difference are
      reported beside it. Instants: the 7 offsets and the instants where E6.1 found the largest session-gain error of
      each rule variant and clock phase. Part A can run in blocks of scenarios (--block i/n, then --merge n).
Before the new numbers the engine reproduces cells of E6 bit for bit (device seeds 260, 261) and, in part A, the
noise-free session-gain excess of E6.1 with the device seeds of E6.1 (E6.1 stored the excess in single precision:
tolerance in the plan); every temperature history of part A is checked against E6.1 piece by piece.

Usage:  python run_step.py --tag J0_cifar100 e63_simulation.py --dataset cifar100 --part J --setting 0
        python run_step.py --tag A0_cifar100_block1of2 e63_simulation.py --dataset cifar100 --part A --setting 0 --block 1/2
        python run_step.py --tag A0_cifar100_merge e63_simulation.py --dataset cifar100 --part A --setting 0 --merge 2
Outputs (results/):  e63_<part><setting>_<dataset>_runs.npz, E63_<part><setting>_<dataset>.json/.txt (blocks:
                     e63_A<setting>_<dataset>_block<i>of<n>.npz/.json)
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
import e61_simulation as m61
import e63_sim as s63
import e81_simulation as m81
import e3_sim as e3s
import e3_rules as r3
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
say = e3sim.say
NQ = len(s6.CLOCK_PHASES)
POL = list(s6.POLICIES)
MET4, Q1 = tuple(m81.MET4), tuple(r3.Q1_METRICS)
ADQ = ('ADEQUATE', 'NOT ADEQUATE', 'NOT SHOWN')
EQV = ('EQUIVALENT', 'NOT EQUIVALENT', 'EQUIVALENCE NOT SHOWN')


# ---------------------------------------------------------------- cells
def lab_of(name, q):
    return name if q is None else f'{name}:{q}'


def split_lab(label):
    name, _, q = label.partition(':')
    return name, (int(q) if q else None)


def cal_of(name, q, cfg):
    if name == 'trig':
        return 'trig'
    if name in ('clock', 'joint'):
        return (name, q)
    v = cfg['parts']['A']['rule_variants'][name]
    return ('rule', q, float(v[0]), float(v[1]), bool(v[2]), float(v[3]))


def cells_of(names, cfg, policies=('S2', 'Hs')):
    out = []
    for n in names:
        if n == 'trig':
            out.append(dict(label='trig', cal='trig'))
        else:
            out += [dict(label=lab_of(n, q), cal=cal_of(n, q, cfg), policies=policies) for q in range(NQ)]
    return out


def scenario_history(spec, wt):
    """Temperature history, base and listed changes of one scenario of part A, built as in E6.1 (e61_simulation)."""
    K = len(wt) - 1
    fam = spec['family']
    on = wt[K] + float(spec.get('onset_s', 3600.0))
    if fam == 'S':
        return [(on, s6.T0 + float(spec['dT']))], on, [on]
    if fam == 'R':
        return s61.ramp_history(on, float(spec['dT']), float(spec['duration_s'])), on, []
    if fam == 'E':
        ret = on + float(spec['tau_s'])
        return [(on, s6.T0 + float(spec['dT'])), (ret, s6.T0)], on, [on, ret]
    if fam == 'G':
        span = 7 * s6.fs.DAY
        return s61.sine_history(float(spec['amp']), float(spec['phase']), wt[K] + span + s6.fs.DAY), wt[K], []
    raise ValueError(fam)


def e61_curve(z61, label61, mode, q):
    """Instants (seconds after the base) and noise-free excess (%) of E6.1 for one scenario, mode and clock phase."""
    meta = json.loads(str(z61['meta_json']))
    names, n = meta['modes'][label61], z61[f'{label61}|n']
    mi = names.index(mode)
    a = int(n[:mi].sum()) + int(n[mi, :q].sum())
    return z61[f'{label61}|off'][a:a + int(n[mi, q])], z61[f'{label61}|ex'][a:a + int(n[mi, q])]


def worst_instants(z61, label61, modes, after_s, changes_rel):
    """Instants (seconds after the base, as stored by E6.1) of the largest excess of E6.1 per mode and clock phase: over
    all instants and, if there are listed changes, over the instants later than after_s after every listed change.
    Returns {(mode, phase): [instants]}."""
    out = {}
    for m in modes:
        for q in range(NQ):
            o, e = e61_curve(z61, label61, m, q)
            xs = [float(o[int(np.argmax(e))])]
            if changes_rel:
                keep = np.ones(len(o), dtype=bool)
                for c in changes_rel:
                    keep &= ~((o > c) & (o <= c + after_s))
                xs.append(float(o[keep][int(np.argmax(e[keep]))]))
            out[(m, q)] = xs
    return out


def excess_nf(Ra, Rb, ca, ta, cb, tb):
    """The noise-free excess of E6.1 per instant: the largest over the sessions 1..K of the mean over the devices of |e|
    of cell ca of Ra (e: its session-gain ratios to the base session against those of the recalibrated cell ta of Ra,
    in %) minus the same of the baseline cell cb of Rb against its recalibrated cell tb."""
    def err(R, c, t):
        g, gt = R['gain_nf'][:, c], R['gain_nf'][:, t]
        return np.abs(((g[..., 1:] / g[..., :1]) / (gt[..., 1:] / gt[..., :1]) - 1.0) * 100.0).mean(0)
    return (err(Ra, ca, ta) - err(Rb, cb, tb)).max(-1)


def regression_e61(cfg, task, model, wt, z61, groups, info):
    """The noise-free excess of E6.1, recomputed through the engine of E6.3 with the device seeds of E6.1 (gains only),
    at every instant of part A that is an instant of E6.1 for the same scenario, mode (the rule variants of the plan and
    the joint clock) and clock phase; every instant taken from E6.1 must be found."""
    meta = json.loads(str(z61['meta_json']))
    seeds61 = [int(x) for x in meta['seeds']]
    var = list(cfg['parts']['A']['rule_variants'])
    tol = float(cfg['common']['regression_e61']['tolerance_pct'])
    sub = []
    for gi in range(len(info)):
        ga, gb = groups[2 * gi], groups[2 * gi + 1]
        sub.append(dict(ga, cells=[c for c in ga['cells'] if split_lab(c['label'])[0] in ['trig', 'joint'] + var]))
        sub.append(dict(gb, cells=[c for c in gb['cells'] if split_lab(c['label'])[0] in ('trig', 'joint')]))
    res, _ = s63.simulate(task, model, seeds61, wt, sub, gains_only=True)
    worst, n, n_joint, missing, largest = 0.0, 0, 0, [], 0.0
    for gi, inf in enumerate(info):
        Ra, Rb = res[2 * gi], res[2 * gi + 1]
        la, lb = [c['label'] for c in sub[2 * gi]['cells']], [c['label'] for c in sub[2 * gi + 1]['cells']]
        for v in ['joint'] + var:
            for q in range(NQ):
                o, e61 = e61_curve(z61, inf['label'], v, q)
                mine = excess_nf(Ra, Rb, la.index(lab_of(v, q)), la.index('trig'), lb.index(lab_of('joint', q)), lb.index('trig'))
                found = set()
                for j, x in enumerate(inf['offsets']):
                    k = np.flatnonzero(np.abs(o - x) <= 1e-6)
                    if len(k):
                        n += 1
                        n_joint += v == 'joint'
                        found.add(x)
                        worst = max(worst, abs(float(mine[j]) - float(e61[k[0]])))
                        largest = max(largest, float(e61[k[0]]))
                if v != 'joint':
                    missing += [f"{inf['label']} {lab_of(v, q)} {x}" for x in inf['from_e61'][(v, q)] if x not in found]
    ok = n > 0 and not missing and worst <= tol
    say(f"regression (E6.1 excess, device seeds {seeds61[0]}-{seeds61[-1]}, {n} instants of which {n_joint} of the joint clock, largest excess there "
        f"{largest:.3f} %): {'AGREES' if ok else 'DIFFERENT'} (largest |difference| {worst:.2e} %, tolerance {tol:g} %"
        f"{', instants of E6.1 not found: ' + str(missing[:3]) if missing else ''})")
    return dict(ok=bool(ok), compared=n, compared_joint=n_joint, largest_abs_difference_pct=worst, tolerance_pct=tol,
                largest_excess_compared_pct=largest, instants_not_found=missing, seeds=seeds61)


def part_a_groups(cfg, cfg61, wt, dts, z61):
    """The groups of part A (per scenario and E_a0 variant: the scenario group and its baseline at T0, the same instants)
    and their description; every history is checked against E6.1 (make_scenarios and the metadata of its arrays)."""
    PA = cfg['parts']['A']
    K = len(wt) - 1
    meta61 = json.loads(str(z61['meta_json']))
    sc61 = {s['label']: s for s in m61.make_scenarios(cfg61, wt)}
    groups, info = [], []
    for spec in PA['scenarios']:
        hist, t_base, changes = scenario_history(spec, wt)
        ch_rel = [c - t_base for c in changes]
        for ea0 in PA['ea0']:
            for kind in PA['relax']:
                lab61 = f"{spec['family']} {kind} {m6.vname(ea0)} {spec['e61_name']}"
                ref = sc61[lab61]
                if (s6.merged(hist) != ref['pieces'] or t_base != ref['t_base'] or [float(c) for c in changes] != [float(c) for c in ref['blind']]
                        or float(meta61['t_base'][lab61]) != t_base or [float(c) for c in meta61['listed_changes'][lab61]] != [float(c) for c in changes]):
                    raise SystemExit(f'{lab61}: the temperature history, base or listed changes differ from E6.1: stop')
                extra = worst_instants(z61, lab61, PA['instants_from_e61_modes'], float(PA['secondary_after_s']), ch_rel)
                if any(t_base + x <= wt[K] + s61.CAL for xs in extra.values() for x in xs):
                    raise SystemExit(f'{lab61}: an instant of E6.1 is not later than 60 s after the last write: stop')
                offs = sorted(set([float(x) for x in dts] + [x for xs in extra.values() for x in xs]))
                offs = [x for x in offs if t_base + x > wt[K] + s61.CAL]
                groups.append(dict(hist=hist, t_base=t_base, ea0=tuple(ea0), relax=kind, offsets=offs, cells=cells_of(PA['modes'], cfg)))
                groups.append(dict(hist=[], t_base=t_base, ea0=tuple(ea0), relax=kind, offsets=offs, cells=cells_of(PA['baseline_modes'], cfg)))
                info.append(dict(label=lab61, family=spec['family'], offsets=offs, changes_rel=ch_rel, from_e61=extra))
    return groups, info


# ---------------------------------------------------------------- statistics
def stat(x, cfg, cfg3):
    """Interval of a mean difference (pp). 1-D (devices): the paired t interval, for 10 devices that of the earlier
    experiments (e8_simulation.stat: e2_rules.paired with the quantiles of e3_config.json, rounded to 1e-4), for another
    number of devices the same expression with the t quantiles of the plan (n - 1 degrees of freedom). 2-D [episode,
    device]: the two-way interval of E9 (e9_sim.two_way). Every value must be finite."""
    x = np.asarray(x, dtype=float)
    if not np.all(np.isfinite(x)):
        raise SystemExit('a difference is not finite: stop')
    if x.ndim == 2 or len(x) == 10:
        return m6.st_of(x, cfg3)
    n = len(x)
    if str(n - 1) not in cfg['common']['t_quantiles']:
        raise SystemExit(f'the plan has no t quantile for {n} devices: stop')
    tq = cfg['common']['t_quantiles'][str(n - 1)]
    mean, se = float(x.mean()), float(x.std(ddof=1) / np.sqrt(n))
    t90, t95 = float(tq['0.95']), float(tq['0.975'])
    return {k: round(float(v), 4) for k, v in dict(mean=mean, se=se, lo90=mean - t90 * se, hi90=mean + t90 * se,
                                                    lo95=mean - t95 * se, hi95=mean + t95 * se).items()}


def is_in(t, margin):
    return t['lo90'] > -margin and t['hi90'] < margin


def is_out(t, margin):
    return t['lo90'] > margin or t['hi90'] < -margin


def counts(ts, margin):
    return dict(inside=int(sum(is_in(t, margin) for t in ts)), outside=int(sum(is_out(t, margin) for t in ts)), of=len(ts))


def label_of(ts, margin, names):
    """names[0] if every 90 % interval is inside +-margin, names[1] if some interval lies entirely outside, else names[2]."""
    if all(is_in(t, margin) for t in ts):
        return names[0]
    return names[1] if any(is_out(t, margin) for t in ts) else names[2]


def run_label(labels, names):
    if all(x == names[0] for x in labels):
        return names[0]
    return names[1] if any(x == names[1] for x in labels) else names[2]


def worst_of(ts, js):
    k = min(range(len(ts)), key=lambda i: ts[i]['mean'])
    return dict(instant_index=int(js[k]), **{n: ts[k][n] for n in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')})


def largest_abs(d, js):
    """The interval with the largest absolute mean over the metrics and instants of d ({metric: [interval per instant]}),
    with its sign: a gain error moves accuracy between sessions, so a harm can show up as a gain in one metric."""
    m, k = max(((m, k) for m in d for k in range(len(d[m]))), key=lambda x: abs(d[x[0]][x[1]]['mean']))
    return dict(metric=m, instant_index=int(js[k]), **{n: d[m][k][n] for n in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')})


def val(R, c, p, m, j):
    return R[m][..., c, POL.index(p), j] * 100


def flat(d):
    return [t for m in d for t in d[m]]


def a_cell(RH, R0, ca, ta, cb, tb, cfg, cfg3, js, margin):
    """Part A for one cell: mode ca under the history (group RH, recalibration ta), its baseline clock cb at T0 (group R0,
    recalibration tb), at the instants js. Primary: cal = (ca - ta) - (cb - tb) for the accuracy (4 metrics) and for the
    age effect S2 - Hs (4 Q1 metrics). Reported: total = ca - cb, within = ca - ta, and the age effect S2 - Hs of ca
    under the history."""
    S = lambda R, c, m, j: val(R, c, 'S2', m, j)
    A = lambda R, c, m, j: val(R, c, 'S2', m, j) - val(R, c, 'Hs', m, j)
    st = lambda x: stat(x, cfg, cfg3)
    cal = {m: [st(S(RH, ca, m, j) - S(RH, ta, m, j) - S(R0, cb, m, j) + S(R0, tb, m, j)) for j in js] for m in MET4}
    cal_age = {m: [st(A(RH, ca, m, j) - A(RH, ta, m, j) - A(R0, cb, m, j) + A(R0, tb, m, j)) for j in js] for m in Q1}
    total = {m: [st(S(RH, ca, m, j) - S(R0, cb, m, j)) for j in js] for m in MET4}
    within = {m: [st(S(RH, ca, m, j) - S(RH, ta, m, j)) for j in js] for m in MET4}
    age_hist = [st(A(RH, ca, m, j)) for m in Q1 for j in js]
    return dict(label=label_of(flat(cal) + flat(cal_age), margin, ADQ),
                primary=dict(newest_worst=worst_of(cal['newest'], js), all_class_worst=worst_of(cal['acc_all'], js),
                             base_worst=worst_of(cal['acc_base'], js), largest_abs_accuracy=largest_abs(cal, js), largest_abs_age=largest_abs(cal_age, js),
                             accuracy=counts(flat(cal), margin), age=counts(flat(cal_age), margin)),
                reported=dict(total=dict(newest_worst=worst_of(total['newest'], js), all_class_worst=worst_of(total['acc_all'], js), accuracy=counts(flat(total), margin)),
                              within_history=dict(newest_worst=worst_of(within['newest'], js), all_class_worst=worst_of(within['acc_all'], js),
                                                  accuracy=counts(flat(within), margin)),
                              age_effect_in_history=dict(**counts(age_hist, margin), largest_abs_mean=float(max(abs(t['mean']) for t in age_hist)))))


def a_direct(RH, R0, ta, tb, cfg, cfg3, js, margin):
    """Recalibration under the history against recalibration at T0 at the same instants: the direct effect of the
    temperature on the accuracy and on the age effect (no calibration rule removes it); and the age effect S2 - Hs of
    recalibration under the history."""
    S = lambda R, c, m, j: val(R, c, 'S2', m, j)
    A = lambda R, c, m, j: val(R, c, 'S2', m, j) - val(R, c, 'Hs', m, j)
    st = lambda x: stat(x, cfg, cfg3)
    acc = {m: [st(S(RH, ta, m, j) - S(R0, tb, m, j)) for j in js] for m in MET4}
    age = {m: [st(A(RH, ta, m, j) - A(R0, tb, m, j)) for j in js] for m in Q1}
    age_hist = [st(A(RH, ta, m, j)) for m in Q1 for j in js]
    return dict(label=label_of(flat(acc) + flat(age), margin, ADQ), newest_worst=worst_of(acc['newest'], js),
                all_class_worst=worst_of(acc['acc_all'], js), base_worst=worst_of(acc['acc_base'], js),
                largest_abs_accuracy=largest_abs(acc, js), largest_abs_age=largest_abs(age, js),
                accuracy=counts(flat(acc), margin), age=counts(flat(age), margin),
                age_effect_in_history=dict(**counts(age_hist, margin), largest_abs_mean=float(max(abs(t['mean']) for t in age_hist))))


def extreme_of(d, js, metric, lowest, beside=None):
    """The lowest (lowest=True) or highest mean of one metric of d ({metric: [interval per instant]}) over the instants,
    with its instant, the means of the four metrics at that instant (the first instant at a tie) and, for every entry
    of beside ({name: {metric: [mean per instant]}}), its four means at that instant."""
    ts = d[metric]
    k = (min if lowest else max)(range(len(ts)), key=lambda i: ts[i]['mean'])
    out = dict(instant_index=int(js[k]), **{n: ts[k][n] for n in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')},
               means_at_this_instant={m: float(d[m][k]['mean']) for m in MET4})
    for name, e in (beside or {}).items():
        out[name] = {m: float(e[m][k]) for m in MET4}
    return out


def signed_counts(ts, margin):
    """Intervals inside +-margin, entirely above +margin and entirely below -margin (90 %)."""
    return dict(inside=int(sum(is_in(t, margin) for t in ts)), above=int(sum(t['lo90'] > margin for t in ts)),
                below=int(sum(t['hi90'] < -margin for t in ts)), of=len(ts))


def a_pair(RH, ca, cb, ct, cfg, cfg3, js, margin):
    """Two modes under the same history, paired (S2 of ca - S2 of cb; the same devices, instants and score reads):
    reported without a label (the rule ca against the per-session clock cb of the manuscript). Both signs are kept: a
    gain error of either mode moves accuracy between sessions, so the newest session can fall while the base classes
    rise at the same instant, and the sign of the difference does not say which mode moved it. For every metric I keep
    the lowest and the highest mean over the instants, each with its instant, the means of the four metrics at that
    instant and, at the same instant, each mode against recalibration ct under the same history (means); I count the
    intervals above +margin and below -margin apart."""
    st = lambda x: stat(x, cfg, cfg3)
    d = {m: [st(val(RH, ca, 'S2', m, j) - val(RH, cb, 'S2', m, j)) for j in js] for m in MET4}
    vs = {f'{w}_minus_recalibration': {m: [st(val(RH, c, 'S2', m, j) - val(RH, ct, 'S2', m, j))['mean'] for j in js] for m in MET4}
          for w, c in (('rule', ca), ('clock', cb))}
    return dict(lowest={m: extreme_of(d, js, m, True, vs) for m in MET4}, highest={m: extreme_of(d, js, m, False, vs) for m in MET4},
                largest_abs_accuracy=largest_abs(d, js), accuracy=signed_counts(flat(d), margin))


def j_statements(R, labels, cfg, cfg3, dn, margin):
    """J1: the age-effect difference of the joint clock against the per-session clock, S2(joint) - S2(clock) on the 4 Q1
    metrics x 7 offsets (the control Hs is the same array under both clocks: H has one write time; checked); J2: the
    joint clock against the per-session clock, S2 on 4 accuracy metrics x 7 offsets; J3: the joint clock against
    recalibration before every evaluation, as J2. Labels per clock phase and per run; for J2 and J3 also the quoted
    estimates over the phases (over_phases). J1_within (description): S2 - Hs within every clock."""
    js = list(range(len(dn)))
    c = labels.index
    S = lambda lab, m, j: val(R, c(lab), 'S2', m, j)
    A = lambda lab, m, j: val(R, c(lab), 'S2', m, j) - val(R, c(lab), 'Hs', m, j)
    st = lambda x: stat(x, cfg, cfg3)
    out = {'J1': {}, 'J1_within': {}, 'J2': {}, 'J3': {}}
    same_hs = all(np.array_equal(R[m][..., c(lab_of('joint', q)), POL.index('Hs'), :], R[m][..., c(lab_of('clock', q)), POL.index('Hs'), :])
                  for m in Q1 for q in range(NQ))
    if not same_hs:
        raise SystemExit('Hs differs between the joint and the per-session clock: stop')
    labs = []
    for q in range(NQ):
        ts = [st(S(lab_of('joint', q), m, j) - S(lab_of('clock', q), m, j)) for m in Q1 for j in js]
        labs.append(label_of(ts, margin, EQV))
        out['J1'][lab_of('joint', q)] = dict(against=lab_of('clock', q), label=labs[-1], **counts(ts, margin),
                                             largest_abs_mean=float(max(abs(t['mean']) for t in ts)),
                                             per_metric={m: ts[i * len(js):(i + 1) * len(js)] for i, m in enumerate(Q1)})
    out['J1']['run_label'] = run_label(labs, EQV)
    for lab in ['trig'] + [lab_of(n, q) for n in ('clock', 'joint') for q in range(NQ)]:
        ts = [st(A(lab, m, j)) for m in Q1 for j in js]
        out['J1_within'][lab] = dict(**counts(ts, margin), largest_abs_mean=float(max(abs(t['mean']) for t in ts)),
                                     newest_1h=st(A(lab, 'newest', m6.JDEC)))
    for key, ref in (('J2', 'clock'), ('J3', 'trig')):
        labs = []
        for q in range(NQ):
            r = lab_of('clock', q) if ref == 'clock' else 'trig'
            per = {m: [st(S(lab_of('joint', q), m, j) - S(r, m, j)) for j in js] for m in MET4}
            labs.append(label_of(flat(per), margin, EQV))
            out[key][lab_of('joint', q)] = dict(against=r, label=labs[-1], **counts(flat(per), margin),
                                                newest_1h=per['newest'][m6.JDEC], all_class_1h=per['acc_all'][m6.JDEC],
                                                newest_worst=worst_of(per['newest'], js), all_class_worst=worst_of(per['acc_all'], js),
                                                largest_abs=largest_abs(per, js), per_metric=per)
        out[key]['run_label'] = run_label(labs, EQV)
        out[key]['over_phases'] = over_phases([out[key][lab_of('joint', q)] for q in range(NQ)])
    return out


def over_phases(ph):
    """The quoted estimates of J2 / J3 over the four clock phases (ph: the per-phase entries in phase order): the
    newest-session and the all-class worst (the lowest mean over the phases of the per-phase worst, with its phase),
    largest_abs (the largest |mean| over the phases, with its phase) and the range of the 1-h means of both metrics;
    the first phase at a tie."""
    lowest = lambda k: min(range(len(ph)), key=lambda q: ph[q][k]['mean'])
    big = max(range(len(ph)), key=lambda q: abs(ph[q]['largest_abs']['mean']))
    return dict(newest_worst=dict(phase=lowest('newest_worst'), **ph[lowest('newest_worst')]['newest_worst']),
                all_class_worst=dict(phase=lowest('all_class_worst'), **ph[lowest('all_class_worst')]['all_class_worst']),
                largest_abs=dict(phase=big, **ph[big]['largest_abs']),
                newest_1h_range=[min(x['newest_1h']['mean'] for x in ph), max(x['newest_1h']['mean'] for x in ph)],
                all_class_1h_range=[min(x['all_class_1h']['mean'] for x in ph), max(x['all_class_1h']['mean'] for x in ph)])


def regression_e6(cfg, task, model, wt, dts, setting, dataset, rep, mod):
    """Cells of E6 recomputed through the engine of E6.3 at the offsets of E6 (device seeds of the plan's regression):
    every metric of the listed policies and the session gains, bit for bit."""
    dep, C = cfg['depends_on'], cfg['common']
    K = len(wt) - 1
    z6 = np.load(os.path.join(HERE, 'results', f'e6_S{setting}_{dataset}_runs.npz'))
    m6meta = json.loads(str(z6['meta_json']))
    if m6meta['config_sha256'] != dep['e6_config_sha256']:
        raise SystemExit('the E6 arrays were not written under the frozen E6 plan: stop')
    RG = C['regression_e6']
    rows = [m6meta['seeds'].index(x) for x in RG['seeds']]
    groups = []
    for g in RG['groups']:
        hist = [(wt[K] + float(t), s6.T0 + float(dT)) for t, dT in g['hist_after_last_write']]
        t_base = wt[K] + float(g['t_base_after_last_write_s'])
        cells = []
        for lab6, name in g['cells'].items():
            q = int(lab6[-1]) if lab6[-1].isdigit() else 0
            cal = 'trig' if name == 'trig' else (('rule', q, 2.0, 1.2, True, 60.0) if name == 'rule2' else (name, q))
            cells.append(dict(label=lab6, cal=cal, policies=tuple(g['policies'])))
        groups.append(dict(hist=hist, t_base=t_base, ea0=tuple(g['ea0']), relax=g['relax'], offsets=dts, cells=cells))
    res, chk = s63.simulate(task, model, RG['seeds'], wt, groups)
    bad, n = [], 0
    for g, r in zip(RG['groups'], res):
        for ci, lab6 in enumerate(g['cells']):
            c6 = m6meta['cells'].index(lab6)
            for p in g['policies']:
                pi = POL.index(p)
                for m in s6.METRICS:
                    n += 1
                    if not np.array_equal(r[m][:, ci, pi], z6[m][rows][:, c6, pi]):
                        bad.append(f'{lab6} {p} {m}')
            for k in ('gain', 'gain_nf'):
                n += 1
                if not np.array_equal(r[k][:, ci], z6[k][rows][:, c6]):
                    bad.append(f'{lab6} {k}')
    say(f"regression (E6 cells, {rep} + {mod}, device seeds {RG['seeds']}, {n} arrays): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad[:5])}")
    return dict(ok=not bad and chk['ok'], mismatching=bad, compared=n, seeds=RG['seeds'], checks=chk)


# ---------------------------------------------------------------- part A
def a_statements(res, groups, info, cfg, cfg3, margin):
    """Statements of part A for the scenarios of info (res and groups: scenario group and baseline, scenario after
    scenario) and the arrays to store."""
    PA = cfg['parts']['A']
    after = float(PA['secondary_after_s'])
    st, arrays = {}, {}
    for gi, inf in enumerate(info):
        Ra, Rb = res[2 * gi], res[2 * gi + 1]
        la = [c['label'] for c in groups[2 * gi]['cells']]
        lb = [c['label'] for c in groups[2 * gi + 1]['cells']]
        js_all = list(range(len(inf['offsets'])))
        js_sec = [j for j in js_all if not any(c < inf['offsets'][j] <= c + after for c in inf['changes_rel'])]
        cell = {}
        for c in groups[2 * gi]['cells']:
            name, q = split_lab(c['label'])
            if name == 'trig':
                cell['trig'] = {scope: a_direct(Ra, Rb, la.index('trig'), lb.index('trig'), cfg, cfg3, js, margin) for scope, js in (('all', js_all), ('after_60s', js_sec))}
                continue
            base = lab_of('clock' if name == 'clock' else 'joint', q)
            x = {scope: a_cell(Ra, Rb, la.index(c['label']), la.index('trig'), lb.index(base), lb.index('trig'), cfg, cfg3, js, margin)
                 for scope, js in (('all', js_all), ('after_60s', js_sec))}
            exn = excess_nf(Ra, Rb, la.index(c['label']), la.index('trig'), lb.index(base), lb.index('trig'))   # reported, the plan's devices
            for scope, js in (('all', js_all), ('after_60s', js_sec)):
                w = x[scope]['primary']['newest_worst']['instant_index']
                x[scope]['gain_excess_nf_pct'] = dict(largest=float(exn[js].max()), at_instant_index=int(js[int(np.argmax(exn[js]))]), at_worst_newest_instant=float(exn[w]))
            if name in cfg['parts']['A']['rule_variants']:
                for scope, js in (('all', js_all), ('after_60s', js_sec)):
                    x[scope]['rule_minus_clock'] = a_pair(Ra, la.index(c['label']), la.index(lab_of('clock', q)), la.index('trig'), cfg, cfg3, js, margin)
            x['baseline'] = base
            cell[c['label']] = x
        st[inf['label']] = dict(family=inf['family'], offsets_s=inf['offsets'], secondary_instants=js_sec, cells=cell,
                                merged_reads=dict(scenario=Ra['merged_reads'], baseline=Rb['merged_reads']),
                                instants_from_e61={lab_of(v, q): xs for (v, q), xs in inf['from_e61'].items()},
                                triggers_S={k: v['S'] for k, v in Ra['triggers'].items() if k.endswith(':0')})
        for k in list(s6.METRICS) + ['gain_nf']:
            arrays[f"{inf['label']}|scenario|{k}"] = Ra[k]
            arrays[f"{inf['label']}|baseline|{k}"] = Rb[k]
    return st, arrays


def a_summary(stA, cfg):
    """Per mode over the scenarios, in both scopes: the number of scenarios in which every clock phase is ADEQUATE (per
    family) and the worst newest-session and all-class contrast over the scenarios and phases (primary estimate);
    for recalibration the direct effect of the temperature. n_estimates is N, the number of scenario x phase x instant
    estimates over which a worst (or a lowest or highest) of this mode and scope is taken (one data set and device
    model per run). For the rule variants also the rule against the per-session clock (A3), both signs."""
    PA = cfg['parts']['A']
    out = {}
    for scope in ('all', 'after_60s'):
        for mname in PA['modes']:
            n_ok, fam, worst_new, worst_all, big, n_est = 0, {}, None, None, None, 0
            for slab, x in stA.items():
                labs = ['trig'] if mname == 'trig' else [lab_of(mname, q) for q in range(NQ)]
                n_est += len(labs) * (len(x['offsets_s']) if scope == 'all' else len(x['secondary_instants']))
                ok = all(x['cells'][l][scope]['label'] == 'ADEQUATE' for l in labs)
                n_ok += ok
                f = fam.setdefault(x['family'], [0, 0])
                f[0] += ok
                f[1] += 1
                for l in labs:
                    y = x['cells'][l][scope]
                    pr = y if mname == 'trig' else y['primary']
                    for key, w in (('newest_worst', 'n'), ('all_class_worst', 'a')):
                        cand = dict(scenario=slab, cell=l, instant_s=x['offsets_s'][pr[key]['instant_index']], **pr[key])
                        if w == 'n' and (worst_new is None or cand['mean'] < worst_new['mean']):
                            worst_new = cand
                        if w == 'a' and (worst_all is None or cand['mean'] < worst_all['mean']):
                            worst_all = cand
                    cand = dict(scenario=slab, cell=l, instant_s=x['offsets_s'][pr['largest_abs_accuracy']['instant_index']], **pr['largest_abs_accuracy'])
                    if big is None or abs(cand['mean']) > abs(big['mean']):
                        big = cand
            out[f'{scope} | {mname}'] = dict(adequate_scenarios=n_ok, of=len(stA), per_family={k: f'{a}/{b}' for k, (a, b) in fam.items()},
                                            contrast='direct effect of the temperature (recalibration)' if mname == 'trig' else 'calibration-attributable (primary)',
                                            n_estimates=n_est, newest_worst=worst_new, all_class_worst=worst_all, largest_abs_accuracy=big)
            if mname in PA['rule_variants']:
                rc = dict(lowest={}, highest={}, largest_abs_accuracy=None, accuracy=dict(inside=0, above=0, below=0, of=0))
                for slab, x in stA.items():
                    for l in [lab_of(mname, q) for q in range(NQ)]:
                        y = x['cells'][l][scope]['rule_minus_clock']
                        for side, better in (('lowest', lambda a, b: a < b), ('highest', lambda a, b: a > b)):
                            for m in MET4:
                                cand = dict(scenario=slab, cell=l, instant_s=x['offsets_s'][y[side][m]['instant_index']], **y[side][m])
                                if m not in rc[side] or better(cand['mean'], rc[side][m]['mean']):
                                    rc[side][m] = cand
                        cand = dict(scenario=slab, cell=l, instant_s=x['offsets_s'][y['largest_abs_accuracy']['instant_index']], **y['largest_abs_accuracy'])
                        if rc['largest_abs_accuracy'] is None or abs(cand['mean']) > abs(rc['largest_abs_accuracy']['mean']):
                            rc['largest_abs_accuracy'] = cand
                        for k in rc['accuracy']:
                            rc['accuracy'][k] += y['accuracy'][k]
                out[f'{scope} | {mname}']['rule_minus_clock'] = dict(contrast='the rule against the per-session clock under the history (reported, no label)',
                                                                     n_estimates=n_est, **rc)
    return out


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--part', required=True, choices=['J', 'JE', 'A'])
    ap.add_argument('--setting', type=int, default=0)
    ap.add_argument('--block', default=None, help='part A only: i/n, the scenarios i, i + n, ... (then --merge n)')
    ap.add_argument('--merge', type=int, default=None, help='part A only: merge the n blocks')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (uses the code-test device seeds)')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--e61_dir', default=None, help='code test only: folder with the E6.1 arrays of a synthetic run')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e63_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
    cfg6 = e3sim.load_json(os.path.join(HERE, 'e6_config.json'))
    cfg61 = e3sim.load_json(os.path.join(HERE, 'e61_config.json'))
    cfg9 = e3sim.load_json(os.path.join(m6.E9_DIR, 'e9_config.json'))
    say(f'e63_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep, C = cfg['depends_on'], cfg['common']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e6', cfg6), ('e61', cfg61), ('e9', cfg9)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e63_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e63_config.json: {pin}: stop')
    margin = float(cfg3['rules']['equivalence_margin_pp'])
    if float(C['equivalence_margin_pp']) != margin:
        raise SystemExit('the margin of the plan is not that of e3_config.json: stop')
    test = args.synthetic is not None
    run = [args.dataset, args.part, args.setting]
    if not test and run not in cfg['runs']:
        raise SystemExit(f'the plan has no run {run}: stop')
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')
    if (args.block or args.merge) and args.part != 'A':
        raise SystemExit('only part A runs in blocks: stop')
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    tag = f'{args.part}{args.setting}'
    dts = [float(x) for x in cfg36['common']['eval_offsets_s']]
    dn = cfg36['common']['eval_offset_names']
    assert dts.index(float(cfg36['common']['decision_offset_s'])) == m6.JDEC
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    K = len(wt) - 1
    rep, mod = cfg['settings'][args.setting]
    model = e3s.make_model(mod, cfg36['common']['device_params'][mod])
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    if test:
        seeds = [int(x) for x in C['seeds_code_test']]
    else:
        seeds = [int(x) for x in (C['seeds_episodes'] if args.part == 'JE' else C['seeds'])]
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, part=args.part,
                  setting=args.setting, representation=rep, model=mod, code_test=test, seeds=seeds)
    base_name = f'e63_{tag}_{args.dataset}'

    # ------------------------------------------------------------ part A: merge of blocks (no simulation)
    if args.merge:
        n = int(args.merge)
        st, arrays, blocks, recs = {}, {}, [], []
        for i in range(1, n + 1):
            pj = os.path.join(out_dir, f'E63_{tag}_{args.dataset}_block{i}of{n}{sfx}.json')
            pz = os.path.join(out_dir, f'{base_name}_block{i}of{n}{sfx}.npz')
            b = json.load(open(pj, encoding='utf-8'))
            if (b['config_sha256'], b['features_sha256'], b['seeds'], b['block']) != (cfg_hash, fhash, seeds, [i, n]) or not b['valid']:
                raise SystemExit(f'block {i} of {n} does not belong to this plan, these features and devices, or is not valid: stop')
            if not (b['regression_e6']['ok'] if not test else True) or not b['regression_e61']['ok'] or not b['identity_checks']['ok']:
                raise SystemExit(f'block {i} of {n}: a regression or an identity check failed: stop')
            z = np.load(pz)
            if json.loads(str(z['meta_json']))['block'] != [i, n]:
                raise SystemExit(f'the arrays of block {i} are not those of block {i}: stop')
            if set(b['statements']['A']) & set(st):
                raise SystemExit('two blocks share a scenario: stop')
            st.update(b['statements']['A'])
            arrays.update({k: z[k] for k in z.files if k != 'meta_json'})
            recs.append(b)
            blocks.append(dict(json_sha256=hashlib.sha256(open(pj, 'rb').read()).hexdigest(), npz_sha256=hashlib.sha256(open(pz, 'rb').read()).hexdigest(),
                               scenarios=list(b['statements']['A']), wall_time_s=b['wall_time_s'], regression_e61=b['regression_e61']))
        want = [f"{s['family']} {kind} {m6.vname(ea0)} {s['e61_name']}" for s in cfg['parts']['A']['scenarios'] for ea0 in cfg['parts']['A']['ea0'] for kind in cfg['parts']['A']['relax']]
        if sorted(st) != sorted(want):
            raise SystemExit('the blocks do not cover every scenario of the plan exactly once: stop')
        st = {k: st[k] for k in want}
        # the checks of the blocks, combined as one run would report them
        r61 = [b['regression_e61'] for b in recs]
        record['histories_equal_e61'] = int(sum(b['histories_equal_e61'] for b in recs))
        record['regression_e61'] = dict(ok=all(r['ok'] for r in r61), compared=int(sum(r['compared'] for r in r61)), compared_joint=int(sum(r['compared_joint'] for r in r61)),
                                        largest_abs_difference_pct=float(max(r['largest_abs_difference_pct'] for r in r61)), tolerance_pct=r61[0]['tolerance_pct'],
                                        largest_excess_compared_pct=float(max(r['largest_excess_compared_pct'] for r in r61)),
                                        instants_not_found=[x for r in r61 for x in r['instants_not_found']], seeds=r61[0]['seeds'])
        if not test:
            record['regression_e6'] = dict(ok=all(b['regression_e6']['ok'] for b in recs), compared=int(sum(b['regression_e6']['compared'] for b in recs)),
                                           per_block=[b['regression_e6'] for b in recs])
        record['identity_checks'] = dict(ok=all(b['identity_checks']['ok'] for b in recs), n=int(sum(b['identity_checks']['n'] for b in recs)))
        record['merged_reads'] = dict(count=int(sum(b['merged_reads']['count'] for b in recs)), largest_gap_s=float(max(b['merged_reads']['largest_gap_s'] for b in recs)),
                                      note=recs[0]['merged_reads']['note'])
        record.update(run_in_blocks=dict(n=n, blocks=blocks), statements=dict(A=st, A_summary=a_summary(st, cfg), counts_as_statement=bool(not test)),
                      wall_time_s=float(sum(b['wall_time_s'] for b in blocks)), valid=True)
        meta = dict(dataset=args.dataset, part='A', setting=args.setting, policies=POL, metrics=list(s6.METRICS), seeds=seeds, config_sha256=cfg_hash,
                    features_sha256=fhash, scenarios=want, offsets={k: st[k]['offsets_s'] for k in want}, block=None, merged_from=n)
        np.savez_compressed(os.path.join(out_dir, f'{base_name}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
        return finish(record, out_dir, tag, args, sfx, rep, mod, seeds, t_all)

    # ------------------------------------------------------------ regression against E6 (bit for bit)
    task = e33s.build_task_general(feat, rep, 60, 5)
    if not test:
        record['regression_e6'] = regression_e6(cfg, task, model, wt, dts, args.setting, args.dataset, rep, mod)
        if not record['regression_e6']['ok']:
            raise SystemExit('regression check failed: stop. No new number was written.')

    # ------------------------------------------------------------ the new numbers
    t0 = time.time()
    PJ = cfg['parts']['J']
    if args.part in ('J', 'JE'):
        groups = [dict(hist=[], t_base=wt[K], ea0=('flat', 0.21), relax='lg2018', offsets=dts, cells=cells_of(PJ['modes'], cfg, policies=tuple(PJ['policies'])))]
        labels = [c['label'] for c in groups[0]['cells']]
        if args.part == 'J':
            res, chk = s63.simulate(task, model, seeds, wt, groups, log=say)
            R, checks = res[0], [chk]
        else:
            import e9_sim as e9s
            novel = np.load(os.path.join(args.synthetic or os.path.join(m6.E9_DIR, 'features'), f'features_{args.dataset}_cec_novel_train.npz'))
            eps = cfg['parts']['JE']['episodes'] if not test else cfg['parts']['JE']['episodes'][:2]
            R, checks, mr_all = None, [], []
            for ei, e in enumerate(eps):
                fe, _ = e9s.episode_features(feat, novel, e, cfg9['common']['episode_base_seed'])
                res, chk = s63.simulate(e9s.build_task(fe, rep), model, seeds, wt, groups)
                checks.append(chk)
                mr_all.append(res[0]['merged_reads'])
                if R is None:
                    R = {k: np.full((len(eps),) + res[0][k].shape, np.nan) for k in list(s6.METRICS) + ['gain', 'gain_nf']}
                for k in list(s6.METRICS) + ['gain', 'gain_nf']:
                    R[k][ei] = res[0][k]
                if e % 10 == 0:
                    say(f'  episode {e}: done')
        st = j_statements(R, labels, cfg, cfg3, dn, margin)
        arrays = {k: R[k] for k in list(s6.METRICS) + ['gain', 'gain_nf']}
        meta_extra = dict(cells=labels, offsets_s=dts, block=None)
    else:
        bi, bn = (int(x) for x in args.block.split('/')) if args.block else (1, 1)
        if not 1 <= bi <= bn:
            raise SystemExit('--block i/n needs 1 <= i <= n: stop')
        if test:
            z61 = np.load(os.path.join(args.e61_dir, f'e61_S{args.setting}_{args.dataset}_runs_synthetic.npz'))
        else:
            p61 = os.path.join(HERE, 'results', f'e61_S{args.setting}_{args.dataset}_runs.npz')
            if hashlib.sha256(open(p61, 'rb').read()).hexdigest() != dep['e61_runs_sha256'][f'S{args.setting}_{args.dataset}']:
                raise SystemExit('the E6.1 arrays are not the files named in e63_config.json: stop')
            z61 = np.load(p61)
        groups_all, info_all = part_a_groups(cfg, cfg61, wt, dts, z61)
        mine = [s for s in range(len(info_all)) if s % bn == bi - 1]
        groups = [g for s in mine for g in (groups_all[2 * s], groups_all[2 * s + 1])]
        info = [info_all[s] for s in mine]
        record['histories_equal_e61'] = len(info)
        record['regression_e61'] = regression_e61(cfg, task, model, wt, z61, groups, info)
        if not record['regression_e61']['ok']:
            raise SystemExit('regression against E6.1 failed: stop. No new number was written.')
        res, chk = s63.simulate(task, model, seeds, wt, groups, log=say)
        checks = [chk]
        stA, arrays = a_statements(res, groups, info, cfg, cfg3, margin)
        st = {'A': stA} if bn > 1 else {'A': stA, 'A_summary': a_summary(stA, cfg)}
        meta_extra = dict(scenarios=[i['label'] for i in info], offsets={i['label']: i['offsets'] for i in info}, block=[bi, bn] if bn > 1 else None)
        if bn > 1:
            record['block'] = [bi, bn]
    record['identity_checks'] = dict(ok=all(c['ok'] for c in checks), n=len(checks))
    mrs = mr_all if args.part == 'JE' else [r['merged_reads'] for r in res]
    record['merged_reads'] = dict(count=int(sum(m[0] for m in mrs)), largest_gap_s=float(max([m[1] for m in mrs], default=0.0)),
                                  note='joint reads of different times within one millisecond served by one read (as E6)')
    say(f"identity checks: {'all passed' if record['identity_checks']['ok'] else 'FAILED'} ({len(checks)})")
    st['counts_as_statement'] = bool(not test)
    record['statements'] = st
    record['wall_time_s'] = time.time() - t0
    record['valid'] = True
    meta = dict(dataset=args.dataset, part=args.part, setting=args.setting, policies=POL, metrics=list(s6.METRICS), seeds=seeds,
                config_sha256=cfg_hash, features_sha256=fhash, **meta_extra)
    if args.part == 'A' and args.block and int(args.block.split('/')[1]) > 1:
        np.savez_compressed(os.path.join(out_dir, f'{base_name}_block{bi}of{bn}{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
        with open(os.path.join(out_dir, f'E63_{tag}_{args.dataset}_block{bi}of{bn}{sfx}.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say(f'block {bi} of {bn}: {len(info)} scenarios written\n\ntotal wall time {time.time() - t_all:.0f} s')
        return record
    np.savez_compressed(os.path.join(out_dir, f'{base_name}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    return finish(record, out_dir, tag, args, sfx, rep, mod, seeds, t_all)


def seed_ranges(seeds):
    """'360-369, 380-399 (30 devices)': the runs of consecutive seeds, in the order given, and their number."""
    runs, start = [], 0
    for i in range(1, len(seeds) + 1):
        if i == len(seeds) or seeds[i] != seeds[i - 1] + 1:
            runs.append(f'{seeds[start]}-{seeds[i - 1]}' if i - 1 > start else f'{seeds[start]}')
            start = i
    return ', '.join(runs) + f' ({len(seeds)} devices)'


def finish(record, out_dir, tag, args, sfx, rep, mod, seeds, t_all):
    st = record['statements']
    with open(os.path.join(out_dir, f'E63_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    if 'A_summary' in st:
        short = {k: dict(**{('direct_effect_adequate' if k.endswith('| trig') else 'adequate'): f"{v['adequate_scenarios']}/{v['of']}"}, per_family=v['per_family'],
                         n_estimates=v['n_estimates'],
                         newest_worst=(v['newest_worst']['scenario'], v['newest_worst']['cell'], v['newest_worst']['mean'], v['newest_worst']['lo95'], v['newest_worst']['hi95']),
                         all_class_worst=(v['all_class_worst']['scenario'], v['all_class_worst']['cell'], v['all_class_worst']['mean'], v['all_class_worst']['lo95'], v['all_class_worst']['hi95']))
                 for k, v in st['A_summary'].items()}
        for k, v in st['A_summary'].items():
            if 'rule_minus_clock' in v:
                y = v['rule_minus_clock']
                e = lambda x: (x['scenario'], x['cell'], x['instant_s'], x['mean'], [x['lo95'], x['hi95']],
                               {m: x['means_at_this_instant'][m] for m in ('acc_all', 'acc_base', 'newest')},
                               {w: {m: x[f'{w}_minus_recalibration'][m] for m in ('acc_base', 'acc_all', 'newest')} for w in ('rule', 'clock')})
                short[k]['rule_minus_clock'] = dict(all_class_lowest=e(y['lowest']['acc_all']), all_class_highest=e(y['highest']['acc_all']),
                                                    newest_lowest=e(y['lowest']['newest']), newest_highest=e(y['highest']['newest']),
                                                    above_below_of=(y['accuracy']['above'], y['accuracy']['below'], y['accuracy']['of']))
    else:
        short = {k: {kk: (vv['label'], vv['inside'], vv['outside'], vv['of']) if isinstance(vv, dict) and 'label' in vv else vv
                     for kk, vv in v.items()} for k, v in st.items() if k in ('J1', 'J2', 'J3')}
    test = record['code_test']
    text = [f'E6.3 {args.dataset}, part {tag} ({rep} + {mod}){" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {record["config_sha256"]}',
            f'Device seeds: {seed_ranges(seeds)}.', json.dumps(e3sim.jsonable(short), indent=1)]
    with open(os.path.join(out_dir, f'E63_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n'.join(text))
    say(f'\ntotal wall time {time.time() - t_all:.0f} s')
    return record


if __name__ == '__main__':
    main()
