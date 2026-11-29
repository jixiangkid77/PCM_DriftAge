"""E8.4: the tolerance of the calibration read to a shift between the reference read and the current read, on a fine
grid at 9 and 10 bits (plan frozen in e84_config.json).

E8.2 found that an offset of every current read relative to the reference reads (one value for all columns, for
example a converter offset that changes between the write and the evaluation) is critical, and at 9 bits it left the
tolerance unresolved: a shift of -0.25 step (0.1 % of the full-scale weight) already failed on both data sets (at 10
bits on miniImageNet the same). E8.4 runs the same error (key cal_shift of e82_sim.py, unchanged) on a grid of 0.05
step at 9 bits and on the same grid in units of the full-scale weight at 10 bits, with the cells, the rule and the
labels of T5 of E8.2 (e82_simulation.k_cells, judge and k_statements, unchanged), so that the tolerance can be stated
as a number. One step is one LSB of the read: 2 / (2**b - 2) of the full-scale weight (the full-scale weight is half
the span of the converter).

One call per data set: CL2N + PCMLike, standard split, ideal score path, the device seeds of the plan. Before the new
numbers the driver reproduces cells of E8.2 (device seeds 240 and 241: the base reads, the identity cell and the
shifts of E8.2 that are also on the grid of this plan) and of E8.1 (seeds 50 and 51: the ideal path and the plain 9-
and 10-bit reads) bit for bit, through the cells of this plan; in the run itself the read of every family through the
extended path with zero errors must equal the plain read bit for bit. At the end the driver names the pre-specified
sentence of the plan that applies to every read (wording.templates) and fills it from the outputs.

Usage:  python run_step.py --tag cifar100 e84_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e84_simulation.py --dataset mini_imagenet
        python run_step.py --tag combined e84_simulation.py --combine      (after both calls: the requirement)
        code test: python e84_simulation.py --dataset cifar100 --synthetic <folder> --results_dir <folder outside results/>
Outputs (results/):  e84_<dataset>_runs.npz (saved before the statements), E84_<dataset>.json/.txt, E84_combined.json/.txt
"""
import argparse
import json
import os
import time
import numpy as np

import e82_sim as s82               # first: it sets up the import paths
import e82_simulation as m82
import e81_sim as s81
import e8_sim as e8s
import e8_simulation as e8m
import e3_sim as e3s
import e3_rules as r3
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
POL = list(s81.POLICIES)
say = e3sim.say
READINGS = ('rule', 'relaxed', 'CNd', 'CNd_relaxed')
ARRAY_KEYS = tuple(s81.METRICS) + ('per_stream',)
DS_NAME = {'cifar100': 'CIFAR-100', 'mini_imagenet': 'miniImageNet'}


def step_fs(read):
    """One step (LSB) of a dev_ read in units of the full-scale weight: 2 / (2**b - 2)."""
    return 2.0 / s82.parse_dev(read)[0]


def refuse_draft(cfg, test):
    """The guard of the plan: no run on the real features while the field frozen starts with DRAFT."""
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')


def check_results_dir(out_dir, test):
    """A code test writes outside results/ of the tree (so that a synthetic output can never stand beside a real one)."""
    res = os.path.realpath(os.path.join(HERE, 'results'))
    o = os.path.realpath(out_dir)
    if test and (o == res or o.startswith(res + os.sep)):
        raise SystemExit('a code test needs --results_dir outside results/ of the tree: stop')


def k_config(cfg):
    """The part K of the plan in the layout of E8.2 (what e82_simulation.k_cells and k_statements read)."""
    PK = cfg['parts']['K']
    return {'parts': {'K': {'base_reads': PK['base_reads'], 'identity_cell': PK['identity_cell'], 'families': PK['families'],
                            'score_references': {}, 'combined': {}}},
            'statements': {'T5': {'relaxed_newest_margin_pp': cfg['statements']['T9']['relaxed_newest_margin_pp']}}}


def make_cells(cfg):
    """The cells of part K of E8.2 (e82_simulation.k_cells, unchanged) for the reads and families of this plan, without the
    converter cells S A and S B, which E8.4 does not need, and with one more identity cell for every further read (the
    extended path with zero errors, as the identity cell of E8.2)."""
    cells = [c for c in m82.k_cells(k_config(cfg)) if c['label'] not in ('S A', 'S B')]
    ext = cfg['parts']['K']['identity_cell']
    for r in cfg['parts']['K']['extra_identity_reads']:
        assert r != ext['cal']
        cells.append(dict(label=f'C {r} extended path', part='I', score='ideal', cal=r, ref='S ideal', cal_col_off=0.0))
    labels = [c['label'] for c in cells]
    assert len(set(labels)) == len(labels), 'cell labels must be unique'
    return cells


def identity_pairs(cfg):
    """(extended-path cell, plain read) for every read of the plan."""
    ext = cfg['parts']['K']['identity_cell']
    return [(ext['label'], f"C {ext['cal']}")] + [(f'C {r} extended path', f'C {r}') for r in cfg['parts']['K']['extra_identity_reads']]


def same_arrays(res, ge, i, k):
    return all(np.array_equal(res[x][:, i], res[x][:, k], equal_nan=True) for x in ARRAY_KEYS) and np.array_equal(ge[:, i], ge[:, k])


def regression(cfg, cfg81, cfg82, dataset, fhash, task, model, wt, dts, in_std, results_dir):
    """Cells of this plan that are cells of E8.2 (same label and the same specification) or of E8.1 (same score path
    and calibration read, no error of E8.2), computed with the device seeds of the regression, against the arrays of
    E8.2 and E8.1 (metrics, S2 gain error, single noise streams of S2), bit for bit."""
    R = cfg['depends_on']['regression']
    rep, mod = cfg['common']['setting']
    cells = {c['label']: c for c in make_cells(cfg)}
    out = {}
    # (A) E8.2, part K, primary setting
    z = np.load(os.path.join(results_dir, R['e82']['file'].format(dataset=dataset)))
    m = json.loads(str(z['meta_json']))
    if m['config_sha256'] != cfg['depends_on']['e82_config_sha256'] or m['features_sha256'] != fhash:
        raise SystemExit('the E8.2 result file does not belong to the frozen E8.2 plan or to these features: stop')
    spec82 = {c['label']: c for c in m82.k_cells(cfg82)}
    want = R['e82']['cells']
    for k in want:
        if cells[k] != spec82[k]:
            raise SystemExit(f'cell {k} of this plan is not the cell of E8.2: stop')
    r, ge = s82.simulate_periph82(task, model, R['e82']['seeds'], wt, dts, [cells[k] for k in want], n_streams=cfg82['common']['n_streams'], in_std=in_std)
    idx = [m['cells'].index(k) for k in want]
    rows = [m['seeds'].index(s) for s in R['e82']['seeds']]
    bad = [x for x in ARRAY_KEYS if not np.array_equal(r[x], z[f'{rep}_{mod}_{x}'][rows][:, idx], equal_nan=True)]
    if not np.array_equal(ge, z[f'{rep}_{mod}_gain_err'][rows][:, idx]):
        bad.append('gain_err')
    out['E8.2'] = dict(ok=not bad, mismatching=bad, cells=want, seeds=R['e82']['seeds'])
    # (B) E8.1, cells of the primary setting
    z = np.load(os.path.join(results_dir, R['e81']['file'].format(dataset=dataset)))
    m = json.loads(str(z['meta_json']))
    if m['config_sha256'] != cfg['depends_on']['e81_config_sha256'] or m['features_sha256'] != fhash:
        raise SystemExit('the E8.1 result file does not belong to the frozen E8.1 plan or to these features: stop')
    pairs = R['e81']['cells']                                               # [cell of this plan, cell of E8.1]
    lab81 = m['cells'][f'{rep}_{mod}']
    for a, _ in pairs:
        if any(k in cells[a] for k in s82.NEW_KEYS):
            raise SystemExit(f'cell {a} carries an error of E8.2 and cannot be compared with E8.1: stop')
    r, ge = s82.simulate_periph82(task, model, R['e81']['seeds'], wt, dts, [cells[a] for a, _ in pairs], n_streams=cfg81['common']['n_streams'], in_std=in_std)
    idx = [lab81.index(b) for _, b in pairs]
    rows = [m['seeds'].index(s) for s in R['e81']['seeds']]
    bad = [x for x in ARRAY_KEYS if not np.array_equal(r[x], z[f'{rep}_{mod}_{x}'][rows][:, idx], equal_nan=True)]
    if not np.array_equal(ge, z[f'{rep}_{mod}_gain_err'][rows][:, idx]):
        bad.append('gain_err')
    out['E8.1'] = dict(ok=not bad, mismatching=bad, cells=pairs, seeds=R['e81']['seeds'])
    return out


def one_sided(by, cells, fam, read, sign):
    """Largest |level| of one sign such that it and every smaller level of that sign are adequate (rule); None if the
    plain read is not adequate."""
    lv = sorted((abs(c['level']), by[c['label']]['rule']['adequate']) for c in cells
                if c.get('family') == fam and c.get('read') == read and np.sign(c['level']) == sign)
    best = 0.0
    for v, ok in lv:
        if not ok:
            break
        best = v
    return best if by[f'C {read}']['rule']['adequate'] else None


def e82_failures(record82, read):
    """Smallest |level| of a shift of E8.2 at this read that was not adequate by the rule (None if every one was)."""
    bad = [abs(float(k.rsplit(' ', 1)[1])) for k, x in record82['statements']['by_cell'].items()
           if k.startswith('C shift') and f' {read} ' in k and not x['rule']['adequate']]
    return min(bad) if bad else None


def e82_smallest_tested(record82, read):
    """Smallest |level| of a shift of E8.2 at this read (None if there is none)."""
    lv = [abs(float(k.rsplit(' ', 1)[1])) for k in record82['statements']['by_cell'] if k.startswith('C shift') and f' {read} ' in k]
    return min(lv) if lv else None


def e82_cap(grid, fail82):
    """The cap of the stated tolerance: the largest level of the E8.4 grid below the smallest level that failed in E8.2
    (None if no level failed in E8.2, 0 if no level of the grid lies below it)."""
    if fail82 is None:
        return None
    below = [g for g in grid if g < fail82]
    return max(below) if below else 0.0


def failing_tests(res, labels, label, ref, cfg3, dn, newest_margin=1.0, a='S2', b='Hs'):
    """The single tests of the rule of T5 (e82_simulation.judge, through e81_simulation.against_reference) of one cell
    that lie outside their margin: metric, offset, kind (accuracy, newest, age) and the side of the 90 % interval
    (+ above the margin, - below it). The same statistics as the rule (e8_simulation.stat)."""
    margin = cfg3['rules']['equivalence_margin_pp']
    ci, c0 = labels.index(label), labels.index(ref)
    v = lambda c, p, m: res[m][:, c, POL.index(p), :] * 100
    out = []
    for kind, metrics, mg, ctl in (('accuracy', ('acc_base', 'acc_novel', 'acc_all'), margin, None), ('newest', ('newest',), newest_margin, None),
                                   ('age', r3.Q1_METRICS, margin, b)):
        for m in metrics:
            d = v(ci, a, m) - v(c0, a, m) - ((v(ci, ctl, m) - v(c0, ctl, m)) if ctl else 0.0)
            for jj in range(d.shape[1]):
                t = e8m.stat(d[:, jj], cfg3)
                if not (t['lo90'] > -mg and t['hi90'] < mg):
                    side = 'both' if (t['lo90'] <= -mg and t['hi90'] >= mg) else ('+' if t['hi90'] >= mg else '-')
                    out.append(dict(kind=kind, metric=m, offset=dn[jj], side=side, lo90=t['lo90'], hi90=t['hi90']))
    return out


def cell_failures(st, res, labels, label, cfg3, dn):
    """What made one cell fail the rule: its label, the failing tests and the removal flag. The counts are checked
    against those of the rule (e82_simulation.judge)."""
    y = st['by_cell'][label]['rule']
    ref = 'S ideal'
    ft = failing_tests(res, labels, label, ref, cfg3, dn)
    n_acc = sum(t['kind'] in ('accuracy', 'newest') for t in ft)
    n_age = sum(t['kind'] == 'age' for t in ft)
    if n_acc != 28 - y['accuracy_inside'] or n_age != 28 - y['age_inside']:
        raise SystemExit(f'the failing tests of {label} do not match the counts of the rule: stop')
    thr = cfg3['parts']['S']['removal_threshold']
    ref_removed = not y['label'].startswith('REFERENCE')
    return dict(label=y['label'], adequate=y['adequate'], failing=ft, removal=y['removal'], removal_at_least_threshold=bool(y['removal'] >= thr),
                reference_removed=ref_removed, removal_ok=bool(y['removal'] >= thr) if ref_removed else y['removal_relative_ok'])


def t9_summary(st, cells, cfg, record82, res, cfg3, dn):
    """Per family: the largest adequate level of every reading in steps and in % of the full-scale weight, whether it is
    the top of the grid, the one-sided levels, the change of the newest-session accuracy at the decision offset by
    level, the tolerance stated with E8.2 (statements.T9.combination_with_E8.2), what failed at the next level of the
    grid (both signs), the levels above it at which both signs are adequate again (non-monotone, reported only), the
    grid index of the stated level and the pre-specified sentence that applies (wording.templates)."""
    by = st['by_cell']
    labels = [c['label'] for c in cells]
    out = {}
    for f, spec in cfg['parts']['K']['families'].items():
        r = spec['reads'][0]
        stp = step_fs(r)
        grid = sorted({abs(float(x)) for x in spec['levels']})
        fam = st['families'][f'{f} {r}']
        fcells = [c for c in cells if c.get('family') == f and c.get('read') == r]
        o = dict(read=r, step_percent_fs=stp * 100, grid_steps=grid, readings={})
        for reading in READINGS:
            lv = fam[reading]['largest_adequate_level']
            nxt = None if lv is None else next((g for g in grid if g > lv), None)
            o['readings'][reading] = dict(steps=lv, percent_fs=None if lv is None else lv * stp * 100, at_top_of_grid=bool(lv is not None and lv == grid[-1]),
                                          next_level_steps=nxt, next_level_percent_fs=None if nxt is None else nxt * stp * 100,
                                          base_read_adequate=fam[reading]['base_read_adequate'], reference_removed=fam[reading]['reference_removed'])
        o['one_sided_rule'] = {'negative': one_sided(by, cells, f, r, -1.0), 'positive': one_sided(by, cells, f, r, 1.0)}
        o['by_level'] = {f"{c['level']:+g}": dict(label=by[c['label']]['rule']['label'], relaxed=by[c['label']]['relaxed']['label'],
                                                 percent_fs=c['level'] * stp * 100, newest_mean=by[c['label']]['rule']['devices']['newest']['mean'],
                                                 newest_sd=by[c['label']]['rule']['devices']['newest']['sd'], widest_newest=by[c['label']]['rule']['widest_newest'],
                                                 accuracy_inside=by[c['label']]['rule']['accuracy_inside'], age_inside=by[c['label']]['rule']['age_inside'])
                         for c in sorted(fcells, key=lambda c: c['level'])}
        rule = o['readings']['rule']
        lv = rule['steps']
        # what failed at the next level of the grid (both signs); for a plain read that fails, the plain read itself
        if lv is None:
            o['next_level_failures'] = {'0': cell_failures(st, res, labels, f'C {r}', cfg3, dn)}
        elif rule['next_level_steps'] is None:
            o['next_level_failures'] = None
        else:
            o['next_level_failures'] = {f"{c['level']:+g}": cell_failures(st, res, labels, c['label'], cfg3, dn)
                                        for c in sorted(fcells, key=lambda c: c['level']) if abs(c['level']) == rule['next_level_steps']}
        # levels above the next level at which both signs are adequate again (non-monotone outcome)
        ok_by = {}
        for c in fcells:
            ok_by.setdefault(abs(c['level']), []).append(by[c['label']]['rule']['adequate'])
        o['non_monotone_levels'] = [] if lv is None else [g for g in grid if g > lv and all(ok_by[g])]
        fail82 = e82_failures(record82, r) if record82 is not None else None
        cap = e82_cap(grid, fail82)
        stated = None if lv is None else (lv if cap is None else min(lv, cap))
        o['stated_tolerance'] = dict(steps=stated, percent_fs=None if stated is None else stated * stp * 100, e82_smallest_failing_level_steps=fail82,
                                     e82_smallest_failing_level_percent_fs=None if fail82 is None else fail82 * stp * 100, cap_steps=cap,
                                     e82_failed_at_its_smallest_tested_level=bool(fail82 is not None and record82 is not None and fail82 == e82_smallest_tested(record82, r)),
                                     capped_by_E82=bool(cap is not None and lv is not None and stated < lv),
                                     at_least=bool(stated is not None and stated == lv and rule['at_top_of_grid']),
                                     grid_index=None if stated is None else ([0.0] + grid).index(stated))
        out[f] = o
    return out


def failed_clause(nf, cfg, thr):
    """The clause that names what failed at a level (both signs), built from the failing tests (wording.metric_names)."""
    W = cfg['wording']['metric_names']
    parts = []
    for k in sorted(nf, key=float):
        x = nf[k]
        if x['adequate']:
            continue
        seen = {}
        for t in x['failing']:
            nm = W[t['metric']] if t['kind'] != 'age' else W['age'].format(metric=W[t['metric']])
            seen.setdefault((t['kind'] == 'age', nm), set()).update({'+', '-'} if t['side'] == 'both' else {t['side']})
        items = []
        for (age, nm), sides in seen.items():
            up, down = ('larger', 'smaller') if age else ('higher', 'lower')
            items.append(f"{nm} {' and '.join(w for s, w in (('+', up), ('-', down)) if s in sides)}")
        if not x['removal_ok']:
            items.append(W['removal'].format(threshold=f'{thr:g}'))
        if not items:
            items.append(x['label'])
        where = 'without offset' if float(k) == 0 else f'at {float(k):+g} LSB'
        parts.append(', '.join(items) + ' ' + where)
    return '; '.join(parts)


def choose_template(o):
    """The pre-specified sentence that applies to one read: none (the read without offset fails), zero (the smallest
    level fails), capped_zero (the cap of E8.2 is 0: no level of the E8.4 grid lies below the level that failed in
    E8.2), capped (the cap of E8.2 acts), uncapped; *_top when the E8.4 level is the top of the grid. A non-monotone
    outcome adds the sentence non_monotone."""
    s = o['stated_tolerance']
    rule = o['readings']['rule']
    if rule['steps'] is None:
        return 'none'
    if s['capped_by_E82']:
        if s['steps'] == 0:
            return 'capped_zero'
        return 'capped_top' if rule['at_top_of_grid'] else 'capped'
    if s['steps'] == 0:
        return 'zero'
    return 'uncapped_top' if rule['at_top_of_grid'] else 'uncapped'


def compare_reads(summ, cfg):
    """9 bits against 10 bits by grid index, twice: the E8.4 levels of the rule without the cap of E8.2 (rule) and the
    stated, capped values (stated). The 10-bit grid is the 9-bit grid times two in steps (the same levels in % of the
    full-scale weight); two values count as about the same if their grid indices differ by at most one
    (statements.T9.comparison). No comparison (None) if a stated value is None or comes from the template capped_zero."""
    mx = cfg['statements']['T9']['comparison']['max_index_difference']
    a, b = summ['shift'], summ['shift10']
    one = lambda i9, i10: dict(index_9_bits=i9, index_10_bits=i10, index_difference=abs(i9 - i10), about_the_same=bool(abs(i9 - i10) <= mx))
    tpl = {f: choose_template(summ[f]) for f in ('shift', 'shift10')}
    out = dict(capped_9_bits=a['stated_tolerance']['capped_by_E82'], capped_10_bits=b['stated_tolerance']['capped_by_E82'], templates=tpl)
    if any(t in ('none', 'capped_zero') for t in tpl.values()):
        out.update(rule=None, stated=None, comparisons_agree=None, about_the_same_in_both=None)
        return out
    ri = lambda o: ([0.0] + o['grid_steps']).index(o['readings']['rule']['steps'])
    out['rule'] = one(ri(a), ri(b))
    out['stated'] = one(a['stated_tolerance']['grid_index'], b['stated_tolerance']['grid_index'])
    out['comparisons_agree'] = out['rule']['about_the_same'] == out['stated']['about_the_same']
    out['about_the_same_in_both'] = bool(out['rule']['about_the_same'] and out['stated']['about_the_same'])
    return out


def comparison_template(cmp):
    """comparison_none (no comparison), comparison_same / comparison_differ (the two comparisons agree),
    comparison_capped (they disagree, which needs a cap of E8.2 on one of the reads)."""
    if cmp['rule'] is None:
        return 'comparison_none'
    if cmp['comparisons_agree']:
        return 'comparison_same' if cmp['stated']['about_the_same'] else 'comparison_differ'
    assert cmp['capped_9_bits'] or cmp['capped_10_bits'], 'the two comparisons can only disagree through the cap'
    return 'comparison_capped'


def value_phrase(o, which):
    """A stated value (which = 'stated') or an E8.4 level (which = 'rule') in words: "up to [at least] y % of the
    full-scale weight (x LSB)", or for 0 "not tolerated at N LSB, the smallest level tested" (never 0.000 %)."""
    rule, s = o['readings']['rule'], o['stated_tolerance']
    v, pct = (s['steps'], s['percent_fs']) if which == 'stated' else (rule['steps'], rule['percent_fs'])
    if v is None:
        return None
    if v == 0:
        return f"not tolerated at {o['grid_steps'][0]:g} LSB, the smallest level tested"
    top = (s['at_least'] if which == 'stated' else rule['at_top_of_grid'])
    return f"up to {'at least ' if top else ''}{pct:.3f} % of the full-scale weight ({v:g} LSB)"


def t9_sentences(summ, cmp, cfg, cfg3, dataset):
    """Fills the pre-specified sentences of the plan (wording.templates) from the outputs."""
    T = cfg['wording']['templates']
    thr = cfg3['parts']['S']['removal_threshold']
    g = lambda x: f'{x:g}'
    pc = lambda x: f'{x:.3f}'
    out = {}
    for f, o in summ.items():
        name = choose_template(o)
        rule, s = o['readings']['rule'], o['stated_tolerance']
        stp = o['step_percent_fs']
        bits = int(o['read'].split('_')[1])
        fields = dict(dataset=DS_NAME[dataset], bits=bits, step_percent=f'{stp:.3f}',
                      grid_levels=', '.join(g(x) for x in o['grid_steps'][:-1]) + ' and ' + g(o['grid_steps'][-1]))
        if rule['steps'] is not None:
            fields.update(L=g(rule['steps']), L_fs=pc(rule['percent_fs']))
        if rule['next_level_steps'] is not None:
            fields.update(N=g(rule['next_level_steps']), N_fs=pc(rule['next_level_percent_fs']))
        if s['steps'] is not None:
            fields.update(S=g(s['steps']), S_fs=pc(s['percent_fs']))
        if s['e82_smallest_failing_level_steps'] is not None:
            fields.update(F=g(s['e82_smallest_failing_level_steps']), F_fs=pc(s['e82_smallest_failing_level_percent_fs']))
        if o['next_level_failures']:
            fields['failed'] = failed_clause(o['next_level_failures'], cfg, thr)
        if name == 'none':
            fields['label'] = o['next_level_failures']['0']['label']
        if name == 'capped_zero' and not s['e82_failed_at_its_smallest_tested_level']:
            # the sentence says that E8.2 failed at the smallest shift of its grid; with the published records of E8.2
            # a cap of 0 cannot occur (self-test check 4), so this only guards a record that is not the published one
            raise SystemExit('cap 0 without a failure of E8.2 at its smallest tested level: no pre-specified sentence: stop')
        sentence = T[name].format(**fields) if name in T else None
        nm = None
        if o['non_monotone_levels']:
            nm = T['non_monotone'].format(levels=', '.join(g(x) for x in o['non_monotone_levels']), **fields)
        out[f] = dict(template=name + (' + non_monotone' if nm else ''), sentence=sentence, non_monotone_sentence=nm)
    name = comparison_template(cmp)
    if name == 'comparison_none':
        out['comparison'] = dict(template=name, sentence=T[name].format(dataset=DS_NAME[dataset]))
    else:
        a, b = summ['shift'], summ['shift10']
        rel = lambda x: 'differ by at most one' if x['about_the_same'] else 'differ by more than one'
        capped = {(True, True): '9 and 10 bits', (True, False): '9 bits', (False, True): '10 bits', (False, False): ''}[(bool(cmp['capped_9_bits']), bool(cmp['capped_10_bits']))]
        out['comparison'] = dict(template=name, sentence=T[name].format(
            dataset=DS_NAME[dataset], V9=value_phrase(a, 'stated'), V10=value_phrase(b, 'stated'), R9=value_phrase(a, 'rule'), R10=value_phrase(b, 'rule'),
            i9=cmp['stated']['index_9_bits'], i10=cmp['stated']['index_10_bits'], r9=cmp['rule']['index_9_bits'], r10=cmp['rule']['index_10_bits'],
            rule_rel=rel(cmp['rule']), stated_rel=rel(cmp['stated']), capped_reads=capped))
    return out


def combine(records, cfg):
    """After the calls of both data sets: the requirement per read (statements.T9.requirement: the smaller stated
    tolerance; a data set with the template none or capped_zero gives no requirement, and the other one is quoted for
    that data set only) and whether "about the same at 9 and 10 bits" holds over both data sets (both comparisons
    comparison_same, rule and stated, on both data sets)."""
    T = cfg['wording']['templates']
    out = {}
    for f in cfg['parts']['K']['families']:
        bits = int(cfg['parts']['K']['families'][f]['reads'][0].split('_')[1])
        ok, why = {}, {}
        for ds, r in records.items():
            o = r['statements']['T9'][f]
            t = choose_template(o)
            if t in ('none', 'capped_zero'):
                why[ds] = 'the read without offset was not adequate there' if t == 'none' else 'no tolerance is stated there (capped_zero)'
            else:
                ok[ds] = o
        if len(ok) == len(records):
            dmin = min(ok, key=lambda ds: (ok[ds]['stated_tolerance']['percent_fs'], ds))
            name = 'requirement'
            sent = T[name].format(bits=bits, ds_min=DS_NAME[dmin], V=value_phrase(ok[dmin], 'stated'),
                                  values='; '.join(f"{DS_NAME[ds]}: {value_phrase(o, 'stated')}" for ds, o in sorted(ok.items())))
        elif ok:
            (dok, o), = ok.items()
            name = 'requirement_one'
            sent = T[name].format(bits=bits, none_ds=' and '.join(DS_NAME[ds] for ds in sorted(why)), why='; '.join(why[ds] for ds in sorted(why)),
                                  other_ds=DS_NAME[dok], V=value_phrase(o, 'stated'))
        else:
            name = 'requirement_none'
            sent = T[name].format(bits=bits, why='; '.join(f'{DS_NAME[ds]}: {why[ds]}' for ds in sorted(why)))
        out[f] = dict(template=name, sentence=sent)
    both = all(r['statements']['comparison_9_10_bits']['about_the_same_in_both'] is True for r in records.values())
    out['about_the_same_on_both_data_sets'] = dict(value=both, sentence=T['overall_same'] if both else None,
                                                   note=None if both else 'not stated over both data sets: the comparison is quoted per data set')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default=None, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--combine', action='store_true', help='after both calls: the requirement and the comparison over both data sets (reads the records)')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (uses the code-test device seeds)')
    ap.add_argument('--results_dir', default='results', help='a code test needs a folder outside results/ of the tree')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e84_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(e8s.E3_DIR, 'e36_config.json'))
    cfg8 = e3sim.load_json(os.path.join(HERE, 'e8_config.json'))
    cfg81 = e3sim.load_json(os.path.join(HERE, 'e81_config.json'))
    cfg82 = e3sim.load_json(os.path.join(HERE, 'e82_config.json'))
    say(f'e84_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e3', cfg3), ('e36', cfg36), ('e8', cfg8), ('e81', cfg81), ('e82', cfg82)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e84_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e84_config.json: {pin}: stop')
    test = args.synthetic is not None
    refuse_draft(cfg, test)
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    check_results_dir(out_dir, test)
    if args.combine:
        sfx = '_synthetic' if test else ''
        recs = {}
        for ds in ('cifar100', 'mini_imagenet'):
            r = e3sim.load_json(os.path.join(out_dir, f'E84_{ds}{sfx}.json'))
            if r['config_sha256'] != cfg_hash or not r['valid'] or r['code_test'] != test:
                raise SystemExit(f'the record of {ds} does not belong to this plan or is not valid: stop')
            recs[ds] = r
        comb = combine(recs, cfg)
        rec = dict(config_sha256=cfg_hash, code_test=test, combined=comb)
        with open(os.path.join(out_dir, f'E84_combined{sfx}.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(rec), f, indent=1, ensure_ascii=False)
        txt = '\n'.join([f'E8.4 both data sets{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}']
                        + [f"  requirement {f}: {x['template']}: {x['sentence']}" for f, x in comb.items() if f != 'about_the_same_on_both_data_sets']
                        + [f"  about the same at 9 and 10 bits on both data sets: {comb['about_the_same_on_both_data_sets']['value']}: "
                           f"{comb['about_the_same_on_both_data_sets']['sentence'] or comb['about_the_same_on_both_data_sets']['note']}"])
        with open(os.path.join(out_dir, f'E84_combined{sfx}.txt'), 'w', encoding='utf-8') as f:
            f.write(txt + '\n')
        say(txt)
        return dict(valid=True)
    if args.dataset is None:
        raise SystemExit('--dataset is needed (or --combine): stop')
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
    os.makedirs(out_dir, exist_ok=True)
    if os.path.exists(os.path.join(out_dir, f'e84_{args.dataset}_runs{sfx}.npz')) and not test:
        raise SystemExit('this run has already written its results: it is not run again: stop')
    rep, mod = C['setting']
    model = e3s.make_model(mod, C36['device_params'][mod])
    in_std = e8m.input_range(feat, rep) / 3.0
    task = e33s.build_task_general(feat, rep, 60, 5)
    seeds = [int(s) for s in (C['seeds_code_test'] if test else C['seeds'])]
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, code_test=test, seeds=seeds)
    if not test:
        reg = regression(cfg, cfg81, cfg82, args.dataset, fhash, task, model, wt, dts, in_std, os.path.join(HERE, 'results'))
        record['regression'] = reg
        say('regression (cells of this plan against E8.2, device seeds ' + str(reg['E8.2']['seeds']) + f": {'IDENTICAL' if reg['E8.2']['ok'] else 'DIFFERENT ' + str(reg['E8.2']['mismatching'])}"
            + '; against E8.1, device seeds ' + str(reg['E8.1']['seeds']) + f": {'IDENTICAL' if reg['E8.1']['ok'] else 'DIFFERENT ' + str(reg['E8.1']['mismatching'])})")
        if not (reg['E8.2']['ok'] and reg['E8.1']['ok']):
            record.update(valid=False, problem='regression check failed')
            with open(os.path.join(out_dir, f'E84_{args.dataset}_invalid.json'), 'w', encoding='utf-8') as f:
                json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
            say('E8.4 stopped: regression check failed. No new number was written.')
            return dict(valid=False)
    cells = make_cells(cfg)
    labels = [c['label'] for c in cells]
    res, ge = s82.simulate_periph82(task, model, seeds, wt, dts, cells, n_streams=C['n_streams'], in_std=in_std, log=say)
    ident = {a: same_arrays(res, ge, labels.index(a), labels.index(b)) for a, b in identity_pairs(cfg)}
    record['identity_extended_path'] = ident
    say('identity of the extended calibration path (zero errors) with the plain read: ' + ', '.join(f"{a}: {'IDENTICAL' if v else 'DIFFERENT'}" for a, v in ident.items()))
    if not all(ident.values()):
        record.update(valid=False, problem='extended path differs from the plain read')
        with open(os.path.join(out_dir, f'E84_{args.dataset}{sfx}_invalid.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say('E8.4 stopped: identity check failed. No new number was written.')
        return dict(valid=False)
    # the arrays are saved before the statements: a stop afterwards (count check, capped_zero guard) writes no sentence,
    # the arrays stay as the record and the run is not repeated (technical_rerun)
    arrays = {f'{rep}_{mod}_{x}': res[x] for x in list(s81.METRICS) + ['per_stream', 'clip']}
    arrays[f'{rep}_{mod}_gain_err'] = ge
    meta = dict(dataset=args.dataset, cells=labels, policies=POL, metrics=list(s81.METRICS), dt_names=dn, seeds=seeds, config_sha256=cfg_hash, features_sha256=fhash,
                keys='<repr>_<model>_<metric>[seed, cell, policy, offset]; _gain_err[seed, cell, offset, session]; _per_stream[seed, cell, stream, offset, (all, base, newest)]')
    np.savez_compressed(os.path.join(out_dir, f'e84_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **arrays)
    D = e8m.describe(res, ge, cells, cfg3, dn, j_dec)
    st = m82.k_statements(D, res, cells, k_config(cfg), cfg3, j_dec)
    record82 = e3sim.load_json(os.path.join(HERE, 'results', cfg['statements']['T9']['e82_record'].format(dataset=args.dataset)))
    if record82['config_sha256'] != dep['e82_config_sha256']:
        raise SystemExit('the E8.2 record does not belong to the frozen E8.2 plan: stop')
    summ = t9_summary(st, cells, cfg, record82, res, cfg3, dn)
    cmp = compare_reads(summ, cfg)
    sent = t9_sentences(summ, cmp, cfg, cfg3, args.dataset)
    role = 'reported with the rule, code test' if test else 'statement'
    record.update(cells=D, cell_labels=labels, statements=dict(T5_rule=st, T9=summ, comparison_9_10_bits=cmp, sentences=sent, role=role), valid=True, problem=None)
    lab = lambda y: y['label']
    L = [f'E8.4 {args.dataset}{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
         f'{rep} + {mod}, device seeds {seeds[0]}-{seeds[-1]}, standard split, ideal score path; shifts of the current calibration read in steps (LSB) of the read', '',
         e8m.text_block(f'[{rep} + {mod}]', D, dn[j_dec]), '',
         f"  T9 ({role}): adequate by the rule of T5 of E8.2 (rule | newest within {cfg['statements']['T9']['relaxed_newest_margin_pp']:g} pp | CNd)"]
    for k, x in st['by_cell'].items():
        y = x['rule']
        L.append(f"     {k:30s} {lab(y):12s} | {lab(x['relaxed']):12s} | CNd {lab(x['CNd'])} / {lab(x['CNd_relaxed'])} | accuracy {y['accuracy_inside']}/28, age {y['age_inside']}/28, "
                 f"removal {y['removal'] * 100:.1f} %, newest widest [{y['widest_newest'][0]:+.2f}, {y['widest_newest'][1]:+.2f}], newest per device {y['devices']['newest']['mean']:+.2f} "
                 f"(sd {y['devices']['newest']['sd']:.2f}), all-class {y['devices']['acc_all']['mean']:+.2f}")
    fmt = lambda x: 'None' if x['steps'] is None else (f"{x['steps']:g} step = {x['percent_fs']:.3f} % FS" + (' (top of the grid: at least)' if x['at_top_of_grid'] else
                                                                                                             (f", next {x['next_level_steps']:g} = {x['next_level_percent_fs']:.3f} % FS not adequate" if x['next_level_steps'] is not None else '')))
    for f, o in summ.items():
        L.append(f"  T9 {f} ({o['read']}, 1 step = 1 LSB = {o['step_percent_fs']:.4f} % of the full-scale weight): rule {fmt(o['readings']['rule'])} | relaxed {fmt(o['readings']['relaxed'])} | CNd {fmt(o['readings']['CNd'])}"
                 f" | one-sided (rule): negative {o['one_sided_rule']['negative']}, positive {o['one_sided_rule']['positive']}")
        s_ = o['stated_tolerance']
        stated = 'None' if s_['steps'] is None else f"{s_['steps']:g} step = {s_['percent_fs']:.3f} % FS (grid index {s_['grid_index']})"
        cap = f" (capped below the smallest level that failed in E8.2, {s_['e82_smallest_failing_level_steps']:g} step)" if s_['capped_by_E82'] else ''
        L.append(f"     stated with E8.2: {stated}{' (at least)' if s_['at_least'] else ''}{cap}")
        nf = o['next_level_failures']
        if nf:
            for k, x in nf.items():
                tests = ', '.join(f"{t['metric']} {t['offset']} {t['side']}" for t in x['failing']) or 'none'
                L.append(f"     {'plain read' if k == '0' else 'next level ' + k}: {x['label']}; failing tests (metric offset side): {tests}; removal {x['removal'] * 100:.1f} % "
                         f"({'>=' if x['removal_at_least_threshold'] else '<'} {cfg3['parts']['S']['removal_threshold']:g})")
        L.append(f"     non-monotone levels (both signs adequate above the next level; reported only): {o['non_monotone_levels'] or 'none'}")
        L.append('     newest-session accuracy, S2 with the shifted read minus S2 with exact reads at ' + dn[j_dec] + ' (mean over devices, sd): '
                 + ', '.join(f"{k} {v['newest_mean']:+.2f} ({v['newest_sd']:.2f})" for k, v in o['by_level'].items()))
        L.append(f"     template: {sent[f]['template']}")
        L.append(f"     sentence: {sent[f]['sentence']}")
        if sent[f]['non_monotone_sentence']:
            L.append(f"     sentence (non-monotone): {sent[f]['non_monotone_sentence']}")
    cx = lambda x: 'None' if x is None else f"{x['index_9_bits']} and {x['index_10_bits']}, difference {x['index_difference']}, about the same {x['about_the_same']}"
    L.append(f"  T9 9 against 10 bits by grid index: E8.4 levels (rule, no cap) {cx(cmp['rule'])} | stated values {cx(cmp['stated'])} | agree {cmp['comparisons_agree']}, "
             f"about the same in both {cmp['about_the_same_in_both']}")
    L.append(f"     template: {sent['comparison']['template']}; sentence: {sent['comparison']['sentence']}")
    txt = '\n'.join(L)
    with open(os.path.join(out_dir, f'E84_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E84_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.4 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
