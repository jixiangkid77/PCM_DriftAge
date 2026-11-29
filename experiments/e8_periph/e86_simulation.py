"""E8.6: the cells of E8.1 on the features of the second backbone (C-FSCIL ResNet-12 + FC 512, CIFAR-100); plan in
e86_config.json.

E8.1 (device seeds 50-59) judged the peripheral circuits on the CEC features only. The post-run review of E3.5 and the
closure audit list one open item: the same cells on the C-FSCIL features. E8.6 runs them, unchanged:
  parts       R (input range of converter B), M (static column mismatch), C (the 19 calibration reads), E (converters A
              and B and two reads on the random episodes of E9 / E3.5.1), with the cells, policies, metrics, noise
              streams and statements T1-T4 of E8.1 (e81_simulation.make_cells, statements, realization_spread; the
              engine e81_sim.simulate_periph81; e8_simulation.describe), called unchanged
  features    the standard split: features_cifar100_cfscil.npz of E3.5; the episodes: the novel-class training
              features of E3.5.1 (features_cifar100_cfscil_novel_train.npz), the draws of E9 (episode base seed of E9)
  devices     the device seeds of the plan (new), crossed with the episodes in part E
  new here    next to every newest-session and novel-accuracy interval of a label: the relative difference of E3.6R
              (100 mean(d) / mean(C), the +-1 pp margin as 100 / mean(C) %) and the control's level; the FLOOR mark
              of the plan on a passing label whose control is at or below the floor level; the labels of E8.1 (CEC,
              devices 50-59) quoted next to the E8.6 labels, never pooled and never tested against them
Before any new number, every call (also every block and the merge) reproduces published arrays bit for bit, otherwise it
stops and writes nothing:
  R1  four cells of E8 on device seeds 40, 41 (CEC features), both settings, against results/e8_cifar100_runs.npz (as E8.1)
  R2  cells of E8.1 (one or more of parts R, M and C) on device seeds 50, 51 (CEC features), against
      results/e81_cells_cifar100_runs.npz
  R3  the ideal cell on the C-FSCIL standard split, device seeds 30, 31, both settings, against the E3.5 arrays
  R4  the ideal cell on random episode 1 of the C-FSCIL features, device seeds 370, 371, both settings, against the
      E3.5.1 arrays (checks the episode path and the novel-class features)
  D   the class order and support images of every random episode of the plan are those recorded with the E3.5.1 arrays

Usage:  python run_step.py --tag regression e86_simulation.py --part cells --regressions_only   (allowed while the plan is
                                                                                                 a DRAFT; writes nothing)
        python run_step.py --tag cells_block1of3 e86_simulation.py --part cells --block 1/3     (blocks of the plan ...)
        python run_step.py --tag cells_merge e86_simulation.py --part cells --merge 3           (... and the merge)
        python run_step.py --tag episodes_block1of2 e86_simulation.py --part episodes --block 1/2
        python run_step.py --tag episodes_merge e86_simulation.py --part episodes --merge 2
        (or one call per part without --block; refused while block files of that part exist)
        python run_step.py --tag aggregate e86_simulation.py --part aggregate                  (after both parts: the sentence
                                                                                                 of wording_aggregate)
Code test:  python e86_simulation.py --part cells|episodes --synthetic <folder> --reference <folder> --results_dir <folder>
            [--test_episodes 4] [--block i/n | --merge n]   (synthetic features, device seeds 900-909)
Outputs (results/):  e86_<part>_cifar100_runs.npz, E86_<part>_cifar100.json, E86_<part>_cifar100.txt
                     (blocks: e86_<part>_cifar100_block<i>of<n>.npz); E86_aggregate_cifar100.json, .txt
The plan's device seeds are refused if they include a retired seed (RETIRED_SEEDS or the plan's seeds_retired).
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import e81_sim as s81               # noqa: E402  first: it sets up the import paths (e3_sens, e1_fscil, e2_comp)
import e8_sim as e8s                # noqa: E402
import e8_simulation as e8m         # noqa: E402  describe(), stat(), input_range(), text_block() (E8 code, unchanged)
import e81_simulation as m81        # noqa: E402  make_cells(), statements(), realization_spread() (E8.1 code, unchanged)
import e3_sim as e3s                # noqa: E402
import e3_rules as r3               # noqa: E402
import e3_simulation as e3sim       # noqa: E402  helpers (E3 code, unchanged)
import e33_sim as e33s              # noqa: E402
import e33_simulation as e33sim     # noqa: E402  LF-normalized file hash (E3.3 code, unchanged)
import e9_sim as e9s                # noqa: E402  (e81_simulation put e9_sampling on the path)
import e36r_reports as e36r         # noqa: E402  rel_diff() of E3.6R (unchanged)

DATASET = 'cifar100'
RETIRED_SEEDS = tuple(range(430, 440))   # device seeds of an earlier draft: used once before the freeze (block 1/3, deleted unread); never used again
POL = list(s81.POLICIES)
METRICS = list(s81.METRICS)
MET4 = m81.MET4                      # the four accuracies of T1 (a)
REL_METRICS = ('acc_novel', 'newest')
IND = e3s.READ_MODELS.index('IND')
say = e3sim.say
# the paired tests of a label: (policy a, policy b or None, metrics, policy whose level in the reference cell is the control)
FAMILIES = {'S2_accuracy': ('S2', None, MET4, 'S2'),
            'age_effect': ('S2', 'Hs', r3.Q1_METRICS, 'Hs'),
            'control_accuracy': ('Hs', None, MET4, 'Hs')}


# ---------------------------------------------------------------- small helpers
def arrays_sha256(d):
    """SHA-256 of the arrays of a feature file in sorted key order (the hash of E3.5, E3.5.1, E8 and E8.1)."""
    h = hashlib.sha256()
    for k in sorted(d):
        h.update(np.ascontiguousarray(d[k]).tobytes())
    return h.hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def load_arrays(path):
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def meta_of(z):
    return json.loads(str(z['meta_json']))


def settings_of(cfg):
    return [tuple(s) for s in cfg['common']['settings']]


def setting_key(rep, mod):
    return f'{rep}_{mod}'


# ---------------------------------------------------------------- inputs
def input_paths(cfg, args):
    """The plan's files, or in a code test the synthetic inputs and synthetic references of two folders."""
    if args.synthetic:
        S, Rf = args.synthetic, args.reference
        return dict(feat=os.path.join(S, 'features_cifar100_cfscil.npz'), novel=os.path.join(S, 'features_cifar100_cfscil_novel_train.npz'),
                    cec=os.path.join(S, 'features_cifar100_cec.npz'),
                    e8_runs=os.path.join(Rf, 'e8_cifar100_runs_reference.npz'), e81_runs=os.path.join(Rf, 'e81_cells_cifar100_runs_reference.npz'),
                    e35_runs=os.path.join(Rf, 'e35_cifar100_runs_reference.npz'), e351_runs=os.path.join(Rf, 'e351_cifar100_runs_reference.npz'),
                    e81_cells_json=os.path.join(EXP, *cfg['depends_on']['inputs']['e81_cells_json']['path'].split('/')),
                    e81_episodes_json=os.path.join(EXP, *cfg['depends_on']['inputs']['e81_episodes_json']['path'].split('/')))
    return {k: os.path.join(EXP, *v['path'].split('/')) for k, v in cfg['depends_on']['inputs'].items()}


def check_feature_hashes(hashes, cfg, test):
    """Real run: every feature file is the one the plan pins. Code test: none of them is."""
    pins = cfg['features_sha256']
    same = {k: hashes[k] == pins[k] for k in ('cifar100_cfscil', 'cifar100_cfscil_novel_train', 'cifar100_cec')}
    if test and any(same.values()):
        return 'a code test must not use the real feature files: ' + ', '.join(k for k, v in same.items() if v)
    if not test and not all(same.values()):
        return 'the feature files are not those the plan pins: ' + ', '.join(k for k, v in same.items() if not v)
    return None


def check_result_files(cfg, P, test):
    """Real run: the published result files read by the regressions and the side-by-side are those the plan pins."""
    bad = []
    for k, v in cfg['depends_on']['inputs'].items():
        if 'sha256' in v and (not test or k.startswith('e81_') and k.endswith('_json')):
            if file_sha256(P[k]) != v['sha256']:
                bad.append(k)
    return bad


# ---------------------------------------------------------------- the engine of E8.1, per block of cells
def block_cells(cfg, block):
    """{setting key: cells} of one block of the plan (blocks.cells[i]: setting and parts); cells in make_cells order."""
    keys = [setting_key(*s) for s in settings_of(cfg)]
    si = keys.index(block['setting'])
    return {block['setting']: [c for c in m81.make_cells(cfg, si) if c['part'] in block['parts']]}


def run_cells(tasks, cells_of, settings, model_of, seeds, wt, dts, n_streams, in_std, log=None):
    """s81.simulate_periph81 for the given cells of every setting; arrays <setting>_<metric | per_stream | clip | gain_err>."""
    arrays, times = {}, {}
    for rep, mod in settings:
        key = setting_key(rep, mod)
        if key not in cells_of:
            continue
        t0 = time.time()
        res, ge = s81.simulate_periph81(tasks[rep], model_of(mod), seeds, wt, dts, cells_of[key], n_streams=n_streams, in_std=in_std[rep])
        for m in METRICS + ['per_stream', 'clip']:
            arrays[f'{key}_{m}'] = res[m]
        arrays[f'{key}_gain_err'] = ge
        times[key] = time.time() - t0
        if log:
            log(f'{rep} + {mod}: {len(cells_of[key])} cells done ({times[key]:.0f} s)')
    return arrays, times


CELL_AXIS = dict(per_stream=1, clip=0, gain_err=1, **{m: 1 for m in METRICS})


def merge_cell_blocks(cfg, parts):
    """parts: list of (block dict of the plan, arrays, cell labels by setting). Returns arrays of every setting with the
    cells in make_cells order; stops if the blocks do not cover the cells of the plan exactly once."""
    out = {}
    for si, (rep, mod) in enumerate(settings_of(cfg)):
        key = setting_key(rep, mod)
        want = [c['label'] for c in m81.make_cells(cfg, si)]
        have = [(lab, bi, i) for bi, (_, _, labs) in enumerate(parts) for i, lab in enumerate(labs.get(key, []))]
        if sorted(h[0] for h in have) != sorted(want) or len({h[0] for h in have}) != len(have):
            raise SystemExit(f'the blocks do not cover the cells of {key} exactly once: stop')
        where = {lab: (bi, i) for lab, bi, i in have}
        for name, ax in CELL_AXIS.items():
            pieces = [np.take(parts[where[lab][0]][1][f'{key}_{name}'], [where[lab][1]], axis=ax) for lab in want]
            out[f'{key}_{name}'] = np.concatenate(pieces, axis=ax)
    return out


def setting_res(arrays, key):
    res = {m: arrays[f'{key}_{m}'] for m in METRICS + ['per_stream', 'clip']}
    return res, arrays[f'{key}_gain_err']


# ---------------------------------------------------------------- part E: simulation per block of episodes, evaluation after the merge
def episode_cells(cfg):
    PE = cfg['parts']['E']
    all_cells = {c['label']: c for c in m81.make_cells(cfg)}
    return [all_cells[k] for k in PE['cells']], [all_cells[k] for k in PE['read_cells']]


def standard_tasks(feat, settings):
    """the class vectors of the standard split for every representation (built once in main and used by R3 and the run)."""
    return {rep: e33s.build_task_general(feat, rep, 60, 5) for rep, _ in settings}


def input_sd(feat, settings):
    """one standard deviation of the base-class training inputs per representation (converter B; built once in main)."""
    return {rep: e8m.input_range(feat, rep) / 3.0 for rep, _ in settings}


def episode_task(feat, novel, e, base_seed, rep):
    """class vectors of one episode (E9 builder) and the record of its draws; used by R4 and by part E."""
    fe, rec = e9s.episode_features(feat, novel, e, base_seed)
    return e9s.build_task(fe, rep), rec


def simulate_episodes(feat, novel, eps, cfg, model, seeds, wt, dts, in_std, base_seed, read_episodes, log=None):
    """The simulation half of e81_simulation.episodes_part for the episodes `eps` (same cells per call, same arrays):
    R[metric][episode, device, cell, policy, offset] for the converter cells, RR for the reads on the read episodes
    among `eps` (cell 0 = S ideal of that episode). Also the draws of every episode."""
    PE = cfg['parts']['E']
    conv, reads = episode_cells(cfg)
    reps = [e for e in eps if e in read_episodes]
    R, RR, draws = None, None, []
    for ei, e in enumerate(eps):
        cells = conv + (reads if e in read_episodes else [])
        task, rec = episode_task(feat, novel, e, base_seed, PE['representation'])
        draws.append(rec)
        res, _ = s81.simulate_periph81(task, model, seeds, wt, dts, cells, n_streams=PE['n_streams'], in_std=in_std)
        if R is None:
            shp = res[METRICS[0]].shape
            R = {m: np.full((len(eps), shp[0], len(conv)) + shp[2:], np.nan) for m in METRICS}
            RR = {m: np.full((len(reps), shp[0], len(reads) + 1) + shp[2:], np.nan) for m in METRICS}
        for m in METRICS:
            R[m][ei] = res[m][:, :len(conv)]
            if e in read_episodes:
                ri = reps.index(e)
                RR[m][ri, :, 0] = res[m][:, 0]
                RR[m][ri, :, 1:] = res[m][:, len(conv):]
        if log:
            log(f'  episode {e}: done')
    return R, RR, draws


def evaluate_episodes(R, RR, cfg, cfg3, dn, j):
    """The evaluation half of e81_simulation.episodes_part (unchanged expressions): returns out, T4, labels, read labels."""
    PE = cfg['parts']['E']
    conv, reads = episode_cells(cfg)
    thr, margin = cfg3['parts']['S']['removal_threshold'], cfg3['rules']['equivalence_margin_pp']
    labels = [c['label'] for c in conv]
    v = lambda lab, p, m: R[m][:, :, labels.index(lab), POL.index(p), :] * 100          # noqa: E731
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
    w = lambda lab, m: RR[m][:, :, rl.index(lab), POL.index('S2'), :] * 100          # noqa: E731
    for lab in rl[1:]:
        tests = [e9s.two_way((w(lab, m) - w('S ideal', m))[:, :, jj]) for m in MET4 for jj in range(len(dn))]
        out[lab] = dict(intervals_inside=int(sum(t['lo90'] > -margin and t['hi90'] < margin for t in tests)), of=len(tests),
                        newest_1h=e9s.two_way((w(lab, 'newest') - w('S ideal', 'newest'))[:, :, j]),
                        all_1h=e9s.two_way((w(lab, 'acc_all') - w('S ideal', 'acc_all'))[:, :, j]))
    T4['reads_all_intervals_inside'] = {lab: bool(out[lab]['intervals_inside'] == out[lab]['of']) for lab in rl[1:]}
    return out, T4, labels, rl


# ---------------------------------------------------------------- relative differences and the FLOOR mark (new in E8.6)
def label_tests(res, labels, label, ref, a, b, metrics, cfg3):
    """Every paired test of a label as e81_simulation.against_reference computes it (e8_simulation.stat over the devices of
    (a - b in the cell) - (a - b in its reference cell)), with metric and offset."""
    ci, c0 = labels.index(label), labels.index(ref)
    v = lambda c, p, m: res[m][:, c, POL.index(p), :] * 100          # noqa: E731
    tests = []
    for m in metrics:
        d = v(ci, a, m) - v(c0, a, m) - ((v(ci, b, m) - v(c0, b, m)) if b else 0.0)
        tests += [dict(metric=m, offset=jj, **e8m.stat(d[:, jj], cfg3)) for jj in range(d.shape[1])]
    return tests


def control_levels(res, labels, ref, pol, metrics):
    """Mean over the devices (%) of policy `pol` in the reference cell, per accuracy metric and offset."""
    c0 = labels.index(ref)
    return {m: [float((res[m][:, c0, POL.index(pol), jj] * 100).mean()) for jj in range(res[m].shape[3])] for m in metrics if m in MET4}


def relative(st, c):
    """E3.6R relative_difference of a statistic st (pp) on a control level c (%): mean and the 95 % interval as E3.6R
    defines them (e36r_reports.rel_diff), the 90 % interval of the label in the same units, and the margin in %."""
    if not c > 0:
        return None
    r = dict(e36r.rel_diff(st, c))
    r.update(lo90=100 * st['lo90'] / c, hi90=100 * st['hi90'] / c)
    return r


def is_floor(c, level):
    """FLOOR: the control's mean c (%) is at or below the floor level (%), i.e. the +-1 pp margin is at least 100 / level %
    of the control (10 % for the level 10 of the plan)."""
    return bool(c <= level)


def family_rows(tests, levels, floor_level, dn):
    """The tests of one family on its accuracy metrics (MET4) with control level, relative difference and floor flag; and
    per accuracy metric the smallest control level over the offsets and whether it is at or below the floor level."""
    rows = []
    for t in tests:
        if t['metric'] in MET4:
            c = levels[t['metric']][t['offset']]
            st = {k: t[k] for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}
            rows.append(dict(metric=t['metric'], offset=dn[t['offset']], difference_pp=st, control_pct=c, relative=relative(st, c),
                             floor=is_floor(c, floor_level)))
    lowest = {m: min(v) for m, v in levels.items()}
    return dict(tests=rows, control_lowest_pct=lowest, floor_metrics=sorted(m for m, v in lowest.items() if is_floor(v, floor_level)))


def cell_families(res, labels, label, ref, cfg3, floor_level, dn):
    out = {}
    for name, (a, b, metrics, ctrl) in FAMILIES.items():
        tests = label_tests(res, labels, label, ref, a, b, metrics, cfg3)
        out[name] = family_rows(tests, control_levels(res, labels, ref, ctrl, metrics), floor_level, dn)
    return out


def mark(passed, fams, families, F):
    """The FLOOR mark of a passing label: the plan's text and the metrics at or below the floor level in the families the
    label rests on; None if the label does not pass or no such metric."""
    if not passed:
        return None
    ms = sorted({m for f in families for m in fams[f]['floor_metrics']})
    return dict(text=F['mark'], metrics=ms) if ms else None


def newest_pair_relative(res, labels, label, j, cfg3):
    """S2 - Hs on the newest session at the decision offset in one cell (the pair of E3.6R), relative to Hs in that cell."""
    ci = labels.index(label)
    d = (res['newest'][:, ci, POL.index('S2'), j] - res['newest'][:, ci, POL.index('Hs'), j]) * 100
    st = e8m.stat(d, cfg3)
    c = float((res['newest'][:, ci, POL.index('Hs'), j] * 100).mean())
    return dict(difference_pp=st, control_pct=c, relative=relative(st, c))


def union_mark(marks, F):
    """the mark of a label that rests on several marked labels: the union of their metrics (None if none is marked)."""
    ms = sorted({m for x in marks if x for m in x['metrics']})
    return dict(text=F['mark'], metrics=ms) if ms else None


def largest_relative(rows):
    """the row with the largest |relative mean| (the first of equal ones; rows with a zero control are skipped)."""
    best = None
    for r in rows:
        if r['relative'] is not None and (best is None or abs(r['relative']['mean']) > abs(best['relative']['mean'])):
            best = r
    return best


def quote_rows(rests, decision):
    """The rows a label with the FLOOR mark is quoted with (floor.wording): for every (label, score path, family) it rests on
    and every metric of that family at or below the floor level, the row at the decision offset and the row at the offset
    with the largest |relative mean|. rests: list of (cell label, score path, family name, family dict)."""
    out = []
    for lab, path, fname, fam in rests:
        for m in fam['floor_metrics']:
            rows = [r for r in fam['tests'] if r['metric'] == m]
            out.append(dict(cell=lab, score_path=path, family=fname, metric=m, at_decision=next(r for r in rows if r['offset'] == decision),
                            largest=largest_relative(rows)))
    return out


T1_FAMILIES = ('S2_accuracy', 'age_effect')                       # T1 (a) and (b)
T3_FAMILIES = dict(removal_unaffected=('age_effect',), no_trimming_needed=('S2_accuracy',),
                   no_trimming_needed_as_written=('S2_accuracy', 'age_effect'))


def t1_summaries(st, T1, cfg):
    """the marks of the T1 summaries: the smallest adequate bits for each noise level (the union of the marks of the reads it
    rests on: dev_bb_nn with bb >= b and nn <= n, as e81_simulation.statements selects them) and the gain-12 read with and
    without offset (the mark of that read); each with the quote rows of the reads it rests on."""
    F = cfg['floor']
    out = dict(smallest_adequate_bits_by_noise={}, gain_12_read={})
    for n, b in st['T1']['smallest_adequate_bits_by_noise'].items():
        reads = [] if b is None else [f'dev_{bb}_{nn}' for bb in (8, 9, 10) if bb >= b for nn in ('0', '0.5', '1') if float(nn) <= float(n)]
        out['smallest_adequate_bits_by_noise'][n] = dict(bits=b, reads=reads, floor_mark=union_mark([T1[r]['floor_mark'] for r in reads], F),
                                                         quote=[q for r in reads for q in T1[r]['quote']])
    g = st['T1']['gain_12_read']
    g12 = cfg['parts']['C']['gain_12_read']
    out['gain_12_read'] = dict(without_offset=dict(adequate=bool(g['adequate_without_offset']), read=g12, floor_mark=T1[g12]['floor_mark'],
                                                   quote=T1[g12]['quote']),
                               with_offset={k: dict(adequate=bool(v), floor_mark=T1[k]['floor_mark'], quote=T1[k]['quote']) for k, v in g['with_offset'].items()})
    return out


def floor_report_cells(st, res, cells, cfg, cfg3, dn, j):
    """Relative differences, FLOOR marks and quote rows of the labels T1 (and its summaries) and T3 of one setting
    (st: e81_simulation.statements)."""
    F = cfg['floor']
    lvl = float(F['level_pct'])
    labels = [c['label'] for c in cells]
    ref_of = {c['label']: c['ref'] for c in cells}
    path_of = {c['label']: c['score'] for c in cells}
    fam = {lab: cell_families(res, labels, lab, ref_of[lab], cfg3, lvl, dn) for lab in labels if lab != ref_of[lab]}
    T1 = {}
    for read, x in st['T1']['by_read'].items():
        lab, lab_a = f'C ideal {read}', f'C A {read}'
        has_a = x['with_score_A'] is not None
        m1 = mark(x['adequate'], fam[lab], T1_FAMILIES, F)
        ma = mark(x['adequate'], fam[lab_a], T1_FAMILIES, F) if has_a else None
        fm = union_mark([m1, ma], F)
        rests = [(lab, 'ideal', f, fam[lab][f]) for f in T1_FAMILIES] + ([(lab_a, 'A', f, fam[lab_a][f]) for f in T1_FAMILIES] if has_a else [])
        T1[read] = dict(adequate=x['adequate'], floor_mark=fm, floor_mark_by_path=dict(ideal=m1, A=ma) if has_a else dict(ideal=m1),
                        quote=quote_rows(rests, dn[j]) if fm else [], families=fam[lab], families_with_score_A=fam[lab_a] if has_a else None)
    out = dict(decision_offset=dn[j], T1=T1, T1_summaries=t1_summaries(st, T1, cfg))
    if 'T3' in st:
        T3 = {}
        for path, x in st['T3'].items():
            by = {}
            for lab, y in x['by_cell'].items():
                flags = dict(removal_unaffected=bool(y['age_ok']), no_trimming_needed=bool(y['single_chip_ok']),
                             no_trimming_needed_as_written=bool(y['single_chip_ok'] and y['age_ok']))
                by[lab] = dict(flags, families=fam[lab])
                for k, fams in T3_FAMILIES.items():
                    mk = mark(flags[k], fam[lab], fams, F)
                    by[lab][f'{k}_floor_mark'] = mk
                    by[lab][f'{k}_quote'] = quote_rows([(lab, path_of[lab], f, fam[lab][f]) for f in fams], dn[j]) if mk else []
            summ = {}
            # the label as the plan text reads it ("in addition" to removal unaffected); the paper quotes it (wording_T3)
            def largest(kind, levels, ok):
                best = 0.0
                for v in levels:
                    if ok(by[f'M {path} {kind} {v:g}']):
                        best = v
                    else:
                        break
                return best
            as_written = {unit: largest(kind, cfg['parts']['M'][lv], lambda z: z['no_trimming_needed_as_written'])
                          for kind, lv, unit in (('off', 'col_off_steps', 'offset_steps'), ('gain', 'col_gain_sd', 'gain_sd'))}
            for name, key, ups in (('removal_unaffected_up_to', 'removal_unaffected', x['removal_unaffected_up_to']),
                                   ('no_trimming_needed_up_to', 'no_trimming_needed', x['no_trimming_needed_up_to']),
                                   ('no_trimming_needed_up_to_as_written', 'no_trimming_needed_as_written', as_written)):
                s = {}
                for kind, levels, unit in (('off', cfg['parts']['M']['col_off_steps'], 'offset_steps'), ('gain', cfg['parts']['M']['col_gain_sd'], 'gain_sd')):
                    up = ups[unit]
                    passing = [f'M {path} {kind} {v:g}' for v in levels if v <= up and up > 0]
                    s[unit] = dict(level=up, cells=passing, floor_mark=union_mark([by[c][f'{key}_floor_mark'] for c in passing], F),
                                   quote=[q for c in passing for q in by[c][f'{key}_quote']])
                summ[name] = s
            T3[path] = dict(by_cell=by, **summ)
        out['T3'] = T3
    out['newest_S2_minus_Hs'] = {lab: newest_pair_relative(res, labels, lab, j, cfg3) for lab in labels}
    return out


def floor_report_episodes(E, R, RR, cfg, dn, j, labels, rl):
    """Relative differences, FLOOR marks and quote rows of part E: the reads (S2 with the read minus S2 with exact reads,
    two-way) and, reported, S2 - Hs on the newest session and on novel accuracy at the decision offset for every converter cell."""
    F = cfg['floor']
    lvl = float(F['level_pct'])
    out = dict(reads={}, converters={})
    w = lambda lab, m: RR[m][:, :, rl.index(lab), POL.index('S2'), :] * 100          # noqa: E731
    lev = {m: [float(e9s.two_way(w('S ideal', m)[:, :, jj])['mean']) for jj in range(len(dn))] for m in MET4}
    for lab in rl[1:]:
        tests = []
        for m in MET4:
            for jj in range(len(dn)):
                st = e9s.two_way((w(lab, m) - w('S ideal', m))[:, :, jj])
                c = lev[m][jj]
                tests.append(dict(metric=m, offset=dn[jj], difference_pp={k: st[k] for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')},
                                  control_pct=c, relative=relative(st, c), floor=is_floor(c, lvl)))
        lowest = {m: min(v) for m, v in lev.items()}
        fm = sorted(m for m, v in lowest.items() if is_floor(v, lvl))
        passed = E[lab]['intervals_inside'] == E[lab]['of']
        fam = dict(tests=tests, control_lowest_pct=lowest, floor_metrics=fm)
        mk = dict(text=F['mark'], metrics=fm) if passed and fm else None
        out['reads'][lab] = dict(all_intervals_inside=bool(passed), tests=tests, control_lowest_pct=lowest, floor_mark=mk,
                                 quote=quote_rows([(lab, 'ideal', 'S2_accuracy', fam)], dn[j]) if mk else [])
    v = lambda lab, p, m: R[m][:, :, labels.index(lab), POL.index(p), j] * 100          # noqa: E731
    for lab in labels:
        x = {}
        for m in REL_METRICS:
            st = e9s.two_way(v(lab, 'S2', m) - v(lab, 'Hs', m))
            c = float(e9s.two_way(v(lab, 'Hs', m))['mean'])
            x[m] = dict(difference_pp={k: st[k] for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}, control_pct=c, relative=relative(st, c),
                        floor=is_floor(c, lvl))
        out['converters'][lab] = x
    return out


# ---------------------------------------------------------------- the labels of E8.1 next to those of E8.6 (quoted, never pooled)
def as_written_levels(T3_path, cfg):
    """the "no trimming needed up to" level as the T3 text reads it (single_chip_ok and age_ok at the level and every smaller
    one), from statements of e81_simulation (also those of the E8.1 result file)."""
    by = T3_path['by_cell']
    path = next(iter(by)).split()[1]
    out = {}
    for kind, lv, unit in (('off', 'col_off_steps', 'offset_steps'), ('gain', 'col_gain_sd', 'gain_sd')):
        best = 0.0
        for v in cfg['parts']['M'][lv]:
            y = by[f'M {path} {kind} {v:g}']
            if y['single_chip_ok'] and y['age_ok']:
                best = v
            else:
                break
        out[unit] = best
    return out


def e81_labels(e81_cells, e81_eps, cfg=None):
    """The labels of E8.1 (CEC features, devices 50-59) as its result files hold them (with cfg: also the T3 levels as written)."""
    out = {}
    for key, s in e81_cells['settings'].items():
        st = s['statements']
        x = dict(T1={k: bool(v['adequate']) for k, v in st['T1']['by_read'].items()},
                 T1_smallest_adequate_bits_by_noise=st['T1']['smallest_adequate_bits_by_noise'],
                 T1_gain_12=st['T1']['gain_12_read'],
                 S2_levels_S_ideal_1h={m: s['cells']['S ideal']['levels']['S2'][m] for m in MET4},
                 Hs_levels_S_ideal_1h={m: s['cells']['S ideal']['levels']['Hs'][m] for m in MET4})
        if 'T2' in st:
            x['T2'] = {k: v['outcome'] for k, v in st['T2']['by_cell'].items()}
            x['T3'] = {p: dict(removal_unaffected_up_to=v['removal_unaffected_up_to'], no_trimming_needed_up_to=v['no_trimming_needed_up_to'])
                       for p, v in st['T3'].items()}
            if cfg is not None:
                for p, v in st['T3'].items():
                    x['T3'][p]['no_trimming_needed_up_to_as_written'] = as_written_levels(v, cfg)
        out[key] = x
    out['T4'] = e81_eps['episodes']['T4']
    return out


def e81_relative(z81, e81_cells, cfg, cfg81, cfg3, dn, j):
    """E8.1's relative differences in the units of E8.6 (descriptive; no simulation): floor_report_cells on the arrays of
    e81_cells_cifar100_runs.npz with the statements of E81_cells_cifar100.json; per setting and T1 read the rows at the decision
    offset (novel and newest session) of each score path and family, and the marks the E8.6 floor level would give."""
    meta = meta_of(z81)
    out = {}
    for si, (rep, mod) in enumerate(settings_of(cfg)):
        key = setting_key(rep, mod)
        cells = m81.make_cells(cfg81, si)
        if meta['cells'].get(key) != [c['label'] for c in cells]:
            raise SystemExit(f'the cells of the E8.1 runs file are not those of make_cells ({key}): stop')
        res = {m: z81[f'{key}_{m}'] for m in METRICS}
        fr = floor_report_cells(e81_cells['settings'][key]['statements'], res, cells, cfg, cfg3, dn, j)
        rows = {}
        for read, x in fr['T1'].items():
            paths = dict(ideal=x['families']) if x['families_with_score_A'] is None else dict(ideal=x['families'], A=x['families_with_score_A'])
            rows[read] = dict(descriptive_floor_mark=x['floor_mark'],
                              rows={p: {f: {r['metric']: r for r in fams[f]['tests'] if r['offset'] == dn[j] and r['metric'] in REL_METRICS}
                                        for f in T1_FAMILIES} for p, fams in paths.items()})
        out[key] = rows
    return out


def side_by_side_cells(st86, fr86, key, L81, R81=None):
    a = L81.get(key)
    if a is None:
        return None
    t1 = {r: dict(E81_CEC=a['T1'].get(r), E86_CFSCIL=bool(x['adequate']), E86_floor_mark=fr86['T1'][r]['floor_mark'])
          for r, x in st86['T1']['by_read'].items()}
    out = dict(T1=t1, T1_smallest_adequate_bits_by_noise=dict(E81_CEC=a['T1_smallest_adequate_bits_by_noise'],
                                                              E86_CFSCIL=st86['T1']['smallest_adequate_bits_by_noise'],
                                                              E86_floor_marks={n: v['floor_mark'] for n, v in
                                                                               fr86['T1_summaries']['smallest_adequate_bits_by_noise'].items()}),
               T1_gain_12=dict(E81_CEC=a['T1_gain_12'], E86_CFSCIL=st86['T1']['gain_12_read'], E86_floor_marks=fr86['T1_summaries']['gain_12_read']),
               E81_control_levels_S_ideal_1h=dict(S2=a['S2_levels_S_ideal_1h'], Hs=a['Hs_levels_S_ideal_1h']))
    if R81 is not None and key in R81:
        out['T1_relative_at_decision'] = {r: dict(E81_CEC=R81[key][r]['rows'], E81_CEC_descriptive_floor_mark=R81[key][r]['descriptive_floor_mark'],
                                                  E86_CFSCIL={p: {f: {rr['metric']: rr for rr in fams[f]['tests'] if rr['offset'] == y['quote_offset']
                                                                      and rr['metric'] in REL_METRICS} for f in T1_FAMILIES}
                                                              for p, fams in y['paths'].items()})
                                          for r, y in t1_paths(fr86).items()}
    if 'T2' in st86 and 'T2' in a:
        out['T2'] = {k: dict(E81_CEC=a['T2'].get(k), E86_CFSCIL=v['outcome']) for k, v in st86['T2']['by_cell'].items()}
        out['T3'] = {p: dict(E81_CEC=a['T3'].get(p), E86_CFSCIL=dict(removal_unaffected_up_to=v['removal_unaffected_up_to'],
                                                                      no_trimming_needed_up_to=v['no_trimming_needed_up_to'],
                                                                      no_trimming_needed_up_to_as_written={
                                                                          u: fr86['T3'][p]['no_trimming_needed_up_to_as_written'][u]['level']
                                                                          for u in ('offset_steps', 'gain_sd')}))
                     for p, v in st86['T3'].items()}
    return out


def t1_paths(fr):
    """per T1 read the families by score path and the decision offset name (for the side by side)."""
    out = {}
    for r, x in fr['T1'].items():
        paths = dict(ideal=x['families']) if x['families_with_score_A'] is None else dict(ideal=x['families'], A=x['families_with_score_A'])
        out[r] = dict(paths=paths, quote_offset=fr['decision_offset'])
    return out


# ---------------------------------------------------------------- regressions (before any new number)
def regression_e8(cec, z8, cfg, cfg8, model_of, wt, dts, seeds):
    """R1: four cells of E8 through the engine of E8.1 on the CEC features, as e81_simulation does it."""
    m8 = meta_of(z8)
    C = cfg['common']
    tasks = {rep: e33s.build_task_general(cec, rep, 60, 5) for rep, _ in settings_of(cfg)}
    in_std = {rep: e8m.input_range(cec, rep) / 3.0 for rep in tasks}
    cells = [dict(label='S ideal', score='ideal', cal='exact'), dict(label='S A', score='A', cal='exact'),
             dict(label='S B', score='B', cal='exact'), dict(label='C ideal dev_8_0.5', score='ideal', cal='dev_8_0.5')]
    out = {}
    if not all(s in m8.get('seeds', []) for s in seeds) or not all(c['label'] in m8.get('cells', []) for c in cells):
        return {'R1 meta': dict(ok=False, mismatching=['meta'])}
    for rep, mod in settings_of(cfg):
        r, ge = s81.simulate_periph81(tasks[rep], model_of(mod), seeds, wt, dts, cells, n_streams=cfg8['common']['n_streams'], in_std=in_std[rep])
        idx = [m8['cells'].index(c['label']) for c in cells]
        rows = [m8['seeds'].index(s) for s in seeds]
        bad = [m for m in METRICS if not np.array_equal(r[m], z8[f'{rep}_{mod}_{m}'][rows][:, idx])]
        if not np.array_equal(ge, z8[f'{rep}_{mod}_gain_err'][rows][:, idx]):
            bad.append('gain_err')
        out[f'R1 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, seeds=list(seeds), cells=[c['label'] for c in cells])
    return out


def regression_e81(cec, z81, cfg, cfg81, model_of, wt, dts, seeds, cells_by_setting):
    """R2: cells of E8.1 (new paths of e81_sim: matched input range, column mismatch, calibration reads) on the CEC
    features against the E8.1 runs file: every metric, the single noise streams and the gain errors."""
    m81_ = meta_of(z81)
    tasks = {rep: e33s.build_task_general(cec, rep, 60, 5) for rep, _ in settings_of(cfg)}
    in_std = {rep: e8m.input_range(cec, rep) / 3.0 for rep in tasks}
    out = {}
    if not all(s in m81_.get('seeds', []) for s in seeds):
        return {'R2 meta': dict(ok=False, mismatching=['meta'])}
    for si, (rep, mod) in enumerate(settings_of(cfg)):
        key = setting_key(rep, mod)
        allc = {c['label']: c for c in m81.make_cells(cfg81, si)}
        want = cells_by_setting.get(key, [])
        if not want:
            continue
        if any(lab not in allc or lab not in m81_['cells'].get(key, []) for lab in want):
            out[f'R2 {rep} {mod}'] = dict(ok=False, mismatching=['cells'])
            continue
        r, ge = s81.simulate_periph81(tasks[rep], model_of(mod), seeds, wt, dts, [allc[lab] for lab in want],
                                      n_streams=cfg81['common']['n_streams'], in_std=in_std[rep])
        idx = [m81_['cells'][key].index(lab) for lab in want]
        rows = [m81_['seeds'].index(s) for s in seeds]
        bad = [m for m in METRICS + ['per_stream'] if not np.array_equal(r[m], z81[f'{key}_{m}'][rows][:, idx], equal_nan=True)]
        if not np.array_equal(ge, z81[f'{key}_gain_err'][rows][:, idx], equal_nan=True):
            bad.append('gain_err')
        out[f'R2 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, seeds=list(seeds), cells=want)
    return out


def against_e36_layout(r, ref, key, rows, P36, episode=None):
    """The 7 policies and 6 metrics of an E8.1 engine result r (one cell) against arrays of the e36_sim layout
    ([seed, read model, policy, offset]; newest = acc_sess[..., -1]; read model IND); episode: first axis of the file."""
    bad = []
    for pi, p in enumerate(POL):
        for m in METRICS:
            src = ref[f'{key}_acc_sess'] if m == 'newest' else ref[f'{key}_{m}']
            if episode is not None:
                src = src[episode]
            old = src[rows][:, IND, P36.index(p), :, -1] if m == 'newest' else src[rows][:, IND, P36.index(p), :]
            if not np.array_equal(r[m][:, 0, pi, :], old):
                bad.append(f'{p}/{m}')
    return bad


IDEAL = dict(label='S ideal', score='ideal', cal='exact')


def regression_e35(tasks, in_std, z35, cfg, model_of, wt, dts, seeds, expect):
    """R3: the ideal cell on the C-FSCIL standard split through the engine of E8.1 equals the E3.5 arrays. tasks and in_std
    are the objects of the run itself (built once in main)."""
    m = meta_of(z35)
    if not all(m.get(k) == v for k, v in expect.items()) or not all(s in m.get('seeds', []) for s in seeds):
        return {'R3 meta': dict(ok=False, mismatching=['meta'])}
    rows = [m['seeds'].index(s) for s in seeds]
    out = {}
    for rep, mod in settings_of(cfg):
        r, _ = s81.simulate_periph81(tasks[rep], model_of(mod), seeds, wt, dts, [IDEAL], n_streams=1, in_std=in_std[rep])
        bad = against_e36_layout(r, z35, setting_key(rep, mod), rows, m['policies'])
        out[f'R3 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, seeds=list(seeds))
    return out


def regression_e351(feat, novel, in_std, z351, cfg, model_of, wt, dts, episode, seeds, expect, base_seed):
    """R4: the ideal cell on one random episode of the C-FSCIL features (E9 builder, novel-class features of E3.5.1)
    through the engine of E8.1 equals the E3.5.1 arrays at (episode, rows of seeds); the draws equal the recorded ones."""
    m = meta_of(z351)
    if (not all(m.get(k) == v for k, v in expect.items()) or not all(s in m.get('seeds', []) for s in seeds)
            or m.get('episode_base_seed') != base_seed or not 0 < episode < len(m.get('draws', []))):
        return {'R4 meta': dict(ok=False, mismatching=['meta'])}
    rows = [m['seeds'].index(s) for s in seeds]
    out = {}
    for rep, mod in settings_of(cfg):
        task, rec = episode_task(feat, novel, episode, base_seed, rep)
        r, _ = s81.simulate_periph81(task, model_of(mod), seeds, wt, dts, [IDEAL], n_streams=1, in_std=in_std[rep])
        bad = against_e36_layout(r, z351, setting_key(rep, mod), rows, m['policies'], episode=episode)
        d = m['draws'][episode]
        if rec['order'] != d['order'] or rec['support_index'] != d['support_index']:
            bad.append('draws')
        out[f'R4 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, episode=episode, seeds=list(seeds))
    return out


def check_draws(novel, meta351, base_seed, episodes):
    """D: class order and support images of every random episode equal the draws recorded with the E3.5.1 arrays."""
    bad = []
    rec = meta351.get('draws', [])
    for e in episodes:
        order, rows = e9s.draw_episode(e, base_seed, novel['novel_train_labels'])
        if e >= len(rec) or [int(c) for c in order] != rec[e].get('order') or novel['novel_train_index'][rows].tolist() != rec[e].get('support_index'):
            bad.append(int(e))
    return dict(ok=bool(not bad and len(episodes) > 0 and meta351.get('episode_base_seed') == base_seed),
                episodes=[int(episodes[0]), int(episodes[-1])] if len(episodes) else [], mismatching=bad)


def run_regressions(cfg, cfgs, P, test, feat, novel, cec, model_of, wt, dts, episodes, tasks, in_std):
    """R1-R4 and D. tasks, in_std: the class vectors of the standard split and the input sd of the run (the same objects)."""
    G = cfg['regression']
    T = G['code_tests'] if test else None
    base_seed = int(cfg['common']['episode_base_seed'])
    z8, z81, z35, z351 = (np.load(P[k], allow_pickle=False) for k in ('e8_runs', 'e81_runs', 'e35_runs', 'e351_runs'))
    s1 = [int(x) for x in (T['R1_seeds'] if test else cfg['common']['seeds_regression'])]
    s2 = [int(x) for x in (T['R2_seeds'] if test else G['R2']['seeds'])]
    s3 = [int(x) for x in (T['R3_seeds'] if test else G['R3']['seeds'])]
    e4, s4 = (int(T['R4_episode']), [int(x) for x in T['R4_seeds']]) if test else (int(G['R4']['episode']), [int(x) for x in G['R4']['seeds']])
    fs = cfg['features_sha256']
    x35 = dict(features_sha256=arrays_sha256(feat)) if test else dict(config_sha256=cfg['depends_on']['configs']['e35']['canonical_sha256'],
                                                                      features_sha256=fs['cifar100_cfscil'])
    x351 = dict(features_sha256=arrays_sha256(feat), novel_features_sha256=arrays_sha256(novel)) if test else dict(
        config_sha256=cfg['depends_on']['configs']['e351']['canonical_sha256'], features_sha256=fs['cifar100_cfscil'],
        novel_features_sha256=fs['cifar100_cfscil_novel_train'])
    reg = regression_e8(cec, z8, cfg, cfgs['e8'], model_of, wt, dts, s1)
    reg.update(regression_e81(cec, z81, cfg, cfgs['e81'], model_of, wt, dts, s2, G['R2']['cells']))
    reg.update(regression_e35(tasks, in_std, z35, cfg, model_of, wt, dts, s3, x35))
    reg.update(regression_e351(feat, novel, in_std, z351, cfg, model_of, wt, dts, e4, s4, x351, base_seed))
    reg['D draws'] = check_draws(novel, meta_of(z351), base_seed, episodes)
    return reg


def regressions_text(reg):
    return 'regression: ' + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items())


# ---------------------------------------------------------------- text
def f2(s, lo='lo90', hi='hi90', d=2):
    return 'n/a' if s is None else f"{s['mean']:+.{d}f} [{s[lo]:+.{d}f}, {s[hi]:+.{d}f}]"


def rel_text(row):
    r = row['relative']
    if r is None:
        return f"{f2(row['difference_pp'])} pp on a control of {row['control_pct']:.2f} % (control 0)"
    return (f"{f2(row['difference_pp'])} pp on a control of {row['control_pct']:.2f} % = {r['mean']:+.1f} % [{r['lo90']:+.1f}, {r['hi90']:+.1f}] "
            f"(95 % [{r['lo95']:+.1f}, {r['hi95']:+.1f}]) of the control, +-1 pp = {r['margin_pct']:.1f} %")


def at(rows, metric, name):
    return next(r for r in rows if r['metric'] == metric and r['offset'] == name)


def mark_text(mk):
    return f" [{mk['text']}: {', '.join(mk['metrics'])}]" if mk else ''


def quote_text(q, indent='        '):
    """the quote rows of a marked label, one line per (cell, score path, family, metric)."""
    L = []
    for r in q:
        lg = r['largest']
        L.append(f"{indent}quote {r['cell']} | path {r['score_path']} | {r['family']} | {r['metric']}: at {r['at_decision']['offset']} "
                 + rel_text(r['at_decision']) + (f" | largest |relative| at {lg['offset']}: " + rel_text(lg) if lg else ' | largest: n/a (control 0)'))
    return L


def reads_text(E, fr, rl, dn, j):
    """the lines of the T4 reads of part E: intervals inside, FLOOR mark, relative differences at the decision offset, quote rows."""
    L = []
    for k in rl[1:]:
        x = fr['reads'][k]
        L.append(f"  {k:22s} S2 with the read minus S2 with exact reads: intervals inside +-1 pp {E[k]['intervals_inside']} of {E[k]['of']}{mark_text(x['floor_mark'])}"
                 f"\n      at {dn[j]}: newest " + rel_text(at(x['tests'], 'newest', dn[j])) + '; novel ' + rel_text(at(x['tests'], 'acc_novel', dn[j])))
        L += quote_text(x['quote'], '      ')
    return L


def floor_text_cells(fr, st, dn, j):
    L = ['  relative differences at ' + dn[j] + ' (S2 with the read minus S2 with exact reads; 90 % interval of the label), FLOOR marks and the '
         'quote rows of every marked label (floor.wording):']
    for read, x in fr['T1'].items():
        f = x['families']['S2_accuracy']['tests']
        L.append(f"    T1 {read:18s} {'ADEQUATE' if x['adequate'] else 'NOT ADEQUATE'}{mark_text(x['floor_mark'])} | newest "
                 + rel_text(at(f, 'newest', dn[j])) + ' | novel ' + rel_text(at(f, 'acc_novel', dn[j])))
        L += quote_text(x['quote'])
    s1 = fr['T1_summaries']
    L.append('    T1 smallest adequate bits by noise: ' + '; '.join(f"noise {n}: {v['bits']}{mark_text(v['floor_mark'])} (reads {', '.join(v['reads']) or 'none'})"
                                                            for n, v in s1['smallest_adequate_bits_by_noise'].items()))
    g = s1['gain_12_read']
    L.append(f"    T1 inference converter behind a gain of 12 ({g['without_offset']['read']}): {'ADEQUATE' if g['without_offset']['adequate'] else 'NOT ADEQUATE'}"
             f"{mark_text(g['without_offset']['floor_mark'])}; with offset " + ', '.join(f"{k} {'ADEQUATE' if v['adequate'] else 'NOT ADEQUATE'}{mark_text(v['floor_mark'])}"
                                                                                       for k, v in g['with_offset'].items()))
    for p, x in fr.get('T3', {}).items():
        for name, title in (('no_trimming_needed_up_to_as_written', 'no trimming needed up to (as the T3 text reads it; quoted)'),
                            ('no_trimming_needed_up_to', 'no trimming needed up to (frozen code of E8.1)'),
                            ('removal_unaffected_up_to', 'removal unaffected up to')):
            s = x[name]
            L.append(f"    T3 {p}: {title}: offset {s['offset_steps']['level']:g}{mark_text(s['offset_steps']['floor_mark'])}, gain "
                     f"{s['gain_sd']['level']:g}{mark_text(s['gain_sd']['floor_mark'])}")
            for unit in ('offset_steps', 'gain_sd'):
                L += quote_text(s[unit]['quote'])
    n = fr['newest_S2_minus_Hs']
    L.append('    newest session, S2 - Hs in the same cell at ' + dn[j] + ': ' + '; '.join(
        f"{k} {x['difference_pp']['mean']:+.2f} pp on {x['control_pct']:.2f} %" + (f" = {x['relative']['mean']:+.1f} %" if x['relative'] else '')
        for k, x in n.items() if k.startswith('S ') or k.startswith('R ')))
    return '\n'.join(L)


def side_text(sb):
    if sb is None:
        return '  next to E8.1: no E8.1 setting of this name'
    t1 = sb['T1']
    sm = sb['T1_smallest_adequate_bits_by_noise']
    L = ['  next to E8.1 (CEC features, devices 50-59; quoted, not pooled, not tested against each other):',
         '    T1 ADEQUATE (E8.1 CEC / E8.6 C-FSCIL): ' + ', '.join(f"{r} {'Y' if x['E81_CEC'] else 'N'}/{'Y' if x['E86_CFSCIL'] else 'N'}"
                                                         + ('*' if x['E86_floor_mark'] else '') for r, x in t1.items()) + '   (* FLOOR mark)',
         f"    T1 smallest adequate bits by noise: E8.1 {sm['E81_CEC']}, E8.6 {sm['E86_CFSCIL']}"
         + ''.join(f" [{n}{mark_text(v)}]" for n, v in sm['E86_floor_marks'].items() if v),
         f"    E8.1 control levels of S ideal at 1 h (%): S2 {sb['E81_control_levels_S_ideal_1h']['S2']}, Hs {sb['E81_control_levels_S_ideal_1h']['Hs']}"]
    for r, x in sb.get('T1_relative_at_decision', {}).items():
        def one(rows):
            return '; '.join(f"{p} {f} {m} {rr['relative']['mean']:+.1f} %" if rr['relative'] else f"{p} {f} {m} n/a"
                             for p, fams in rows.items() for f, ms in fams.items() for m, rr in ms.items())
        L.append(f"    T1 {r} relative at the decision offset (% of the control): E8.1 {one(x['E81_CEC'])} | E8.6 {one(x['E86_CFSCIL'])}")
    if 'T2' in sb:
        L.append('    T2: ' + '; '.join(f"{k[2:]} {x['E81_CEC']} / {x['E86_CFSCIL']}" for k, x in sb['T2'].items()))
        for p, x in sb['T3'].items():
            L.append(f"    T3 {p}: E8.1 {x['E81_CEC']} | E8.6 {x['E86_CFSCIL']}")
    return '\n'.join(L)


# ---------------------------------------------------------------- the aggregate sentence (wording_aggregate), from the two records
def aggregate(rec_cells, rec_eps, L81, cfg):
    """the comparison that decides the aggregate sentence (wording_aggregate): the labels the paper quotes, on the primary
    setting, against E8.1 on CEC: T1 of the paper's read, the smallest adequate bits by noise, T2 of every cell that counts
    (counts true; the clipping cell is descriptive), the T3 levels (removal unaffected, no trimming needed by the frozen code
    and as written, both paths) and T4 (converters and reads). The names must be those of wording_aggregate.labels.
    A T4 label NOT EVALUATED on C-FSCIL is listed as such (not_evaluated), not as a differing periphery label; the sentence
    needs every label the same and none NOT EVALUATED. Returns the items with both labels, the lists and the sentence, and
    the FLOOR marks and quote rows of the compared E8.6 labels."""
    A = cfg['wording_aggregate']
    key = setting_key(*settings_of(cfg)[0])
    s, a = rec_cells['settings'][key], L81[key]
    st, fr = s['statements'], s['relative_and_floor']
    read = A['paper_read']
    items = {f'T1 {read}': (a['T1'][read], bool(st['T1']['by_read'][read]['adequate'])),
             'T1 smallest adequate bits by noise': (a['T1_smallest_adequate_bits_by_noise'], st['T1']['smallest_adequate_bits_by_noise'])}
    for k, v in st['T2']['by_cell'].items():
        if v['counts']:
            items[f'T2 {k}'] = (a['T2'].get(k), v['outcome'])
    for p, v in st['T3'].items():
        for name in ('removal_unaffected_up_to', 'no_trimming_needed_up_to', 'no_trimming_needed_up_to_as_written'):
            mine = v[name] if name in v else {u: fr['T3'][p][name][u]['level'] for u in ('offset_steps', 'gain_sd')}
            items[f'T3 {p} {name}'] = ({u: float(x) for u, x in a['T3'][p][name].items()}, {u: float(x) for u, x in mine.items()})
    T4 = rec_eps['episodes']['T4']
    for k, v in T4['by_converter'].items():
        items[f'T4 {k}'] = (L81['T4']['by_converter'].get(k), v)
    for k, v in T4['reads_all_intervals_inside'].items():
        items[f'T4 read {k}'] = (L81['T4']['reads_all_intervals_inside'].get(k), v)
    if list(items) != list(A['labels']):
        raise SystemExit(f'the compared labels are not those of wording_aggregate.labels: {list(items)}: stop')
    out = {k: dict(E81_CEC=x, E86_CFSCIL=y, same=bool(x == y)) for k, (x, y) in items.items()}
    not_evaluated = [k for k, v in out.items() if v['E86_CFSCIL'] == 'NOT EVALUATED']
    differ = [k for k, v in out.items() if not v['same'] and k not in not_evaluated]
    rd = rec_eps['episodes']['relative_and_floor']['reads']
    marks = {f'T1 {read}': fr['T1'][read]['floor_mark'],
             'T1 smallest adequate bits by noise': {n: v['floor_mark'] for n, v in fr['T1_summaries']['smallest_adequate_bits_by_noise'].items()},
             'T4 reads': {k: v['floor_mark'] for k, v in rd.items()}}
    quotes = {f'T1 {read}': fr['T1'][read]['quote'],
              'T1 smallest adequate bits by noise': {n: v['quote'] for n, v in fr['T1_summaries']['smallest_adequate_bits_by_noise'].items()},
              'T4 reads': {k: v['quote'] for k, v in rd.items()}}
    for p in fr['T3']:
        for name in ('removal_unaffected_up_to', 'no_trimming_needed_up_to', 'no_trimming_needed_up_to_as_written'):
            marks[f'T3 {p} {name}'] = {u: fr['T3'][p][name][u]['floor_mark'] for u in ('offset_steps', 'gain_sd')}
            quotes[f'T3 {p} {name}'] = {u: fr['T3'][p][name][u]['quote'] for u in ('offset_steps', 'gain_sd')}
    holds = not differ and not not_evaluated
    parts = []
    if differ:
        parts.append(A['otherwise'] + ' ' + '; '.join(differ))
    if not_evaluated:
        parts.append(A['not_evaluated'] + ' ' + '; '.join(not_evaluated))
    return dict(setting=key, n_labels=len(out), items=out, differ=differ, not_evaluated=not_evaluated, holds=holds,
                sentence=A['sentence'] if holds else None, labels_that_differ_sentence=' '.join(parts) if parts else None,
                floor_marks=marks, quote_rows=quotes)


def aggregate_main(cfg, cfg_hash, out_dir, sfx, test):
    """--part aggregate: reads the records of the cells and of the episodes (same plan, both valid) and writes the sentence."""
    paths = {p: os.path.join(out_dir, f'E86_{p}_{DATASET}{sfx}.json') for p in ('cells', 'episodes')}
    outs = [os.path.join(out_dir, f'E86_aggregate_{DATASET}{sfx}.{x}') for x in ('json', 'txt')]
    if any(os.path.exists(f) for f in outs):
        raise SystemExit('the aggregate has already been written: stop')
    missing = [p for p, f in paths.items() if not os.path.exists(f)]
    if missing:
        raise SystemExit(f'the records of {missing} are missing: stop')
    rec = {p: e3sim.load_json(f) for p, f in paths.items()}
    for p, r in rec.items():                                        # both records: plan, validity, code test
        if r.get('config_sha256') != cfg_hash or not r.get('valid') or bool(r.get('code_test')) != test:
            raise SystemExit(f'the record of {p} was not written under this plan (or is not valid): stop')
    if rec['cells']['features_sha256'] != rec['episodes']['features_sha256'] or rec['cells']['seeds'] != rec['episodes']['seeds']:
        raise SystemExit('the two records differ in features or device seeds: stop')
    P = {k: os.path.join(EXP, *cfg['depends_on']['inputs'][k]['path'].split('/')) for k in ('e81_cells_json', 'e81_episodes_json')}
    if any(file_sha256(P[k]) != cfg['depends_on']['inputs'][k]['sha256'] for k in P):
        raise SystemExit('the E8.1 result files are not those the plan pins: stop')
    L81 = e81_labels(e3sim.load_json(P['e81_cells_json']), e3sim.load_json(P['e81_episodes_json']), cfg)
    agg = aggregate(rec['cells'], rec['episodes'], L81, cfg)
    record = dict(config_sha256=cfg_hash, code_test=test, counts=not test, records_sha256={p: file_sha256(f) for p, f in paths.items()}, **agg)
    with open(outs[0], 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    L = [f'E8.6 {DATASET}, aggregate (wording_aggregate){" (SYNTHETIC FEATURES: code test, no statement counts)" if test else ""} | config {cfg_hash}',
         f"setting {agg['setting']}: {len(agg['items'])} labels compared with E8.1 (CEC, devices 50-59); differing: {', '.join(agg['differ']) or 'none'}",
         'sentence: ' + (agg['sentence'] if agg['holds'] else '(no aggregate sentence) ' + agg['labels_that_differ_sentence'])]
    if agg['not_evaluated']:
        L.append('not evaluated (quoted as wording_T4 prescribes): ' + ', '.join(agg['not_evaluated']))
    L += [f"  {k}: E8.1 {v['E81_CEC']} | E8.6 {v['E86_CFSCIL']} | {'same' if v['same'] else 'DIFFERENT'}" for k, v in agg['items'].items()]
    L.append('  FLOOR marks of the E8.6 labels compared: ' + json.dumps(agg['floor_marks']))
    for k, q in agg['quote_rows'].items():
        rows = q if isinstance(q, list) else [r for v in q.values() for r in v]
        L += [f'  {k}:'] + quote_text(rows, '    ')
    with open(outs[1], 'w', encoding='utf-8') as f:
        f.write('\n'.join(L) + '\n')
    say('\n'.join(L))
    return dict(valid=True, aggregate=agg)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--part', required=True, choices=['cells', 'episodes', 'aggregate'],
                    help='cells: parts R, M, C on the standard split; episodes: part E; aggregate: the sentence of wording_aggregate from the two records')
    ap.add_argument('--regressions_only', action='store_true', help='R1-R4 and D only (allowed while the plan is a DRAFT); writes nothing')
    ap.add_argument('--block', default=None, help='i/n: the i-th of the n blocks of the plan')
    ap.add_argument('--merge', type=int, default=None, help='n: put the n blocks together and write the outputs')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files')
    ap.add_argument('--reference', default=None, help='code test only: folder with synthetic reference files for R1-R4 and D')
    ap.add_argument('--test_episodes', type=int, default=4, help='random episodes of a code test of part E (only with --synthetic)')
    args = ap.parse_args(argv)
    if args.block and args.merge:
        raise SystemExit('give --block or --merge, not both')
    if args.regressions_only and (args.block or args.merge):
        raise SystemExit('--regressions_only runs no cell: stop')
    test = args.synthetic is not None
    if test != (args.reference is not None):
        raise SystemExit('a code test needs --synthetic and --reference; a real run takes neither: stop')
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e86_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e86_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"]}')
    dep = cfg['depends_on']
    cfgs = {}
    for name, c in dep['configs'].items():
        cfgs[name] = e3sim.load_json(os.path.join(EXP, *c['path'].split('/')))
        if e3sim.canonical_sha256(cfgs[name]) != c['canonical_sha256']:
            raise SystemExit(f"{c['path']} is not the frozen file named in e86_config.json: stop")
    cfg3, cfg36, cfg9 = cfgs['e3'], cfgs['e36'], cfgs['e9']
    code_lf = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e86_config.json (LF-normalized SHA-256): {pin}: stop')
    this_lf = code_lf['e8_periph/e86_simulation.py']
    C, C36 = cfg['common'], cfg36['common']
    if int(C['episode_base_seed']) != int(cfg9['common']['episode_base_seed']):
        raise SystemExit('the episode base seed is not that of E9: stop')
    if not test and not args.regressions_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is a DRAFT: no run on the real features (only --regressions_only): stop')
    if test and args.test_episodes < 2:
        raise SystemExit('a code test needs at least 2 random episodes: stop')
    if set(int(x) for x in C['seeds']) & (set(RETIRED_SEEDS) | set(int(x) for x in C.get('seeds_retired', []))):
        raise SystemExit('the device seeds of the plan include retired seeds: stop')
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    if not test and set(seeds) & set(int(x) for x in C['seeds_code_test']):
        raise SystemExit('the device seeds of the plan overlap the code-test seeds: stop')

    # ---------------------------------------------------------------- outputs already written? (before any heavy step)
    PE = cfg['parts']['E']
    episodes = list(range(1, args.test_episodes + 1)) if test else [int(e) for e in PE['episodes']]
    read_episodes = [int(e) for e in (cfg['regression']['code_tests']['read_episodes'] if test else PE['read_episodes'])]
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    if args.part == 'aggregate':
        if args.regressions_only or args.block or args.merge:
            raise SystemExit('the aggregate takes no --regressions_only, --block or --merge: stop')
        return aggregate_main(cfg, cfg_hash, out_dir, sfx, test)
    blocks = cfg['blocks'][args.part]
    block_file = lambda i, n: os.path.join(out_dir, f'e86_{args.part}_{DATASET}_block{i}of{n}{sfx}.npz')      # noqa: E731
    outs = [os.path.join(out_dir, f) for f in (f'e86_{args.part}_{DATASET}_runs{sfx}.npz', f'E86_{args.part}_{DATASET}{sfx}.json',
                                               f'E86_{args.part}_{DATASET}{sfx}.txt')]
    n_blocks = len(blocks) if args.part == 'cells' else int(blocks['n'])
    if not args.regressions_only:
        if any(os.path.exists(f) for f in outs):
            raise SystemExit('this run has already written its results: it is not run again: stop')
        if args.block:
            i, n = (int(x) for x in args.block.split('/'))
            if n != n_blocks or not 1 <= i <= n:
                raise SystemExit(f'--block i/n needs the {n_blocks} blocks of the plan (1 <= i <= {n_blocks}): stop')
            if os.path.exists(block_file(i, n)):
                raise SystemExit(f'block {i} of {n} has already written its results: it is not run again: stop')
        if args.merge and args.merge != n_blocks:
            raise SystemExit(f'--merge needs the {n_blocks} blocks of the plan: stop')
        pat = re.compile(rf'e86_{args.part}_{DATASET}_block\d+of\d+{sfx}\.npz$')
        if not args.block and not args.merge and os.path.isdir(out_dir) and any(pat.match(f) for f in os.listdir(out_dir)):
            raise SystemExit('block files of this part exist: the part is completed by --merge, not by one call: stop')
    P = input_paths(cfg, args)

    # ---------------------------------------------------------------- features
    feat, novel, cec = load_arrays(P['feat']), load_arrays(P['novel']), load_arrays(P['cec'])
    hashes = dict(cifar100_cfscil=arrays_sha256(feat), cifar100_cfscil_novel_train=arrays_sha256(novel), cifar100_cec=arrays_sha256(cec))
    why = check_feature_hashes(hashes, cfg, test)
    if why:
        raise SystemExit(why + ': stop')
    bad = check_result_files(cfg, P, test)
    if bad:
        raise SystemExit(f'the published result files are not those the plan pins: {bad}: stop')
    shp = cfg['standard_features_shapes']
    bad = [k for k, v in shp.items() if k not in feat or list(feat[k].shape) != list(v)]
    if bad or list(novel['novel_train_feats'].shape) != list(cfg['novel_features_shape']):
        raise SystemExit(f'the C-FSCIL features do not have the shapes of the plan: {bad or "novel"}: stop')
    say(f"C-FSCIL features {hashes['cifar100_cfscil'][:16]}..., novel-class training features {hashes['cifar100_cfscil_novel_train'][:16]}..., "
        f"CEC features (regressions R1, R2) {hashes['cifar100_cec'][:16]}...")
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfgs['e36']['runs']['T']['write_days']]
    model_of = lambda name: e3s.make_model(name, C36['device_params'][name])      # noqa: E731
    base_seed = int(C['episode_base_seed'])
    record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, features_sha256=hashes, dataset=DATASET, backbone='cfscil',
                  part=args.part, code_test=test, seeds=seeds)
    settings = settings_of(cfg)
    tasks = standard_tasks(feat, settings)          # the same objects in R3 and in the run
    in_std = input_sd(feat, settings)               # the same object in R3, R4 and the run

    # ---------------------------------------------------------------- regressions R1-R4 and D (before any new number)
    t0 = time.time()
    reg = run_regressions(cfg, cfgs, P, test, feat, novel, cec, model_of, wt, dts, episodes, tasks, in_std)
    say(regressions_text(reg) + f' ({time.time() - t0:.0f} s)')
    record['regression'] = reg
    if not all(v['ok'] for v in reg.values()):
        raise SystemExit('regression check failed: ' + ', '.join(k for k, v in reg.items() if not v['ok']) + ': stop. No new number was written.')
    if args.regressions_only:
        say(f'\nregressions only: all checks IDENTICAL; nothing was written ({time.time() - t_all:.0f} s).')
        return dict(valid=True, regression=reg)

    # ---------------------------------------------------------------- the cells (blocks of the plan) or the episodes
    os.makedirs(out_dir, exist_ok=True)
    record['input_sd'] = in_std
    record['input_sd_times_3_equals_range'] = {rep: bool(3.0 * in_std[rep] == e8m.input_range(feat, rep)) for rep in in_std}
    ident = dict(config_sha256=cfg_hash, features_sha256=hashes, seeds=seeds, part=args.part, driver_sha256_lf=this_lf, code_test=test,
                 episodes=episodes if args.part == 'episodes' else None)
    if args.part == 'cells':
        if args.block:
            blk = blocks[i - 1]
            cells_of = block_cells(cfg, blk)
            say(f"block {i} of {n}: {blk['setting']}, parts {'+'.join(blk['parts'])} ({sum(len(v) for v in cells_of.values())} cells); device seeds {seeds[0]}-{seeds[-1]}")
            t0 = time.time()
            arrays, times = run_cells(tasks, cells_of, settings, model_of, seeds, wt, dts, C['n_streams'], in_std, say)
            meta = dict(ident, block=[i, n], cells={k: [c['label'] for c in v] for k, v in cells_of.items()}, wall_time_s=time.time() - t0,
                        setting_time_s=times, regression=reg)
            np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(meta)), **arrays)
            say(f'block {i} of {n} written ({time.time() - t_all:.0f} s)')
            return dict(valid=True, block=[i, n])
        if args.merge:
            parts, walls, times = [], [], {}
            for bi in range(1, n_blocks + 1):
                if not os.path.exists(block_file(bi, n_blocks)):
                    raise SystemExit(f'block {bi} of {n_blocks} is missing: stop')
                z = load_arrays(block_file(bi, n_blocks))
                mz = json.loads(str(z.pop('meta_json')))
                if any(mz.get(k) != v for k, v in e3sim.jsonable(ident).items()) or mz.get('block') != [bi, n_blocks]:
                    raise SystemExit(f'block {bi} was not written under this plan, features, device seeds, part and driver: stop')
                want = {k: [c['label'] for c in v] for k, v in block_cells(cfg, blocks[bi - 1]).items()}
                if mz.get('cells') != want:
                    raise SystemExit(f'block {bi} does not hold the cells the plan gives it: stop')
                parts.append((blocks[bi - 1], z, mz['cells']))
                walls.append(mz['wall_time_s'])
                for k, v in mz['setting_time_s'].items():
                    times[k] = times.get(k, 0.0) + v
            arrays = merge_cell_blocks(cfg, parts)
            record['run_in_blocks'] = dict(n=n_blocks, wall_time_s=walls, block_files_sha256=[file_sha256(block_file(bi, n_blocks)) for bi in range(1, n_blocks + 1)])
            say(f'merged {n_blocks} blocks of cells')
        else:
            cells_of = {setting_key(rep, mod): m81.make_cells(cfg, si) for si, (rep, mod) in enumerate(settings)}
            arrays, times = run_cells(tasks, cells_of, settings, model_of, seeds, wt, dts, C['n_streams'], in_std, say)
        record['setting_time_s'] = times
        j81 = e3sim.load_json(P['e81_cells_json'])
        L81 = e81_labels(j81, e3sim.load_json(P['e81_episodes_json']), cfg)
        p81 = os.path.join(EXP, *cfg['depends_on']['inputs']['e81_runs']['path'].split('/'))      # the published E8.1 arrays (also in a code test)
        if file_sha256(p81) != cfg['depends_on']['inputs']['e81_runs']['sha256']:
            raise SystemExit('the E8.1 runs file is not the one the plan pins: stop')
        with np.load(p81, allow_pickle=False) as z81:
            R81 = e81_relative(z81, j81, cfg, cfgs['e81'], cfg3, dn, j_dec)
        text = [f'E8.6 {DATASET}, C-FSCIL backbone, cells{" (SYNTHETIC FEATURES: code test, no statements count)" if test else ""} | config {cfg_hash}',
                f'Device seeds {seeds[0]}-{seeds[-1]}; intervals over the devices; standard split.', regressions_text(reg), '']
        settings_out = {}
        for si_, (rep, mod) in enumerate(settings):
            key = setting_key(rep, mod)
            cells = m81.make_cells(cfg, si_)
            res, ge = setting_res(arrays, key)
            D = e8m.describe(res, ge, cells, cfg3, dn, j_dec)
            sr = m81.realization_spread(res, cells, j_dec)
            st = m81.statements(D, res, cells, cfg, cfg3, j_dec)
            st['counts'] = bool(si_ == 0 and not test)
            fr = floor_report_cells(st, res, cells, cfg, cfg3, dn, j_dec)
            sb = side_by_side_cells(st, fr, key, L81, R81)
            settings_out[key] = dict(representation=rep, device_model=mod, primary=si_ == 0, cell_labels=[c['label'] for c in cells], cells=D,
                                     single_realizations=sr, weights_in_8_bit_steps=m81.weights_in_steps(tasks[rep]),
                                     inputs_clipped_fraction={f'{k:g}': float((np.abs(tasks[rep]['Q']) > k * in_std[rep]).mean())
                                                              for k in [3] + list(cfg['parts']['R']['in_k'])},
                                     statements=st, relative_and_floor=fr, next_to_E81=sb)
            text.append(e8m.text_block(f'[{rep} + {mod}]', D, dn[j_dec]))
            text.append('  single noise streams, S2 with the read minus S2 with exact reads at ' + dn[j_dec] + ' (newest session: share beyond +-1 pp, min, max | base min, max):\n'
                        + '\n'.join(f"    {k:26s} {x['newest_beyond_1pp'] * 100:5.1f} %  {x['newest_min']:+6.2f} {x['newest_max']:+6.2f} | {x['base_min']:+6.2f} {x['base_max']:+6.2f}"
                                    for k, x in sr.items()))
            text.append(m81.statement_text(st, si_ == 0 and not test))
            text.append(floor_text_cells(fr, st, dn, j_dec))
            text.append(side_text(sb))
        record['settings'] = settings_out
        meta = dict(dataset=DATASET, backbone='cfscil', part='cells', policies=POL, metrics=METRICS, dt_names=dn, seeds=seeds, config_sha256=cfg_hash,
                    features_sha256=hashes, cells={k: v['cell_labels'] for k, v in settings_out.items()},
                    keys='<repr>_<model>_<metric>[seed, cell, policy, offset]; _per_stream[seed, cell, stream, offset, (all, base, newest)]; '
                         '_clip[cell, (clipped, total)]; _gain_err[seed, cell, offset, session]')
    else:
        rep, mod = PE['representation'], PE['device_model']
        model = model_of(mod)
        if args.block:
            eps = [int(e) for e in np.array_split(np.array(episodes), n)[i - 1]]
            say(f'block {i} of {n}: episodes {eps[0]}-{eps[-1]}; device seeds {seeds[0]}-{seeds[-1]}')
            t0 = time.time()
            R, RR, draws = simulate_episodes(feat, novel, eps, cfg, model, seeds, wt, dts, in_std[rep], base_seed, read_episodes, say)
            meta = dict(ident, block=[i, n], block_episodes=eps, block_read_episodes=[e for e in eps if e in read_episodes], draws=draws,
                        wall_time_s=time.time() - t0, regression=reg)
            arr = {f'E_{m}': R[m] for m in METRICS}
            arr.update({f'Eread_{m}': RR[m] for m in METRICS})
            np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(meta)), **arr)
            say(f'block {i} of {n} written ({time.time() - t_all:.0f} s)')
            return dict(valid=True, block=[i, n])
        if args.merge:
            zs, metas = [], []
            for bi in range(1, n_blocks + 1):
                if not os.path.exists(block_file(bi, n_blocks)):
                    raise SystemExit(f'block {bi} of {n_blocks} is missing: stop')
                z = load_arrays(block_file(bi, n_blocks))
                mz = json.loads(str(z.pop('meta_json')))
                if any(mz.get(k) != v for k, v in e3sim.jsonable(ident).items()) or mz.get('block') != [bi, n_blocks]:
                    raise SystemExit(f'block {bi} was not written under this plan, features, device seeds, part and driver: stop')
                zs.append(z)
                metas.append(mz)
            if [e for mz in metas for e in mz['block_episodes']] != episodes or [e for mz in metas for e in mz['block_read_episodes']] != read_episodes:
                raise SystemExit('the blocks do not cover the episodes of the plan in order: stop')
            R = {m: np.concatenate([z[f'E_{m}'] for z in zs]) for m in METRICS}
            RR = {m: np.concatenate([z[f'Eread_{m}'] for z in zs]) for m in METRICS}
            draws = [d for mz in metas for d in mz['draws']]
            record['run_in_blocks'] = dict(n=n_blocks, episodes=[mz['block_episodes'] for mz in metas], wall_time_s=[mz['wall_time_s'] for mz in metas],
                                           block_files_sha256=[file_sha256(block_file(bi, n_blocks)) for bi in range(1, n_blocks + 1)])
            say(f'merged {n_blocks} blocks of episodes')
        else:
            R, RR, draws = simulate_episodes(feat, novel, episodes, cfg, model, seeds, wt, dts, in_std[rep], base_seed, read_episodes, say)
        if [d['order'] for d in draws] != [meta_of(np.load(P['e351_runs'], allow_pickle=False))['draws'][e]['order'] for e in episodes]:
            raise SystemExit('the episodes simulated are not the recorded draws: stop')
        E, T4, lab_e, lab_r = evaluate_episodes(R, RR, cfg, cfg3, dn, j_dec)
        fr = floor_report_episodes(E, R, RR, cfg, dn, j_dec, lab_e, lab_r)
        L81 = e81_labels(e3sim.load_json(P['e81_cells_json']), e3sim.load_json(P['e81_episodes_json']), cfg)
        sb = dict(T4=dict(E81_CEC=L81['T4'], E86_CFSCIL=T4))
        record['episodes'] = dict(cells=E, labels=lab_e, read_labels=lab_r, T4=T4, counts=not test, relative_and_floor=fr, next_to_E81=sb)
        L = [f'E8.6 {DATASET}, C-FSCIL backbone, episodes{" (SYNTHETIC FEATURES: code test, no statements count)" if test else ""} | config {cfg_hash}',
             regressions_text(reg), '',
             f"[E] {rep} + {mod}, random episodes {episodes[0]}-{episodes[-1]} of E9 / E3.5.1 (reads: {read_episodes[0]}-{read_episodes[-1]}), device seeds "
             f"{seeds[0]}-{seeds[-1]}, {PE['n_streams']} noise stream, two-way intervals over episodes and devices"]
        for k in lab_e:
            b, nw = E[k]['bias'], E[k]['newest_S2_minus_Hs']
            cv = fr['converters'][k]
            L.append(f"  {k:22s} bias at {dn[j_dec]} {b['mean']:+.2f} [{b['lo95']:+.2f}, {b['hi95']:+.2f}] (episode means {b['episode_means']['min']:+.2f} to {b['episode_means']['max']:+.2f})"
                     + (f", minus ideal {E[k]['bias_minus_ideal']['mean']:+.2f} [{E[k]['bias_minus_ideal']['lo95']:+.2f}, {E[k]['bias_minus_ideal']['hi95']:+.2f}]" if k != 'S ideal' else '')
                     + f" | S2 removal {E[k]['removal_S2'] * 100:.1f} %, intervals inside {E[k]['S2_intervals_inside']} of 28, newest S2 - Hs {nw['mean']:+.2f} [{nw['lo90']:+.2f}, {nw['hi90']:+.2f}]"
                     + f"\n      S2 - Hs at {dn[j_dec]}: newest " + rel_text(cv['newest']) + '; novel ' + rel_text(cv['acc_novel']))
        L += reads_text(E, fr, lab_r, dn, j_dec)
        L.append(f"  T4 bias on average over the episodes under the converters: {T4['by_converter']} (ideal on these devices present: {T4['ideal_present']})"
                 f" | reads with all intervals inside: {T4['reads_all_intervals_inside']}" + ('' if not test else '  [code test]'))
        L.append(f"  next to E8.1 (CEC features, devices 50-59; quoted, not pooled): T4 {L81['T4']['by_converter']}, reads {L81['T4']['reads_all_intervals_inside']}")
        text = ['\n'.join(L)]
        meta = dict(dataset=DATASET, backbone='cfscil', part='episodes', policies=POL, metrics=METRICS, dt_names=dn, seeds=seeds, config_sha256=cfg_hash,
                    features_sha256=hashes, episodes=episodes, read_episodes=read_episodes, episode_cells=lab_e, read_cells=lab_r, draws=draws,
                    keys='E_<metric>[episode, seed, cell, policy, offset]; Eread_<metric>[read episode, seed, read cell (0 = S ideal), policy, offset]')
        arrays = {f'E_{m}': R[m] for m in METRICS}
        arrays.update({f'Eread_{m}': RR[m] for m in METRICS})
    np.savez_compressed(outs[0], meta_json=json.dumps(e3sim.jsonable(meta)), **arrays)
    record.update(valid=True, problem=None, wall_time_s=time.time() - t_all)
    with open(outs[1], 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(outs[2], 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE8.6 {args.part} finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True)


if __name__ == '__main__':
    main()
