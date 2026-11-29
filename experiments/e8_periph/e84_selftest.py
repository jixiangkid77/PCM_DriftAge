"""Self-tests of e84_simulation.py (random arrays, hand-made result arrays and small synthetic features in a temporary
folder outside the tree; device seeds of the code tests only). The engine, the rule and the cells are those of E8.2,
whose own checks are in its plan; here I test their use in E8.4. The self-test never runs the driver on the real
features and writes nothing into the tree, also when the plan is frozen.

  1  cells: 33 cells (9 and 10 bits), labels unique; every family has a cell at every level of the plan with
     cal_shift = level; the cells that carry a label of E8.2 are the cells of E8.2 (e82_simulation.k_cells, the same
     dictionaries), among them every cell of the regression; an identity cell for every read, built as the identity
     cell of E8.2; no 8-bit cell
  2  steps in % of the full-scale weight: one step is 2 / (2**b - 2); the grids of the two reads agree in % FS within
     0.2 % (the 2**b - 2) and equal the table of the plan; the 10-bit grid is twice the 9-bit grid in steps
  3  the rule on hand-made arrays, cases A-K: cells equal to the reference except chosen cells whose S2
     accuracy is moved (newest-session +3 pp or +1.5 pp, novel-class -3 pp). A hand-made E8.2 record with several
     failing levels per read. Checked: the largest adequate level, the next level, the top of the grid, the one-sided
     levels, the relaxed reading (+1.5 pp: outside the rule, inside the relaxed margin), the cap and the stated
     tolerance, at_least, the failing tests at the next level (metric, side, removal flag) and their clause, the
     non-monotone levels, the grid index and the comparison of 9 and 10 bits, the template that applies and the
     filled sentence; case G: a cap of 0 (template capped_zero)
  4  the cap with the published records of E8.2 (results/E82_K0_<dataset>.json): smallest failing levels 0.25 / 1.0
     step (CIFAR-100) and 0.25 / 0.5 step (miniImageNet), caps 0.2 / 0.6 and 0.2 / 0.4 step
  5  the engine on a random task (device seeds 900, 901): the identity cells equal the plain reads bit for bit, a shift
     of 0 through the extended path equals the plain read, the cells of E8.4 equal the cells of E8.2 with the same label
     bit for bit, and the change of the S2 gain error of the newest session against the plain read changes sign with
     the shift and grows with its size
  6  the guards: refuse_draft on copies of the plan (frozen = DRAFT ... refuses a real run and lets a code test pass;
     frozen = a date lets it pass, tested on the function only), check_results_dir (a code test may not write into
     results/ of the tree)
  7  the driver end to end on small synthetic features (device seeds 900-909, outputs in a temporary folder): runs of
     both data set layouts are valid and name a template for every read, --combine gives the requirement and refuses a
     record of another plan, an invalid record or a record of the other kind of run; with one
     deliberately different identity pair a run is invalid and writes only the invalid record; a stop at the sentence
     stage keeps the arrays; without --results_dir it stops before loading any feature; the E8.4 files in results/ and
     logs/ of the whole tree are unchanged (names and hashes; other files that appear are reported)
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import tempfile
import numpy as np
import e84_simulation as m84
import e82_simulation as m82
import e82_sim as s82
import e8_simulation as e8m
import e3_sim as e3s
import e3_simulation as e3sim

ok_all = True


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)


HERE = m84.HERE
cfg = e3sim.load_json(os.path.join(HERE, 'e84_config.json'))
cfg82 = e3sim.load_json(os.path.join(HERE, 'e82_config.json'))
cfg3 = e3sim.load_json(os.path.join(m84.e8s.E3_DIR, 'e3_config.json'))
cfg36 = e3sim.load_json(os.path.join(m84.e8s.E3_DIR, 'e36_config.json'))
POL = m84.POL
FAM = cfg['parts']['K']['families']
print(f"e84_config.json: frozen = {cfg['frozen']!r}, SHA-256 (canonical) {e3sim.canonical_sha256(cfg)}", flush=True)

# 1 cells
cells = m84.make_cells(cfg)
labels = [c['label'] for c in cells]
c82 = {c['label']: c for c in m82.k_cells(cfg82)}
by = {c['label']: c for c in cells}
lv_ok = all(sorted(c['level'] for c in cells if c.get('family') == f) == sorted(float(x) for x in s['levels'])
            and all(c['cal_shift'] == c['level'] and c['cal'] == s['reads'][0] for c in cells if c.get('family') == f) for f, s in FAM.items())
shared = [k for k in labels if k in c82]
same = all(by[k] == c82[k] for k in shared)
reg_in = set(cfg['depends_on']['regression']['e82']['cells']) <= set(shared)
ident = all(a in by and b in by for a, b in m84.identity_pairs(cfg))
strip = lambda c: {k: v for k, v in c.items() if k not in ('label', 'cal')}
id_like = all(strip(by[a]) == strip(c82[cfg82['parts']['K']['identity_cell']['label']]) for a, _ in m84.identity_pairs(cfg))
no8 = not any('dev_8' in k for k in labels)
check('1 cells of the plan', len(cells) == 33 and len(set(labels)) == 33 and lv_ok and same and reg_in and ident and id_like and no8,
      f'{len(cells)} cells; {len(shared)} carry a label of E8.2 and equal its cells: {same}; regression cells among them: {reg_in}; identity cells: {ident}, '
      f'built as the identity cell of E8.2: {id_like}; no 8-bit cell: {no8}')

# 2 steps in % FS
fs_tab = {f: [abs(x) * m84.step_fs(s['reads'][0]) * 100 for x in s['levels'] if x > 0] for f, s in FAM.items()}
agree = max(abs(a / b - 1) for f in fs_tab for a, b in zip(fs_tab[f], fs_tab['shift']))
tab_ok = all(np.allclose(fs_tab[f], cfg['parts']['K']['grid_percent_fs'][f], atol=1e-4) for f in FAM)
twice = [2 * x for x in FAM['shift']['levels']] == [float(x) for x in FAM['shift10']['levels']]
check('2 steps in % of the full-scale weight', abs(m84.step_fs('dev_9_0.5') - 2 / 510) < 1e-15 and abs(m84.step_fs('dev_10_0.5') - 2 / 1022) < 1e-15 and agree < 0.002 and tab_ok and twice,
      f"9-bit grid in % FS {[round(x, 4) for x in fs_tab['shift']]}; largest relative difference between the reads {agree:.4f}; 10-bit grid = 2 x 9-bit grid in steps: {twice}")

# 3 the rule on hand-made arrays
n_dev, n_off, K = 10, 7, 8
j = 2
dn = cfg36['common']['eval_offset_names']
S9, S10 = 'C shift dev_9_0.5 ', 'C shift10 dev_10_0.5 '
ad = lambda x: {'rule': {'adequate': x}}
# several failing levels per read: the smallest one sets the cap (9 bits 0.25 -> 0.2; 10 bits 0.5 -> 0.4)
rec82 = {'statements': {'by_cell': {S9 + '-0.25': ad(False), S9 + '+0.25': ad(True), S9 + '-0.5': ad(False), S9 + '+0.5': ad(False),
                                    S10 + '-1': ad(False), S10 + '-0.5': ad(True), S10 + '+0.5': ad(False), S10 + '+1': ad(False)}}}
rec82_no10 = {'statements': {'by_cell': {S9 + '-0.25': ad(False), S9 + '+0.25': ad(True), S9 + '-0.5': ad(False), S9 + '+0.5': ad(False),
                                         S10 + '-1': ad(True), S10 + '-0.5': ad(True), S10 + '+0.5': ad(True), S10 + '+1': ad(True)}}}


LAST = {}


def rule_case(moves, rec):
    """T9 on result arrays in which every cell equals the reference except the moved ones: moves = {label: [(metric,
    change of S2[, sd of the noise])]}. The sentences are {'STOP': message} if the driver stops."""
    rng = np.random.default_rng(3)
    base = {m: 0.5 + 0.02 * rng.standard_normal((n_dev, 1, 1, n_off)) for m in m84.s81.METRICS}
    res = {m: np.repeat(np.repeat(base[m], len(cells), 1), len(POL), 2).copy() for m in m84.s81.METRICS}
    bias = 0.05 + 0.002 * rng.standard_normal((n_dev, 1, n_off))
    for p in ('H', 'HCNd'):
        res['acc_base'][:, :, POL.index(p)] += bias                     # bias H - S1 of 5 pp in every cell, removed by S2 (S2 = Hs)
    for k, mv in moves.items():
        for x in mv:
            met, dv, sd = (x + (0.001,))[:3]
            res[met][:, labels.index(k), POL.index('S2')] += dv + sd * rng.standard_normal((n_dev, n_off))
    res['per_stream'] = np.zeros((n_dev, len(cells), 4, n_off, 3))
    res['clip'] = np.zeros((len(cells), 2), dtype=np.int64)
    ge = np.zeros((n_dev, len(cells), n_off, K + 1))
    D = e8m.describe(res, ge, cells, cfg3, dn, j)
    st = m82.k_statements(D, res, cells, m84.k_config(cfg), cfg3, j)
    LAST.update(st=st, res=res)
    summ = m84.t9_summary(st, cells, cfg, rec, res, cfg3, dn)
    cmp = m84.compare_reads(summ, cfg)
    try:
        sent = m84.t9_sentences(summ, cmp, cfg, cfg3, 'cifar100')
    except SystemExit as e:
        sent = {'STOP': str(e)}
    return summ, cmp, sent


NW3, NW15, NV3 = [('newest', 0.03)], [('newest', 0.015)], [('acc_novel', -0.03)]
R, ST = (lambda T, f: T[f]['readings']['rule']), (lambda T, f: T[f]['stated_tolerance'])
nl = lambda T, f: {k: (x['adequate'], sorted({(t['kind'], t['metric'], t['side']) for t in x['failing']}), len(x['failing']), x['removal_ok'])
                   for k, x in (T[f]['next_level_failures'] or {}).items()}
filled = lambda S: all(x['sentence'] is None or ('{' not in x['sentence'] and '}' not in x['sentence']) for x in S.values())
cx = lambda C: None if C['rule'] is None else (C['rule']['index_9_bits'], C['rule']['index_10_bits'], C['stated']['index_9_bits'], C['stated']['index_10_bits'], C['comparisons_agree'])
lone = lambda t: (' are about the same' not in t and 'not about the same' not in t)        # comparison_capped never says either on its own
pub3 = {ds: e3sim.load_json(os.path.join(HERE, 'results', f'E82_K0_{ds}.json')) for ds in ('cifar100', 'mini_imagenet')}
res3 = {}
# A: 9 bits fail from -0.2 (newest) and at +0.5; 10 bits never (capped at the top of the grid): the comparisons disagree through the cap
TA, CA, SA = rule_case({S9 + x: NW3 for x in ('-0.2', '-0.25', '-0.3', '-0.5', '+0.5')}, rec82)
res3['A'] = (R(TA, 'shift')['steps'] == 0.15 and not R(TA, 'shift')['at_top_of_grid'] and R(TA, 'shift')['next_level_steps'] == 0.2
             and abs(R(TA, 'shift')['percent_fs'] - 0.15 * 200 / 510) < 1e-12 and R(TA, 'shift10')['steps'] == 1.0 and R(TA, 'shift10')['at_top_of_grid']
             and TA['shift']['one_sided_rule'] == {'negative': 0.15, 'positive': 0.3} and TA['shift']['readings']['relaxed']['steps'] == 0.15
             and ST(TA, 'shift')['steps'] == 0.15 and not ST(TA, 'shift')['capped_by_E82'] and ST(TA, 'shift')['e82_smallest_failing_level_steps'] == 0.25
             and ST(TA, 'shift10')['steps'] == 0.4 and ST(TA, 'shift10')['capped_by_E82'] and not ST(TA, 'shift10')['at_least'] and ST(TA, 'shift10')['e82_smallest_failing_level_steps'] == 0.5
             and nl(TA, 'shift') == {'-0.2': (False, [('newest', 'newest', '+')], 7, True), '+0.2': (True, [], 0, True)} and TA['shift10']['next_level_failures'] is None
             and TA['shift']['non_monotone_levels'] == [] and SA['shift']['template'] == 'uncapped' and SA['shift10']['template'] == 'capped_top'
             and m84.failed_clause(TA['shift']['next_level_failures'], cfg, 0.9) == 'newest-session accuracy higher at -0.2 LSB'
             and '0.15 LSB' in SA['shift']['sentence'] and '0.059 %' in SA['shift']['sentence'] and 'newest-session accuracy higher at -0.2 LSB' in SA['shift']['sentence']
             and '0.4 LSB' in SA['shift10']['sentence'] and '0.5 LSB' in SA['shift10']['sentence'] and '0.05, 0.1, 0.15, 0.2, 0.25, 0.3 and 0.5 LSB' in SA['shift']['sentence']
             and cx(CA) == (3, 7, 3, 4, False) and SA['comparison']['template'] == 'comparison_capped' and 'applies at 10 bits' in SA['comparison']['sentence']
             and lone(SA['comparison']['sentence']) and filled(SA))
# A2 (review 2, a): E8.4 gives 9 b 0.3 and 10 b 0.6 (the same index), the published CIFAR-100 record caps 9 b at 0.2
TA2, CA2, SA2 = rule_case({S9 + '-0.5': NW3, S10 + '-1': NW3}, pub3['cifar100'])
res3['A2'] = (cx(CA2) == (6, 6, 4, 6, False) and SA2['comparison']['template'] == 'comparison_capped' and 'applies at 9 bits.' in SA2['comparison']['sentence']
              and 'which differ by at most one' in SA2['comparison']['sentence'] and 'which differ by more than one' in SA2['comparison']['sentence']
              and lone(SA2['comparison']['sentence']) and not CA2['about_the_same_in_both'] and filled(SA2))
# A3 (review 2, b): every level adequate, published CIFAR-100 record: E8.4 7 and 7, stated 4 and 6
TA3, CA3, SA3 = rule_case({}, pub3['cifar100'])
res3['A3'] = (cx(CA3) == (7, 7, 4, 6, False) and SA3['comparison']['template'] == 'comparison_capped' and 'applies at 9 and 10 bits' in SA3['comparison']['sentence']
              and 'at least' in SA3['comparison']['sentence'] and lone(SA3['comparison']['sentence']) and filled(SA3))
# B: the plain 10-bit read fails; 9 bits never (capped at the top of the grid): no comparison
TB, CB, SB = rule_case({'C dev_10_0.5': NW3}, rec82)
res3['B'] = (R(TB, 'shift10')['steps'] is None and not R(TB, 'shift10')['base_read_adequate'] and ST(TB, 'shift10')['steps'] is None
             and TB['shift10']['one_sided_rule'] == {'negative': None, 'positive': None} and nl(TB, 'shift10') == {'0': (False, [('newest', 'newest', '+')], 7, True)}
             and R(TB, 'shift')['steps'] == 0.5 and R(TB, 'shift')['at_top_of_grid'] and ST(TB, 'shift')['steps'] == 0.2 and ST(TB, 'shift')['capped_by_E82']
             and not ST(TB, 'shift')['at_least'] and SB['shift10']['template'] == 'none' and SB['shift']['template'] == 'capped_top'
             and 'without offset' in SB['shift10']['sentence'] and cx(CB) is None and SB['comparison']['template'] == 'comparison_none' and filled(SB))
# C: non-monotone: 9 bits fail only at -0.1, 10 bits only at +0.1 (the smallest level: stated 0, quoted as not tolerated)
TC, CC, SC = rule_case({S9 + '-0.1': NW3, S10 + '+0.1': NW3}, rec82)
res3['C'] = (R(TC, 'shift')['steps'] == 0.05 and R(TC, 'shift')['next_level_steps'] == 0.1 and TC['shift']['one_sided_rule'] == {'negative': 0.05, 'positive': 0.5}
             and TC['shift']['non_monotone_levels'] == [0.15, 0.2, 0.25, 0.3, 0.5] and SC['shift']['template'] == 'uncapped + non_monotone'
             and SC['shift']['non_monotone_sentence'] is not None and '0.15, 0.2, 0.25, 0.3, 0.5 LSB' in SC['shift']['non_monotone_sentence']
             and R(TC, 'shift10')['steps'] == 0.0 and ST(TC, 'shift10')['steps'] == 0.0 and not ST(TC, 'shift10')['capped_by_E82']
             and SC['shift10']['template'] == 'zero + non_monotone' and 'is not tolerated at 0.1 LSB' in SC['shift10']['sentence'] and '0.020 %' in SC['shift10']['sentence']
             and 'the smallest level tested (only the read without offset is adequate)' in SC['shift10']['sentence']
             and 'newest-session accuracy higher at +0.1 LSB' in SC['shift10']['sentence'] and TC['shift10']['one_sided_rule'] == {'negative': 1.0, 'positive': 0.0}
             and cx(CC) == (1, 0, 1, 0, True) and SC['comparison']['template'] == 'comparison_same' and 'not tolerated at 0.1 LSB' in SC['comparison']['sentence']
             and '0.000' not in SC['comparison']['sentence'] and CC['about_the_same_in_both'] and filled(SC))
# D: +1.5 pp at 9 bits +-0.2 (fails the rule, inside the relaxed margin); 10 bits +3 pp at +-0.2
TD, CD, SD = rule_case({S9 + '-0.2': NW15, S9 + '+0.2': NW15, S10 + '-0.2': NW3, S10 + '+0.2': NW3}, rec82)
res3['D'] = (R(TD, 'shift')['steps'] == 0.15 and TD['shift']['readings']['relaxed']['steps'] == 0.5 and TD['shift']['readings']['relaxed']['at_top_of_grid']
             and TD['shift']['one_sided_rule'] == {'negative': 0.15, 'positive': 0.15}
             and m84.failed_clause(TD['shift']['next_level_failures'], cfg, 0.9) == 'newest-session accuracy higher at -0.2 LSB; newest-session accuracy higher at +0.2 LSB'
             and R(TD, 'shift10')['steps'] == 0.1 and ST(TD, 'shift10')['steps'] == 0.1 and TD['shift']['non_monotone_levels'] == [0.25, 0.3, 0.5]
             and cx(CD) == (3, 1, 3, 1, True) and SD['comparison']['template'] == 'comparison_differ' and filled(SD))
# E: the next level fails by the novel accuracy (and its age effect and the removal), not by the newest session
TE, CE, SE = rule_case({S9 + '+0.25': NV3, S9 + '+0.3': NV3, S9 + '+0.5': NV3, S9 + '-0.5': NW3}, rec82)
cl_e = m84.failed_clause(TE['shift']['next_level_failures'], cfg, 0.9)
res3['E'] = (R(TE, 'shift')['steps'] == 0.2 and ST(TE, 'shift')['steps'] == 0.2 and not ST(TE, 'shift')['capped_by_E82']
             and nl(TE, 'shift') == {'-0.25': (True, [], 0, True), '+0.25': (False, [('accuracy', 'acc_novel', '-'), ('age', 'acc_novel', '-')], 14, False)}
             and 'newest' not in cl_e and cl_e.startswith(cfg['wording']['metric_names']['acc_novel'] + ' lower') and 'removal below 0.9' in cl_e and cl_e.endswith('at +0.25 LSB')
             and SE['shift']['template'] == 'uncapped' and cl_e in SE['shift']['sentence'] and filled(SE))
# F: the cap acts below the next level (9 bits 0.25 adequate, stated 0.2); no failure of E8.2 at 10 bits (uncapped at the top: at least)
TF, CF, SF = rule_case({S9 + '-0.3': NW3, S9 + '-0.5': NW3}, rec82_no10)
res3['F'] = (R(TF, 'shift')['steps'] == 0.25 and ST(TF, 'shift')['steps'] == 0.2 and ST(TF, 'shift')['capped_by_E82'] and SF['shift']['template'] == 'capped'
             and 'up to 0.2 LSB' in SF['shift']['sentence'] and 'up to 0.25 LSB' in SF['shift']['sentence'] and 'newest-session accuracy higher at -0.3 LSB' in SF['shift']['sentence']
             and ST(TF, 'shift10')['steps'] == 1.0 and ST(TF, 'shift10')['e82_smallest_failing_level_steps'] is None and ST(TF, 'shift10')['at_least']
             and SF['shift10']['template'] == 'uncapped_top' and 'at least 1 LSB' in SF['shift10']['sentence']
             and cx(CF) == (5, 7, 4, 7, True) and SF['comparison']['template'] == 'comparison_differ' and filled(SF))
# G: the cap of E8.2 is 0 (a hand-made record that fails at 0.05 step, its smallest tested level): no tolerance is stated, no comparison
rec82_zero = {'statements': {'by_cell': {S9 + '-0.05': ad(False), S9 + '+0.05': ad(True), S9 + '-0.25': ad(False), S10 + '-0.5': ad(True), S10 + '+0.5': ad(True)}}}
TG, CG, SG = rule_case({}, rec82_zero)
res3['G'] = (R(TG, 'shift')['steps'] == 0.5 and ST(TG, 'shift')['cap_steps'] == 0.0 and ST(TG, 'shift')['steps'] == 0.0 and ST(TG, 'shift')['capped_by_E82']
             and ST(TG, 'shift')['e82_failed_at_its_smallest_tested_level'] and SG['shift']['template'] == 'capped_zero'
             and 'no tolerance is stated' in SG['shift']['sentence'] and '(0.05 LSB' in SG['shift']['sentence'] and 'up to 0.5 LSB' in SG['shift']['sentence']
             and ST(TG, 'shift10')['steps'] == 1.0 and SG['shift10']['template'] == 'uncapped_top' and cx(CG) is None and SG['comparison']['template'] == 'comparison_none'
             and filled(SG))
# H: an interval outside both margins at the next level (side both: the clause says higher and lower)
TH, CH, SH = rule_case({S9 + '-0.2': [('newest', 0.0, 0.03)], S9 + '-0.25': NW3, S9 + '-0.3': NW3, S9 + '-0.5': NW3}, rec82)
fh = TH['shift']['next_level_failures']['-0.2']['failing'] if TH['shift']['next_level_failures'] and '-0.2' in TH['shift']['next_level_failures'] else []
res3['H'] = (R(TH, 'shift')['steps'] == 0.15 and any(t['side'] == 'both' for t in fh) and 'newest-session accuracy higher and lower at -0.2 LSB' in SH['shift']['sentence'])
# I: the reference is not removed (every cell has S2 - Hs of -3 pp in the novel accuracy, exactly): the removal flag follows the relative reading
TI, CI, SI = rule_case(dict({k: [('acc_novel', -0.03, 0.0)] for k in labels}, **{S9 + x: [('acc_novel', -0.03, 0.0), ('newest', 0.03)] for x in ('-0.2', '-0.25', '-0.3', '-0.5', '+0.5')}), rec82)
xi = (TI['shift']['next_level_failures'] or {}).get('-0.2', {})
res3['I'] = (R(TI, 'shift')['steps'] == 0.15 and xi.get('reference_removed') is False and not xi.get('removal_at_least_threshold', True) and xi.get('removal_ok') is True
             and nl(TI, 'shift')['-0.2'] == (False, [('newest', 'newest', '+')], 7, True) and 'removal' not in m84.failed_clause(TI['shift']['next_level_failures'], cfg, 0.9))
# J (review 2, c): zero at 9 bits against uncapped_top at 10 bits: the comparison quotes "not tolerated at 0.05 LSB", never 0.000 %
TJ, CJ, SJ = rule_case({S9 + '-0.05': NW3}, rec82_no10)
res3['J'] = (SJ['shift']['template'] == 'zero + non_monotone' and SJ['shift10']['template'] == 'uncapped_top' and cx(CJ) == (0, 7, 0, 7, True)
             and SJ['comparison']['template'] == 'comparison_differ' and 'not tolerated at 0.05 LSB' in SJ['comparison']['sentence'] and '0.000' not in SJ['comparison']['sentence'])
# K: a record for which the premise of capped_zero is false (smallest tested 0.01 adequate, failing at 0.05): the driver stops
rec82_k = {'statements': {'by_cell': {S9 + '-0.01': ad(True), S9 + '-0.05': ad(False), S10 + '-1': ad(True)}}}
TK, CK, SK = rule_case({}, rec82_k)
res3['K'] = SK.get('STOP', '').startswith('cap 0 without a failure of E8.2 at its smallest tested level')
# the count check of cell_failures stops the driver when a failing test is missing (case A, cell -0.2)
rule_case({S9 + x: NW3 for x in ('-0.2', '-0.25', '-0.3', '-0.5', '+0.5')}, rec82)
real_ft = m84.failing_tests
m84.failing_tests = lambda *a, **k: real_ft(*a, **k)[:-1]
try:
    stop_count = stops_ = None
    try:
        m84.cell_failures(LAST['st'], LAST['res'], labels, S9 + '-0.2', cfg3, dn)
    except SystemExit as e:
        stop_count = str(e)
finally:
    m84.failing_tests = real_ft
res3['count'] = bool(stop_count and 'do not match the counts' in stop_count)
# the requirement and the comparison over both data sets (--combine), on the hand-made outputs
rc = lambda T, C, S: {'statements': {'T9': T, 'comparison_9_10_bits': C, 'sentences': S}}
q1 = m84.combine({'cifar100': rc(TA, CA, SA), 'mini_imagenet': rc(TB, CB, SB)}, cfg)
q2 = m84.combine({'cifar100': rc(TB, CB, SB), 'mini_imagenet': rc(TB, CB, SB)}, cfg)
q3 = m84.combine({'cifar100': rc(TC, CC, SC), 'mini_imagenet': rc(TA, CA, SA)}, cfg)
q4 = m84.combine({'cifar100': rc(TC, CC, SC), 'mini_imagenet': rc(TC, CC, SC)}, cfg)
q5 = m84.combine({'cifar100': rc(TG, CG, SG), 'mini_imagenet': rc(TA, CA, SA)}, cfg)              # capped_zero gives no requirement either
res3['requirement'] = (q1['shift']['template'] == 'requirement' and 'follows from CIFAR-100: up to 0.059 %' in q1['shift']['sentence'] and '(0.15 LSB)' in q1['shift']['sentence']
                       and q1['shift10']['template'] == 'requirement_one' and 'no requirement follows from miniImageNet' in q1['shift10']['sentence']
                       and 'for CIFAR-100 only: up to 0.078 %' in q1['shift10']['sentence'] and q2['shift10']['template'] == 'requirement_none'
                       and q3['shift10']['template'] == 'requirement' and 'follows from CIFAR-100: not tolerated at 0.1 LSB' in q3['shift10']['sentence']
                       and q1['about_the_same_on_both_data_sets']['value'] is False and q3['about_the_same_on_both_data_sets']['value'] is False
                       and q4['about_the_same_on_both_data_sets']['value'] is True and q4['about_the_same_on_both_data_sets']['sentence'] == cfg['wording']['templates']['overall_same']
                       and q5['shift']['template'] == 'requirement_one' and 'no requirement follows from CIFAR-100 (no tolerance is stated there' in q5['shift']['sentence']
                       and 'for miniImageNet only: up to 0.059 %' in q5['shift']['sentence']
                       and all('{' not in x['sentence'] for q in (q1, q2, q3, q4, q5) for f, x in q.items() if f in FAM))
check('3 the rule of T5 through E8.4 on hand-made arrays (cases A-K, the count check, the requirement)', all(res3.values()),
      '; '.join(f"{k} {'ok' if v else 'WRONG'}" for k, v in res3.items())
      + f" | A: 9 bits {R(TA, 'shift')['steps']} (next {R(TA, 'shift')['next_level_steps']}, {SA['shift']['template']}), 10 bits {ST(TA, 'shift10')['steps']} ({SA['shift10']['template']}), "
        f"{SA['comparison']['template']} | C: one-sided {TC['shift']['one_sided_rule']}, non-monotone {TC['shift']['non_monotone_levels']} | D: relaxed {TD['shift']['readings']['relaxed']['steps']} "
        f"| E: clause '{cl_e}' | F: {SF['shift']['template']} / {SF['shift10']['template']} | G: {SG['shift']['template']} | K: {SK.get('STOP', 'no stop')[:40]}")
print('     example (case A2, comparison): ' + SA2['comparison']['sentence'], flush=True)
print('     example (case C, 10 bits): ' + SC['shift10']['sentence'], flush=True)
print('     example (requirement, 10 bits): ' + q1['shift10']['sentence'], flush=True)

# 4 the cap with the published records of E8.2
pub = {}
for ds in ('cifar100', 'mini_imagenet'):
    rec = e3sim.load_json(os.path.join(HERE, 'results', f'E82_K0_{ds}.json'))
    for f, s in FAM.items():
        fl = m84.e82_failures(rec, s['reads'][0])
        pub[(ds, f)] = (fl, m84.e82_cap(sorted({abs(float(x)) for x in s['levels']}), fl))
want4 = {('cifar100', 'shift'): (0.25, 0.2), ('cifar100', 'shift10'): (1.0, 0.6), ('mini_imagenet', 'shift'): (0.25, 0.2), ('mini_imagenet', 'shift10'): (0.5, 0.4)}
check('4 the cap with the published records of E8.2', pub == want4, ', '.join(f'{ds} {f}: smallest failing {v[0]}, cap {v[1]}' for (ds, f), v in pub.items()))

# 5 the engine on a random task
rng = np.random.default_rng(4)
d, nq = 8, 300
P = rng.standard_normal((100, d))
P /= np.linalg.norm(P, axis=1, keepdims=True)
L = rng.integers(0, 100, nq)
Q = P[L] + 0.5 * rng.standard_normal((nq, d)) / np.sqrt(d)
task = dict(P=P, sess=np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)]), Q=Q, L=L)
model = e3s.make_model('PCMLike', cfg36['common']['device_params']['PCMLike'])
dts = [float(x) for x in cfg36['common']['eval_offsets_s']]
wt = [x * e3s.DAY for x in cfg36['runs']['T']['write_days']]
pick = ['S ideal', 'C dev_9_0.5', 'C dev_9_0.5 extended path', 'C dev_10_0.5', 'C dev_10_0.5 extended path', 'C shift dev_9_0.5 -0.25', 'C shift dev_9_0.5 +0.25',
        'C shift dev_9_0.5 -0.1', 'C shift dev_9_0.5 +0.1', 'C shift dev_9_0.5 +0.2', 'C shift dev_9_0.5 -0.2', 'C shift10 dev_10_0.5 +1']
zero = dict(label='C dev_9_0.5 shift 0', part='I', score='ideal', cal='dev_9_0.5', ref='S ideal', cal_shift=0.0)
cl = [by[k] for k in pick] + [zero]
r, g = s82.simulate_periph82(task, model, [900, 901], wt, dts, cl, n_streams=4)
ix = {c['label']: i for i, c in enumerate(cl)}
id_ok = m84.same_arrays(r, g, ix['C dev_9_0.5 extended path'], ix['C dev_9_0.5']) and m84.same_arrays(r, g, ix['C dev_10_0.5 extended path'], ix['C dev_10_0.5']) \
    and m84.same_arrays(r, g, ix['C dev_9_0.5 shift 0'], ix['C dev_9_0.5'])
c82l = [c82[k] for k in ('C dev_9_0.5', 'C shift dev_9_0.5 -0.25', 'C shift dev_9_0.5 +0.25', 'C shift10 dev_10_0.5 +1')]
r2, g2 = s82.simulate_periph82(task, model, [900, 901], wt, dts, c82l, n_streams=4)
same82 = all(np.array_equal(r[x][:, ix[c['label']]], r2[x][:, i], equal_nan=True) for i, c in enumerate(c82l) for x in m84.ARRAY_KEYS) and \
    all(np.array_equal(g[:, ix[c['label']]], g2[:, i]) for i, c in enumerate(c82l))
g0 = float(g[:, ix['C dev_9_0.5'], :, -1].mean())                                        # the plain read has a gain error of its own
gn = {k: float(g[:, ix[k], :, -1].mean()) - g0 for k in pick if 'shift dev_9' in k}       # change of the newest-session S2 gain error, mean over devices and offsets
sign_ok = np.sign(gn['C shift dev_9_0.5 -0.2']) == -np.sign(gn['C shift dev_9_0.5 +0.2']) != 0
grow = abs(gn['C shift dev_9_0.5 +0.1']) < abs(gn['C shift dev_9_0.5 +0.2']) < abs(gn['C shift dev_9_0.5 +0.25']) and \
    abs(gn['C shift dev_9_0.5 -0.1']) < abs(gn['C shift dev_9_0.5 -0.2']) < abs(gn['C shift dev_9_0.5 -0.25'])
check('5 the engine of E8.2 with the cells of E8.4 (random task, device seeds 900-901)', id_ok and same82 and sign_ok and grow,
      f'identity cells {id_ok}; equal to the cells of E8.2 {same82}; newest-session S2 gain error of the plain read {g0 * 100:+.3f} %, change by the shift (%): ' + ', '.join(f"{k.rsplit(' ', 1)[1]} {v * 100:+.3f}" for k, v in sorted(gn.items(), key=lambda kv: float(kv[0].rsplit(' ', 1)[1]))))


# 6 the guards, on copies of the plan (the driver is never called without --synthetic)
def stops(fn, *a):
    try:
        fn(*a)
    except SystemExit as e:
        return str(e)
    return None


c_draft, c_date = copy.deepcopy(cfg), copy.deepcopy(cfg)
c_draft['frozen'], c_date['frozen'] = 'DRAFT (copy for the self-test)', '2026-12-01'
g_draft_real = stops(m84.refuse_draft, c_draft, False)
g_draft_test = stops(m84.refuse_draft, c_draft, True)
g_date_real = stops(m84.refuse_draft, c_date, False)
tmp = tempfile.mkdtemp(prefix='e84_selftest_')
r_in = stops(m84.check_results_dir, os.path.join(HERE, 'results'), True)
r_sub = stops(m84.check_results_dir, os.path.join(HERE, 'results', 'sub'), True)
r_out = stops(m84.check_results_dir, tmp, True)
r_real = stops(m84.check_results_dir, os.path.join(HERE, 'results'), False)
guards = (g_draft_real is not None and g_draft_real.startswith('the plan is not frozen') and g_draft_test is None and g_date_real is None
          and r_in is not None and r_sub is not None and r_out is None and r_real is None)
state = 'the plan is a draft' if str(cfg['frozen']).startswith('DRAFT') else 'the plan is frozen: guard tested on a DRAFT copy'
check('6 the guards (refuse_draft on copies of the plan, check_results_dir)', guards,
      f'{state}; DRAFT copy, real run: "{g_draft_real}"; DRAFT copy, code test: passes {g_draft_test is None}; dated copy, real run: passes {g_date_real is None} (function only); '
      f'code test into results/: "{r_in}"; into a temporary folder: passes {r_out is None}')

# 7 the driver end to end on small synthetic features (outputs in a temporary folder outside the tree)
rng = np.random.default_rng(7)
dd = 16
mu = rng.standard_normal((100, dd))
draw = lambda c, n: mu[c] + 0.3 * rng.standard_normal((n, dd))
feat = dict(train_base_feats=np.concatenate([draw(c, 6) for c in range(60)]).astype(np.float32), train_base_labels=np.repeat(np.arange(60), 6),
            session_feats=np.stack([np.concatenate([draw(c, 5) for c in range(60 + 5 * k, 65 + 5 * k)]) for k in range(8)]).astype(np.float32),
            session_labels=np.stack([np.repeat(np.arange(60 + 5 * k, 65 + 5 * k), 5) for k in range(8)]),
            test_feats=np.concatenate([draw(c, 4) for c in range(100)]).astype(np.float32), test_labels=np.repeat(np.arange(100), 4))
fdir = os.path.join(tmp, 'features')
os.makedirs(fdir)
for ds in ('cifar100', 'mini_imagenet'):
    np.savez(os.path.join(fdir, f'features_{ds}_cec.npz'), **feat)


def tree_e84():
    """Names and content hashes of every E8.4 file in results/ and logs/ of every experiment folder of the tree, and the
    names of the other files there (reported only: other experiments may run at the same time)."""
    root = os.path.dirname(HERE)
    own, other = {}, set()
    for d in sorted(os.listdir(root)):
        for sub in ('results', 'logs'):
            for rt, _, fs in os.walk(os.path.join(root, d, sub)):
                for f in fs:
                    q = os.path.join(rt, f)
                    if 'e84' in f.lower():
                        own[os.path.relpath(q, root)] = hashlib.sha256(open(q, 'rb').read()).hexdigest()
                    else:
                        other.add(os.path.relpath(q, root))
    return own, other


tree_before = tree_e84()
quiet = io.StringIO()
out_ok, out_bad, out_stop = os.path.join(tmp, 'ok'), os.path.join(tmp, 'bad'), os.path.join(tmp, 'stop')
with contextlib.redirect_stdout(quiet):
    v_ok = m84.main(['--dataset', 'cifar100', '--synthetic', fdir, '--results_dir', out_ok])
    v_ok2 = m84.main(['--dataset', 'mini_imagenet', '--synthetic', fdir, '--results_dir', out_ok])
    v_comb = m84.main(['--combine', '--synthetic', fdir, '--results_dir', out_ok])
rec_ok = e3sim.load_json(os.path.join(out_ok, 'E84_cifar100_synthetic.json')) if v_ok.get('valid') else {}
sent_ok = bool(rec_ok) and all(rec_ok['statements']['sentences'][f]['template'] for f in FAM) and rec_ok['seeds'] == list(range(900, 910)) and all(rec_ok['identity_extended_path'].values())
comb_ok = v_ok2.get('valid') is True and v_comb.get('valid') is True and os.path.exists(os.path.join(out_ok, 'E84_combined_synthetic.json'))
comb = e3sim.load_json(os.path.join(out_ok, 'E84_combined_synthetic.json'))['combined'] if comb_ok else {}
# --combine must refuse a record of another plan, an invalid record and a record of the other kind of run (real
# against code test); each case gets its own folder with copies of the two valid records, and none may be combined


def comb_refused(field, value):
    d = os.path.join(tmp, f'comb_{field}')
    os.makedirs(d)
    for ds in ('cifar100', 'mini_imagenet'):
        shutil.copy(os.path.join(out_ok, f'E84_{ds}_synthetic.json'), d)
    q = os.path.join(d, 'E84_cifar100_synthetic.json')
    r = e3sim.load_json(q)
    r[field] = value
    with open(q, 'w', encoding='utf-8') as f:
        json.dump(r, f)
    with contextlib.redirect_stdout(quiet):
        s = stops(m84.main, ['--combine', '--synthetic', fdir, '--results_dir', d])
    return s is not None and 'does not belong to this plan or is not valid' in s and not any(x.startswith('E84_combined') for x in os.listdir(d))


comb_refusals = {k: comb_refused(k, v) for k, v in (('config_sha256', '0' * 64), ('valid', False), ('code_test', False))} if comb_ok else {}
real_pairs = m84.identity_pairs
m84.identity_pairs = lambda c: real_pairs(c) + [('C dev_9_0.5', 'C shift dev_9_0.5 +0.5')]  # a pair that must differ
try:
    with contextlib.redirect_stdout(quiet):
        v_bad = m84.main(['--dataset', 'cifar100', '--synthetic', fdir, '--results_dir', out_bad])
finally:
    m84.identity_pairs = real_pairs
bad_files = sorted(os.listdir(out_bad)) if os.path.isdir(out_bad) else []
# a stop at the sentence stage (as the count check or the capped_zero guard): the arrays are already saved, no record written


def stop_here(*a, **k):
    raise SystemExit('a stop at the sentence stage (self-test)')


real_sent = m84.t9_sentences
m84.t9_sentences = stop_here
try:
    with contextlib.redirect_stdout(quiet):
        s_stop = stops(m84.main, ['--dataset', 'cifar100', '--synthetic', fdir, '--results_dir', out_stop])
finally:
    m84.t9_sentences = real_sent
stop_files = sorted(os.listdir(out_stop)) if os.path.isdir(out_stop) else []
# without --results_dir, with a features folder that does not exist: a working guard stops first; a broken one fails on
# the missing file before anything is written, so this call can never write into results/ of the tree
try:
    s_default = stops(m84.main, ['--dataset', 'cifar100', '--synthetic', os.path.join(tmp, 'no_features')])
except Exception as e:
    s_default = f'no stop by the guard ({type(e).__name__})'
tree_after = tree_e84()
appeared = sorted(tree_after[1] - tree_before[1])
e2e = (v_ok.get('valid') is True and sent_ok and comb_ok and set(comb) == set(FAM) | {'about_the_same_on_both_data_sets'}
       and len(comb_refusals) == 3 and all(comb_refusals.values())
       and v_bad.get('valid') is False and bad_files == ['E84_cifar100_synthetic_invalid.json']
       and s_stop is not None and stop_files == ['e84_cifar100_runs_synthetic.npz']
       and s_default is not None and s_default.startswith('a code test needs --results_dir') and tree_before[0] == tree_after[0])
check('7 the driver end to end on synthetic features (device seeds 900-909, temporary folder)', e2e,
      f"valid runs {v_ok.get('valid')} / {v_ok2.get('valid')}, templates {[rec_ok['statements']['sentences'][f]['template'] for f in FAM] if rec_ok else None}; "
      f"--combine {v_comb.get('valid')}: {[comb[f]['template'] for f in FAM] if comb else None}; "
      f"--combine refuses a changed record (stop, nothing written): {comb_refusals}; "
      f"with a different identity pair: valid {v_bad.get('valid')}, files {bad_files}; a stop at the sentence stage keeps {stop_files}; "
      f"without --results_dir: \"{s_default}\"; E8.4 files in results/ and logs/ of the tree unchanged (names and hashes) {tree_before[0] == tree_after[0]}"
      + (f"; other files that appeared meanwhile (not E8.4, reported only): {appeared}" if appeared else ''))
shutil.rmtree(tmp, ignore_errors=True)

print('\nall self-tests passed' if ok_all else '\nSOME SELF-TESTS FAILED')
