"""E6.4: the temperature-triggered rule against recalibration before every evaluation under the same temperature history
(plan in e64_config.json).

E6.3 part A compared every calibration mode with its own behavior at constant temperature. The question a designer asks
is another one: under a temperature history, does the triggered rule give the accuracy of recalibration before every
evaluation, which is the most any schedule of one gain per session can give? E6.4 asks exactly this, pre-specified, on
new devices. One contrast per scenario, mode, clock phase, metric and instant:

    D = S2 accuracy of the mode - S2 accuracy of recalibration before every evaluation,

both under the same temperature history, on the same devices, with the same read noise of the score read (the same
evaluation group of the frozen E6.3 engine), on the base, novel, all-class and newest-session accuracy.

The statement quantity is the scenario average A: per device, the mean of D over the evaluated instants of the scope and
the four clock phases (every evaluated instant has the same weight: an average over the instant grid of E6.3 part A,
not a time average), then a t interval of the mean of A over the devices per metric; 90 % intervals against +-1 pp
(two one-sided tests at 5 %), 95 % intervals reported. Label per scenario, mode and scope over the four metric
intervals: EQUIVALENT ON AVERAGE (all inside), NOT EQUIVALENT ON AVERAGE (some entirely outside), EQUIVALENCE ON
AVERAGE NOT SHOWN (otherwise). The statement scope is the instants later than 60 s after every listed change; the label
over all instants is reported beside it. Because an average can hide a short transient, every statement is quoted with
(reported, not the statement): the per-instant label (every single interval of D, four phases x four metrics x the
instants, inside +-1 pp; with 30 devices "not shown" is expected from the interval width alone), the lowest and highest
single-instant newest-session D, and the newest-session D at the first evaluated instant after each step.

Everything else is E6.3 part A unchanged: scenarios, temperature histories, E_a0 variants, relaxation form, instants,
read noise, evaluation, data sets, device models, blocks. The engine is e63_sim.simulate (frozen, used by import); the
groups and instants are built by e63_simulation.part_a_groups (frozen), which also checks every history against E6.1.
Modes: the two rule variants of E6.3 part A, the variant of E6.2 with a first delay of 0.5 s (th0.25_d0.5_r1.05) and,
as controls that the test can fail, the joint clock without a trigger and the per-session clock.

Before any new number every call reproduces E6.3 part A bit for bit: the cells of its scenario group and of its
baseline group for the scenarios of the call, on two of its published device seeds, against its published arrays.
Any difference stops the call and nothing is written.

Usage:  python run_step.py --tag S0_cifar100_block1of2 e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --block 1/2
        python run_step.py --tag S0_cifar100_merge e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --merge 2
        python run_step.py --tag S0_statement e64_simulation.py --plan_sha256 <h> --setting 0 --combine
        python e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --regressions_only   (allowed on a DRAFT plan)
Outputs (results/):  e64_S<setting>_<dataset>_runs.npz, E64_S<setting>_<dataset>.json/.txt (blocks: e64_S<s>_<d>_block<i>of<n>.npz,
                     E64_S<s>_<d>_block<i>of<n>.json), E64_S<setting>_statement.json/.txt (both data sets of one device model)
"""
import argparse
import hashlib
import json
import os
import time
from decimal import Decimal, ROUND_HALF_UP

import numpy as np

import e6_simulation as m6          # first: it sets up the import paths
import e6_sim as s6
import e63_sim as s63
import e63_simulation as m63
import e3_sim as e3s
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
PLAN = 'e64_config.json'
say = e3sim.say
NQ = m63.NQ
POL = m63.POL
MET4 = m63.MET4
EQV = m63.EQV
AVG = ('EQUIVALENT ON AVERAGE', 'NOT EQUIVALENT ON AVERAGE', 'EQUIVALENCE ON AVERAGE NOT SHOWN')
REF = 'trig'
SCOPES = ('after_60s', 'all')        # the statement scope first; the scope all is reported beside it, never instead of it
DATASETS = ('cifar100', 'mini_imagenet')
DS_NAME = {'cifar100': 'CIFAR-100', 'mini_imagenet': 'miniImageNet'}


# ---------------------------------------------------------------- plan and modes
def load_plan():
    return e3sim.load_json(os.path.join(HERE, PLAN))


def mode_order(cfg):
    """the modes compared with recalibration, in the order of the plan (rule variants first, then the controls)"""
    return list(cfg['modes']['rule_variants']) + list(cfg['modes']['controls'])


def cal64(name, q, cfg):
    """calibration mode of the E6.3 engine for a mode of this plan and clock phase q"""
    if name == REF:
        return 'trig'
    if name in cfg['modes']['controls']:
        return (name, q)
    v = cfg['modes']['rule_variants'][name]
    return ('rule', q, float(v[0]), float(v[1]), bool(v[2]), float(v[3]))


def cells64(cfg):
    """the cells of one evaluation group of E6.4: recalibration (every policy, as in E6.3) and every mode at the four
    clock phases (S2 and Hs, as in E6.3)"""
    out = [dict(label=REF, cal='trig')]                 # every policy, as the recalibration cell of E6.3
    for n in mode_order(cfg):
        out += [dict(label=m63.lab_of(n, q), cal=cal64(n, q, cfg), policies=('S2', 'Hs')) for q in range(NQ)]
    return out


def groups64(groups63, cfg):
    # I keep the scenario group of E6.3 as it is (history, base, E_a0, relaxation, instants) and change only its cells, so
    # that recalibration and every mode share the devices and the read noise of the score read instant by instant
    """per scenario the scenario group of E6.3 (history, base, E_a0, relaxation, instants) with the cells of E6.4; the
    baseline group of E6.3 at constant temperature is not part of the contrast"""
    return [dict(groups63[2 * i], cells=cells64(cfg)) for i in range(len(groups63) // 2)]


def scope_instants(offsets, changes_rel, after_s):
    """instant indices of the two scopes: all instants, and the instants outside (c, c + after_s] of every listed change c
    (the scope 'from 60 s after a change' of E6.1 and E6.3)"""
    js_all = list(range(len(offsets)))
    js_sec = [j for j in js_all if not any(c < offsets[j] <= c + after_s for c in changes_rel)]
    return {'all': js_all, 'after_60s': js_sec}


# ---------------------------------------------------------------- the contrast, labels and summaries
def d_intervals(R, labels, mode, cfg, cfg3):
    # the one contrast of the plan: the mode minus recalibration in the same group (never the baseline group at T0)
    """D = S2(mode:q) - S2(recalibration) under the same history, per clock phase, metric and instant of the group
    (all instants): {q: {metric: [interval per instant]}}"""
    r = labels.index(REF)
    out = {}
    for q in range(NQ):
        c = labels.index(m63.lab_of(mode, q))
        out[q] = {m: [m63.stat(m63.val(R, c, 'S2', m, j) - m63.val(R, r, 'S2', m, j), cfg, cfg3) for j in range(R[m].shape[-1])] for m in MET4}
    return out


def extreme(ints, js, offsets, lowest):
    """the lowest (or highest) mean of the newest-session D over the clock phases and the instants js; the first in the
    order phase, instant at a tie"""
    cand = [(q, j) for q in range(NQ) for j in js]
    pick = (min if lowest else max)(cand, key=lambda x: ints[x[0]]['newest'][x[1]]['mean'])
    t = ints[pick[0]]['newest'][pick[1]]
    return dict(phase=pick[0], instant_index=int(pick[1]), instant_s=float(offsets[pick[1]]),
                **{k: t[k] for k in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')})


def scope_entry(ints, js, offsets, margin):
    # one label over every interval of the scope: four clock phases x four metrics x the instants js
    """label, counts and newest-session extremes of one scenario and mode over the instants js"""
    flat = [ints[q][m][j] for q in range(NQ) for m in MET4 for j in js]
    return dict(label=m63.label_of(flat, margin, EQV), **m63.counts(flat, margin), n_estimates_newest=NQ * len(js),
                newest_lowest=extreme(ints, js, offsets, True), newest_highest=extreme(ints, js, offsets, False))


def avg_entry(R, labels, mode, js, cfg, cfg3, margin):
    # the statement quantity: per device, A = the mean of D over the instants js and the four clock phases (each
    # evaluated instant with the same weight); then one t interval of the mean of A over the devices per metric
    """A per metric (interval over the devices), the label over the four metric intervals and its counts"""
    r = labels.index(REF)
    ints = {}
    for m in MET4:
        D = np.stack([m63.val(R, labels.index(m63.lab_of(mode, q)), 'S2', m, j) - m63.val(R, r, 'S2', m, j) for q in range(NQ) for j in js], axis=1)
        ints[m] = m63.stat(D.mean(axis=1), cfg, cfg3)
    ts = [ints[m] for m in MET4]
    return dict(label=m63.label_of(ts, margin, AVG), **m63.counts(ts, margin), intervals=ints, n_instants=len(js), n_phases=NQ)


def transient_entry(R, labels, mode, offsets, changes_rel, family, cfg, cfg3):
    """step scenarios (family S) only: the newest-session D at the first evaluated instant after the step, per device
    the mean over the four clock phases, with its interval over the devices; None for the other families"""
    if family != 'S':
        return None
    c = float(changes_rel[0])
    j0 = min(j for j in range(len(offsets)) if offsets[j] > c)
    r = labels.index(REF)
    D = np.stack([m63.val(R, labels.index(m63.lab_of(mode, q)), 'S2', 'newest', j0) - m63.val(R, r, 'S2', 'newest', j0) for q in range(NQ)], axis=1)
    return dict(instant_index=int(j0), instant_s=float(offsets[j0]), after_change_s=float(offsets[j0] - c), **m63.stat(D.mean(axis=1), cfg, cfg3))


def run_statements(res_list, labels, info, modes, cfg, cfg3):
    """per scenario (plan order) and mode: the scenario average A of both scopes (the statement quantity), the
    intervals of D at every instant and the per-instant entries of both scopes (reported), the step transient"""
    margin = float(cfg['common']['equivalence_margin_pp'])
    after = float(cfg['scopes']['after_s'])
    st = {}
    for R, inf in zip(res_list, info):
        sc = scope_instants(inf['offsets'], inf['changes_rel'], after)
        ent = dict(family=inf['family'], offsets_s=[float(x) for x in inf['offsets']], changes_rel_s=[float(c) for c in inf['changes_rel']],
                   instants=sc, modes={})
        for mode in modes:
            ints = d_intervals(R, labels, mode, cfg, cfg3)
            ent['modes'][mode] = dict(average={s: avg_entry(R, labels, mode, sc[s], cfg, cfg3, margin) for s in SCOPES},
                                      transient=transient_entry(R, labels, mode, inf['offsets'], inf['changes_rel'], inf['family'], cfg, cfg3),
                                      intervals={str(q): ints[q] for q in range(NQ)},
                                      **{s: scope_entry(ints, sc[s], inf['offsets'], margin) for s in SCOPES})
        st[inf['label']] = ent
    return st


def run_summary(st, modes):
    """per mode and scope over the scenarios of one run: the scenarios EQUIVALENT / NOT EQUIVALENT / NOT SHOWN, and the
    lowest and highest newest-session mean over the scenarios, phases and instants (the first scenario at a tie) with N"""
    out = {}
    for mode in modes:
        out[mode] = {}
        for s in SCOPES:
            labs = [st[k]['modes'][mode][s]['label'] for k in st]
            lo = hi = None
            for k in st:
                e = st[k]['modes'][mode][s]
                if lo is None or e['newest_lowest']['mean'] < lo['mean']:
                    lo = dict(scenario=k, **e['newest_lowest'])
                if hi is None or e['newest_highest']['mean'] > hi['mean']:
                    hi = dict(scenario=k, **e['newest_highest'])
            out[mode][s] = dict(counts={n: labs.count(n) for n in EQV}, of=len(labs), newest_lowest=lo, newest_highest=hi,
                                n_estimates_newest=int(sum(st[k]['modes'][mode][s]['n_estimates_newest'] for k in st)))
        out[mode]['average'] = {}
        for s in SCOPES:
            labs = [st[k]['modes'][mode]['average'][s]['label'] for k in st]
            y = dict(counts={n: labs.count(n) for n in AVG}, of=len(labs))
            for m in ('newest', 'acc_all'):
                for side, better in (('lowest', lambda a, b: a < b), ('highest', lambda a, b: a > b)):
                    best = None
                    for k in st:
                        t = st[k]['modes'][mode]['average'][s]['intervals'][m]
                        if best is None or better(t['mean'], best['mean']):
                            best = dict(scenario=k, **{x: t[x] for x in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')})
                    y[f'{m}_{side}'] = best
            out[mode]['average'][s] = y
        tr = [dict(scenario=k, **st[k]['modes'][mode]['transient']) for k in st if st[k]['modes'][mode]['transient'] is not None]
        out[mode]['transient'] = dict(n=len(tr), lowest=min(tr, key=lambda x: x['mean']) if tr else None, highest=max(tr, key=lambda x: x['mean']) if tr else None)
    return out


def combined_label(a, b, names=EQV):
    """statements.combination: EQUIVALENT (ON AVERAGE) if both data sets are, NOT EQUIVALENT (ON AVERAGE) if either is,
    else not shown"""
    if a == names[0] and b == names[0]:
        return names[0]
    if names[1] in (a, b):
        return names[1]
    return names[2]


# ---------------------------------------------------------------- wording (statement.template of the plan)
def f2(x):
    """2 decimals, half away from zero, with a sign; a value that is 0 after rounding keeps the sign of the unrounded
    value ('+0.00' / '-0.00'), an exact 0 prints '0.00'"""
    d = Decimal(repr(float(x))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    if float(x) == 0.0:
        return '0.00'
    s = f'{abs(d):.2f}'
    return ('-' if float(x) < 0 else '+') + s


def fsec(t):
    """an instant in s: an integer when it is within 1e-6 s of one, else 1 decimal (half away from zero)"""
    if abs(t - round(t)) < 1e-6:
        return f'{int(round(t))}'
    return f"{Decimal(repr(float(t))).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}"


def dur(t):
    """a duration: s below 60 s, min below 1 h, h below 1 day, else days; whole numbers as integers; '1 day'"""
    t = float(t)
    for unit, size, limit in (('s', 1.0, 60.0), ('min', 60.0, 3600.0), ('h', 3600.0, 86400.0)):
        if t < limit:
            v = t / size
            return f'{int(v) if v == int(v) else v:g} {unit}'
    v = t / 86400.0
    return '1 day' if v == 1 else f'{int(v) if v == int(v) else v:g} days'


def scenario_index(cfg63):
    """{scenario label of E6.3 part A: (scenario spec, E_a0 variant)} in plan order"""
    PA = cfg63['parts']['A']
    return {f"{s['family']} {kind} {m6.vname(ea0)} {s['e61_name']}": (s, ea0) for s in PA['scenarios'] for ea0 in PA['ea0'] for kind in PA['relax']}


def scenario_phrase(label, cfg63):
    s, ea0 = scenario_index(cfg63)[label]
    sg = lambda v: f'{float(v):+g}'                                                 # noqa: E731
    fam = s['family']
    if fam == 'S':
        p = f"a step of {sg(s['dT'])} K {dur(s['onset_s'])} after the last write"
    elif fam == 'R':
        p = f"a ramp of {sg(s['dT'])} K in {dur(s['duration_s'])} from {dur(s['onset_s'])} after the last write"
    elif fam == 'E':
        p = f"an excursion of {sg(s['dT'])} K for {dur(s['tau_s'])} from {dur(s['onset_s'])} after the last write"
    else:
        p = f"a daily sine of {s['amp']:g} K at phase {s['phase']:g} degrees"
    return p + (' (E_a0 flat 0.21 eV)' if ea0[0] == 'flat' else ' (E_a0 ramp 0.30-0.04 eV)')


def age_phrase(label, t, changes_rel, cfg63, after_s):
    """', newest session <onset + t> s old' for an instant in (c, c + 60 s] of a listed change c, else ''"""
    s, _ = scenario_index(cfg63)[label]
    if any(c < t <= c + after_s for c in changes_rel):
        return f", newest session {fsec(float(s.get('onset_s', 3600.0)) + t)} s old"
    return ''


def mode_phrase(name, cfg):
    if name in cfg['modes']['rule_variants']:
        v = cfg['modes']['rule_variants'][name]
        return (f'the rule with theta = {v[0]:g} K (the trigger fires at up to theta plus one step of the history, as in E6.1), '
                f'ratio {v[1]:g} and first delay {v[3]:g} s')
    return {'joint': 'the joint clock without a trigger', 'clock': 'the per-session clock of the manuscript'}[name]


def extreme_text(e, rec, cfg, cfg63, n):
    """'<mean> pp (95 % interval <lo95> to <hi95>; <scenario>, clock phase <q>, <t> s after the base<age>; lowest or
    highest of N estimates, the interval does not account for the selection)'"""
    ch = rec['statements'][e['scenario']]['changes_rel_s']
    return (f"{f2(e['mean'])} pp (95 % interval {f2(e['lo95'])} to {f2(e['hi95'])}; {scenario_phrase(e['scenario'], cfg63)}, "
            f"clock phase {e['phase']}, {fsec(e['instant_s'])} s after the base"
            f"{age_phrase(e['scenario'], e['instant_s'], ch, cfg63, float(cfg['scopes']['after_s']))}; of {n} estimates, "
            f"the interval does not account for the selection)")


def counts_text(comb, scope, cfg, names):
    """'<mode phrase> k/m/s' for the rule variants, joined by '; ' (combined counts of the scope)"""
    return '; '.join(f"{mode_phrase(m, cfg)} {comb[m][scope]['counts'][names[0]]}/{comb[m][scope]['counts'][names[1]]}/"
                     f"{comb[m][scope]['counts'][names[2]]}" for m in cfg['modes']['rule_variants'])


def avg_text(t, cfg63):
    return f"{f2(t['mean'])} pp (95 % interval {f2(t['lo95'])} to {f2(t['hi95'])}; {scenario_phrase(t['scenario'], cfg63)})"


def avg_extremes_text(recs, cfg, cfg63):
    out = []
    for m in cfg['modes']['rule_variants']:
        parts = []
        for s, sname in (('after_60s', 'statement scope'), ('all', 'all evaluated instants')):
            per = []
            for ds in DATASETS:
                y = recs[ds]['summary'][m]['average'][s]
                per.append(f"{DS_NAME[ds]} newest session from {avg_text(y['newest_lowest'], cfg63)} to {avg_text(y['newest_highest'], cfg63)}, "
                           f"all classes from {avg_text(y['acc_all_lowest'], cfg63)} to {avg_text(y['acc_all_highest'], cfg63)}")
            parts.append(f"{sname}: " + '; '.join(per))
        out.append(f"Scenario averages A of {mode_phrase(m, cfg)} (lowest and highest of {recs[DATASETS[0]]['summary'][m]['average']['after_60s']['of']} "
                   f"scenarios), {parts[0]}; {parts[1]}.")
    return ' '.join(out)


def transient_text(t, cfg63):
    return f"{f2(t['mean'])} pp (95 % interval {f2(t['lo95'])} to {f2(t['hi95'])}; {scenario_phrase(t['scenario'], cfg63)}, {fsec(t['after_change_s'])} s after the step)"


def transients_text(recs, cfg, cfg63):
    per = []
    for m in cfg['modes']['rule_variants']:
        per.append(f"{mode_phrase(m, cfg)}: " + ', '.join(f"{DS_NAME[ds]} from {transient_text(recs[ds]['summary'][m]['transient']['lowest'], cfg63)} to "
                                                          f"{transient_text(recs[ds]['summary'][m]['transient']['highest'], cfg63)}" for ds in DATASETS))
    n = recs[DATASETS[0]]['summary'][list(cfg['modes']['rule_variants'])[0]]['transient']['n']
    return (f"Newest-session D at the first evaluated instant after the step (the {n} step scenarios; per device the mean over the four clock "
            f"phases): " + '; '.join(per) + '.')


def extremes_text(recs, cfg, cfg63):
    out = []
    for m in cfg['modes']['rule_variants']:
        parts = []
        for s, sname in (('after_60s', 'statement scope'), ('all', 'all evaluated instants')):
            per = []
            for ds in DATASETS:
                y = recs[ds]['summary'][m][s]
                n = y['n_estimates_newest']
                per.append(f"{DS_NAME[ds]} lowest {extreme_text(y['newest_lowest'], recs[ds], cfg, cfg63, n)} and highest "
                           f"{extreme_text(y['newest_highest'], recs[ds], cfg, cfg63, n)}")
            parts.append(f"{sname}: " + '; '.join(per))
        out.append(f"Single-instant newest-session D of {mode_phrase(m, cfg)}, {parts[0]}; {parts[1]}.")
    return ' '.join(out)


def conclusion_text(comb, cfg, model):
    """conclusion_each for every rule variant EQUIVALENT ON AVERAGE in every scenario of the statement scope, else conclusion_none"""
    full = [m for m in cfg['modes']['rule_variants'] if comb[m]['after_60s']['counts'][AVG[0]] == comb[m]['after_60s']['of']]
    if not full:
        return cfg['statement']['conclusion_none']
    return ' '.join(cfg['statement']['conclusion_each'].format(mode_phrase=mode_phrase(m, cfg), model=model, of=comb[m]['after_60s']['of'])
                    for m in full)


def sentence(recs, comb, cfg, cfg63, setting, seeds):
    rep, mod = cfg['settings'][setting]
    ca, ci = comb['average'], comb['per_instant']
    return cfg['statement']['template'].format(
        opening=cfg['statement']['opening_text'], model=f'{rep} + {mod}', seeds=m63.seed_ranges(seeds), of=ca[mode_order(cfg)[0]]['after_60s']['of'],
        avg_counts_after_60s=counts_text(ca, 'after_60s', cfg, AVG), avg_counts_all=counts_text(ca, 'all', cfg, AVG),
        avg_extremes=avg_extremes_text(recs, cfg, cfg63), inst_counts_after_60s=counts_text(ci, 'after_60s', cfg, EQV),
        inst_counts_all=counts_text(ci, 'all', cfg, EQV), inst_extremes=extremes_text(recs, cfg, cfg63),
        transients=transients_text(recs, cfg, cfg63), conclusion=conclusion_text(ca, cfg, f'{rep} + {mod}'))


def wording_label(test):
    """the label of the sentence block: a code test says so; a real run prints the pre-specified statement"""
    if test:
        return 'Sentence a real run would print (SYNTHETIC code test: not a statement)'
    return 'Pre-specified statement (filled from the records of both data sets)'


def header_of(what, cfg_hash, test):
    return f'E6.4 {what}{" (SYNTHETIC FEATURES: code test, no statement)" if test else ""} | plan {cfg_hash}'


def table_lines(recs, comb, cfg):
    """the one table of the plan, one row per mode (controls included): the combined counts of the averaged rule and of
    the per-instant rule in both scopes, the newest-session scenario averages A (from 60 s), the single-instant newest
    extremes (from 60 s) and the step transient, per data set"""
    L = [' | '.join(['mode', 'average from 60 s E/NE/NS', 'average all E/NE/NS', 'per-instant from 60 s E/NE/NS', 'per-instant all E/NE/NS']
                    + [f'{DS_NAME[d]} {w}' for w in ('newest A lowest .. highest (from 60 s)', 'newest single-instant lowest .. highest (from 60 s)',
                                                     'newest step transient lowest .. highest') for d in DATASETS])]
    for m in mode_order(cfg):
        row = [m] + ['/'.join(str(comb['average'][m][s]['counts'][n]) for n in AVG) for s in SCOPES] + \
            ['/'.join(str(comb['per_instant'][m][s]['counts'][n]) for n in EQV) for s in SCOPES]
        row += [f"{f2(recs[d]['summary'][m]['average']['after_60s']['newest_lowest']['mean'])} .. {f2(recs[d]['summary'][m]['average']['after_60s']['newest_highest']['mean'])}"
                for d in DATASETS]
        row += [f"{f2(recs[d]['summary'][m]['after_60s']['newest_lowest']['mean'])} .. {f2(recs[d]['summary'][m]['after_60s']['newest_highest']['mean'])}" for d in DATASETS]
        row += [f"{f2(recs[d]['summary'][m]['transient']['lowest']['mean'])} .. {f2(recs[d]['summary'][m]['transient']['highest']['mean'])}" for d in DATASETS]
        L.append(' | '.join(row))
    return L


def combine_records(recs, cfg, cfg63, setting, test, cfg_hash):
    # the real run and the code test go through this same function; only the label of the wording and the header differ
    """the statement of one device model from the records of both data sets (statements.combination; mechanical)"""
    order = list(recs[DATASETS[0]]['statements'])
    if order != list(recs[DATASETS[1]]['statements']):
        raise SystemExit('the two data sets do not have the same scenarios in the same order: stop')
    comb = {'average': {}, 'per_instant': {}}
    for m in mode_order(cfg):
        comb['average'][m], comb['per_instant'][m] = {}, {}
        for s in SCOPES:
            a, b = recs[DATASETS[0]]['statements'], recs[DATASETS[1]]['statements']
            per = {k: combined_label(a[k]['modes'][m]['average'][s]['label'], b[k]['modes'][m]['average'][s]['label'], AVG) for k in order}
            comb['average'][m][s] = dict(per_scenario=per, counts={n: list(per.values()).count(n) for n in AVG}, of=len(per))
            per = {k: combined_label(a[k]['modes'][m][s]['label'], b[k]['modes'][m][s]['label'], EQV) for k in order}
            comb['per_instant'][m][s] = dict(per_scenario=per, counts={n: list(per.values()).count(n) for n in EQV}, of=len(per))
    seeds = recs[DATASETS[0]]['seeds']
    text_s = sentence(recs, comb, cfg, cfg63, setting, seeds)
    rep, mod = cfg['settings'][setting]
    L = [header_of(f'statement, {rep} + {mod}, both data sets', cfg_hash, test), f'Device seeds: {m63.seed_ranges(seeds)}.',
         'Regressions (E6.3 part A through the E6.4 code): ' + '; '.join(f"{DS_NAME[d]} {'IDENTICAL' if recs[d]['regression_e63']['ok'] else 'DIFFERENT'}" for d in DATASETS),
         ''] + table_lines(recs, comb, cfg) + ['', wording_label(test) + ':', text_s]
    return dict(combined=comb, sentence=text_s, label=wording_label(test), counts_as_statement=bool(not test)), '\n'.join(L) + '\n'


def run_text(rec, cfg, cfg_hash):
    test = rec['code_test']
    L = [header_of(f"{DS_NAME[rec['dataset']]}, {rec['representation']} + {rec['model']}", cfg_hash, test),
         f"Device seeds: {m63.seed_ranges(rec['seeds'])}.",
         f"Regression (E6.3 part A, device seeds {rec['regression_e63']['seeds']}, {rec['regression_e63']['compared']} arrays): "
         f"{'IDENTICAL' if rec['regression_e63']['ok'] else 'DIFFERENT'}",
         f"Reads within 1 ms served by one read: {rec['merged_reads']['count']} (largest gap {rec['merged_reads']['largest_gap_s']:.2e} s)", '',
         'Average A (the statement quantity): mode | scope | E/NE/NS ON AVERAGE of scenarios | newest A lowest (scenario) | highest | all-class A lowest | highest']
    for m in mode_order(cfg):
        for s in SCOPES:
            y = rec['summary'][m]['average'][s]
            L.append(f"{m} | {s} | {'/'.join(str(y['counts'][n]) for n in AVG)} of {y['of']} | "
                     + ' | '.join(f"{f2(y[k]['mean'])} [{f2(y[k]['lo95'])}, {f2(y[k]['hi95'])}] ({y[k]['scenario']})"
                                  for k in ('newest_lowest', 'newest_highest', 'acc_all_lowest', 'acc_all_highest')))
    L += ['', 'Step transient (newest D at the first evaluated instant after the step, mean over the phases): mode | n | lowest (scenario, s after the step) | highest']
    for m in mode_order(cfg):
        y = rec['summary'][m]['transient']
        L.append(f"{m} | {y['n']} | " + ' | '.join(f"{f2(y[k]['mean'])} [{f2(y[k]['lo95'])}, {f2(y[k]['hi95'])}] ({y[k]['scenario']}, {fsec(y[k]['after_change_s'])})"
                                                for k in ('lowest', 'highest')))
    L += ['', 'Per instant (reported, not the statement): mode | scope | E/NE/NS of scenarios | newest D lowest (scenario, phase, instant s) | highest | N']
    for m in mode_order(cfg):
        for s in SCOPES:
            y = rec['summary'][m][s]
            lo, hi = y['newest_lowest'], y['newest_highest']
            L.append(f"{m} | {s} | {'/'.join(str(y['counts'][n]) for n in EQV)} of {y['of']} | {f2(lo['mean'])} [{f2(lo['lo95'])}, {f2(lo['hi95'])}] "
                     f"({lo['scenario']}, {lo['phase']}, {fsec(lo['instant_s'])}) | {f2(hi['mean'])} [{f2(hi['lo95'])}, {f2(hi['hi95'])}] "
                     f"({hi['scenario']}, {hi['phase']}, {fsec(hi['instant_s'])}) | {y['n_estimates_newest']}")
    L += ['', 'A run record is not a statement; the statement is the combined record of both data sets (E64_S<setting>_statement).']
    return '\n'.join(L) + '\n'


# ---------------------------------------------------------------- regression against E6.3 part A (bit for bit)
def res_from_npz(z, label, part):
    """the arrays of one scenario of an E6.3 part-A file: {metric or gain_nf: [seed, cell, policy, instant]}"""
    return {k: z[f'{label}|{part}|{k}'] for k in list(s6.METRICS) + ['gain_nf']}


def regression63(task, model, wt, groups63, info, z63, seeds_reg, rows):
    """the cells of E6.3 part A (scenario and baseline group) of the scenarios of this call, recomputed through the
    frozen engine with the regression seeds, against the published arrays (rows: the indices of those seeds there):
    every metric array (NaN where E6.3 computes no policy) and the noise-free session gains, bit for bit; the instants
    must equal those stored with the arrays"""
    meta = json.loads(str(z63['meta_json']))
    bad, n = [], 0
    for inf in info:
        if [float(x) for x in meta['offsets'][inf['label']]] != [float(x) for x in inf['offsets']]:
            bad.append(f"{inf['label']} instants")
    res, chk = s63.simulate(task, model, seeds_reg, wt, groups63)
    for i, inf in enumerate(info):
        for part, r in (('scenario', res[2 * i]), ('baseline', res[2 * i + 1])):
            for k in list(s6.METRICS) + ['gain_nf']:
                n += 1
                try:
                    pub = z63[f"{inf['label']}|{part}|{k}"][rows]
                except KeyError:
                    pub = None
                if pub is None or r[k].shape != pub.shape or not np.array_equal(r[k], pub, equal_nan=True):
                    bad.append(f"{inf['label']} {part} {k}")
    return dict(ok=bool(not bad and chk['ok'] and n > 0), compared=n, mismatching=bad[:10], seeds=list(seeds_reg), identity_checks_ok=bool(chk['ok']))


# ---------------------------------------------------------------- checks of the plan
def check_plan(cfg, cfg3, cfg62, cfg63):
    """the plan takes from E6.3 part A what it says it takes, and the first-delay variant is that of E6.2"""
    PA = cfg63['parts']['A']
    bad = []
    if list(cfg['scenarios']) != list(scenario_index(cfg63)):
        bad.append('scenarios')
    for k in ('th0.25_d10_r1.1', 'th0.5_d10_r1.1'):
        if cfg['modes']['rule_variants'].get(k) != PA['rule_variants'].get(k):
            bad.append(k)
    v = cfg['modes']['first_delay_variant']
    if cfg['modes']['rule_variants'].get(v) != cfg62['cells']['variants'].get(v) or float(cfg['modes']['rule_variants'][v][3]) != 0.5:
        bad.append('first_delay_variant')
    if list(cfg['modes']['controls']) != ['joint', 'clock'] or cfg['modes']['reference'] != REF:
        bad.append('controls / reference')
    if float(cfg['common']['equivalence_margin_pp']) != float(cfg3['rules']['equivalence_margin_pp']):
        bad.append('margin')
    if cfg['common']['t_quantiles'] != {k: v for k, v in cfg63['common']['t_quantiles'].items() if k in cfg['common']['t_quantiles']}:
        bad.append('t_quantiles')
    if float(cfg['scopes']['after_s']) != float(PA['secondary_after_s']):
        bad.append('scope')
    if cfg['settings'] != cfg63['settings']:
        bad.append('settings')
    if bad:
        raise SystemExit(f'the plan differs from E6.3 / E6.2 in {bad}: stop')


def check_seeds(cfg, cfg63, test):
    """plan seeds new and disjoint from the code-test, regression and used seeds; regression seeds published E6.3 seeds"""
    C = cfg['common']
    seeds, ct = [int(x) for x in C['seeds']], [int(x) for x in C['seeds_code_test']]
    reg, reg_ct = [int(x) for x in C['seeds_regression']], [int(x) for x in C['seeds_regression_code_test']]
    used = {s for a, b in C['seeds_used_before'] for s in range(int(a), int(b) + 1)}
    if set(seeds) & (set(ct) | used | set(int(x) for x in cfg63['common']['seeds'])) or len(set(seeds)) != len(seeds):
        raise SystemExit('the device seeds of the plan were used before or overlap the code-test seeds: stop')
    if not set(reg) <= set(int(x) for x in cfg63['common']['seeds']) or len(reg) != 2:
        raise SystemExit('the regression seeds are not two published seeds of E6.3 part A: stop')
    if not (all(900 <= s <= 909 for s in ct + reg_ct) and set(reg_ct) <= set(ct)):
        raise SystemExit('a code test uses the device seeds 900-909 only: stop')
    return (ct, reg_ct) if test else (seeds, reg)


def outputs_of(out_dir, setting, dataset, sfx, block=None, merge=None, combine=False):
    if combine:
        return [os.path.join(out_dir, f'E64_S{setting}_statement{sfx}.{e}') for e in ('json', 'txt')]
    if block:
        i, n = block
        return [os.path.join(out_dir, f'e64_S{setting}_{dataset}_block{i}of{n}{sfx}.npz'), os.path.join(out_dir, f'E64_S{setting}_{dataset}_block{i}of{n}{sfx}.json')]
    return [os.path.join(out_dir, f'e64_S{setting}_{dataset}_runs{sfx}.npz'), os.path.join(out_dir, f'E64_S{setting}_{dataset}{sfx}.json'),
            os.path.join(out_dir, f'E64_S{setting}_{dataset}{sfx}.txt')]


def file_sha256(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def load_npz(path):
    return np.load(path)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan_sha256', required=True, help='canonical SHA-256 of e64_config.json that this call must use')
    ap.add_argument('--dataset', choices=list(DATASETS))
    ap.add_argument('--setting', type=int, required=True)
    ap.add_argument('--block', default=None, help='i/n: the scenarios i, i + n, ... of the plan order (then --merge n)')
    ap.add_argument('--merge', type=int, default=None, help='merge the n blocks of one run')
    ap.add_argument('--combine', action='store_true', help='the statement of one device model from the records of both data sets')
    ap.add_argument('--regressions_only', action='store_true', help='the regression against E6.3 only (allowed on a DRAFT plan); writes nothing')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (device seeds 900-909)')
    ap.add_argument('--reference', default=None, help='code test only: folder with synthetic E6.3 part-A arrays')
    ap.add_argument('--e61_dir', default=None, help='code test only: folder with synthetic E6.1 arrays')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all, c_all = time.time(), time.process_time()
    cfg = load_plan()
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'{PLAN}: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"]}')
    if cfg_hash != args.plan_sha256:
        raise SystemExit(f'the plan has the SHA-256 {cfg_hash}, not the one given ({args.plan_sha256}): stop')
    dep = cfg['depends_on']
    cfgs = {}
    for name, c in dep['configs'].items():
        cfgs[name] = e3sim.load_json(os.path.join(EXP, *c['path'].split('/')))
        if e3sim.canonical_sha256(cfgs[name]) != c['canonical_sha256']:
            raise SystemExit(f"{c['path']} is not the frozen file named in {PLAN}: stop")
    cfg3, cfg36, cfg61, cfg62, cfg63 = cfgs['e3'], cfgs['e36'], cfgs['e61'], cfgs['e62'], cfgs['e63']
    code_lf = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in {PLAN} (LF-normalized SHA-256): {pin}: stop')
    check_plan(cfg, cfg3, cfg62, cfg63)
    test = args.synthetic is not None
    if not (args.combine or args.merge) and test != (args.reference is not None and args.e61_dir is not None):
        raise SystemExit('a code test needs --synthetic, --reference and --e61_dir; a real run takes none of them: stop')
    if not test and (args.reference is not None or args.e61_dir is not None):
        raise SystemExit('--reference and --e61_dir are for a code test only: stop')
    if args.setting not in range(len(cfg['settings'])):
        raise SystemExit('the plan has no such setting: stop')
    if sum(bool(x) for x in (args.block, args.merge, args.combine, args.regressions_only)) > 1:
        raise SystemExit('--block, --merge, --combine and --regressions_only exclude each other: stop')
    if not args.combine and (args.dataset is None or [args.dataset, args.setting] not in cfg['runs']):
        raise SystemExit(f'the plan has no run {[args.dataset, args.setting]}: stop')
    seeds, seeds_reg = check_seeds(cfg, cfg63, test)
    if not test and not args.regressions_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is a DRAFT: no run on the real features (only --regressions_only): stop')
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    block = None
    if args.block:
        block = tuple(int(x) for x in args.block.split('/'))
        if not (len(block) == 2 and 1 <= block[0] <= block[1] and block[1] == int(cfg['blocks'][args.dataset])):
            raise SystemExit('--block i/n needs 1 <= i <= n and n the blocks of the plan for this data set: stop')
    if args.merge and int(args.merge) != int(cfg['blocks'][args.dataset]):
        raise SystemExit('--merge n needs n the blocks of the plan for this data set: stop')
    outs = outputs_of(out_dir, args.setting, args.dataset, sfx, block=block, combine=args.combine)
    if not args.regressions_only and any(os.path.exists(f) for f in outs):
        raise SystemExit('this call has already written its results: it is not run again: stop')
    rep, mod = cfg['settings'][args.setting]

    # ------------------------------------------------------------ the statement of one device model (no simulation)
    if args.combine:
        recs = {}
        for ds in DATASETS:
            p = os.path.join(out_dir, f'E64_S{args.setting}_{ds}{sfx}.json')
            r = json.load(open(p, encoding='utf-8'))
            if (r['config_sha256'], r['seeds'], r['setting'], r['dataset'], r['code_test']) != (cfg_hash, seeds, args.setting, ds, test) or not r['valid']:
                raise SystemExit(f'{os.path.basename(p)} does not belong to this plan, setting, data set, devices or kind of call, or is not valid: stop')
            if not test and r['features_sha256'] != cfg36['features_sha256'][ds]:
                raise SystemExit(f'{os.path.basename(p)} was not made with the published features: stop')
            if not r['regression_e63']['ok'] or list(r['statements']) != list(cfg['scenarios']):
                raise SystemExit(f'{os.path.basename(p)}: the regression failed or the scenarios are not those of the plan: stop')
            recs[ds] = r
        stmt, txt = combine_records(recs, cfg, cfg63, args.setting, test, cfg_hash)
        record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, setting=args.setting, representation=rep, model=mod,
                      code_test=test, seeds=seeds, inputs={ds: dict(file=f'E64_S{args.setting}_{ds}{sfx}.json',
                                                                    sha256=file_sha256(os.path.join(out_dir, f'E64_S{args.setting}_{ds}{sfx}.json'))) for ds in DATASETS},
                      statement=stmt, valid=True)
        os.makedirs(out_dir, exist_ok=True)
        with open(outs[0], 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        with open(outs[1], 'w', encoding='utf-8') as f:
            f.write(txt)
        say('\n' + txt)
        return record

    record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, dataset=args.dataset, setting=args.setting,
                  representation=rep, model=mod, code_test=test, seeds=seeds)
    modes = mode_order(cfg)

    # ------------------------------------------------------------ merge of the blocks of one run (no simulation)
    if args.merge:
        n = int(args.merge)
        st, arrays, blocks, regs, mr = {}, {}, [], [], [0, 0.0]
        for i in range(1, n + 1):
            pz, pj = outputs_of(out_dir, args.setting, args.dataset, sfx, block=(i, n))
            b = json.load(open(pj, encoding='utf-8'))
            if (b['config_sha256'], b['seeds'], b['block'], b['code_test'], b['dataset'], b['setting']) != (cfg_hash, seeds, [i, n], test, args.dataset, args.setting) \
                    or not b['valid'] or not b['regression_e63']['ok']:
                raise SystemExit(f'block {i} of {n} does not belong to this plan, run and devices, is not valid or its regression failed: stop')
            if i > 1 and b['features_sha256'] != record['features_sha256']:
                raise SystemExit('the blocks were made with different features: stop')
            record['features_sha256'] = b['features_sha256']
            z = load_npz(pz)
            if json.loads(str(z['meta_json']))['block'] != [i, n]:
                raise SystemExit(f'the arrays of block {i} are not those of block {i}: stop')
            if set(b['statements']) & set(st):
                raise SystemExit('two blocks share a scenario: stop')
            st.update(b['statements'])
            arrays.update({k: z[k] for k in z.files if k != 'meta_json'})
            regs.append(b['regression_e63'])
            mr = [mr[0] + b['merged_reads']['count'], max(mr[1], b['merged_reads']['largest_gap_s'])]
            blocks.append(dict(json_sha256=file_sha256(pj), npz_sha256=file_sha256(pz), scenarios=list(b['statements']),
                               wall_time_s=b['wall_time_s'], cpu_time_s=b['cpu_time_s']))
        if not test and record['features_sha256'] != cfg36['features_sha256'][args.dataset]:
            raise SystemExit('the blocks were not made with the published features: stop')
        if sorted(st) != sorted(cfg['scenarios']):
            raise SystemExit('the blocks do not cover every scenario of the plan exactly once: stop')
        st = {k: st[k] for k in cfg['scenarios']}
        record.update(regression_e63=dict(ok=all(r['ok'] for r in regs), compared=int(sum(r['compared'] for r in regs)), seeds=regs[0]['seeds'], per_block=regs),
                      merged_reads=dict(count=mr[0], largest_gap_s=mr[1], note='reads of different times within one millisecond served by one read (as E6.3)'),
                      run_in_blocks=dict(n=n, blocks=blocks), statements=st, summary=run_summary(st, modes), counts_as_statement=False,
                      wall_time_s=float(sum(b['wall_time_s'] for b in blocks)), cpu_time_s=float(sum(b['cpu_time_s'] for b in blocks)), valid=True)
        meta = dict(dataset=args.dataset, setting=args.setting, policies=POL, metrics=list(s6.METRICS), seeds=seeds, config_sha256=cfg_hash,
                    features_sha256=record['features_sha256'], scenarios=list(st), cells=[c['label'] for c in cells64(cfg)],
                    offsets={k: st[k]['offsets_s'] for k in st}, block=None, merged_from=n)
        return write_run(record, arrays, meta, outs, cfg, cfg_hash)

    # ------------------------------------------------------------ inputs (only now: every refusal above loads nothing)
    # I read no feature file before this point, so a DRAFT plan, a wrong hash or written outputs stop the call first
    feat = load_npz(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    real_hashes = set(cfg36['features_sha256'].values())
    if test and fhash in real_hashes:
        raise SystemExit('a code test must not use the real feature files: stop')
    if not test and fhash != cfg36['features_sha256'][args.dataset]:
        raise SystemExit('the features are not those the plan pins: stop')
    record['features_sha256'] = fhash
    say(f"features: features_{args.dataset}_cec.npz | SHA-256 of arrays {fhash} | {'SYNTHETIC: code test' if test else 'the published features'}")
    key = f'S{args.setting}_{args.dataset}'
    if test:
        p61 = os.path.join(args.e61_dir, f'e61_S{args.setting}_{args.dataset}_runs_synthetic.npz')
        p63 = os.path.join(args.reference, f'e63_A{args.setting}_{args.dataset}_runs_synthetic.npz')
    else:
        p61 = os.path.join(HERE, 'results', f'e61_S{args.setting}_{args.dataset}_runs.npz')
        p63 = os.path.join(HERE, 'results', f'e63_A{args.setting}_{args.dataset}_runs.npz')
        if file_sha256(p61) != dep['e61_runs_sha256'][key] or file_sha256(p63) != dep['e63_runs_sha256'][key]:
            raise SystemExit('the E6.1 or E6.3 arrays are not the files named in the plan: stop')
    z61, z63 = load_npz(p61), load_npz(p63)
    m63meta = json.loads(str(z63['meta_json']))
    if (m63meta['dataset'], int(m63meta['setting']), m63meta['features_sha256']) != (args.dataset, args.setting, fhash) or \
            (not test and m63meta['config_sha256'] != dep['configs']['e63']['canonical_sha256']) or not set(seeds_reg) <= set(m63meta['seeds']):
        raise SystemExit('the E6.3 arrays do not belong to this data set, setting, features, plan or regression seeds: stop')
    rows = [m63meta['seeds'].index(s) for s in seeds_reg]
    dts = [float(x) for x in cfg36['common']['eval_offsets_s']]
    wt = [d * e3s.DAY for d in cfg36['runs']['T']['write_days']]
    model = e3s.make_model(mod, cfg36['common']['device_params'][mod])
    task = e33s.build_task_general(feat, rep, 60, 5)
    groups_all, info_all = m63.part_a_groups(cfg63, cfg61, wt, dts, z61)
    if [i['label'] for i in info_all] != list(cfg['scenarios']):
        raise SystemExit('the scenarios built from E6.3 are not those of the plan: stop')
    bi, bn = block if block else (1, 1)
    mine = [s for s in range(len(info_all)) if s % bn == bi - 1]
    groups63 = [g for s in mine for g in (groups_all[2 * s], groups_all[2 * s + 1])]
    info = [info_all[s] for s in mine]

    # ------------------------------------------------------------ regression against E6.3 part A (before any new number)
    # I recompute both groups of E6.3 for the scenarios of this call with two of its published devices; one differing
    # value stops the call before any E6.4 number exists
    t0 = time.time()
    reg = regression63(task, model, wt, groups63, info, z63, seeds_reg, rows)
    say(f"regression (E6.3 part A cells of {len(info)} scenarios, scenario and baseline groups, device seeds {seeds_reg}, {reg['compared']} arrays "
        f"against the {'synthetic reference' if test else 'published arrays'}): {'IDENTICAL' if reg['ok'] else 'DIFFERENT ' + str(reg['mismatching'][:5])} "
        f"({time.time() - t0:.0f} s)")
    if not reg['ok']:
        raise SystemExit('regression check failed: stop. No new number was written.')
    record['regression_e63'] = reg
    if args.regressions_only:
        say(f'regressions only: nothing written ({time.time() - t_all:.0f} s).')
        return record

    # ------------------------------------------------------------ the new numbers
    t0, c0 = time.time(), time.process_time()
    g64 = groups64(groups63, cfg)
    res, chk = s63.simulate(task, model, seeds, wt, g64, log=say)
    if not chk['ok']:
        raise SystemExit('identity check failed: stop. No new number was written.')
    labels = [c['label'] for c in cells64(cfg)]
    st = run_statements(res, labels, info, modes, cfg, cfg3)
    record.update(identity_checks=dict(ok=bool(chk['ok']), n_weight_checks=chk['n_weight_checks']),
                  merged_reads=dict(count=int(sum(r['merged_reads'][0] for r in res)), largest_gap_s=float(max([r['merged_reads'][1] for r in res], default=0.0)),
                                    note='reads of different times within one millisecond served by one read (as E6.3)'),
                  statements=st, triggers_S={i['label']: {k: v['S'] for k, v in r['triggers'].items() if k.endswith(':0')} for i, r in zip(info, res)},
                  wall_time_s=time.time() - t0, cpu_time_s=time.process_time() - c0, valid=True)
    arrays = {f"{i['label']}|{k}": r[k] for i, r in zip(info, res) for k in list(s6.METRICS) + ['gain_nf']}
    meta = dict(dataset=args.dataset, setting=args.setting, policies=POL, metrics=list(s6.METRICS), seeds=seeds, config_sha256=cfg_hash,
                features_sha256=fhash, scenarios=[i['label'] for i in info], cells=labels, offsets={i['label']: i['offsets'] for i in info},
                block=[bi, bn] if block else None)
    if block:
        record['block'] = [bi, bn]
        os.makedirs(out_dir, exist_ok=True)
        np.savez_compressed(outs[0], meta_json=json.dumps(meta), **arrays)
        with open(outs[1], 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say(f'block {bi} of {bn}: {len(info)} scenarios written ({time.time() - t_all:.0f} s, CPU {time.process_time() - c_all:.0f} s)')
        return record
    record.update(summary=run_summary(st, modes), counts_as_statement=False)
    return write_run(record, arrays, meta, outs, cfg, cfg_hash)


def write_run(record, arrays, meta, outs, cfg, cfg_hash):
    os.makedirs(os.path.dirname(outs[0]), exist_ok=True)
    np.savez_compressed(outs[0], meta_json=json.dumps(meta), **arrays)
    with open(outs[1], 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = run_text(record, cfg, cfg_hash)
    with open(outs[2], 'w', encoding='utf-8') as f:
        f.write(txt)
    say('\n' + txt)
    return record


if __name__ == '__main__':
    main()
