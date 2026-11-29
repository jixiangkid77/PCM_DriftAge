"""E8.6 self-test on synthetic data (no real feature value, no new result), and the synthetic inputs of the code test of
e86_simulation.py.

  python e86_selftest.py
      unit checks, in memory and in temporary folders, on small synthetic features (device seeds 900-909 only):
        1. the plan copies E8.1 (parts R, M, C, the cells of part E, statements T1-T4, policies, settings, streams) word for
           word, its device seeds are new and disjoint from the code-test seeds and from the retired seeds (seeds_retired),
           its pins are those of E3.5.1 / E3.6
        2. cells run in the blocks of the plan and merged equal one run of all cells bit for bit; an incomplete or
           doubled set of blocks is refused
        3. part E run in two blocks of episodes, merged and evaluated (simulate_episodes, evaluate_episodes) equals
           e81_simulation.episodes_part (the frozen E8.1 code) bit for bit: arrays, description, T4
        4. label_tests reproduce e81_simulation.against_reference (counts inside +-1 pp, widest interval) for every
           cell and the three families
        5. relative() equals the E3.6R definition (e36r_reports.rel_diff and an independent formula)
        6. FLOOR: the boundary of the level; marks recomputed independently from the arrays for T1, T3 and the reads of
           T4 at the plan's level and at levels 0 and 100 (no mark / a mark on every passing label)
        7. the E8.1 labels quoted next to E8.6 are those of the E8.1 result files (JSON against the printed text)
        8. feature selection: the paths of the plan, the hash rules for real runs and code tests, the published
           result files have the pinned SHA-256
        9. draws: check_draws accepts the recorded draws and detects a changed order, support image or base seed;
           the episodes and read episodes of the plan are those of E8.1
       10. regression wiring: R1-R4 pass on synthetic references made with the published engines and fail on a
           reference with one changed value or on other device seeds
       11. refusals of the driver: real features under DRAFT, real (pinned) features in a code test, outputs or a
           block already written, a dependency that is not the pinned file, a block from another plan, a wrong
           number of blocks, a plan whose device seeds overlap the code-test seeds
       12. a small end-to-end code test through main(): part E in two blocks and merged equals one run; the cells part
           runs with the code-test seeds and writes statements, relative differences, marks and the E8.1 labels
  python e86_selftest.py --make_synthetic <folder> [--episodes 4]
      full-size synthetic inputs (the shapes of the plan) in <folder>/inputs and synthetic references for R1-R4 and D in
      <folder>/reference, made with the published engines and code-test device seeds
  python e86_selftest.py --compare_blocks <folder of one run> <folder of the merged blocks> --part episodes|cells
      the arrays of a merged block run equal those of one run bit for bit
"""
import argparse
import contextlib
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
import e86_simulation as m           # noqa: E402  first: it sets up the import paths
import e81_sim as s81                # noqa: E402
import e81_simulation as m81         # noqa: E402
import e8_sim as e8s                 # noqa: E402
import e8_simulation as e8m          # noqa: E402
import e3_sim as e3s                 # noqa: E402
import e3_rules as r3                # noqa: E402
import e3_simulation as e3sim        # noqa: E402
import e33_sim as e33s               # noqa: E402
import e36_sim as e36s               # noqa: E402
import e9_sim as e9s                 # noqa: E402
import e36r_reports as e36r          # noqa: E402
E35_DIR = os.path.join(m.EXP, 'e35_backbone')
if E35_DIR not in sys.path:
    sys.path.insert(0, E35_DIR)
import e351_selftest as t351         # noqa: E402  synthetic_set(), small_layout(), real_layout() (E3.5.1 code, unchanged)

POL19 = list(e36s.E36_POLICIES)
CODE_SEEDS = list(range(900, 910))
E35_KEYS = list(e3s.METRICS) + ['acc_sess', 'gain_group', 'clock_gain_error', 'acc_nodrift', 'n_clipped']
E351_KEYS = list(e3s.METRICS) + ['acc_sess', 'acc_nodrift', 'n_clipped']


def plan():
    return e3sim.load_json(os.path.join(HERE, 'e86_config.json'))


def env(cfg):
    cfgs = {k: e3sim.load_json(os.path.join(m.EXP, *v['path'].split('/'))) for k, v in cfg['depends_on']['configs'].items()}
    C36 = cfgs['e36']['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j = dts.index(float(C36['decision_offset_s']))
    wt = [d * e3s.DAY for d in cfgs['e36']['runs']['T']['write_days']]
    mo = lambda name: e3s.make_model(name, C36['device_params'][name])          # noqa: E731
    return cfgs, dts, dn, j, wt, mo


def small_inputs():
    lay = t351.small_layout()
    feat, novel = t351.synthetic_set(16, lay, seed=861)
    for s in range(862, 900):                        # the CEC stand-in: the converter-B range identity of E8.1 must hold
        cec, _ = t351.synthetic_set(8, lay, seed=s)
        cec['ckpt_fc'] = np.zeros((100, 8), dtype=np.float32)
        if all(3.0 * (e8m.input_range(cec, rep) / 3.0) == e8m.input_range(cec, rep) for rep in ('CL2N',)):
            break
    return feat, novel, cec


# ---------------------------------------------------------------- a constructed engine for the branches of T4
# the converter cells of part E with (bias in pp, sd of the bias over episodes, removed?), and the reads (S2 change in pp, its sd over episodes)
SCENARIOS = [
    {'S ideal': (5.0, 0.3, True), 'S A': (8.0, 0.3, True), 'S B': (8.0, 0.3, False), 'reads': (0.05, 3.0)},
    {'S ideal': (2.6, 0.3, True), 'S A': (1.0, 0.3, True), 'S B': (1.8, 3.0, True), 'reads': (0.05, 0.05)},
    {'S ideal': (1.0, 0.3, True), 'S A': (8.0, 0.3, True), 'S B': (8.0, 0.3, True), 'reads': (2.0, 0.05)},
]


def fake_engine(scen):
    """a stand-in for e81_sim.simulate_periph81 with the bias, its spread over episodes and the removal of each cell set by
    scen; deterministic per (episode, cells) through the test labels of the task."""
    def sim(task, model, seeds, wt, dts, cells, n_streams=4, in_std=1.0, log=None):
        key = int.from_bytes(hashlib.sha256(np.ascontiguousarray(task['L']).tobytes()).digest()[:8], 'little')
        r = np.random.default_rng([key, len(cells)])
        S, Cn, P, J = len(seeds), len(cells), len(m.POL), len(dts)
        res = {mm: r.uniform(0.3, 0.6, (S, Cn, P, J)) for mm in m.METRICS}
        ip = {p: m.POL.index(p) for p in m.POL}
        for ci, c in enumerate(cells):
            if c['label'] in scen:
                b, sd, removed = scen[c['label']]
                shift = (b + sd * r.standard_normal()) / 100 + 0.002 * r.standard_normal((S, 1))
            else:
                shift, removed = 0.0, True
            for mm in m.METRICS:
                H = 0.7 + 0.01 * r.standard_normal((S, J))
                res[mm][:, ci, ip['H']] = H
                res[mm][:, ci, ip['S1']] = H - (shift if mm == 'acc_base' else -shift / 2)
                res[mm][:, ci, ip['Hs']] = H + 0.001 * r.standard_normal((S, J))
                res[mm][:, ci, ip['S2']] = res[mm][:, ci, ip['Hs']] + (0.0005 * r.standard_normal((S, J)) if removed else (res[mm][:, ci, ip['S1']] - H) / 2)
        d, sp = scen['reads']
        for ci in range(3, Cn):                                       # a read: S2 differs from S2 of S ideal by d +- sp (pp) over episodes
            for mm in m.METRICS:
                res[mm][:, ci, ip['S2']] = res[mm][:, 0, ip['S2']] + (d + sp * r.standard_normal()) / 100 + 0.0005 * r.standard_normal((S, J))
        return res, np.zeros((S, Cn, J, 9))
    return sim


# ---------------------------------------------------------------- synthetic references with the published engines
def make_references(feat, novel, cec, folder, cfg, n_ep):
    """reference files for R1-R4 and D with code-test seeds: E8 (e8_sim.simulate_periph), E8.1 (e81_sim.simulate_periph81),
    E3.5 and E3.5.1 (e36_sim.simulate_last36 through the E3.5 path and the E9 path)."""
    cfgs, dts, dn, j, wt, mo = env(cfg)
    T = cfg['regression']['code_tests']
    os.makedirs(folder, exist_ok=True)
    settings = m.settings_of(cfg)
    # E8: four cells, the E8 engine with the input range of E8
    c8 = {c['label']: c for c in e8m.make_cells(cfgs['e8'])}
    lab8 = ['S ideal', 'S A', 'S B', 'C ideal dev_8_0.5']
    arr = {}
    for rep, mod in settings:
        r, ge = e8s.simulate_periph(e33s.build_task_general(cec, rep, 60, 5), mo(mod), T['R1_seeds'], wt, dts, [c8[k] for k in lab8],
                                    n_streams=cfgs['e8']['common']['n_streams'], in_range=e8m.input_range(cec, rep))
        for k in e8s.METRICS:
            arr[f'{rep}_{mod}_{k}'] = r[k]
        arr[f'{rep}_{mod}_gain_err'] = ge
    np.savez_compressed(os.path.join(folder, 'e8_cifar100_runs_reference.npz'), meta_json=json.dumps(dict(cells=lab8, seeds=T['R1_seeds'])), **arr)
    # E8.1: the R2 cells, the E8.1 engine
    arr, cells = {}, {}
    for si, (rep, mod) in enumerate(settings):
        key = m.setting_key(rep, mod)
        allc = {c['label']: c for c in m81.make_cells(cfgs['e81'], si)}
        labs = cfg['regression']['R2']['cells'].get(key, [])
        cells[key] = labs
        r, ge = s81.simulate_periph81(e33s.build_task_general(cec, rep, 60, 5), mo(mod), T['R2_seeds'], wt, dts, [allc[k] for k in labs],
                                      n_streams=cfgs['e81']['common']['n_streams'], in_std=e8m.input_range(cec, rep) / 3.0)
        for k in list(s81.METRICS) + ['per_stream']:
            arr[f'{key}_{k}'] = r[k]
        arr[f'{key}_gain_err'] = ge
    np.savez_compressed(os.path.join(folder, 'e81_cells_cifar100_runs_reference.npz'), meta_json=json.dumps(dict(cells=cells, seeds=T['R2_seeds'])), **arr)
    # E3.5: the standard split of the C-FSCIL stand-in
    arr = {}
    for rep, mod in settings:
        r = e36s.simulate_last36(e33s.build_task_general(feat, rep, 60, 5), mo(mod), T['R3_seeds'], wt, dts, POL19)
        for k in E35_KEYS:
            arr[f'{rep}_{mod}_{k}'] = r[k]
    np.savez_compressed(os.path.join(folder, 'e35_cifar100_runs_reference.npz'), meta_json=json.dumps(dict(
        policies=POL19, seeds=T['R3_seeds'], features_sha256=m.arrays_sha256(feat), backbone='cfscil')), **arr)
    # E3.5.1: episodes 0 .. R4 episode (arrays) and the draws of episodes 0 .. n_ep
    base = int(cfg['common']['episode_base_seed'])
    e4 = int(T['R4_episode'])
    arr, draws = {}, []
    for e in range(max(n_ep, e4) + 1):
        draws.append(e9s.episode_features(feat, novel, e, base)[1])
    for rep, mod in settings:
        rows = []
        for e in range(e4 + 1):
            fe, _ = e9s.episode_features(feat, novel, e, base)
            rows.append(e36s.simulate_last36(e9s.build_task(fe, rep), mo(mod), T['R4_seeds'], wt, dts, POL19))
        for k in E351_KEYS:
            arr[f'{rep}_{mod}_{k}'] = np.stack([np.asarray(r[k]) for r in rows])
    np.savez_compressed(os.path.join(folder, 'e351_cifar100_runs_reference.npz'), meta_json=json.dumps(e3sim.jsonable(dict(
        policies=POL19, seeds=T['R4_seeds'], episode_base_seed=base, n_episodes=max(n_ep, e4), draws=draws,
        features_sha256=m.arrays_sha256(feat), novel_features_sha256=m.arrays_sha256(novel)))), **arr)


def write_inputs(folder, feat, novel, cec):
    os.makedirs(folder, exist_ok=True)
    for name, a in (('features_cifar100_cfscil.npz', feat), ('features_cifar100_cfscil_novel_train.npz', novel), ('features_cifar100_cec.npz', cec)):
        np.savez(os.path.join(folder, name), **a)


def small_plan(cfg, feat, novel, folder, **changes):
    """a copy of the plan for the small synthetic split (shapes), written as e86_config.json into `folder`."""
    c = copy.deepcopy(cfg)
    c['standard_features_shapes'] = {k: list(feat[k].shape) for k in c['standard_features_shapes']}
    c['novel_features_shape'] = list(novel['novel_train_feats'].shape)
    for path, v in changes.items():
        d = c
        ks = path.split('.')
        for k in ks[:-1]:
            d = d[k]
        d[ks[-1]] = v
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'e86_config.json'), 'w', encoding='utf-8') as f:
        json.dump(c, f, indent=1)
    return c


class NoFeatures(Exception):
    pass


def call_main(plan_dir, argv, no_features=False):
    """main() with the plan of plan_dir; returns (result, None) or (None, the SystemExit message). no_features: any
    attempt to load a feature file stops the call (used where the driver must refuse before reading the real features,
    so that a driver that fails to refuse never computes anything on them)."""
    old, old_load = m.HERE, m.load_arrays
    m.HERE = plan_dir
    if no_features:
        def refuse_load(path):
            raise NoFeatures(os.path.basename(path))
        m.load_arrays = refuse_load
    try:
        with open(os.devnull, 'w') as dn_, contextlib.redirect_stdout(dn_):
            return m.main(argv), None
    except SystemExit as e:
        return None, str(e)
    except NoFeatures as e:
        return None, f'NOT REFUSED: the driver went on to load {e}'
    finally:
        m.HERE, m.load_arrays = old, old_load


# ---------------------------------------------------------------- independent recomputations
def my_floor_cells(res, cells, st, level, j):
    """the FLOOR marks of T1 and T3 from the arrays alone: a passing label is marked iff the device mean of its control
    (S2, and Hs for the age effect, in the reference cell) is <= level at some offset for an accuracy it tests."""
    labels = [c['label'] for c in cells]
    ref = {c['label']: c['ref'] for c in cells}

    def low(lab, pol, metrics):
        c0 = labels.index(ref[lab])
        return {mm for mm in metrics if mm in ('acc_base', 'acc_novel', 'acc_all', 'newest')
                and (res[mm][:, c0, m.POL.index(pol), :] * 100).mean(0).min() <= level}
    t1 = {}
    for read, x in st['T1']['by_read'].items():
        ms = set()
        for lab in [f'C ideal {read}'] + ([f'C A {read}'] if x['with_score_A'] is not None else []):
            ms |= low(lab, 'S2', ('acc_base', 'acc_novel', 'acc_all', 'newest')) | low(lab, 'Hs', ('acc_base', 'acc_novel'))
        t1[read] = sorted(ms) if x['adequate'] and ms else None
    t3 = {}
    for p, x in st.get('T3', {}).items():
        for lab, y in x['by_cell'].items():
            a = low(lab, 'Hs', ('acc_base', 'acc_novel'))
            b = low(lab, 'S2', ('acc_base', 'acc_novel', 'acc_all', 'newest'))
            t3[lab] = (sorted(a) if y['age_ok'] and a else None, sorted(b) if y['single_chip_ok'] and b else None,
                       sorted(a | b) if y['single_chip_ok'] and y['age_ok'] and (a | b) else None)
    return t1, t3


RETIRED_SEEDS = list(range(430, 440))          # seeds of an earlier draft, retired (plan: incidents_before_freeze)


def retired_seed_problems(cfg):
    """the rule on retired device seeds: the plan lists exactly the retired seeds of the draft, and neither its device seeds
    nor its code-test seeds are among them. Returns the problems found (empty if none)."""
    C = cfg['common']
    S, R = set(C['seeds']), set(C.get('seeds_retired', []))
    out = []
    if sorted(R) != RETIRED_SEEDS:
        out.append('seeds_retired is not the list of the retired seeds')
    if S & (R | set(RETIRED_SEEDS)):
        out.append('device seeds among the retired ones')
    if set(C['seeds_code_test']) & (R | set(RETIRED_SEEDS)):
        out.append('code-test seeds among the retired ones')
    return out


def my_as_written(T3p, cfg):
    """the T3 "no trimming needed" level as written (single_chip_ok and age_ok at the level and every smaller one)."""
    by = T3p['by_cell']
    path = next(iter(by)).split()[1]
    out = {}
    for kind, lv, unit in (('off', 'col_off_steps', 'offset_steps'), ('gain', 'col_gain_sd', 'gain_sd')):
        best = 0.0
        for v in cfg['parts']['M'][lv]:
            y = by[f'M {path} {kind} {v:g}']
            if not (y['single_chip_ok'] and y['age_ok']):
                break
            best = v
        out[unit] = best
    return out


def my_rel_at(res, labels, lab, ref, fam, metric, jj, cfg3):
    """relative mean (% of the control) of one test of a family, from the arrays (independent of the driver)."""
    ci, c0 = labels.index(lab), labels.index(ref)
    v = lambda c, p: res[metric][:, c, m.POL.index(p), jj] * 100          # noqa: E731
    if fam == 'S2_accuracy':
        d, ctrl = v(ci, 'S2') - v(c0, 'S2'), v(c0, 'S2').mean()
    elif fam == 'age_effect':
        d, ctrl = (v(ci, 'S2') - v(ci, 'Hs')) - (v(c0, 'S2') - v(c0, 'Hs')), v(c0, 'Hs').mean()
    else:
        d, ctrl = v(ci, 'Hs') - v(c0, 'Hs'), v(c0, 'Hs').mean()
    return 100 * e8m.stat(d, cfg3)['mean'] / ctrl if ctrl > 0 else None


def close(a, b, tol=1e-9):
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= tol)


def side_by_side_check(jc, L81, z81, cfg, cfgs, cfg3, dn, j):
    """every field of the side by side, built independently from the records, the E8.1 result files and the E8.1 arrays."""
    bad = []
    c81 = cfgs['e81']
    for si, (rep, mod) in enumerate(m.settings_of(cfg)):
        key = m.setting_key(rep, mod)
        s_, sb = jc['settings'][key], jc['settings'][key]['next_to_E81']
        st, fr, a = s_['statements'], s_['relative_and_floor'], L81[key]
        want = dict(T1={r: dict(E81_CEC=a['T1'][r], E86_CFSCIL=x['adequate'], E86_floor_mark=fr['T1'][r]['floor_mark']) for r, x in st['T1']['by_read'].items()},
                    T1_smallest_adequate_bits_by_noise=dict(E81_CEC=a['T1_smallest_adequate_bits_by_noise'], E86_CFSCIL=st['T1']['smallest_adequate_bits_by_noise'],
                                                            E86_floor_marks={n: v['floor_mark'] for n, v in fr['T1_summaries']['smallest_adequate_bits_by_noise'].items()}),
                    T1_gain_12=dict(E81_CEC=a['T1_gain_12'], E86_CFSCIL=st['T1']['gain_12_read'], E86_floor_marks=fr['T1_summaries']['gain_12_read']),
                    E81_control_levels_S_ideal_1h=dict(S2=a['S2_levels_S_ideal_1h'], Hs=a['Hs_levels_S_ideal_1h']))
        for k, v in want.items():
            if json.dumps(sb.get(k), sort_keys=True) != json.dumps(v, sort_keys=True):
                bad.append(f'{key} {k}')
        if 'T2' in st:
            if json.dumps(sb['T2'], sort_keys=True) != json.dumps({k: dict(E81_CEC=a['T2'][k], E86_CFSCIL=v['outcome']) for k, v in st['T2']['by_cell'].items()}, sort_keys=True):
                bad.append(f'{key} T2')
            j81 = e3sim.load_json(os.path.join(HERE, 'results', 'E81_cells_cifar100.json'))
            for p_, v in st['T3'].items():
                e81p = j81['settings'][key]['statements']['T3'][p_]
                w81 = dict(removal_unaffected_up_to=e81p['removal_unaffected_up_to'], no_trimming_needed_up_to=e81p['no_trimming_needed_up_to'],
                           no_trimming_needed_up_to_as_written=my_as_written(e81p, cfg))
                w86 = dict(removal_unaffected_up_to=v['removal_unaffected_up_to'], no_trimming_needed_up_to=v['no_trimming_needed_up_to'],
                           no_trimming_needed_up_to_as_written=my_as_written(v, cfg))
                if json.dumps(sb['T3'][p_], sort_keys=True) != json.dumps(dict(E81_CEC=w81, E86_CFSCIL=w86), sort_keys=True):
                    bad.append(f'{key} T3 {p_}')
        # relative differences at the decision offset, recomputed from the arrays (E8.1: the published runs file; E8.6: the code test)
        cells81 = m81.make_cells(c81, si)
        lab81 = [c['label'] for c in cells81]
        res81 = {mm: z81[f'{key}_{mm}'] for mm in m.METRICS}
        zc = jc['_arrays']
        res86 = {mm: zc[f'{key}_{mm}'] for mm in m.METRICS}
        lab86 = jc['settings'][key]['cell_labels']
        for r, x in sb['T1_relative_at_decision'].items():
            for side, res_, labs in (('E81_CEC', res81, lab81), ('E86_CFSCIL', res86, lab86)):
                for p_, fams in x[side].items():
                    cell, ref = (f'C ideal {r}', 'S ideal') if p_ == 'ideal' else (f'C A {r}', 'S A')
                    for f_, ms in fams.items():
                        for mm, row in ms.items():
                            if not close(row['relative']['mean'] if row['relative'] else None, my_rel_at(res_, labs, cell, ref, f_, mm, j, cfg3)):
                                bad.append(f'{key} relative {side} {r} {p_} {f_} {mm}')
                if set(x[side]) != ({'ideal', 'A'} if st['T1']['by_read'][r]['with_score_A'] is not None else {'ideal'}):
                    bad.append(f'{key} relative paths {side} {r}')
    return bad


def run_row0(feat, novel, cfg, zc, ze, wt, dts, mo, base):
    """row 0 (seed 900) of S ideal, S B and R B 2 sd of the cells run (CL2N + PCMLike), of S B (CL2N + Hermes), and of S B on episode 1 of part E, by direct calls of
    simulate_periph81 on the synthetic C-FSCIL files (class vectors and input sd built here, not by the driver)."""
    bad = []
    in_std = {rep: e8m.input_range(feat, rep) / 3.0 for rep in ('CL2N',)}
    cells = {c['label']: c for c in m81.make_cells(cfg, 0)}
    task = e33s.build_task_general(feat, 'CL2N', 60, 5)
    labels = [c['label'] for c in m81.make_cells(cfg, 0)]
    for lab in ('S ideal', 'S B', 'R B 2 sd'):
        r, _ = s81.simulate_periph81(task, mo('PCMLike'), [900], wt, dts, [cells[lab]], n_streams=cfg['common']['n_streams'], in_std=in_std['CL2N'])
        if not all(np.array_equal(r[mm][:, 0], zc[f'CL2N_PCMLike_{mm}'][:1, labels.index(lab)]) for mm in m.METRICS):
            bad.append(f'cells row 0 {lab}')
    cells_h = {c['label']: c for c in m81.make_cells(cfg, 1)}
    labels_h = [c['label'] for c in m81.make_cells(cfg, 1)]
    r, _ = s81.simulate_periph81(task, mo('Hermes'), [900], wt, dts, [cells_h['S B']], n_streams=cfg['common']['n_streams'], in_std=in_std['CL2N'])
    if not all(np.array_equal(r[mm][:, 0], zc[f'CL2N_Hermes_{mm}'][:1, labels_h.index('S B')]) for mm in m.METRICS):
        bad.append('cells row 0 S B (CL2N + Hermes)')
    fe, _ = e9s.episode_features(feat, novel, 1, base)
    r, _ = s81.simulate_periph81(e9s.build_task(fe, 'CL2N'), mo('PCMLike'), [900], wt, dts, [cells['S B']], n_streams=cfg['parts']['E']['n_streams'],
                                 in_std=in_std['CL2N'])
    if not all(np.array_equal(r[mm][:, 0], ze[f'E_{mm}'][0, :1, cfg['parts']['E']['cells'].index('S B')]) for mm in m.METRICS):
        bad.append('episode 1 row 0 S B')
    return bad


def my_aggregate(jc, je, L81, cfg):
    """the aggregate of wording_aggregate, built independently: [(name, E8.1 label, E8.6 label)] on the primary setting (T2 of
    the cells that count only), the names that differ (NOT EVALUATED apart) and those NOT EVALUATED."""
    A = cfg['wording_aggregate']
    key = m.setting_key(*m.settings_of(cfg)[0])
    s_ = jc['settings'][key]
    st, a = s_['statements'], L81[key]
    j81 = e3sim.load_json(os.path.join(HERE, 'results', 'E81_cells_cifar100.json'))
    rd = A['paper_read']
    rows = [(f'T1 {rd}', a['T1'][rd], st['T1']['by_read'][rd]['adequate']),
            ('T1 smallest adequate bits by noise', a['T1_smallest_adequate_bits_by_noise'], st['T1']['smallest_adequate_bits_by_noise'])]
    rows += [(f'T2 {k}', a['T2'][k], v['outcome']) for k, v in st['T2']['by_cell'].items() if v['counts']]
    for p_, v in st['T3'].items():
        e81p = j81['settings'][key]['statements']['T3'][p_]
        aw86 = {u: s_['relative_and_floor']['T3'][p_]['no_trimming_needed_up_to_as_written'][u]['level'] for u in ('offset_steps', 'gain_sd')}
        for name, x81, x86 in (('removal_unaffected_up_to', e81p['removal_unaffected_up_to'], v['removal_unaffected_up_to']),
                               ('no_trimming_needed_up_to', e81p['no_trimming_needed_up_to'], v['no_trimming_needed_up_to']),
                               ('no_trimming_needed_up_to_as_written', my_as_written(e81p, cfg), aw86)):
            rows.append((f'T3 {p_} {name}', {u: float(x) for u, x in x81.items()}, {u: float(x) for u, x in x86.items()}))
    T4 = je['episodes']['T4']
    rows += [(f'T4 {k}', L81['T4']['by_converter'][k], v) for k, v in T4['by_converter'].items()]
    rows += [(f'T4 read {k}', L81['T4']['reads_all_intervals_inside'][k], v) for k, v in T4['reads_all_intervals_inside'].items()]
    ne = [n for n, x, y in rows if y == 'NOT EVALUATED']
    return rows, [n for n, x, y in rows if x != y and n not in ne], ne


def agg_problems(ja, jc, je, L81, cfg):
    """the aggregate written by the driver against my_aggregate: names, both labels, the lists, the sentence and the marks and
    quote rows of the compared E8.6 labels."""
    A = cfg['wording_aggregate']
    rows, differ, ne = my_aggregate(jc, je, L81, cfg)
    bad = []
    if [n for n, _, _ in rows] != list(A['labels']) or len(rows) != A['n_labels'] or list(ja['items']) != [n for n, _, _ in rows]:
        bad.append('names')
    for n, x, y in rows:
        it = ja['items'].get(n, {})
        if json.dumps([it.get('E81_CEC'), it.get('E86_CFSCIL')], sort_keys=True) != json.dumps([x, y], sort_keys=True) or it.get('same') != (x == y):
            bad.append(f'labels of {n}')
    holds = not differ and not ne
    if ja['differ'] != differ or ja['not_evaluated'] != ne or ja['holds'] != holds:
        bad.append(f"lists: differ {ja['differ']} / {differ}, not evaluated {ja['not_evaluated']} / {ne}")
    if (ja['sentence'] != (A['sentence'] if holds else None)
            or (not holds and not ja['labels_that_differ_sentence'].startswith(A['otherwise'] if differ else A['not_evaluated']))):
        bad.append('sentence')
    key = m.setting_key(*m.settings_of(cfg)[0])
    fr = jc['settings'][key]['relative_and_floor']
    rf = je['episodes']['relative_and_floor']['reads']
    want_m = {f"T1 {A['paper_read']}": fr['T1'][A['paper_read']]['floor_mark'],
              'T1 smallest adequate bits by noise': {n: v['floor_mark'] for n, v in fr['T1_summaries']['smallest_adequate_bits_by_noise'].items()},
              'T4 reads': {k: v['floor_mark'] for k, v in rf.items()}}
    want_q = {f"T1 {A['paper_read']}": fr['T1'][A['paper_read']]['quote'],
              'T1 smallest adequate bits by noise': {n: [q for r in v['reads'] for q in fr['T1'][r]['quote']]
                                                    for n, v in fr['T1_summaries']['smallest_adequate_bits_by_noise'].items()},
              'T4 reads': {k: v['quote'] for k, v in rf.items()}}
    for p_ in fr['T3']:
        for name in ('removal_unaffected_up_to', 'no_trimming_needed_up_to', 'no_trimming_needed_up_to_as_written'):
            want_m[f'T3 {p_} {name}'] = {u: fr['T3'][p_][name][u]['floor_mark'] for u in ('offset_steps', 'gain_sd')}
            want_q[f'T3 {p_} {name}'] = {u: fr['T3'][p_][name][u]['quote'] for u in ('offset_steps', 'gain_sd')}
    if json.dumps(ja['floor_marks'], sort_keys=True) != json.dumps(want_m, sort_keys=True):
        bad.append('floor marks')
    if json.dumps(ja['quote_rows'], sort_keys=True) != json.dumps(want_q, sort_keys=True):
        bad.append('quote rows')
    return bad


def records_like_e81(jc, je, L81, cfg):
    """copies of the two records in which every compared E8.6 label is set to the E8.1 label (the "holds" branch), and the paper's
    read carries a FLOOR mark."""
    A = cfg['wording_aggregate']
    key = m.setting_key(*m.settings_of(cfg)[0])
    c, e = copy.deepcopy(jc), copy.deepcopy(je)
    st, a, fr = c['settings'][key]['statements'], L81[key], c['settings'][key]['relative_and_floor']
    st['T1']['by_read'][A['paper_read']]['adequate'] = a['T1'][A['paper_read']]
    st['T1']['smallest_adequate_bits_by_noise'] = copy.deepcopy(a['T1_smallest_adequate_bits_by_noise'])
    for k, v in st['T2']['by_cell'].items():
        if v['counts']:
            v['outcome'] = a['T2'][k]
    for p_, v in st['T3'].items():
        v['removal_unaffected_up_to'] = dict(a['T3'][p_]['removal_unaffected_up_to'])
        v['no_trimming_needed_up_to'] = dict(a['T3'][p_]['no_trimming_needed_up_to'])
        for u in ('offset_steps', 'gain_sd'):
            fr['T3'][p_]['no_trimming_needed_up_to_as_written'][u]['level'] = a['T3'][p_]['no_trimming_needed_up_to_as_written'][u]
    if fr['T1'][A['paper_read']]['floor_mark'] is None:                 # a mark on the paper's read, so that the copy of the marks is seen
        fr['T1'][A['paper_read']]['floor_mark'] = dict(text=cfg['floor']['mark'], metrics=['newest'])
    e['episodes']['T4']['by_converter'] = dict(L81['T4']['by_converter'])
    e['episodes']['T4']['reads_all_intervals_inside'] = dict(L81['T4']['reads_all_intervals_inside'])
    return c, e

def text_problems(folder, jc, je):
    """a light check of the text outputs: the FLOOR star of the side by side where the JSON has a mark, and one "quote" line per
    quote row of the JSON (T1 reads and T3 "up to" levels of the cells; the reads of part E)."""
    bad = []
    tc = open(os.path.join(folder, 'E86_cells_cifar100_synthetic.txt'), encoding='utf-8').read()
    n_rows = 0
    for key, s_ in jc['settings'].items():
        title = f"[{s_['representation']} + {s_['device_model']}]"
        sec = tc.split(title, 1)[1]
        sec = sec.split('\n[', 1)[0]
        line = next((x for x in sec.splitlines() if 'T1 ADEQUATE (E8.1 CEC / E8.6 C-FSCIL)' in x), '')
        for r, x in s_['next_to_E81']['T1'].items():
            tok = f"{r} {'Y' if x['E81_CEC'] else 'N'}/{'Y' if x['E86_CFSCIL'] else 'N'}" + ('*' if x['E86_floor_mark'] else '')
            if (tok + ',') not in (line + ',') and (tok + ' ') not in line:
                bad.append(f'text: side by side {key} {r}')
        fr = s_['relative_and_floor']
        n = sum(len(x['quote']) for x in fr['T1'].values())
        n += sum(len(fr['T3'][p][name][u]['quote']) for p in fr.get('T3', {}) for name in ('no_trimming_needed_up_to_as_written', 'no_trimming_needed_up_to',
                                                                                        'removal_unaffected_up_to') for u in ('offset_steps', 'gain_sd'))
        got = sum(1 for x in sec.splitlines() if x.startswith('        quote '))
        if got != n:
            bad.append(f'text: {got} quote lines for {n} quote rows ({key})')
        n_rows += n
    te = open(os.path.join(folder, 'E86_episodes_cifar100_synthetic.txt'), encoding='utf-8').read()
    n = sum(len(x['quote']) for x in je['episodes']['relative_and_floor']['reads'].values())
    if sum(1 for x in te.splitlines() if x.startswith('      quote ')) != n:
        bad.append(f'text: part E quote lines for {n} quote rows')
    if n_rows == 0:
        bad.append('text: no quote row of the cells in the code test (the check would not see a missing line)')
    return bad

def checks():
    out = []
    cfg = plan()
    cfgs, dts, dn, j, wt, mo = env(cfg)
    cfg3, c81 = cfgs['e3'], cfgs['e81']
    feat, novel, cec = small_inputs()
    seeds2 = CODE_SEEDS[:2]

    # 1. the plan copies E8.1
    bad = [k for k in ('R', 'M', 'C') if cfg['parts'][k] != c81['parts'][k]]
    bad += [f'E.{k}' for k in c81['parts']['E'] if k != 'note' and cfg['parts']['E'][k] != c81['parts']['E'][k]]
    bad += [f'statements.{k}' for k in ('T1', 'T2', 'T3', 'T4', 'rule_note', 'descriptive') if cfg['statements'][k] != c81['statements'][k]]
    bad += [f'common.{k}' for k in ('n_streams', 'settings', 'statement_setting', 'policies', 'seeds_regression', 'regression', 'evaluation')
            if cfg['common'][k] != c81['common'][k]]
    used = set()
    for f in os.listdir(m.EXP):
        d = os.path.join(m.EXP, f)
        if os.path.isdir(d):
            for g in os.listdir(d):
                if g.endswith('_config.json') and g != 'e86_config.json':
                    used |= seeds_of(e3sim.load_json(os.path.join(d, g)))
    S = set(cfg['common']['seeds'])
    if retired_seed_problems(cfg):
        bad.append('retired seeds: ' + '; '.join(retired_seed_problems(cfg)))
    for name, change in (('plan with the retired seeds', dict(seeds=list(range(430, 440)))),
                         ('plan listing its own seeds as retired', dict(seeds_retired=list(cfg['common']['seeds'])))):
        cb = copy.deepcopy(cfg)
        cb['common'].update(change)
        if not retired_seed_problems(cb):
            bad.append(f'retired-seeds rule does not refuse a {name}')
    if S & used or S & set(cfg['common']['seeds_code_test']) or sorted(S) != list(range(440, 450)) or cfg['common']['seeds_code_test'] != CODE_SEEDS:
        bad.append('seeds')
    c351, c36 = cfgs['e351'], cfgs['e36']
    if (cfg['features_sha256']['cifar100_cfscil'] != c351['features_sha256']['cifar100_cfscil']
            or cfg['features_sha256']['cifar100_cfscil_novel_train'] != c351['novel_features']['sha256_of_arrays']
            or cfg['features_sha256']['cifar100_cec'] != c36['features_sha256']['cifar100']):
        bad.append('feature pins')
    if int(cfg['common']['episode_base_seed']) != int(cfgs['e9']['common']['episode_base_seed']) or float(cfg['floor']['level_pct']) != 10.0:
        bad.append('base seed or floor level')
    if set(m.FAMILIES) != set(cfg['relative_difference']['control']) - {'S2 - Hs in one cell'}:
        bad.append('families')
    out.append(('the plan copies E8.1 word for word; seeds 440-449 are new and not retired; pins of E3.5.1 / E3.6', not bad, ', '.join(bad)))

    # 2. blocks of cells = one run
    tasks = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep, _ in m.settings_of(cfg)}
    in_std = {rep: e8m.input_range(feat, rep) / 3.0 for rep in tasks}
    settings = m.settings_of(cfg)
    full = {m.setting_key(r_, mo_): m81.make_cells(cfg, si) for si, (r_, mo_) in enumerate(settings)}
    one, _ = m.run_cells(tasks, full, settings, mo, seeds2, wt, dts, cfg['common']['n_streams'], in_std)
    parts = []
    for b in cfg['blocks']['cells']:
        cb = m.block_cells(cfg, b)
        a, _ = m.run_cells(tasks, cb, settings, mo, seeds2, wt, dts, cfg['common']['n_streams'], in_std)
        parts.append((b, a, {k: [c['label'] for c in v] for k, v in cb.items()}))
    merged = m.merge_cell_blocks(cfg, parts)
    bad = [k for k in one if not np.array_equal(one[k], merged[k], equal_nan=True)] + [k for k in merged if k not in one]
    refused = []
    for name, ps in (('missing', parts[:-1]), ('doubled', parts + parts[-1:])):
        try:
            m.merge_cell_blocks(cfg, ps)
        except SystemExit:
            refused.append(name)
    out.append(('cells in the blocks of the plan, merged = one run (bit for bit); missing and doubled blocks refused',
                not bad and refused == ['missing', 'doubled'], ', '.join(bad[:5]) + ' ' + str(refused)))

    # 3. part E in blocks = e81_simulation.episodes_part
    cx = copy.deepcopy(cfg)
    cx['parts']['E']['episodes'] = [1, 2, 3]
    cx['parts']['E']['read_episodes'] = [1, 2]
    cx['common']['seeds'] = seeds2
    c9 = dict(common=dict(episode_base_seed=cfg['common']['episode_base_seed']))
    model = mo('PCMLike')
    E0, T40, A0, lab0, rl0 = m81.episodes_part(feat, novel, cx, cfg3, c9, model, wt, dts, dn, j, in_std['CL2N'], lambda *_: None)
    base = int(cfg['common']['episode_base_seed'])
    Rb, RRb = [], []
    for eps in ([1, 2], [3]):
        R_, RR_, _ = m.simulate_episodes(feat, novel, eps, cx, model, seeds2, wt, dts, in_std['CL2N'], base, [1, 2])
        Rb.append(R_)
        RRb.append(RR_)
    R = {k: np.concatenate([x[k] for x in Rb]) for k in m.METRICS}
    RR = {k: np.concatenate([x[k] for x in RRb]) for k in m.METRICS}
    E1, T41, lab1, rl1 = m.evaluate_episodes(R, RR, cx, cfg3, dn, j)
    bad = [k for k in m.METRICS if not np.array_equal(A0[f'E_{k}'], R[k], equal_nan=True) or not np.array_equal(A0[f'Eread_{k}'], RR[k], equal_nan=True)]
    if json.dumps(e3sim.jsonable(E0), sort_keys=True) != json.dumps(e3sim.jsonable(E1), sort_keys=True):
        bad.append('description')
    if T40 != T41 or lab0 != lab1 or rl0 != rl1:
        bad.append('T4 or labels')
    out.append(('part E in two blocks of episodes, merged and evaluated = e81_simulation.episodes_part (arrays, description, T4)', not bad, ', '.join(bad)))

    # 3b. the T4 branches on constructed arrays: the same fake engine under e81_simulation.episodes_part and under the blocked path
    labels_seen, bad, n_quotes_e = set(), [], 0
    for scen in SCENARIOS:
        orig = s81.simulate_periph81
        s81.simulate_periph81 = fake_engine(scen)
        try:
            cy = copy.deepcopy(cx)
            cy['parts']['E']['episodes'] = [1, 2, 3, 4, 5, 6]
            cy['parts']['E']['read_episodes'] = [1, 2, 3]
            cy['common']['seeds'] = CODE_SEEDS
            Ea, Ta, Aa, _, _ = m81.episodes_part(feat, novel, cy, cfg3, c9, model, wt, dts, dn, j, 1.0, lambda *_: None)
            Rs, RRs = [], []
            for eps in ([1, 2, 3, 4], [5, 6]):
                R_, RR_, _ = m.simulate_episodes(feat, novel, eps, cy, model, CODE_SEEDS, wt, dts, 1.0, base, [1, 2, 3])
                Rs.append(R_)
                RRs.append(RR_)
            Rc = {k: np.concatenate([x[k] for x in Rs]) for k in m.METRICS}
            RRc = {k: np.concatenate([x[k] for x in RRs]) for k in m.METRICS}
            Eb, Tb, _, _ = m.evaluate_episodes(Rc, RRc, cy, cfg3, dn, j)
        finally:
            s81.simulate_periph81 = orig
        if json.dumps(e3sim.jsonable(Ea), sort_keys=True) != json.dumps(e3sim.jsonable(Eb), sort_keys=True) or Ta != Tb:
            bad.append(str(scen))
        labels_seen |= set(Tb['by_converter'].values()) | {str(v) for v in Tb['reads_all_intervals_inside'].values()}
        _, _, lb_, rb_ = m.evaluate_episodes(Rc, RRc, cy, cfg3, dn, j)
        fe_ = m.floor_report_episodes(Eb, Rc, RRc, cfg, dn, j, lb_, rb_)
        c100 = copy.deepcopy(cfg)
        c100['floor']['level_pct'] = 100.0
        f100 = m.floor_report_episodes(Eb, Rc, RRc, c100, dn, j, lb_, rb_)
        lines = '\n'.join(m.reads_text(Eb, f100, rb_, dn, j)).splitlines()
        n_q = sum(len(f100['reads'][k]['quote']) for k in rb_[1:])
        if sum(1 for x in lines if x.startswith('      quote ')) != n_q:
            bad.append(f'{scen} reads text: quote lines')
        n_quotes_e += n_q
        for lab_ in rb_[1:]:
            for row in fe_['reads'][lab_]['tests']:
                jj = dn.index(row['offset'])
                c_ = e9s.two_way(RRc[row['metric']][:, :, 0, m.POL.index('S2'), jj] * 100)['mean']
                d_ = e9s.two_way((RRc[row['metric']][:, :, rb_.index(lab_), m.POL.index('S2'), jj] - RRc[row['metric']][:, :, 0, m.POL.index('S2'), jj]) * 100)
                if abs(row['control_pct'] - c_) > 1e-12 or abs(row['relative']['mean'] - 100 * d_['mean'] / c_) > 1e-9:
                    bad.append(f'{scen} read control {lab_} {row["metric"]} {row["offset"]}')
                    break
    if n_quotes_e == 0:
        bad.append('no quote row of a T4 read on the constructed arrays (the text check would not see a missing line)')
    want_labels = {'PERSISTS AND IS REMOVED', 'PERSISTS, NOT REMOVED', 'DOES NOT PERSIST', 'INCONCLUSIVE', 'NOT EVALUATED', 'True', 'False'}
    out.append(('T4 on constructed arrays (every label of T4 and both read outcomes): the blocked path = e81_simulation.episodes_part; the read controls of part E',
                not bad and labels_seen == want_labels, ', '.join(bad) + ' seen ' + str(sorted(labels_seen))))

    # 5. relative()
    st = dict(mean=-0.7, lo95=-1.4, hi95=0.1, lo90=-1.2, hi90=-0.1, se=0.3)
    r = m.relative(st, 8.0)
    r36 = e36r.rel_diff(st, 8.0)
    ok = (all(abs(r[k] - r36[k]) < 1e-12 for k in r36) and abs(r['mean'] + 8.75) < 1e-12 and abs(r['lo90'] + 15.0) < 1e-12
          and abs(r['hi90'] + 1.25) < 1e-12 and abs(r['margin_pct'] - 12.5) < 1e-12 and abs(r['lo95'] + 17.5) < 1e-12 and m.relative(st, 0.0) is None)
    out.append(('relative(): E3.6R relative_difference (rel_diff and an independent formula) with the 90 % interval', bool(ok), str(r)))

    # 6. FLOOR
    F = cfg['floor']
    ok = m.is_floor(10.0, 10.0) and m.is_floor(9.99, 10.0) and not m.is_floor(10.01, 10.0)
    fam = {'S2_accuracy': dict(floor_metrics=['newest']), 'age_effect': dict(floor_metrics=[])}
    ok = ok and m.mark(True, fam, ('S2_accuracy', 'age_effect'), F) == dict(text=F['mark'], metrics=['newest'])
    ok = ok and m.mark(False, fam, ('S2_accuracy',), F) is None and m.mark(True, fam, ('age_effect',), F) is None
    ok = ok and F['mark'] == 'floor: the +-1 pp margin is >= 10 % of the control'
    bad = []
    for lvl in (float(F['level_pct']), 0.0, 100.0):
        cl = copy.deepcopy(cfg)
        cl['floor']['level_pct'] = lvl
        # part E reads
        fe = m.floor_report_episodes(E1, R, RR, cl, dn, j, lab1, rl1)
        for lab in rl1[1:]:
            lows = {mm for mm in m.MET4 if min(e9s.two_way(RR[mm][:, :, 0, m.POL.index('S2'), jj] * 100)['mean'] for jj in range(len(dn))) <= lvl}
            want = sorted(lows) if E1[lab]['intervals_inside'] == E1[lab]['of'] and lows else None
            got = fe['reads'][lab]['floor_mark']['metrics'] if fe['reads'][lab]['floor_mark'] else None
            if got != want or abs(m.at(fe['reads'][lab]['tests'], 'acc_novel', dn[0])['control_pct']
                                  - e9s.two_way(RR['acc_novel'][:, :, 0, m.POL.index('S2'), 0] * 100)['mean']) > 1e-12:
                bad.append(f'{lvl} E read {lab}')
            want_q = []
            if want:
                ri = rl1.index(lab)
                for mm in want:
                    rows = []
                    for jj in range(len(dn)):
                        c_ = e9s.two_way(RR[mm][:, :, 0, m.POL.index('S2'), jj] * 100)['mean']
                        d_ = e9s.two_way((RR[mm][:, :, ri, m.POL.index('S2'), jj] - RR[mm][:, :, 0, m.POL.index('S2'), jj]) * 100)['mean']
                        rows.append((dn[jj], 100 * d_ / c_ if c_ > 0 else None))
                    lg = max((r_ for r_ in rows if r_[1] is not None), key=lambda r_: abs(r_[1]), default=None)
                    want_q.append((mm, rows[j][0], rows[j][1], lg[0] if lg else None))
            got_q = [(q['metric'], q['at_decision']['offset'], q['at_decision']['relative']['mean'] if q['at_decision']['relative'] else None,
                      q['largest']['offset'] if q['largest'] else None) for q in fe['reads'][lab]['quote']]
            if len(got_q) != len(want_q) or any(a_[0] != b_[0] or a_[1] != b_[1] or a_[3] != b_[3] or (a_[2] is None) != (b_[2] is None)
                                                 or (a_[2] is not None and abs(a_[2] - b_[2]) > 1e-9) for a_, b_ in zip(got_q, want_q)):
                bad.append(f'{lvl} E read quote rows {lab}')
        cv = fe['converters']['S A']['newest']
        hsA = e9s.two_way(R['newest'][:, :, 1, m.POL.index('Hs'), j] * 100)['mean']
        dA = e9s.two_way((R['newest'][:, :, 1, m.POL.index('S2'), j] - R['newest'][:, :, 1, m.POL.index('Hs'), j]) * 100)
        if abs(cv['control_pct'] - hsA) > 1e-12 or abs(cv['relative']['mean'] - 100 * dA['mean'] / hsA) > 1e-9:
            bad.append(f'{lvl} E converter S A')
    floor_unit, floor_e_bad = bool(ok), list(bad)            # completed with the cells in check 12 (10 devices)

    # 7. the E8.1 labels quoted are those of the E8.1 result files
    P = m.input_paths(cfg, argparse.Namespace(synthetic=None, reference=None))
    j81, e81 = e3sim.load_json(P['e81_cells_json']), e3sim.load_json(P['e81_episodes_json'])
    L = m.e81_labels(j81, e81)
    txt = open(os.path.join(HERE, 'results', 'E81_cells_cifar100.txt'), encoding='utf-8').read()
    etxt = open(os.path.join(HERE, 'results', 'E81_episodes_cifar100.txt'), encoding='utf-8').read()
    bad = []
    for key, title in (('CL2N_PCMLike', '[CL2N + PCMLike]'), ('CL2N_Hermes', '[CL2N + Hermes]')):
        block = txt.split(title)[1]
        line = next(x for x in block.splitlines() if x.strip().startswith('T1 adequate reads'))
        listed = line.split('(two-sided):')[1].split('|')[0].strip()
        mine = ', '.join(k for k, v in L[key]['T1'].items() if v) or 'none'
        if listed != mine or str(L[key]['T1_smallest_adequate_bits_by_noise']) not in line:
            bad.append(f'{key} T1')
    if str(L['T4']['by_converter']) not in etxt or str(L['T4']['reads_all_intervals_inside']) not in etxt:
        bad.append('T4')
    if 'PRESENT AND REMOVED' not in L['CL2N_PCMLike']['T2'].values() or 'T2' in L['CL2N_Hermes']:
        bad.append('T2')
    # the as-written T3 level of E8.1 from its flags: on a constructed copy where it differs from the level of the frozen code
    jx = copy.deepcopy(j81)
    tx = jx['settings']['CL2N_PCMLike']['statements']['T3']['M8']
    g0 = cfg['parts']['M']['col_gain_sd'][0]
    tx['by_cell'][f'M M8 gain {g0:g}'].update(single_chip_ok=True, age_ok=False)
    tx['no_trimming_needed_up_to']['gain_sd'] = max(tx['no_trimming_needed_up_to']['gain_sd'], g0)
    Lx = m.e81_labels(jx, e81, cfg)
    if Lx['CL2N_PCMLike']['T3']['M8']['no_trimming_needed_up_to_as_written']['gain_sd'] != 0.0 or \
            Lx['CL2N_PCMLike']['T3']['M8']['no_trimming_needed_up_to']['gain_sd'] != tx['no_trimming_needed_up_to']['gain_sd']:
        bad.append('E8.1 as-written T3 level not taken from the flags')
    out.append(('the E8.1 labels quoted next to E8.6 are those printed in the E8.1 result files', not bad, ', '.join(bad)))

    # 8. feature selection and hash rules
    want = dict(feat='e35_backbone/features/features_cifar100_cfscil.npz', novel='e35_backbone/features/features_cifar100_cfscil_novel_train.npz',
                cec='e1_fscil/features/features_cifar100_cec.npz', e35_runs='e35_backbone/results/e35_cifar100_runs.npz',
                e351_runs='e35_backbone/results/e351_cifar100_runs.npz', e8_runs='e8_periph/results/e8_cifar100_runs.npz',
                e81_runs='e8_periph/results/e81_cells_cifar100_runs.npz')
    bad = [k for k, v in want.items() if os.path.normpath(P[k]) != os.path.normpath(os.path.join(m.EXP, *v.split('/')))]
    pins = cfg['features_sha256']
    h_ok = dict(pins)
    if m.check_feature_hashes(h_ok, cfg, False) is not None or m.check_feature_hashes(h_ok, cfg, True) is None:
        bad.append('hash rules (pinned)')
    for k in pins:
        h = dict(pins, **{k: '0' * 64})
        if m.check_feature_hashes(h, cfg, False) is None or (k in m.check_feature_hashes(h, cfg, False)) is False:
            bad.append(f'real run with {k} changed')
        if m.check_feature_hashes({kk: '0' * 64 if kk != k else pins[k] for kk in pins}, cfg, True) is None:
            bad.append(f'code test with real {k}')
    if m.check_feature_hashes({k: '0' * 64 for k in pins}, cfg, True) is not None:
        bad.append('code test with synthetic files')
    if m.check_result_files(cfg, P, False):
        bad.append('published result files: ' + str(m.check_result_files(cfg, P, False)))
    for k in ('e8_runs', 'e351_runs', 'e81_cells_json'):
        cw = copy.deepcopy(cfg)
        cw['depends_on']['inputs'][k]['sha256'] = '0' * 64
        if m.check_result_files(cw, P, False) != [k]:
            bad.append(f'a wrong pin of {k} is not found')
    out.append(('feature selection: the plan paths, the hash rules for real runs and code tests, the pinned result files', not bad, ', '.join(bad)))

    # 9. draws
    rec = [e9s.episode_features(feat, novel, e, base)[1] for e in range(6)]
    meta = dict(draws=rec, episode_base_seed=base)
    d0 = m.check_draws(novel, meta, base, [1, 2, 3, 4, 5])
    m1 = copy.deepcopy(meta)
    m1['draws'][3]['order'] = m1['draws'][3]['order'][::-1]
    m2 = copy.deepcopy(meta)
    m2['draws'][2]['support_index'][0] = -1
    d1, d2 = m.check_draws(novel, m1, base, [1, 2, 3, 4, 5]), m.check_draws(novel, m2, base, [1, 2, 3, 4, 5])
    d3 = m.check_draws(novel, meta, base + 1, [1, 2, 3, 4, 5])
    ok = (d0['ok'] and not d1['ok'] and d1['mismatching'] == [3] and not d2['ok'] and d2['mismatching'] == [2] and not d3['ok']
          and cfg['parts']['E']['episodes'] == list(range(1, 51)) == c81['parts']['E']['episodes']
          and cfg['parts']['E']['read_episodes'] == list(range(1, 11)) == c81['parts']['E']['read_episodes'])
    out.append(('draws: recorded draws accepted, a changed order / support image / base seed detected; the episodes of E8.1', bool(ok), ''))

    # 10. regression wiring on synthetic references
    tmp = tempfile.mkdtemp(prefix='e86_selftest_')
    try:
        inp, ref = os.path.join(tmp, 'inputs'), os.path.join(tmp, 'reference')
        write_inputs(inp, feat, novel, cec)
        make_references(feat, novel, cec, ref, cfg, n_ep=4)
        Pt = m.input_paths(cfg, argparse.Namespace(synthetic=inp, reference=ref))
        tk, isd = m.standard_tasks(feat, m.settings_of(cfg)), m.input_sd(feat, m.settings_of(cfg))
        reg = m.run_regressions(cfg, cfgs, Pt, True, feat, novel, cec, mo, wt, dts, [1, 2, 3, 4], tk, isd)
        good = all(v['ok'] for v in reg.values()) and {k.split()[0] for k in reg} == {'R1', 'R2', 'R3', 'R4', 'D'}
        caught = []
        for fname, key in (('e8_cifar100_runs_reference.npz', 'CL2N_PCMLike_acc_base'), ('e81_cells_cifar100_runs_reference.npz', 'CL2N_PCMLike_per_stream'),
                           ('e81_cells_cifar100_runs_reference.npz', 'CL2N_Hermes_gain_err'), ('e35_cifar100_runs_reference.npz', 'CL2N_Hermes_acc_sess'),
                           ('e35_cifar100_runs_reference.npz', 'CL2N_PCMLike_capture'), ('e351_cifar100_runs_reference.npz', 'CL2N_PCMLike_acc_novel'),
                           ('e351_cifar100_runs_reference.npz', 'CL2N_Hermes_to_younger')):
            path = os.path.join(ref, fname)
            keep = os.path.join(tmp, 'keep.npz')
            shutil.copy(path, keep)
            z = m.load_arrays(path)
            a = z[key].copy()
            if fname.startswith('e351'):
                idx = (int(cfg['regression']['code_tests']['R4_episode']), 1, m.IND, POL19.index('S2'), j) + (() if a.ndim == 5 else (-1,))
            elif fname.startswith('e35_'):
                idx = (0, m.IND, POL19.index('Hs'), j) + (() if a.ndim == 4 else (-1,))
            elif key.endswith('per_stream'):
                idx = (1, 6, 0, j, 2)
            elif key.endswith('gain_err'):
                idx = (0, 0, j, 1)
            else:
                idx = (1, 2, m.POL.index('S2'), j)
            a[idx] += 1e-12 if abs(a[idx]) > 0 else 1e-3
            z[key] = a
            np.savez(path, **z)
            rg = m.run_regressions(cfg, cfgs, Pt, True, feat, novel, cec, mo, wt, dts, [1, 2, 3, 4], tk, isd)
            caught.append(not all(v['ok'] for v in rg.values()))
            shutil.copy(keep, path)
        cs = copy.deepcopy(cfg)
        cs['regression']['code_tests']['R3_seeds'] = cfg['regression']['code_tests']['R4_seeds']
        cs['regression']['code_tests']['R1_seeds'] = [901, 905]
        rg = m.run_regressions(cs, cfgs, Pt, True, feat, novel, cec, mo, wt, dts, [1, 2, 3, 4], tk, isd)
        caught.append(not rg.get('R3 meta', {'ok': True})['ok'] and not rg.get('R1 meta', {'ok': True})['ok'])
        out.append(('regressions R1-R4 and D pass on synthetic references of the published engines and fail on one changed value or other seeds',
                    bool(good and all(caught)), regression_short(reg) + ' ' + str(caught)))

        # 11. refusals
        rs = []
        res_dir = os.path.join(tmp, 'res')
        pd = os.path.join(tmp, 'plan_ok')
        small_plan(cfg, feat, novel, pd)
        base_args = ['--synthetic', inp, '--reference', ref, '--results_dir', res_dir, '--test_episodes', '2']
        _, e = call_main(HERE, ['--part', 'cells', '--block', '1/3', '--results_dir', res_dir], no_features=True)
        rs.append(('real features under DRAFT', bool(e and 'DRAFT' in e) if str(cfg['frozen']).startswith('DRAFT') else True))
        pp = os.path.join(tmp, 'plan_pinned')
        small_plan(cfg, feat, novel, pp, **{'features_sha256.cifar100_cfscil': m.arrays_sha256(feat)})
        _, e = call_main(pp, ['--part', 'episodes'] + base_args)
        rs.append(('pinned (real) features in a code test', bool(e and 'must not use the real feature files' in e)))
        os.makedirs(res_dir, exist_ok=True)
        open(os.path.join(res_dir, 'E86_episodes_cifar100_synthetic.json'), 'w').close()
        _, e = call_main(pd, ['--part', 'episodes'] + base_args, no_features=True)
        rs.append(('outputs already written', bool(e and 'already written' in e)))
        _, e = call_main(pd, ['--part', 'episodes', '--block', '1/2'] + base_args, no_features=True)
        rs.append(('a block call while the outputs exist', bool(e and 'already written' in e)))
        os.remove(os.path.join(res_dir, 'E86_episodes_cifar100_synthetic.json'))
        open(os.path.join(res_dir, 'e86_episodes_cifar100_block1of2_synthetic.npz'), 'w').close()
        _, e = call_main(pd, ['--part', 'episodes', '--block', '1/2'] + base_args)
        rs.append(('block already written', bool(e and 'already written' in e)))
        os.remove(os.path.join(res_dir, 'e86_episodes_cifar100_block1of2_synthetic.npz'))
        pw = os.path.join(tmp, 'plan_dep')
        small_plan(cfg, feat, novel, pw, **{'depends_on.configs.e81.canonical_sha256': '0' * 64})
        _, e = call_main(pw, ['--part', 'episodes'] + base_args)
        rs.append(('a dependency that is not the pinned file', bool(e and 'is not the frozen file' in e)))
        _, e = call_main(pd, ['--part', 'episodes', '--block', '1/3'] + base_args)
        rs.append(('a number of blocks other than the plan', bool(e and 'blocks of the plan' in e)))
        po = os.path.join(tmp, 'plan_overlap')
        small_plan(cfg, feat, novel, po, **{'common.seeds': [905, 441, 442, 443, 444, 445, 446, 447, 448, 449]})
        _, e = call_main(po, ['--part', 'episodes', '--regressions_only'])
        rs.append(('device seeds overlapping the code-test seeds', bool(e and 'overlap' in e)))
        pr = os.path.join(tmp, 'plan_reg')
        small_plan(cfg, feat, novel, pr, **{'regression.code_tests.R3_seeds': [901, 902]})
        rd = os.path.join(tmp, 'res_reg')
        _, e = call_main(pr, ['--part', 'episodes', '--synthetic', inp, '--reference', ref, '--results_dir', rd, '--test_episodes', '2'])
        rs.append(('a regression that is not identical (nothing written)', bool(e and 'regression check failed' in e) and not (os.path.isdir(rd) and os.listdir(rd))))
        r1, e1 = call_main(pd, ['--part', 'episodes', '--block', '1/2'] + base_args)
        _, e = call_main(pd, ['--part', 'episodes'] + base_args, no_features=True)
        rs.append(('an unblocked call while block files exist', bool(r1 and e and 'block files of this part exist' in e)))
        for name, ch in (('retired seeds in the plan, with seeds_retired', {'common.seeds': list(range(430, 440))}),
                         ('retired seeds in the plan, without seeds_retired', {'common.seeds': list(range(430, 440)), 'common.seeds_retired': []}),
                         ('a seed of seeds_retired in the plan', {'common.seeds_retired': list(range(440, 450))})):
            px = os.path.join(tmp, 'plan_ret')
            small_plan(cfg, feat, novel, px, **ch)
            _, e = call_main(px, ['--part', 'cells', '--regressions_only'], no_features=True)
            rs.append((name, bool(e and 'retired seeds' in e)))
        pn = os.path.join(tmp, 'plan_other')
        small_plan(cfg, feat, novel, pn, **{'purpose': 'another plan'})
        shutil.copy(os.path.join(res_dir, 'e86_episodes_cifar100_block1of2_synthetic.npz'), os.path.join(tmp, 'b1.npz'))
        r2_, e2 = call_main(pn, ['--part', 'episodes', '--block', '2/2'] + base_args)
        _, e = call_main(pn, ['--part', 'episodes', '--merge', '2'] + base_args)
        rs.append(('a block written under another plan', bool(r1 and r2_ and e and 'not written under this plan' in e)))
        bad = [n for n, ok in rs if not ok]
        out.append(('refusals: ' + ', '.join(n for n, _ in rs), not bad, ', '.join(bad)))

        # 12. small end-to-end code test
        for f in os.listdir(res_dir):
            os.remove(os.path.join(res_dir, f))
        bad = []
        for i in (1, 2):
            r_, e = call_main(pd, ['--part', 'episodes', '--block', f'{i}/2'] + base_args)
            if e:
                bad.append(f'block {i}: {e}')
        r_, e = call_main(pd, ['--part', 'episodes', '--merge', '2'] + base_args)
        if e:
            bad.append(f'merge: {e}')
        one_dir = os.path.join(tmp, 'res_one')
        r_, e = call_main(pd, ['--part', 'episodes', '--synthetic', inp, '--reference', ref, '--results_dir', one_dir, '--test_episodes', '2'])
        if e:
            bad.append(f'one run: {e}')
        if not bad:
            za, zb = m.load_arrays(os.path.join(res_dir, 'e86_episodes_cifar100_runs_synthetic.npz')), m.load_arrays(os.path.join(one_dir, 'e86_episodes_cifar100_runs_synthetic.npz'))
            bad += [k for k in za if k != 'meta_json' and not np.array_equal(za[k], zb[k], equal_nan=True)]
            ja = e3sim.load_json(os.path.join(res_dir, 'E86_episodes_cifar100_synthetic.json'))
            jb = e3sim.load_json(os.path.join(one_dir, 'E86_episodes_cifar100_synthetic.json'))
            if json.dumps(ja['episodes'], sort_keys=True) != json.dumps(jb['episodes'], sort_keys=True) or ja['seeds'] != CODE_SEEDS:
                bad.append('episodes record')
        r_, e = call_main(pd, ['--part', 'cells', '--synthetic', inp, '--reference', ref, '--results_dir', one_dir])
        if e:
            bad.append(f'cells: {e}')
        else:
            jc = e3sim.load_json(os.path.join(one_dir, 'E86_cells_cifar100_synthetic.json'))
            s = jc['settings']['CL2N_PCMLike']
            zc = m.load_arrays(os.path.join(one_dir, 'e86_cells_cifar100_runs_synthetic.npz'))
            if (jc['seeds'] != CODE_SEEDS or zc['CL2N_PCMLike_acc_all'].shape[0] != 10 or not {'statements', 'relative_and_floor', 'next_to_E81'} <= set(s)
                    or s['statements']['counts'] or 'T3' not in s['relative_and_floor'] or 'T2' not in s['next_to_E81']):
                bad.append('cells record')
            L81 = m.e81_labels(j81, e81, cfg)
            with np.load(os.path.join(HERE, 'results', 'e81_cells_cifar100_runs.npz')) as z81:
                jc['_arrays'] = zc
                bad += ['side by side ' + x for x in side_by_side_check(jc, L81, z81, cfg, cfgs, cfg3, dn, j)]
                del jc['_arrays']
            bad += run_row0(feat, novel, cfg, zc, m.load_arrays(os.path.join(one_dir, 'e86_episodes_cifar100_runs_synthetic.npz')), wt, dts, mo, base)
            bad += text_problems(one_dir, jc, e3sim.load_json(os.path.join(one_dir, 'E86_episodes_cifar100_synthetic.json')))
            # the aggregate from the two records, and from constructed pairs of records (all the same; only the as-written T3 level
            # differs; a T4 converter NOT EVALUATED); refusals of records of another plan, not valid, of a real run, other seeds or features
            je = e3sim.load_json(os.path.join(one_dir, 'E86_episodes_cifar100_synthetic.json'))
            r_, e = call_main(pd, ['--part', 'aggregate', '--synthetic', inp, '--reference', ref, '--results_dir', one_dir])
            if e:
                bad.append(f'aggregate: {e}')
            else:
                ja_ = e3sim.load_json(os.path.join(one_dir, 'E86_aggregate_cifar100_synthetic.json'))
                bad += ['aggregate: ' + x for x in agg_problems(ja_, jc, je, L81, cfg)]
                ta = open(os.path.join(one_dir, 'E86_aggregate_cifar100_synthetic.txt'), encoding='utf-8').read()
                n_q = sum(len(q) if isinstance(q, list) else sum(len(v) for v in q.values()) for q in ja_['quote_rows'].values())
                if ta.count('\n    quote ') != n_q:
                    bad.append(f"aggregate text: {ta.count(chr(10) + '    quote ')} quote lines for {n_q} quote rows")
                _, e = call_main(pd, ['--part', 'aggregate', '--synthetic', inp, '--reference', ref, '--results_dir', one_dir])
                if not (e and 'already been written' in e):
                    bad.append('aggregate written twice')

            def agg_of(c_, e_, name):
                ag = os.path.join(tmp, 'res_agg_' + name)
                shutil.rmtree(ag, ignore_errors=True)
                os.makedirs(ag)
                for part_, r__ in (('cells', c_), ('episodes', e_)):
                    with open(os.path.join(ag, f'E86_{part_}_cifar100_synthetic.json'), 'w', encoding='utf-8') as f:
                        json.dump(r__, f)
                return call_main(pd, ['--part', 'aggregate', '--synthetic', inp, '--reference', ref, '--results_dir', ag]), ag
            cs_, es_ = records_like_e81(jc, je, L81, cfg)
            (r_, e), ag = agg_of(cs_, es_, 'same')
            if e:
                bad.append(f'aggregate of equal labels: {e}')
            else:
                ja_ = e3sim.load_json(os.path.join(ag, 'E86_aggregate_cifar100_synthetic.json'))
                bad += ['aggregate of equal labels: ' + x for x in agg_problems(ja_, cs_, es_, L81, cfg)]
                ta = open(os.path.join(ag, 'E86_aggregate_cifar100_synthetic.txt'), encoding='utf-8').read()
                if not ja_['holds'] or ja_['sentence'] != cfg['wording_aggregate']['sentence'] or ('sentence: ' + cfg['wording_aggregate']['sentence']) not in ta:
                    bad.append('aggregate of equal labels: holds / sentence')
            key0 = m.setting_key(*m.settings_of(cfg)[0])
            ca, ea = copy.deepcopy(cs_), copy.deepcopy(es_)
            frt = ca['settings'][key0]['relative_and_floor']['T3']['M8']['no_trimming_needed_up_to_as_written']['offset_steps']
            lv_ = [v for v in cfg['parts']['M']['col_off_steps'] if v != frt['level']]
            frt['level'] = lv_[0] if frt['level'] == 0.0 else 0.0
            (r_, e), ag = agg_of(ca, ea, 'as_written')
            if e:
                bad.append(f'aggregate with the as-written level changed: {e}')
            else:
                ja_ = e3sim.load_json(os.path.join(ag, 'E86_aggregate_cifar100_synthetic.json'))
                bad += ['aggregate with the as-written level changed: ' + x for x in agg_problems(ja_, ca, ea, L81, cfg)]
                if ja_['differ'] != ['T3 M8 no_trimming_needed_up_to_as_written'] or ja_['holds'] or ja_['sentence'] is not None:
                    bad.append(f"aggregate with the as-written level changed: differ {ja_['differ']}")
            cn, en = copy.deepcopy(cs_), copy.deepcopy(es_)
            en['episodes']['T4']['by_converter']['S A'] = 'NOT EVALUATED'
            (r_, e), ag = agg_of(cn, en, 'not_evaluated')
            if e:
                bad.append(f'aggregate with NOT EVALUATED: {e}')
            else:
                ja_ = e3sim.load_json(os.path.join(ag, 'E86_aggregate_cifar100_synthetic.json'))
                ta = open(os.path.join(ag, 'E86_aggregate_cifar100_synthetic.txt'), encoding='utf-8').read()
                bad += ['aggregate with NOT EVALUATED: ' + x for x in agg_problems(ja_, cn, en, L81, cfg)]
                if (ja_['not_evaluated'] != ['T4 S A'] or ja_['differ'] or ja_['holds'] or ja_['sentence'] is not None
                        or cfg['wording_aggregate']['not_evaluated'] not in ta):
                    bad.append(f"aggregate with NOT EVALUATED: {ja_['not_evaluated']} {ja_['differ']}")
            for what, part_, change in (('another plan', 'cells', dict(config_sha256='0' * 64)), ('not valid', 'cells', dict(valid=False)),
                                        ('a real run', 'cells', dict(code_test=False)), ('another plan', 'episodes', dict(config_sha256='0' * 64)),
                                        ('not valid', 'episodes', dict(valid=False)), ('a real run', 'episodes', dict(code_test=False)),
                                        ('other seeds', 'episodes', dict(seeds=list(range(440, 450)))),
                                        ('other features', 'episodes', dict(features_sha256=dict(je['features_sha256'], cifar100_cfscil='0' * 64)))):
                c_, e_ = copy.deepcopy(jc), copy.deepcopy(je)
                (c_ if part_ == 'cells' else e_).update(change)
                (r_, e), _ = agg_of(c_, e_, 'refuse')
                if not (e and ('was not written under this plan' in e or 'differ in features or device seeds' in e)):
                    bad.append(f'the aggregate accepts a {part_} record of {what}')
            c_ = copy.deepcopy(jc)                                          # a record whose labels are not those of wording_aggregate.labels
            c_['settings'][key0]['statements']['T2']['by_cell'].pop(f"R B {cfg['parts']['R']['in_k'][-1]:g} sd")
            (r_, e), _ = agg_of(c_, copy.deepcopy(je), 'labels')
            if not (e and 'not those of wording_aggregate.labels' in e):
                bad.append('the aggregate accepts a record with other labels')
            # the cells in the three blocks of the plan and merged = the one run; a block whose cells are not those of the plan is refused
            cb = os.path.join(tmp, 'res_cb')
            args_cb = ['--synthetic', inp, '--reference', ref, '--results_dir', cb]
            for i in (1, 2, 3):
                _, e = call_main(pd, ['--part', 'cells', '--block', f'{i}/3'] + args_cb)
                if e:
                    bad.append(f'cells block {i}: {e}')
            cb2 = os.path.join(tmp, 'res_cb2')
            shutil.copytree(cb, cb2)
            _, e = call_main(pd, ['--part', 'cells', '--merge', '3'] + args_cb)
            if e:
                bad.append(f'cells merge: {e}')
            else:
                zm = m.load_arrays(os.path.join(cb, 'e86_cells_cifar100_runs_synthetic.npz'))
                bad += [f'cells merged {k}' for k in zc if k != 'meta_json' and not np.array_equal(zc[k], zm[k], equal_nan=True)]
                jm = e3sim.load_json(os.path.join(cb, 'E86_cells_cifar100_synthetic.json'))
                if json.dumps(jm['settings'], sort_keys=True) != json.dumps(jc['settings'], sort_keys=True):
                    bad.append('cells merged record')
            for what, change, msg in (('other cells', lambda t: t.update(cells={k: v[::-1] for k, v in t['cells'].items()}), 'does not hold the cells the plan gives it'),
                                      ('the retired seeds', lambda t: t.update(seeds=list(range(430, 440))), 'was not written under this plan'),
                                      ('another plan', lambda t: t.update(config_sha256='0' * 64), 'was not written under this plan'),
                                      ('another driver', lambda t: t.update(driver_sha256_lf='0' * 64), 'was not written under this plan'),
                                      ('another block index', lambda t: t.update(block=[2, 3]), 'was not written under this plan')):
                cbx = os.path.join(tmp, 'res_cbx')
                shutil.rmtree(cbx, ignore_errors=True)
                shutil.copytree(cb2, cbx)
                bf = os.path.join(cbx, 'e86_cells_cifar100_block1of3_synthetic.npz')
                zt = m.load_arrays(bf)
                mt = json.loads(str(zt.pop('meta_json')))
                change(mt)
                np.savez(bf, meta_json=json.dumps(mt), **zt)
                _, e = call_main(pd, ['--part', 'cells', '--merge', '3', '--synthetic', inp, '--reference', ref, '--results_dir', cbx])
                if not (e and msg in e):
                    bad.append(f'a block with {what} is not refused at the merge')
            full10 = {m.setting_key(r_, mo_): m81.make_cells(cfg, si) for si, (r_, mo_) in enumerate(settings)}
            cells_out = cells_checks(cfg, cfg3, zc, full10, settings, dn, j, floor_unit, floor_e_bad)
        out.append(('small end-to-end code test: part E and the cells in the blocks of the plan and merged = one run (a block with other cells refused); '
                    'seeds 900-909; row 0 of S ideal, S B, R B 2 sd and of S B on episode 1 recomputed directly; every side-by-side field; the aggregate',
                    not bad, '; '.join(bad[:3])))
        out += cells_out if 'cells_out' in locals() else [('checks 4 and 6 on the cells of the code test', False, 'the cells run failed')]
    except Exception as ex:                                   # a step that could not run is a failed check, not a crash
        out.append(('checks 10-12 ran to the end', False, f'{type(ex).__name__}: {str(ex)[:200]}'))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def cells_checks(cfg, cfg3, merged, full, settings, dn, j, ok_unit, bad_e):
    """checks 4 and 6 on the arrays of a cells run with the 10 code-test devices (the rules need 10 devices)."""
    out = []
    F = cfg['floor']
    # 4. label_tests = against_reference
    bad = []
    margin = cfg3['rules']['equivalence_margin_pp']
    for si, (rep, mod) in enumerate(settings):
        key = m.setting_key(rep, mod)
        res, _ = m.setting_res(merged, key)
        cells = full[key]
        labels = [c['label'] for c in cells]
        for c in cells:
            if c['ref'] == c['label']:
                continue
            for fam, (a, b, mets, _) in m.FAMILIES.items():
                t = m.label_tests(res, labels, c['label'], c['ref'], a, b, mets, cfg3)
                ar = m81.against_reference(res, labels, c['label'], c['ref'], a, b, mets, cfg3, margin)
                w = max(t, key=lambda x: max(abs(x['lo90']), abs(x['hi90'])))
                if (sum(x['lo90'] > -margin and x['hi90'] < margin for x in t) != ar['intervals_inside'] or len(t) != ar['of']
                        or [w['lo90'], w['hi90']] != ar['widest_interval']):
                    bad.append(f'{key} {c["label"]} {fam}')
    out.append(('label_tests reproduce e81_simulation.against_reference for every cell and family', not bad, ', '.join(bad[:4])))

    bad = list(bad_e)
    for lvl in (float(F['level_pct']), 0.0, 100.0):
        cl = copy.deepcopy(cfg)
        cl['floor']['level_pct'] = lvl
        for si, (rep, mod) in enumerate(settings):
            key = m.setting_key(rep, mod)
            res, ge = m.setting_res(merged, key)
            cells = full[key]
            D = e8m.describe(res, ge, cells, cfg3, dn, j)
            stt = m81.statements(D, res, cells, cfg, cfg3, j)
            fr = m.floor_report_cells(stt, res, cells, cl, cfg3, dn, j)
            t1, t3 = my_floor_cells(res, cells, stt, lvl, j)
            labels_ = [c['label'] for c in cells]
            for read, x in fr['T1'].items():
                c0 = labels_.index('S ideal')
                for fam_, pol in (('S2_accuracy', 'S2'), ('age_effect', 'Hs')):
                    lowest = x['families'][fam_]['control_lowest_pct']
                    for mm, v in lowest.items():
                        if abs(v - (res[mm][:, c0, m.POL.index(pol), :] * 100).mean(0).min()) > 1e-12:
                            bad.append(f'{lvl} {key} control level {read} {fam_} {mm}')
            for read, x in fr['T1'].items():
                if (x['floor_mark']['metrics'] if x['floor_mark'] else None) != t1[read]:
                    bad.append(f'{lvl} {key} T1 {read}')
            for p, x in fr.get('T3', {}).items():
                for lab, y in x['by_cell'].items():
                    got = tuple((y[k]['metrics'] if y[k] else None) for k in ('removal_unaffected_floor_mark', 'no_trimming_needed_floor_mark',
                                                                                  'no_trimming_needed_as_written_floor_mark'))
                    if got != t3[lab]:
                        bad.append(f'{lvl} {key} T3 {lab}')
            # one relative row recomputed from the arrays
            labels = [c['label'] for c in cells]
            lab = 'C ideal dev_8_0.5'
            row = m.at(fr['T1']['dev_8_0.5']['families']['S2_accuracy']['tests'], 'newest', dn[j])
            ci, c0 = labels.index(lab), labels.index('S ideal')
            d = (res['newest'][:, ci, m.POL.index('S2'), j] - res['newest'][:, c0, m.POL.index('S2'), j]) * 100
            cc = (res['newest'][:, c0, m.POL.index('S2'), j] * 100).mean()
            sd = e8m.stat(d, cfg3)
            if abs(row['control_pct'] - cc) > 1e-12 or (cc > 0 and abs(row['relative']['mean'] - 100 * sd['mean'] / cc) > 1e-9) or row['floor'] != (cc <= lvl):
                bad.append(f'{lvl} {key} relative row')
            sens = False
            for ci_, lab_ in enumerate(labels):
                nr = fr['newest_S2_minus_Hs'][lab_]
                hs = (res['newest'][:, ci_, m.POL.index('Hs'), j] * 100).mean()
                sens = sens or abs(hs - (res['newest'][:, ci_, m.POL.index('S2'), j] * 100).mean()) > 1e-9
                if abs(nr['control_pct'] - hs) > 1e-12:
                    bad.append(f'{lvl} {key} newest pair control {lab_}')
            if not sens:
                bad.append(f'{key}: no cell where S2 and Hs differ (the check would not see a wrong control)')
            # the "up to" summaries of T3 with every level passing (so that each summary mark is sensitive to its family)
            if 'T3' in stt:
                st2 = copy.deepcopy(stt)
                for p_, x_ in st2['T3'].items():
                    for y_ in x_['by_cell'].values():
                        y_['age_ok'] = y_['single_chip_ok'] = True
                    for nm in ('removal_unaffected_up_to', 'no_trimming_needed_up_to'):
                        x_[nm] = dict(offset_steps=cfg['parts']['M']['col_off_steps'][-1], gain_sd=cfg['parts']['M']['col_gain_sd'][-1])
                fr2 = m.floor_report_cells(st2, res, cells, cl, cfg3, dn, j)
                c_of = {c['label']: c['ref'] for c in cells}
                for p_, x_ in fr2['T3'].items():
                    for nm, pol, mets in (('removal_unaffected_up_to', 'Hs', ('acc_base', 'acc_novel')),
                                          ('no_trimming_needed_up_to', 'S2', ('acc_base', 'acc_novel', 'acc_all', 'newest'))):
                        for kind, unit in (('off', 'offset_steps'), ('gain', 'gain_sd')):
                            levels = cfg['parts']['M']['col_off_steps' if kind == 'off' else 'col_gain_sd']
                            ms = set()
                            for v_ in levels:
                                c0_ = labels.index(c_of[f'M {p_} {kind} {v_:g}'])
                                ms |= {mm for mm in mets if (res[mm][:, c0_, m.POL.index(pol), :] * 100).mean(0).min() <= lvl}
                            got = x_[nm][unit]['floor_mark']['metrics'] if x_[nm][unit]['floor_mark'] else []
                            if got != sorted(ms):
                                bad.append(f'{lvl} {key} T3 summary {p_} {nm} {unit}')
    out.append(('FLOOR: boundary at the level, the mark text, marks of T1, T3 and the T4 reads recomputed from the arrays at levels 10, 0, 100',
                bool(ok_unit and not bad), ', '.join(bad[:4])))
    # T1 per score path, quote rows and summaries; T3 on constructed statements (as written, top level of a summary)
    bad = []
    key = m.setting_key(*settings[0])
    res, ge = m.setting_res(merged, key)
    cells = full[key]
    labels = [c['label'] for c in cells]
    D = e8m.describe(res, ge, cells, cfg3, dn, j)
    stt = m81.statements(D, res, cells, cfg, cfg3, j)
    lowS2 = lambda ref, mm: (res[mm][:, labels.index(ref), m.POL.index('S2'), :] * 100).mean(0).min()          # noqa: E731
    gaps = sorted(((abs(lowS2('S ideal', mm) - lowS2('S A', mm)), mm) for mm in m.MET4), reverse=True)
    gap, mm0 = gaps[0]
    lvl_sep = (lowS2('S ideal', mm0) + lowS2('S A', mm0)) / 2            # a level that marks one score path and not the other
    st_all = copy.deepcopy(stt)                                            # every read adequate, so that every mark is computed
    for x in st_all['T1']['by_read'].values():
        x['adequate'] = True
    st_mix = copy.deepcopy(stt)                                            # the gain-12 read adequate, its offset reads not
    for k, x in st_mix['T1']['by_read'].items():
        x['adequate'] = k == cfg['parts']['C']['gain_12_read']
    for lvl in (lvl_sep, 100.0):
        cl = copy.deepcopy(cfg)
        cl['floor']['level_pct'] = lvl
        fr = m.floor_report_cells(st_all, res, cells, cl, cfg3, dn, j)
        ref_of = {c['label']: c['ref'] for c in cells}

        def low(lab, pol, mets):
            c0 = labels.index(ref_of[lab])
            return sorted(mm for mm in mets if mm in m.MET4 and (res[mm][:, c0, m.POL.index(pol), :] * 100).mean(0).min() <= lvl)
        sep_seen = False
        for read, x in fr['T1'].items():
            paths = [('ideal', f'C ideal {read}')] + ([('A', f'C A {read}')] if stt['T1']['by_read'][read]['with_score_A'] is not None else [])
            want_q = []
            for p_, lab in paths:
                fams = dict(S2_accuracy=low(lab, 'S2', m.MET4), age_effect=low(lab, 'Hs', ('acc_base', 'acc_novel')))
                ms = sorted(set(fams['S2_accuracy']) | set(fams['age_effect']))
                got = x['floor_mark_by_path'][p_]
                if (got['metrics'] if got else []) != ms:
                    bad.append(f'{lvl:.3f} T1 {read} path {p_}')
                for f_ in ('S2_accuracy', 'age_effect'):
                    for mm in fams[f_]:
                        rels = [my_rel_at(res, labels, lab, ref_of[lab], f_, mm, jj, cfg3) for jj in range(len(dn))]
                        cand = [(abs(v), -jj, jj) for jj, v in enumerate(rels) if v is not None]
                        want_q.append((lab, p_, f_, mm, rels[j], dn[max(cand)[2]] if cand else None))
            if len(paths) == 2 and (x['floor_mark_by_path']['ideal'] or {}).get('metrics') != (x['floor_mark_by_path']['A'] or {}).get('metrics'):
                sep_seen = True
            got_q = [(q['cell'], q['score_path'], q['family'], q['metric'], q['at_decision']['relative']['mean'] if q['at_decision']['relative'] else None,
                      q['largest']['offset'] if q['largest'] else None) for q in x['quote']]
            if len(got_q) != len(want_q) or any(a_[:4] != b_[:4] or not close(a_[4], b_[4]) or a_[5] != b_[5] for a_, b_ in zip(got_q, want_q)):
                bad.append(f'{lvl:.3f} T1 quote rows {read}')
        if lvl == lvl_sep and not sep_seen:
            bad.append(f'no read whose two score paths differ at level {lvl:.3f} (the test would not see a path mix-up)')
        # T1 summaries: the union of the marks of the reads they rest on
        for n, b in st_all['T1']['smallest_adequate_bits_by_noise'].items():
            reads = [] if b is None else [f'dev_{bb}_{nn}' for bb in (8, 9, 10) if bb >= b for nn in ('0', '0.5', '1') if float(nn) <= float(n)]
            ms = sorted({mm for r in reads for mm in ((fr['T1'][r]['floor_mark'] or {}).get('metrics', []))})
            got = fr['T1_summaries']['smallest_adequate_bits_by_noise'][n]
            if got['reads'] != reads or (got['floor_mark']['metrics'] if got['floor_mark'] else []) != ms or got['bits'] != b:
                bad.append(f'{lvl:.3f} T1 summary bits {n}')
            if json.dumps(got['quote'], sort_keys=True) != json.dumps([q for r in reads for q in fr['T1'][r]['quote']], sort_keys=True):
                bad.append(f'{lvl:.3f} T1 summary bits {n} quote')
        g12 = cfg['parts']['C']['gain_12_read']
        for st_v, tag in ((st_all, 'all adequate'), (st_mix, 'only the gain-12 read adequate')):
            fr_v = fr if st_v is st_all else m.floor_report_cells(st_v, res, cells, cl, cfg3, dn, j)
            g = fr_v['T1_summaries']['gain_12_read']
            if (g['without_offset']['floor_mark'] != fr_v['T1'][g12]['floor_mark'] or g['without_offset']['quote'] != fr_v['T1'][g12]['quote']
                    or any(v['floor_mark'] != fr_v['T1'][k]['floor_mark'] or v['quote'] != fr_v['T1'][k]['quote'] for k, v in g['with_offset'].items())):
                bad.append(f'{lvl:.3f} T1 summary gain 12 ({tag})')
            if st_v is st_mix and not any(fr_v['T1'][k]['floor_mark'] != fr_v['T1'][g12]['floor_mark'] for k in g['with_offset']):
                bad.append(f'{lvl:.3f} gain-12 summary test not sensitive')
    # T3 on constructed statements: single_chip_ok without age_ok at the second offset level, and summaries at the smallest level
    st3 = copy.deepcopy(stt)
    P_ = cfg['parts']['M']
    for p_, x in st3['T3'].items():
        for kind, lv in (('off', 'col_off_steps'), ('gain', 'col_gain_sd')):
            for i_, v in enumerate(P_[lv]):
                y = x['by_cell'][f'M {p_} {kind} {v:g}']
                y['single_chip_ok'] = i_ <= 1
                y['age_ok'] = i_ == 0 or (kind == 'gain' and i_ <= 1)
        x['no_trimming_needed_up_to'] = dict(offset_steps=P_['col_off_steps'][1], gain_sd=P_['col_gain_sd'][1])
        x['removal_unaffected_up_to'] = dict(offset_steps=P_['col_off_steps'][0], gain_sd=P_['col_gain_sd'][1])
    cl = copy.deepcopy(cfg)
    cl['floor']['level_pct'] = 100.0
    fr3 = m.floor_report_cells(st3, res, cells, cl, cfg3, dn, j)
    for p_, x in fr3['T3'].items():
        aw = x['no_trimming_needed_up_to_as_written']
        if aw['offset_steps']['level'] != P_['col_off_steps'][0] or aw['gain_sd']['level'] != P_['col_gain_sd'][1]:
            bad.append(f'T3 {p_} as written: {aw["offset_steps"]["level"]}, {aw["gain_sd"]["level"]}')
        if x['by_cell'][f'M {p_} off {P_["col_off_steps"][1]:g}']['no_trimming_needed_as_written']:
            bad.append(f'T3 {p_} as written true without removal unaffected')
        for name, fams in (('removal_unaffected_up_to', (('Hs', ('acc_base', 'acc_novel')),)),
                           ('no_trimming_needed_up_to', (('S2', m.MET4),)),
                           ('no_trimming_needed_up_to_as_written', (('S2', m.MET4), ('Hs', ('acc_base', 'acc_novel'))))):
            for unit in ('offset_steps', 'gain_sd'):
                s_ = x[name][unit]
                c0 = labels.index(f'S {p_}')
                ms = sorted({mm for pol, mets in fams for mm in mets if (res[mm][:, c0, m.POL.index(pol), :] * 100).mean(0).min() <= 100.0}) if s_['level'] > 0 else []
                if (s_['floor_mark']['metrics'] if s_['floor_mark'] else []) != ms:
                    bad.append(f'T3 {p_} {name} {unit} mark')
                kind = 'off' if unit == 'offset_steps' else 'gain'
                lv = P_['col_off_steps' if kind == 'off' else 'col_gain_sd']
                if s_['cells'] != [f'M {p_} {kind} {v:g}' for v in lv if v <= s_['level'] and s_['level'] > 0]:
                    bad.append(f'T3 {p_} {name} {unit} cells')
                # the quote rows: every passing cell, every family the label rests on, every metric of that family at or below the level
                fam_of = dict(removal_unaffected_up_to=(('age_effect', 'Hs', ('acc_base', 'acc_novel')),),
                              no_trimming_needed_up_to=(('S2_accuracy', 'S2', m.MET4),),
                              no_trimming_needed_up_to_as_written=(('S2_accuracy', 'S2', m.MET4), ('age_effect', 'Hs', ('acc_base', 'acc_novel'))))[name]
                want_rows = [(c_, p_, f_, mm) for c_ in s_['cells'] for f_, pol, mets in fam_of for mm in sorted(mets)
                             if (res[mm][:, c0, m.POL.index(pol), :] * 100).mean(0).min() <= 100.0]
                if [(q['cell'], q['score_path'], q['family'], q['metric']) for q in s_['quote']] != want_rows:
                    bad.append(f'T3 {p_} {name} {unit} quote rows')
                for q in s_['quote']:                                 # the values at the decision offset and at the largest |relative|
                    rels = [my_rel_at(res, labels, q['cell'], f'S {p_}', q['family'], q['metric'], jj, cfg3) for jj in range(len(dn))]
                    cand = [(abs(v), -jj, jj) for jj, v in enumerate(rels) if v is not None]
                    got_d = q['at_decision']['relative']['mean'] if q['at_decision']['relative'] else None
                    if (q['at_decision']['offset'] != dn[j] or not close(got_d, rels[j])
                            or (q['largest']['offset'] if q['largest'] else None) != (dn[max(cand)[2]] if cand else None)
                            or (q['largest'] and not close(q['largest']['relative']['mean'], rels[max(cand)[2]]))):
                        bad.append(f'T3 {p_} {name} {unit} quote values {q["cell"]} {q["family"]} {q["metric"]}')
                        break
    out.append(('T1 marks by score path (a level that separates the paths), quote rows and summaries; T3 as written and its "up to" levels on '
                'constructed statements (single_chip_ok without age_ok; a summary at the smallest level)', not bad, ', '.join(bad[:4])))
    return out


def regression_short(reg):
    return ', '.join(f"{k} {'ok' if v['ok'] else 'DIFFERENT'}" for k, v in reg.items())


def seeds_of(c):
    found = set()

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, path + '.' + k)
        elif isinstance(o, list):
            if o and all(isinstance(x, int) and not isinstance(x, bool) for x in o):
                if 'seed' in path.lower():
                    found.update(o)
            else:
                for v in o:
                    walk(v, path)
    walk(c, '')
    return found


# ---------------------------------------------------------------- full-size synthetic inputs and references
def make_synthetic(folder, n_ep):
    t0 = time.time()
    cfg = plan()
    lay = t351.real_layout()
    feat, novel = t351.synthetic_set(512, lay, seed=8601, scale=1.0, mean_scale=0.35)
    for s in range(8602, 8700):
        cec, _ = t351.synthetic_set(64, lay, seed=s, scale=1.0, mean_scale=0.75)
        if 3.0 * (e8m.input_range(cec, 'CL2N') / 3.0) == e8m.input_range(cec, 'CL2N'):
            break
    cec['ckpt_fc'] = np.zeros((100, 64), dtype=np.float32)
    assert all(list(feat[k].shape) == list(v) for k, v in cfg['standard_features_shapes'].items())
    assert list(novel['novel_train_feats'].shape) == list(cfg['novel_features_shape'])
    write_inputs(os.path.join(folder, 'inputs'), feat, novel, cec)
    print(f'synthetic inputs written ({time.time() - t0:.0f} s): C-FSCIL stand-in {m.arrays_sha256(feat)[:16]}..., novel {m.arrays_sha256(novel)[:16]}..., '
          f'CEC stand-in {m.arrays_sha256(cec)[:16]}... (seed {s})')
    make_references(feat, novel, cec, os.path.join(folder, 'reference'), cfg, n_ep)
    print(f'synthetic references written ({time.time() - t0:.0f} s)')


def compare_runs(a, b, part):
    za = m.load_arrays(os.path.join(a, f'e86_{part}_cifar100_runs_synthetic.npz'))
    zb = m.load_arrays(os.path.join(b, f'e86_{part}_cifar100_runs_synthetic.npz'))
    bad = [k for k in za if k != 'meta_json' and (k not in zb or not np.array_equal(za[k], zb[k], equal_nan=True))] + [k for k in zb if k not in za]
    ja = e3sim.load_json(os.path.join(a, f'E86_{part}_cifar100_synthetic.json'))
    jb = e3sim.load_json(os.path.join(b, f'E86_{part}_cifar100_synthetic.json'))
    sec = 'settings' if part == 'cells' else 'episodes'
    same = json.dumps(ja[sec], sort_keys=True) == json.dumps(jb[sec], sort_keys=True)
    print(f'{part}: one run against the merged blocks: arrays {"IDENTICAL" if not bad else "DIFFERENT " + str(bad[:5])} ({len(za) - 1} arrays); '
          f'description and statements {"IDENTICAL" if same else "DIFFERENT"}')
    return not bad and same


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--make_synthetic', default=None)
    ap.add_argument('--episodes', type=int, default=4)
    ap.add_argument('--compare_blocks', nargs=2, default=None)
    ap.add_argument('--part', default='episodes')
    a = ap.parse_args()
    if a.make_synthetic:
        make_synthetic(a.make_synthetic, a.episodes)
        raise SystemExit(0)
    if a.compare_blocks:
        raise SystemExit(0 if compare_runs(a.compare_blocks[0], a.compare_blocks[1], a.part) else 1)
    t = time.time()
    res = checks()
    for name, ok, detail in res:
        print(('PASS  ' if ok else 'FAIL  ') + name + (f' ({detail})' if detail else ''))
    print(f'{sum(bool(ok) for _, ok, _ in res)} of {len(res)} checks passed ({time.time() - t:.0f} s)')
    raise SystemExit(0 if all(ok for _, ok, _ in res) else 1)
