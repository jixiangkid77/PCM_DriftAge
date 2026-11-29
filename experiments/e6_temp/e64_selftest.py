"""E6.4 self-test (synthetic features and constructed arrays only, device seeds 900-909; never the real features).

python run_step.py --tag selftest e64_selftest.py
Checks (each prints PASS or FAIL; the exit code is 0 only if every check passes):
   1. d_intervals: D = S2(mode:q) - S2(recalibration) of the same group, for 10 and 30 devices, against an independent
      paired t interval (rounded to 1e-4); the arms are not exchanged; a non-finite difference stops
   2. the label rule at its boundaries (an interval touching +-1 is neither inside nor outside) and the counts
   3. scope_instants against an independent rule and against the secondary instants that E6.3 stored for its 22
      scenarios (four published records); R and G keep every instant
   4. cells64 / cal64 / groups64 against the plan written out by hand; groups64 keeps the history, base, E_a0, relaxation
      and instants of the E6.3 scenario group and drops its baseline group
   5. the frozen engine on a small synthetic task (two device seeds, a +40 K step, a ramp): (a) every cell of E6.4 that
      E6.3 also has equals the E6.3 cell bit for bit; (b) regression63 is IDENTICAL against arrays written in the E6.3
      format and DIFFERENT for one changed value, other rows, other instants, a missing baseline array
   6. run_statements / run_summary on constructed arrays (planted effects, ties) against an independent recomputation of
      every label (both rules), count, scenario average A, extreme, instant, N and step transient, in both scopes
   6b. the scenario average A on planted values: the device mean first (an instant-to-instant spread that cancels per
      device gives a narrow interval, narrower than the pooled one), the scope, the four phases, the df of 10 and 30
      devices; the transient at the first instant after the step, none outside family S
   7. combined_label for the nine pairs of labels of each rule; combine_records counts
   8. wording: f2 / fsec / dur at their edges against independent formatting; every scenario phrase against a table
      written by hand; the mode phrases; the sentence, the table and the run text against independent rebuilds, with
      both branches of the conclusion (one where only the scope from 60 s is EQUIVALENT ON AVERAGE) and the age clause
   9. the labels of a code test and of a real run (wording label, header, counts_as_statement); no real-run label
      contains SYNTHETIC
  10. main() end to end with a fast stand-in engine (deterministic arrays keyed by device, cell, group, metric, data set
      and device model), synthetic features and constructed E6.1 arrays: blocks, merge, unblocked run, combination, both
      device models; every output (arrays, records, summaries, text, the statement) against an independent rebuild;
      blocked = unblocked; a second call refused
  10b. the path of a real run (a copy of the plan with frozen set, every input path mapped to synthetic files, no real
      file read; the reference lists its devices in another order): the real labels, counts_as_statement true, no
      SYNTHETIC in its outputs, the same statements as the code test; E6.3 arrays of another plan refused
  11. refusals: wrong plan hash, DRAFT before any load, outputs present before any load, a changed pinned file, a plan
      that differs from E6.3, seeds (used, overlapping, regression seeds, code-test seeds), real features in a code test,
      a code test without its references, a real call with them, a failed regression (nothing written), blocks or records
      of another plan or kind of call
  12. the plan: seeds 460-489 in no other *_config.json of the tree; the combined counts of known_before_freezing (both
      label rules) equal a recomputation from the published E6.3 arrays through run_statements
"""
import contextlib
import copy
import glob
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zlib

import numpy as np

import e6_simulation as m6          # first: it sets up the import paths
import e6_sim as s6
import e63_sim as s63
import e63_simulation as m63
import e64_simulation as m64
import e3_simulation as e3sim
import e33_simulation as e33sim
import e3_sim as e3s

ok_all = True
HERE = os.path.dirname(os.path.abspath(__file__))
CFG = m64.load_plan()
CFG3 = e3sim.load_json(os.path.join(m64.EXP, 'e3_sens', 'e3_config.json'))
CFG36 = e3sim.load_json(os.path.join(m64.EXP, 'e3_sens', 'e36_config.json'))
CFG61 = e3sim.load_json(os.path.join(HERE, 'e61_config.json'))
CFG63 = e3sim.load_json(os.path.join(HERE, 'e63_config.json'))
MET4 = ('acc_base', 'acc_novel', 'acc_all', 'newest')
EQV = ('EQUIVALENT', 'NOT EQUIVALENT', 'EQUIVALENCE NOT SHOWN')
AVG = ('EQUIVALENT ON AVERAGE', 'NOT EQUIVALENT ON AVERAGE', 'EQUIVALENCE ON AVERAGE NOT SHOWN')
T = {9: (1.8331129326536335, 2.2621571627409915), 29: (1.6991270265334972, 2.045229642132703)}
WT = [d * e3s.DAY for d in CFG36['runs']['T']['write_days']]
K = len(WT) - 1
DTS = [float(x) for x in CFG36['common']['eval_offsets_s']]
TMP = tempfile.mkdtemp(prefix='e64st_')


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}")


def quiet(f, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return f(*a, **k)


def refused(f, *a, **k):
    """the message of the SystemExit that f raises, or None"""
    try:
        quiet(f, *a, **k)
    except SystemExit as e:
        return str(e)
    return None


# ---------------------------------------------------------------- independent helpers (no driver code)
def my_t(x):
    """paired t interval, rounded to 1e-4 (as the earlier experiments)"""
    x = np.asarray(x, dtype=float)
    n = len(x)
    t90, t95 = T[n - 1]
    mu, se = float(x.mean()), float(x.std(ddof=1) / np.sqrt(n))
    return {k: round(v, 4) for k, v in dict(mean=mu, se=se, lo90=mu - t90 * se, hi90=mu + t90 * se, lo95=mu - t95 * se, hi95=mu + t95 * se).items()}


def my_label(ts, names=EQV):
    ins = [t['lo90'] > -1.0 and t['hi90'] < 1.0 for t in ts]
    out = [t['lo90'] > 1.0 or t['hi90'] < -1.0 for t in ts]
    return (names[0] if all(ins) else (names[1] if any(out) else names[2])), sum(ins), sum(out), len(ts)


def my_avg(R, lab, mode, jj):
    """per device the mean of D over the instants jj and the four phases (summed instant by instant, phase by phase in my
    own order), then my t interval over the devices; per metric"""
    n = R['newest'].shape[0]
    out = {}
    for m in MET4:
        acc = np.zeros(n)
        for j in jj:
            for q in range(4):
                acc += R[m][:, lab.index(f'{mode}:{q}'), 2, j] * 100 - R[m][:, 0, 2, j] * 100
        out[m] = my_t(acc / (4 * len(jj)))
    return out


def my_tr(R, lab, mode, inf):
    if inf['family'] != 'S':
        return None
    j0 = [j for j in range(len(inf['offsets'])) if inf['offsets'][j] > inf['changes_rel'][0]][0]
    v = np.mean([R['newest'][:, lab.index(f'{mode}:{q}'), 2, j0] * 100 - R['newest'][:, 0, 2, j0] * 100 for q in range(4)], axis=0)
    return j0, my_t(v)


def close(a, b, tol=1.0001e-4):
    """two rounded intervals equal up to one unit of the 4th decimal (my sums run in another order)"""
    return all(abs(a[k] - b[k]) <= tol for k in ('mean', 'lo90', 'hi90', 'lo95', 'hi95'))


def my_round(x, nd):
    """round half away from zero from the decimal digits of repr(x) (string arithmetic)"""
    s = repr(abs(float(x)))
    if 'e' in s:
        s = f'{abs(float(x)):.15f}'
    ip, _, fp = s.partition('.')
    fp = (fp + '0' * (nd + 1))
    digits = [int(c) for c in ip + fp[:nd]]
    if int(fp[nd]) >= 5:
        i = len(digits) - 1
        while i >= 0:
            digits[i] += 1
            if digits[i] < 10:
                break
            digits[i] = 0
            i -= 1
        if i < 0:
            digits = [1] + digits
    txt = ''.join(str(d) for d in digits)
    whole, frac = txt[:len(txt) - nd] or '0', txt[len(txt) - nd:]
    return (whole.lstrip('0') or '0') + ('.' + frac if nd else '')


def my_f2(x):
    if float(x) == 0.0:
        return '0.00'
    return ('-' if x < 0 else '+') + my_round(x, 2)


def my_fsec(t):
    if abs(t - round(t)) < 1e-6:
        return str(int(round(t)))
    return my_round(t, 1)


SCEN_TEXT = {   # written by hand from e63_config.json parts.A.scenarios
    'S +40 onset 10 min': 'a step of +40 K 10 min after the last write', 'S +40': 'a step of +40 K 1 h after the last write',
    'S +20': 'a step of +20 K 1 h after the last write', 'S -20': 'a step of -20 K 1 h after the last write',
    'R +40 in 10 min': 'a ramp of +40 K in 10 min from 1 h after the last write', 'R +20 in 120 min': 'a ramp of +20 K in 2 h from 1 h after the last write',
    'E +40 1 h': 'an excursion of +40 K for 1 h from 1 h after the last write', 'E -20 1 day': 'an excursion of -20 K for 1 day from 1 h after the last write',
    'G 10 phase 225': 'a daily sine of 10 K at phase 225 degrees', 'G 10 phase 0': 'a daily sine of 10 K at phase 0 degrees',
    'G 5 phase 90': 'a daily sine of 5 K at phase 90 degrees'}
MODE_TEXT = {
    'th0.25_d10_r1.1': 'the rule with theta = 0.25 K (the trigger fires at up to theta plus one step of the history, as in E6.1), ratio 1.1 and first delay 10 s',
    'th0.5_d10_r1.1': 'the rule with theta = 0.5 K (the trigger fires at up to theta plus one step of the history, as in E6.1), ratio 1.1 and first delay 10 s',
    'th0.25_d0.5_r1.05': 'the rule with theta = 0.25 K (the trigger fires at up to theta plus one step of the history, as in E6.1), ratio 1.05 and first delay 0.5 s',
    'joint': 'the joint clock without a trigger', 'clock': 'the per-session clock of the manuscript'}
MODES = ['th0.25_d10_r1.1', 'th0.5_d10_r1.1', 'th0.25_d0.5_r1.05', 'joint', 'clock']
CAL_TEXT = {'th0.25_d10_r1.1': (0.25, 1.1, True, 10.0), 'th0.5_d10_r1.1': (0.5, 1.1, True, 10.0), 'th0.25_d0.5_r1.05': (0.25, 1.05, True, 0.5)}


def my_scen_label_parts(label):
    """(E6.3 scenario name, E_a0 phrase) of a scenario label '<fam> lg2018 <ea0> <e61 name>'"""
    fam, _, ea0, *rest = label.split(' ')
    name = fam + ' ' + ' '.join(rest)
    return name, (' (E_a0 flat 0.21 eV)' if ea0.startswith('flat') else ' (E_a0 ramp 0.30-0.04 eV)')


def my_scen_phrase(label):
    n, e = my_scen_label_parts(label)
    return SCEN_TEXT[n] + e


ONSET = {'S +40 onset 10 min': 600.0}


def my_age(label, t, changes):
    n, _ = my_scen_label_parts(label)
    if any(c < t <= c + 60.0 for c in changes):
        return f', newest session {my_fsec(ONSET.get(n, 3600.0) + t)} s old'
    return ''


# ---------------------------------------------------------------- 1 d_intervals
rng = np.random.default_rng(64)
ok1 = True
for n in (10, 30):
    lab = ['trig'] + [m63.lab_of(m, q) for m in MODES for q in range(4)]
    R = {m: rng.normal(0.6, 0.05, (n, len(lab), 7, 5)) for m in s6.METRICS}
    for m in MET4:
        R[m][:, 0, 2] += 0.01                                    # recalibration differs from every mode
    for mode in MODES:
        d = m64.d_intervals(R, lab, mode, CFG, CFG3)
        for q in range(4):
            c = lab.index(f'{mode}:{q}')
            for m in MET4:
                for j in range(5):
                    mine = my_t(R[m][:, c, 2, j] * 100 - R[m][:, 0, 2, j] * 100)
                    ok1 &= all(abs(d[q][m][j][k] - mine[k]) <= 1e-9 for k in ('mean', 'lo90', 'hi90', 'lo95', 'hi95'))
    R2 = copy.deepcopy(R)
    R2['newest'][3, 1, 2, 0] = np.nan
    ok1 &= refused(m64.d_intervals, R2, lab, MODES[0], CFG, CFG3) is not None
check('1 D intervals = independent paired t intervals (10 and 30 devices, every mode, phase, metric, instant); non-finite stops', ok1)

# ---------------------------------------------------------------- 2 label rule
iv = lambda lo, hi: dict(mean=(lo + hi) / 2, lo90=lo, hi90=hi, lo95=lo - .1, hi95=hi + .1)   # noqa: E731
cases = [([iv(-.5, .5), iv(-.99, .99)], EQV[0]), ([iv(-1.0, .5)], EQV[2]), ([iv(1.0, 2.0)], EQV[2]), ([iv(1.0001, 2.0)], EQV[1]),
         ([iv(-3, -1.0001), iv(-.2, .2)], EQV[1]), ([iv(-.5, .5), iv(.5, 1.5)], EQV[2]), ([iv(-.5, 1.0)], EQV[2])]
ok2 = all(m63.label_of(ts, 1.0, EQV) == want == my_label(ts)[0] and m63.counts(ts, 1.0) == dict(zip(('inside', 'outside', 'of'), my_label(ts)[1:]))
          for ts, want in cases)
check('2 label rule at the boundaries (touching +-1 is neither inside nor outside) and the counts', ok2)

# ---------------------------------------------------------------- 3 scopes
ok3 = all(m64.scope_instants(o, ch, 60.0)['after_60s'] == [j for j in range(len(o)) if not any(c < o[j] <= c + 60 for c in ch)]
          for o, ch in (([9.9, 60.0, 60.5, 100.0], [0.0]), ([10.0, 3600.0, 3600.5, 3660.0, 3660.1], [0.0, 3600.0]), ([1.0, 2.0], [])))
idx = m64.scenario_index(CFG63)
n3 = 0
for s in (0, 1):
    for ds in ('cifar100', 'mini_imagenet'):
        rec = json.load(open(os.path.join(HERE, 'results', f'E63_A{s}_{ds}.json'), encoding='utf-8'))['statements']['A']
        for lab, x in rec.items():
            _, tb, ch = m63.scenario_history(idx[lab][0], WT)
            sc = m64.scope_instants(x['offsets_s'], [c - tb for c in ch], 60.0)
            ok3 &= sc['after_60s'] == x['secondary_instants'] and sc['all'] == list(range(len(x['offsets_s'])))
            if x['family'] in ('R', 'G'):
                ok3 &= sc['after_60s'] == sc['all']
            n3 += 1
check('3 scopes = independent rule and the secondary instants E6.3 stored (4 records)', ok3 and n3 == 88, f'{n3} scenarios')

# ---------------------------------------------------------------- 4 cells and groups
cl = m64.cells64(CFG)
want = [('trig', 'trig')] + [(f'{m}:{q}', ('rule', q) + CAL_TEXT[m] if m in CAL_TEXT else (m, q)) for m in MODES for q in range(4)]
ok4 = [(c['label'], c['cal']) for c in cl] == want and 'policies' not in cl[0] and all(c['policies'] == ('S2', 'Hs') for c in cl[1:]) and m64.mode_order(CFG) == MODES
g63 = [dict(hist=[(1.0, 300.0)], t_base=5.0, ea0=('flat', 0.21), relax='lg2018', offsets=[1.0, 2.0], cells=['a']),
       dict(hist=[], t_base=5.0, ea0=('flat', 0.21), relax='lg2018', offsets=[1.0, 2.0], cells=['b']),
       dict(hist=[(2.0, 310.0)], t_base=6.0, ea0=('ramp', 0.3, 0.04), relax='lg2018', offsets=[3.0], cells=['c']),
       dict(hist=[], t_base=6.0, ea0=('ramp', 0.3, 0.04), relax='lg2018', offsets=[3.0], cells=['d'])]
g64 = m64.groups64(g63, CFG)
ok4 &= len(g64) == 2 and all(g64[i]['hist'] == g63[2 * i]['hist'] and g64[i]['t_base'] == g63[2 * i]['t_base'] and g64[i]['offsets'] == g63[2 * i]['offsets']
                             and g64[i]['ea0'] == g63[2 * i]['ea0'] and g64[i]['cells'] == cl for i in range(2))
check('4 cells64 / cal64 / groups64 = the plan written out by hand; the baseline group dropped', ok4)


# ---------------------------------------------------------------- synthetic inputs
def synth_features(path, seed, d=8):
    r = np.random.default_rng(seed)
    mu = r.normal(0, 1, (100, d))
    draw = lambda lbl: np.abs(mu[lbl] + 0.8 * r.normal(0, 1, (len(lbl), d))).astype(np.float32)   # noqa: E731
    tb = np.repeat(np.arange(60), 3)
    sl = np.array([[60 + 5 * k + w for w in range(5) for _ in range(5)] for k in range(8)])
    np.savez(path, train_base_feats=draw(tb), train_base_labels=tb, session_feats=np.stack([draw(sl[k]) for k in range(8)]),
             session_labels=sl, session_index=np.arange(200).reshape(8, 25), test_feats=draw(np.repeat(np.arange(100), 2)),
             test_labels=np.repeat(np.arange(100), 2))


FEAT = os.path.join(TMP, 'feat')
os.makedirs(FEAT)
synth_features(os.path.join(FEAT, 'features_cifar100_cec.npz'), 1)
synth_features(os.path.join(FEAT, 'features_mini_imagenet_cec.npz'), 2)
feat_c = np.load(os.path.join(FEAT, 'features_cifar100_cec.npz'))
task_c = m64.e33s.build_task_general(feat_c, 'CL2N', 60, 5)

# ---------------------------------------------------------------- 5 the frozen engine on a small task
model = e3s.make_model('PCMLike', CFG36['common']['device_params']['PCMLike'])
hist_s = [(WT[K] + 3600.0, s6.T0 + 40.0)]
gr63 = [dict(hist=hist_s, t_base=WT[K] + 3600.0, ea0=('flat', 0.21), relax='lg2018', offsets=[9.9, 600.0], cells=m63.cells_of(CFG63['parts']['A']['modes'], CFG63)),
        dict(hist=[], t_base=WT[K] + 3600.0, ea0=('flat', 0.21), relax='lg2018', offsets=[9.9, 600.0], cells=m63.cells_of(CFG63['parts']['A']['baseline_modes'], CFG63))]
res63, chk63 = s63.simulate(task_c, model, [900, 901], WT, gr63)
res64, chk64 = s63.simulate(task_c, model, [900, 901], WT, m64.groups64(gr63, CFG))
l63, l64 = [c['label'] for c in gr63[0]['cells']], [c['label'] for c in m64.cells64(CFG)]
ok5a = chk63['ok'] and chk64['ok'] and set(l63) <= set(l64)
for lab in l63:
    for k in list(s6.METRICS) + ['gain_nf']:
        ok5a &= np.array_equal(res63[0][k][:, l63.index(lab)], res64[0][k][:, l64.index(lab)], equal_nan=True)
check('5a every E6.3 cell inside the E6.4 group = the E6.3 cell bit for bit (small task, +40 K step, seeds 900-901)', ok5a,
      f"merged reads {res64[0]['merged_reads']}")
info5 = [dict(label='S lg2018 flat0.21 +40', offsets=[9.9, 600.0], changes_rel=[0.0], family='S')]


def write63(path, res, info, seeds, offsets=None, drop=None, change=None):
    arrays = {}
    for i, inf in enumerate(info):
        for k in list(s6.METRICS) + ['gain_nf']:
            arrays[f"{inf['label']}|scenario|{k}"] = res[2 * i][k].copy()
            arrays[f"{inf['label']}|baseline|{k}"] = res[2 * i + 1][k].copy()
    if change:
        arrays[change][(0,) * arrays[change].ndim] += 1e-12
    if drop:
        arrays.pop(drop)
    meta = dict(dataset='cifar100', setting=0, seeds=seeds, features_sha256='x', offsets=offsets or {i['label']: i['offsets'] for i in info})
    np.savez(path, meta_json=json.dumps(meta), **arrays)
    return np.load(path)


p5 = os.path.join(TMP, 'r63.npz')
ok5b = quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901]), [900, 901], [0, 1])['ok']
ok5b &= quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901]), [900], [0])['ok']
ok5b &= not quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901], change='S lg2018 flat0.21 +40|baseline|newest'), [900, 901], [0, 1])['ok']
ok5b &= not quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901]), [900, 901], [1, 0])['ok']
ok5b &= not quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901], offsets={'S lg2018 flat0.21 +40': [9.9, 600.5]}), [900, 901], [0, 1])['ok']
ok5b &= not quiet(m64.regression63, task_c, model, WT, gr63, info5, write63(p5, res63, info5, [900, 901], drop='S lg2018 flat0.21 +40|baseline|gain_nf'), [900, 901], [0, 1])['ok']
check('5b regression63: IDENTICAL on its own arrays; DIFFERENT for one value changed by 1e-12, other rows, other instants; a missing array fails', ok5b)


# ---------------------------------------------------------------- the stand-in engine (fast, deterministic)
def crc(x):
    return zlib.crc32(repr(x).encode())


def fake_simulate(task, model, seeds, write_times, groups, log=None, gains_only=False):
    """stand-in for e63_sim.simulate: arrays [seed, cell, policy, instant] keyed by the device seed, the cell, the group,
    the metric, the data set (through the task) and the device model; the same seed gives the same values in any list"""
    dkey = crc(round(float(np.abs(task['Q']).sum()), 6))
    mkey = crc(type(model).__name__)
    out = []
    for g in groups:
        gk = crc((tuple(g['hist']), float(g['t_base']), tuple(g['ea0']), g['relax'], tuple(g['offsets'])))
        I, C, S = len(g['offsets']), len(g['cells']), len(seeds)
        r = {m: np.full((S, C, len(s6.POLICIES), I), np.nan) for m in s6.METRICS}
        r['gain'] = np.full((S, C, I, K + 1), np.nan)
        r['gain_nf'] = np.full((S, C, I, K + 1), np.nan)
        for si, sd in enumerate(seeds):
            shared = np.random.default_rng([sd, gk, dkey, mkey]).normal(0.6, 0.02, (len(s6.METRICS), I))
            for ci, c in enumerate(g['cells']):
                cal = c['cal']
                z = np.random.default_rng([sd, gk, dkey, mkey, crc(cal)]).standard_normal((len(s6.POLICIES), len(s6.METRICS), I))
                for pi, p in enumerate(s6.POLICIES):
                    if p not in c.get('policies', s6.POLICIES):
                        continue
                    for mi, m in enumerate(s6.METRICS):
                        eff = np.zeros(I)
                        if isinstance(cal, tuple):
                            if cal[0] == 'rule' and cal[2] == 0.5:
                                eff[:] = 0.006 * ((gk + mi) % 3 == 0)
                            elif cal[0] == 'rule' and cal[5] == 10.0:
                                eff[:] = 0.001 * mi + (0.004 if (dkey % 2 and m == 'newest' and gk % 4 == 0) else 0.0)
                            elif cal[0] == 'joint':
                                eff[:] = -0.02 if m == 'newest' else -0.002
                            elif cal[0] == 'clock':
                                eff[:] = 0.03 if gk % 2 else -0.03
                        r[m][si, ci, pi] = shared[mi] + eff + 0.003 * z[pi, mi]
                r['gain_nf'][si, ci] = 1.0 + 0.001 * z[0, 0][:, None]
        r['triggers'] = {c['label']: {s: [] for s in 'SHF'} for c in g['cells']}
        r['merged_reads'] = [0, 0.0]
        out.append(r)
    return out, dict(ok=True, n_weight_checks=1, identity={'ok': True}, weights_equal_e6=True)


# ---------------------------------------------------------------- 6 / 7 statements, summaries and combination on constructed arrays
def constructed_run(dataset_key, model_name, n_scen=22):
    """per scenario of the plan a group and its arrays from the stand-in engine (10 devices) and the info"""
    info, res = [], []
    for k, lab in enumerate(CFG['scenarios'][:n_scen]):
        spec, ea0 = idx[lab]
        hist, tb, ch = m63.scenario_history(spec, WT)
        offs = [9.9, 60.0, 61.0, 600.0, 3600.0, 3600.5, 3660.0, 86400.0] if spec['family'] != 'G' else [100.0, 600.0, 3600.0, 86400.0]
        g = dict(hist=hist, t_base=tb, ea0=tuple(ea0), relax='lg2018', offsets=offs, cells=m64.cells64(CFG))
        fake_task = dict(Q=np.full((2, 2), dataset_key))
        r, _ = fake_simulate(fake_task, type(model_name, (), {})(), list(range(900, 910)), WT, [g])
        res.append(r[0])
        info.append(dict(label=lab, family=spec['family'], offsets=offs, changes_rel=[c - tb for c in ch]))
    return res, info


def my_statements(res, info):
    lab = ['trig'] + [f'{m}:{q}' for m in MODES for q in range(4)]
    out = {}
    for R, inf in zip(res, info):
        js = {'all': list(range(len(inf['offsets']))), 'after_60s': [j for j in range(len(inf['offsets'])) if not any(c < inf['offsets'][j] <= c + 60.0 for c in inf['changes_rel'])]}
        out[inf['label']] = {}
        for mode in MODES:
            iv_ = {(q, m, j): my_t(R[m][:, lab.index(f'{mode}:{q}'), 2, j] * 100 - R[m][:, 0, 2, j] * 100) for q in range(4) for m in MET4 for j in js['all']}
            out[inf['label']][mode] = {}
            for s, jj in js.items():
                ts = [iv_[(q, m, j)] for q in range(4) for m in MET4 for j in jj]
                l_, i_, o_, n_ = my_label(ts)
                newest = [(q, j) for q in range(4) for j in jj]
                lo = newest[int(np.argmin([iv_[(q, 'newest', j)]['mean'] for q, j in newest]))]
                hi = newest[int(np.argmax([iv_[(q, 'newest', j)]['mean'] for q, j in newest]))]
                av = my_avg(R, lab, mode, jj)
                out[inf['label']][mode][s] = dict(label=l_, inside=i_, outside=o_, of=n_, N=4 * len(jj),
                                                  lo=(lo[0], lo[1], iv_[(lo[0], 'newest', lo[1])]), hi=(hi[0], hi[1], iv_[(hi[0], 'newest', hi[1])]),
                                                  avg=(my_label([av[m] for m in MET4], AVG), av))
            out[inf['label']][mode]['tr'] = my_tr(R, lab, mode, inf)
    return out


def same_avg(em, mine_m):
    """the average entries of both scopes and the transient of one scenario and mode against my own"""
    ok = True
    for s in ('after_60s', 'all'):
        a = em['average'][s]
        (l_, i_, o_, n_), av = mine_m[s]['avg']
        ok &= (a['label'], a['inside'], a['outside'], a['of'], a['n_phases']) == (l_, i_, o_, 4, 4) and all(close(a['intervals'][m], av[m]) for m in MET4)
    t, mt = em['transient'], mine_m['tr']
    ok &= (t is None) == (mt is None)
    if t is not None:
        ok &= t['instant_index'] == mt[0] and close(t, mt[1])
    return ok


def same_entry(e, mine, offsets):
    ok = (e['label'], e['inside'], e['outside'], e['of'], e['n_estimates_newest']) == (mine['label'], mine['inside'], mine['outside'], mine['of'], mine['N'])
    for side, key in (('lo', 'newest_lowest'), ('hi', 'newest_highest')):
        q, j, t = mine[side]
        x = e[key]
        ok &= (x['phase'], x['instant_index'], x['instant_s']) == (q, j, offsets[j]) and all(abs(x[k] - t[k]) < 1e-9 for k in ('mean', 'lo90', 'hi90', 'lo95', 'hi95'))
    return ok


def my_summary(mine, offsets_of):
    out = {}
    for mode in MODES:
        out[mode] = {}
        for s in ('after_60s', 'all'):
            labs = [mine[k][mode][s]['label'] for k in mine]
            los = [(mine[k][mode][s]['lo'][2]['mean'], i, k) for i, k in enumerate(mine)]
            his = [(-mine[k][mode][s]['hi'][2]['mean'], i, k) for i, k in enumerate(mine)]
            out[mode][s] = dict(counts=[labs.count(n) for n in EQV], lo=min(los)[2], hi=min(his)[2], N=sum(mine[k][mode][s]['N'] for k in mine))
            al = [mine[k][mode][s]['avg'][0][0] for k in mine]
            ex = {}
            for m in ('newest', 'acc_all'):
                ex[f'{m}_lowest'] = min((mine[k][mode][s]['avg'][1][m]['mean'], i, k) for i, k in enumerate(mine))[2]
                ex[f'{m}_highest'] = min((-mine[k][mode][s]['avg'][1][m]['mean'], i, k) for i, k in enumerate(mine))[2]
            out[mode][f'avg_{s}'] = dict(counts=[al.count(n) for n in AVG], **ex)
        tr = [(mine[k][mode]['tr'][1]['mean'], i, k) for i, k in enumerate(mine) if mine[k][mode]['tr'] is not None]
        out[mode]['tr'] = (min(tr)[2], min((-a, i, k) for a, i, k in tr)[2], len(tr)) if tr else None
    return out


def same_summary(y, ms):
    """a run summary of one mode against my own (both label rules, extremes, transient); the extremes of A by scenario
    and value (my sums can differ in the 4th decimal)"""
    ok = True
    for s in ('after_60s', 'all'):
        z = y[s]
        ok &= [z['counts'][n] for n in EQV] == ms[s]['counts'] and z['newest_lowest']['scenario'] == ms[s]['lo'] and z['newest_highest']['scenario'] == ms[s]['hi'] \
            and z['n_estimates_newest'] == ms[s]['N'] and z['of'] == 22
        a = y['average'][s]
        ok &= [a['counts'][n] for n in AVG] == ms[f'avg_{s}']['counts'] and a['of'] == 22
        ok &= all(a[k]['scenario'] == ms[f'avg_{s}'][k] for k in ('newest_lowest', 'newest_highest', 'acc_all_lowest', 'acc_all_highest'))
    t = y['transient']
    ok &= (t['lowest']['scenario'], t['highest']['scenario'], t['n']) == ms['tr']
    return ok


res6, info6 = constructed_run(0.25, 'PCMLikeVariant')
lab6 = [c['label'] for c in m64.cells64(CFG)]
st6 = m64.run_statements(res6, lab6, info6, MODES, CFG, CFG3)
mine6 = my_statements(res6, info6)
ok6 = list(st6) == list(CFG['scenarios'])
for inf in info6:
    for mode in MODES:
        for s in ('after_60s', 'all'):
            ok6 &= same_entry(st6[inf['label']]['modes'][mode][s], mine6[inf['label']][mode][s], inf['offsets'])
        ok6 &= same_avg(st6[inf['label']]['modes'][mode], mine6[inf['label']][mode])
sm6 = m64.run_summary(st6, MODES)
ms6 = my_summary(mine6, None)
for mode in MODES:
    ok6 &= same_summary(sm6[mode], ms6[mode])
avg_seen = {st6[k]['modes'][m]['average'][s]['label'] for k in st6 for m in MODES for s in ('after_60s', 'all')}
labs_seen = {st6[k]['modes'][m][s]['label'] for k in st6 for m in MODES for s in ('after_60s', 'all')}
# a tie: two phases with the same newest mean -> the first phase; two scenarios with the same extreme -> the first scenario
Rt = {m: np.zeros((10, len(lab6), 7, 2)) + 0.5 for m in s6.METRICS}
for q in (1, 2):
    Rt['newest'][:, lab6.index(f'clock:{q}'), 2, 1] -= 0.01 + np.linspace(0, 1e-3, 10)
st_t = m64.run_statements([Rt, Rt], lab6, [dict(label='a', family='G', offsets=[100.0, 200.0], changes_rel=[]),
                                            dict(label='b', family='G', offsets=[100.0, 200.0], changes_rel=[])], MODES, CFG, CFG3)
e_t = st_t['a']['modes']['clock']['all']['newest_lowest']
ok6 &= (e_t['phase'], e_t['instant_index']) == (1, 1) and m64.run_summary(st_t, MODES)['clock']['all']['newest_lowest']['scenario'] == 'a'
ok6 &= st_t['a']['modes']['clock']['all']['newest_highest']['phase'] == 0                      # ties at 0: phase 0, instant 0
check('6 run_statements / run_summary = independent recomputation (both label rules, counts, A, extremes, instants, N, transient; both scopes; ties)', ok6,
      f'labels seen {sorted(labs_seen)}; average labels seen {sorted(avg_seen)}')

# ---------------------------------------------------------------- 6b the averaging itself on planted values
ok6b = True
for n in (10, 30):
    r6 = np.random.default_rng(n)
    offs = [9.9, 60.0, 600.0, 3600.0, 86400.0]
    Rb = {m: np.full((n, len(lab6), 7, 5), 0.5) for m in s6.METRICS}
    dev = r6.normal(0, 0.003, n)                                  # a device effect shared by every instant and phase
    sgn = r6.choice([-1, 1], n)                                   # a sign per device; (-1)^(j + q) cancels over the four phases
    for q in range(4):
        for j in range(5):
            for m in MET4:
                # a large instant-to-instant spread that cancels in the device mean: per-instant intervals wide, the A interval narrow
                Rb[m][:, lab6.index(f'th0.25_d10_r1.1:{q}'), 2, j] = 0.5 + 0.004 + dev + 0.05 * (-1) ** (j + q) * sgn
            Rb['newest'][:, lab6.index(f'th0.5_d10_r1.1:{q}'), 2, j] = 0.5 + (0.08 if q == 3 else 0.0) + 0.001 * r6.standard_normal(n)
    Rb['newest'][:, lab6.index('th0.25_d0.5_r1.05:0'), 2, 0] = 0.5 + 0.40 + 0.001 * r6.standard_normal(n)   # only at 9.9 s, phase 0
    infb = dict(label='S lg2018 flat0.21 +40', family='S', offsets=offs, changes_rel=[0.0])
    stb = m64.run_statements([Rb], lab6, [infb], MODES, CFG, CFG3)['S lg2018 flat0.21 +40']['modes']
    for mode in ('th0.25_d10_r1.1', 'th0.5_d10_r1.1', 'th0.25_d0.5_r1.05'):
        for s, jj in (('all', list(range(5))), ('after_60s', [2, 3, 4])):
            mine = my_avg(Rb, lab6, mode, jj)
            ok6b &= all(close(stb[mode]['average'][s]['intervals'][m], mine[m]) for m in MET4)
    a = stb['th0.25_d10_r1.1']['average']['all']['intervals']['newest']
    single = stb['th0.25_d10_r1.1']['intervals']['0']['newest'][0]          # one instant, one phase: the wide spread
    ok6b &= abs(a['mean'] - 0.4 - round(float(dev.mean()) * 100, 4)) < 2e-4 and (a['hi90'] - a['lo90']) < 0.2 * (single['hi90'] - single['lo90'])   # device mean first
    ok6b &= stb['th0.25_d10_r1.1']['average']['all']['label'] == AVG[0] and stb['th0.25_d10_r1.1']['all']['label'] != EQV[0]
    ok6b &= abs(stb['th0.5_d10_r1.1']['average']['all']['intervals']['newest']['mean'] - 2.0) < 0.05          # 8 pp in one phase of four
    ok6b &= stb['th0.5_d10_r1.1']['average']['all']['label'] == AVG[1]
    ok6b &= abs(stb['th0.25_d0.5_r1.05']['average']['all']['intervals']['newest']['mean'] - 40.0 / 20) < 0.05      # one instant of 5, one phase of 4
    ok6b &= abs(stb['th0.25_d0.5_r1.05']['average']['after_60s']['intervals']['newest']['mean']) < 0.05          # the first minute is outside the scope
    ok6b &= abs(stb['th0.25_d0.5_r1.05']['transient']['mean'] - 10.0) < 0.05 and stb['th0.25_d0.5_r1.05']['transient']['instant_index'] == 0
    t = T[n - 1][0]
    x = np.mean([Rb['acc_base'][:, lab6.index(f'th0.25_d10_r1.1:{q}'), 2, j] * 100 - Rb['acc_base'][:, 0, 2, j] * 100 for q in range(4) for j in range(5)], axis=0)
    ok6b &= abs(stb['th0.25_d10_r1.1']['average']['all']['intervals']['acc_base']['lo90'] - round(x.mean() - t * x.std(ddof=1) / np.sqrt(n), 4)) <= 1.0001e-4   # the df of n devices
infg = dict(label='G lg2018 flat0.21 10 phase 0', family='G', offsets=[100.0, 200.0], changes_rel=[])
ok6b &= m64.run_statements([Rt], lab6, [infg], MODES, CFG, CFG3)[infg['label']]['modes']['clock']['transient'] is None
check('6b the scenario average A: device mean first (narrow interval where the instants spread), scope, phases, the df of 10 and 30 devices; the transient', ok6b)
ok7 = all(m64.combined_label(a, b) == (EQV[0] if a == b == EQV[0] else (EQV[1] if EQV[1] in (a, b) else EQV[2])) for a in EQV for b in EQV)
ok7 &= all(m64.combined_label(a, b, m64.AVG) == (AVG[0] if a == b == AVG[0] else (AVG[1] if AVG[1] in (a, b) else AVG[2])) for a in AVG for b in AVG)
check('7 combined_label for the nine pairs of each label rule', ok7)

# ---------------------------------------------------------------- 8 wording
nums = [0.0, 0.004, -0.004, 0.005, -0.005, 1.005, -1.005, 2.675, 0.125, -0.125, 12.3449, 99.995, -0.0049, 1e-05, 63.3777]
ok8a = all(m64.f2(x) == my_f2(x) for x in nums) and m64.f2(0.004) == '+0.00' and m64.f2(-0.004) == '-0.00' and m64.f2(0.0) == '0.00' and m64.f2(1.005) == '+1.01'
ok8a &= all(m64.fsec(t) == my_fsec(t) for t in (9.900000000372529, 60.0, 83.2656699763611, 604799.0, 3600.0000001, 0.05, 1749.75))
ok8a &= [m64.dur(x) for x in (10, 59, 600, 3600, 7200, 86400, 172800, 5400)] == ['10 s', '59 s', '10 min', '1 h', '2 h', '1 day', '2 days', '1.5 h']
check('8a f2 / fsec / dur at their edges = independent formatting', ok8a)
ok8b = all(m64.scenario_phrase(lab, CFG63) == my_scen_phrase(lab) for lab in CFG['scenarios']) and len(CFG['scenarios']) == 22
ok8b &= all(m64.mode_phrase(m, CFG) == MODE_TEXT[m] for m in MODES)
check('8b the 22 scenario phrases and 5 mode phrases = tables written by hand', ok8b)


def my_ext(e, rec, N):
    ch = rec['statements'][e['scenario']]['changes_rel_s']
    return (f"{my_f2(e['mean'])} pp (95 % interval {my_f2(e['lo95'])} to {my_f2(e['hi95'])}; {my_scen_phrase(e['scenario'])}, clock phase {e['phase']}, "
            f"{my_fsec(e['instant_s'])} s after the base{my_age(e['scenario'], e['instant_s'], ch)}; of {N} estimates, the interval does not account for the selection)")


def my_avg_txt(t):
    return f"{my_f2(t['mean'])} pp (95 % interval {my_f2(t['lo95'])} to {my_f2(t['hi95'])}; {my_scen_phrase(t['scenario'])})"


def my_tr_txt(t):
    return f"{my_f2(t['mean'])} pp (95 % interval {my_f2(t['lo95'])} to {my_f2(t['hi95'])}; {my_scen_phrase(t['scenario'])}, {my_fsec(t['instant_s'])} s after the step)"


def my_sentence(recs, model, cc):
    """independent rebuild of the statement from the run records and my combined counts (cc['avg'], cc['inst'])"""
    S = CFG['statement']
    cnt = lambda key, s: '; '.join(f"{MODE_TEXT[m]} {'/'.join(str(x) for x in cc[key][m][s])}" for m in MODES[:3])   # noqa: E731
    DSN = (('cifar100', 'CIFAR-100'), ('mini_imagenet', 'miniImageNet'))
    aex = []
    for m in MODES[:3]:
        parts = []
        for s, nm in (('after_60s', 'statement scope'), ('all', 'all evaluated instants')):
            per = []
            for ds, dn in DSN:
                y = recs[ds]['summary'][m]['average'][s]
                per.append(f"{dn} newest session from {my_avg_txt(y['newest_lowest'])} to {my_avg_txt(y['newest_highest'])}, all classes from "
                           f"{my_avg_txt(y['acc_all_lowest'])} to {my_avg_txt(y['acc_all_highest'])}")
            parts.append(nm + ': ' + '; '.join(per))
        aex.append(f'Scenario averages A of {MODE_TEXT[m]} (lowest and highest of 22 scenarios), {parts[0]}; {parts[1]}.')
    ext = []
    for m in MODES[:3]:
        parts = []
        for s, nm in (('after_60s', 'statement scope'), ('all', 'all evaluated instants')):
            per = []
            for ds, dn in DSN:
                y = recs[ds]['summary'][m][s]
                per.append(f"{dn} lowest {my_ext(y['newest_lowest'], recs[ds], y['n_estimates_newest'])} and highest {my_ext(y['newest_highest'], recs[ds], y['n_estimates_newest'])}")
            parts.append(nm + ': ' + '; '.join(per))
        ext.append(f'Single-instant newest-session D of {MODE_TEXT[m]}, {parts[0]}; {parts[1]}.')
    trs = []
    for m in MODES[:3]:
        trs.append(f"{MODE_TEXT[m]}: " + ', '.join(f"{dn} from {my_tr_txt(recs[ds]['summary'][m]['transient']['lowest'])} to {my_tr_txt(recs[ds]['summary'][m]['transient']['highest'])}"
                                                    for ds, dn in DSN))
    ntr = recs['cifar100']['summary'][MODES[0]]['transient']['n']
    tr = f"Newest-session D at the first evaluated instant after the step (the {ntr} step scenarios; per device the mean over the four clock phases): " + '; '.join(trs) + '.'
    full = [m for m in MODES[:3] if cc['avg'][m]['after_60s'][0] == 22]
    concl = ' '.join(f"With {MODE_TEXT[m]}, the 90 % interval of the scenario average A lay inside +-1 pp on all four metrics in all 22 scenarios at the "
                     f"evaluated instants later than 60 s after every listed change ({model}, both data sets); A weights every evaluated instant equally and "
                     f"does not exclude a short transient (the per-instant label, the single-instant extremes and the step transient above)." for m in full) or \
        'No rule variant was EQUIVALENT ON AVERAGE in every scenario at the evaluated instants later than 60 s after every listed change.'
    seeds = recs['cifar100']['seeds']
    return (f"{S['opening_text']} {model}, devices {seeds[0]}-{seeds[-1]} ({len(seeds)} devices), CIFAR-100 and miniImageNet combined (statements.combination), "
            f"the 22 scenarios of E6.3 part A (11 temperature histories, each with the E_a0 variants flat 0.21 eV and ramp 0.30-0.04 eV; relaxation form "
            f"lg2018). D is the S2 accuracy of the mode minus the S2 accuracy of recalibration before every evaluation under the same history (the same "
            f"devices and the same read noise of the score read). A is, per device, the mean of D over the evaluated instants of the scope and the four "
            f"clock phases, every evaluated instant with the same weight (an average over the instant grid of E6.3 part A, not a time average; it can hide "
            f"a short transient, which is reported below); 90 % intervals of the mean of A over the devices against +-1 pp, on base, novel, all-class and "
            f"newest-session accuracy. Scenarios EQUIVALENT ON AVERAGE / NOT EQUIVALENT ON AVERAGE / EQUIVALENCE ON AVERAGE NOT SHOWN at the evaluated "
            f"instants later than 60 s after every listed change (the statement scope; R and G have no listed change, so there it holds all instants): "
            f"{cnt('avg', 'after_60s')}; at all evaluated instants (reported beside it): {cnt('avg', 'all')}. {' '.join(aex)} Reported with it (not the "
            f"statement): the per-instant label (every single interval of D, four clock phases x four metrics x the instants of the scope, inside +-1 pp; "
            f"on the E6.3 devices the median 90 % half-width of a single newest-session interval was 0.61 / 0.35 pp on CIFAR-100 and 0.23 / 0.13 pp on "
            f"miniImageNet with PCMLike / Hermes, so with 30 devices EQUIVALENCE NOT SHOWN is expected from the interval width alone), scenarios "
            f"EQUIVALENT / NOT EQUIVALENT / EQUIVALENCE NOT SHOWN from 60 s: {cnt('inst', 'after_60s')}; at all evaluated instants: {cnt('inst', 'all')}. "
            f"{' '.join(ext)} {tr} {concl}")


def my_comb(recs):
    out = {'avg': {}, 'inst': {}}
    for m in MODES:
        out['avg'][m], out['inst'][m] = {}, {}
        for s in ('after_60s', 'all'):
            a, b = recs['cifar100']['statements'], recs['mini_imagenet']['statements']
            per = [m64.combined_label(a[k]['modes'][m][s]['label'], b[k]['modes'][m][s]['label']) for k in CFG['scenarios']]
            out['inst'][m][s] = [per.count(n) for n in EQV]
            pa = []
            for k in CFG['scenarios']:
                x, y = a[k]['modes'][m]['average'][s]['label'], b[k]['modes'][m]['average'][s]['label']
                pa.append(AVG[0] if x == y == AVG[0] else (AVG[1] if AVG[1] in (x, y) else AVG[2]))
            out['avg'][m][s] = [pa.count(n) for n in AVG]
    return out


def my_table(recs, cc):
    L = ['mode | average from 60 s E/NE/NS | average all E/NE/NS | per-instant from 60 s E/NE/NS | per-instant all E/NE/NS | '
         'CIFAR-100 newest A lowest .. highest (from 60 s) | miniImageNet newest A lowest .. highest (from 60 s) | '
         'CIFAR-100 newest single-instant lowest .. highest (from 60 s) | miniImageNet newest single-instant lowest .. highest (from 60 s) | '
         'CIFAR-100 newest step transient lowest .. highest | miniImageNet newest step transient lowest .. highest']
    for m in MODES:
        row = [m, '/'.join(map(str, cc['avg'][m]['after_60s'])), '/'.join(map(str, cc['avg'][m]['all'])),
               '/'.join(map(str, cc['inst'][m]['after_60s'])), '/'.join(map(str, cc['inst'][m]['all']))]
        for ds in ('cifar100', 'mini_imagenet'):
            y = recs[ds]['summary'][m]['average']['after_60s']
            row.append(f"{my_f2(y['newest_lowest']['mean'])} .. {my_f2(y['newest_highest']['mean'])}")
        for ds in ('cifar100', 'mini_imagenet'):
            y = recs[ds]['summary'][m]['after_60s']
            row.append(f"{my_f2(y['newest_lowest']['mean'])} .. {my_f2(y['newest_highest']['mean'])}")
        for ds in ('cifar100', 'mini_imagenet'):
            y = recs[ds]['summary'][m]['transient']
            row.append(f"{my_f2(y['lowest']['mean'])} .. {my_f2(y['highest']['mean'])}")
        L.append(' | '.join(row))
    return L


def fake_record(dataset_key, ds, model_name, seeds=None, eq_all=False):
    """eq_all: the first-delay variant equal to recalibration except 8 pp in the newest session inside the first 60 s
    after each change (so its average is EQUIVALENT from 60 s and NOT over all instants); else the three rule variants
    2 pp apart in the newest session of the first scenario (so no rule variant is EQUIVALENT ON AVERAGE everywhere)"""
    res, info = constructed_run(dataset_key, model_name)
    for i, (R, inf) in enumerate(zip(res, info)):
        first = np.array([any(c < t <= c + 60.0 for c in inf['changes_rel']) for t in inf['offsets']])
        for q in range(4):
            for m in s6.METRICS:
                c = lab6.index(f'th0.25_d0.5_r1.05:{q}')
                R[m][:, c] = R[m][:, 0] + 1e-4
                if eq_all and m == 'newest':
                    R[m][:, c, :, first] += 0.08
                if not eq_all and i == 0 and m == 'newest':
                    for mode in MODES[:3]:
                        R[m][:, lab6.index(f'{mode}:{q}')] = R[m][:, 0] + 0.02
    st = m64.run_statements(res, lab6, info, MODES, CFG, CFG3)
    return dict(dataset=ds, seeds=seeds or list(range(900, 910)), statements=st, summary=m64.run_summary(st, MODES), regression_e63=dict(ok=True))


ok8c = True
for eq_all in (False, True):
    recs = {'cifar100': fake_record(0.25, 'cifar100', 'P', eq_all=eq_all), 'mini_imagenet': fake_record(0.75, 'mini_imagenet', 'P', eq_all=eq_all)}
    for test in (True, False):
        stmt, txt = m64.combine_records(recs, CFG, CFG63, 0, test, 'h' * 64)
        cc = my_comb(recs)
        mine = my_sentence(recs, 'CL2N + PCMLike', cc)
        ok8c &= stmt['sentence'] == mine
        ok8c &= all([stmt['combined']['per_instant'][m][s]['counts'][n] for n in EQV] == cc['inst'][m][s] and
                    [stmt['combined']['average'][m][s]['counts'][n] for n in AVG] == cc['avg'][m][s] for m in MODES for s in ('after_60s', 'all'))
        lines = txt.rstrip('\n').split('\n')
        ok8c &= lines[4:4 + 6] == my_table(recs, cc) and lines[-1] == mine and lines[-2] == (CFG['statement']['label_code_test'] if test else CFG['statement']['label_real']) + ':'
        ok8c &= lines[0] == f"E6.4 statement, CL2N + PCMLike, both data sets{' (SYNTHETIC FEATURES: code test, no statement)' if test else ''} | plan {'h' * 64}"
    ok8c &= ('ratio 1.05 and first delay 0.5 s, the 90 % interval of the scenario average' in mine) == eq_all
    ok8c &= ('No rule variant was EQUIVALENT ON AVERAGE' in mine) == (not eq_all)
    if eq_all:
        ok8c &= cc['avg']['th0.25_d0.5_r1.05']['after_60s'] == [22, 0, 0] and cc['avg']['th0.25_d0.5_r1.05']['all'][0] < 22
# the age clause: an extreme inside (c, c + 60 s] of a listed change
e_age = dict(scenario='S lg2018 flat0.21 +40 onset 10 min', mean=-1.0, lo95=-2.0, hi95=0.0, phase=0, instant_s=9.900000000372529)
rec_age = dict(statements={'S lg2018 flat0.21 +40 onset 10 min': dict(changes_rel_s=[0.0])})
ok8c &= m64.extreme_text(e_age, rec_age, CFG, CFG63, 7) == my_ext(e_age, rec_age, 7) and 'newest session 609.9 s old' in my_ext(e_age, rec_age, 7)
e_age2 = dict(e_age, scenario='E lg2018 ramp0.3-0.04 +40 1 h', instant_s=3610.0)
rec_age2 = dict(statements={'E lg2018 ramp0.3-0.04 +40 1 h': dict(changes_rel_s=[0.0, 3600.0])})
ok8c &= m64.extreme_text(e_age2, rec_age2, CFG, CFG63, 7) == my_ext(e_age2, rec_age2, 7) and 'newest session 7210 s old' in my_ext(e_age2, rec_age2, 7)
check('8c the sentence, the table and the text lines = independent rebuilds (both conclusion branches, code test and real, the age clause)', ok8c)

# ---------------------------------------------------------------- 9 labels of a code test and of a real run
ok9 = m64.wording_label(True) == CFG['statement']['label_code_test'] and m64.wording_label(False) == CFG['statement']['label_real']
ok9 &= 'SYNTHETIC' not in m64.wording_label(False) and 'SYNTHETIC' in m64.wording_label(True)
ok9 &= m64.header_of('x', 'h', True) == 'E6.4 x (SYNTHETIC FEATURES: code test, no statement) | plan h' and m64.header_of('x', 'h', False) == 'E6.4 x | plan h'
st_r, _ = m64.combine_records(recs, CFG, CFG63, 1, False, 'h')
st_c, _ = m64.combine_records(recs, CFG, CFG63, 1, True, 'h')
ok9 &= st_r['counts_as_statement'] is True and st_c['counts_as_statement'] is False and 'SYNTHETIC' not in st_r['label'] and 'CL2N + Hermes' in st_r['sentence']
check('9 labels of a code test and of a real run (wording label, header, counts_as_statement); no SYNTHETIC in a real label', ok9)


# ---------------------------------------------------------------- 10 main() end to end with the stand-in engine
def fake_z61(path):
    """E6.1-like arrays with every scenario of the plan: instants and excess per mode and clock phase, the bases and the
    listed changes of E6.1 (part_a_groups checks them against e61_simulation.make_scenarios)"""
    meta = dict(modes={}, t_base={}, listed_changes={}, seeds=list(range(900, 910)))
    arr = {}
    for lab in CFG['scenarios']:
        spec, _ = idx[lab]
        _, tb, ch = m63.scenario_history(spec, WT)
        lab61 = lab
        meta['modes'][lab61] = ['joint', 'th0.25_d10_r1.1', 'th0.5_d10_r1.1']
        meta['t_base'][lab61], meta['listed_changes'][lab61] = tb, ch
        off, ex = [], []
        r = np.random.default_rng(crc(lab))
        for mi in range(3):
            for q in range(4):
                first = 9.9 + q if spec['family'] != 'G' else 100.5 + q
                off += [first, 1000.5 + 10 * mi + q, 5000.25]
                ex += list(r.uniform(0, 1, 3))
        arr[f'{lab61}|n'] = np.full((3, 4), 3)
        arr[f'{lab61}|off'] = np.array(off)
        arr[f'{lab61}|ex'] = np.array(ex, dtype=np.float32)
    np.savez(path, meta_json=json.dumps(meta), **arr)


E61D, REFD, OUT = os.path.join(TMP, 'e61'), os.path.join(TMP, 'ref'), os.path.join(TMP, 'out')
for d in (E61D, REFD, OUT):
    os.makedirs(d)
for s in (0, 1):
    for ds in m64.DATASETS:
        fake_z61(os.path.join(E61D, f'e61_S{s}_{ds}_runs_synthetic.npz'))
H = e3sim.canonical_sha256(CFG)
real_sim = s63.simulate


def make_refs():
    """E6.3-format reference arrays of the stand-in engine (seeds 900-909) for the four runs"""
    for s in (0, 1):
        for ds in m64.DATASETS:
            feat = np.load(os.path.join(FEAT, f'features_{ds}_cec.npz'))
            task = m64.e33s.build_task_general(feat, 'CL2N', 60, 5)
            mdl = e3s.make_model(CFG['settings'][s][1], CFG36['common']['device_params'][CFG['settings'][s][1]])
            g, info = m63.part_a_groups(CFG63, CFG61, WT, DTS, np.load(os.path.join(E61D, f'e61_S{s}_{ds}_runs_synthetic.npz')))
            res, _ = fake_simulate(task, mdl, list(range(900, 910)), WT, g)
            arrays = {}
            for i, inf in enumerate(info):
                for k in list(s6.METRICS) + ['gain_nf']:
                    arrays[f"{inf['label']}|scenario|{k}"] = res[2 * i][k]
                    arrays[f"{inf['label']}|baseline|{k}"] = res[2 * i + 1][k]
            meta = dict(dataset=ds, setting=s, seeds=list(range(900, 910)), features_sha256=e33sim.arrays_sha256(feat), offsets={i['label']: i['offsets'] for i in info})
            np.savez(os.path.join(REFD, f'e63_A{s}_{ds}_runs_synthetic.npz'), meta_json=json.dumps(meta), **arrays)


def argv(*extra, ds='cifar100', s=0, h=None, out=OUT, test=True):
    a = ['--plan_sha256', h or H, '--setting', str(s), '--results_dir', out]
    if ds:
        a += ['--dataset', ds]
    if test:
        a += ['--synthetic', FEAT] + ([] if '--combine' in extra or '--merge' in extra else ['--reference', REFD, '--e61_dir', E61D])
    return a + list(extra)


s63.simulate = fake_simulate
try:
    make_refs()
    recs10 = {}
    ok10 = True
    for s in (0, 1):
        quiet(m64.main, argv(ds='cifar100', s=s, *['--block', '1/2']))
        quiet(m64.main, argv(ds='cifar100', s=s, *['--block', '2/2']))
        quiet(m64.main, argv(ds='cifar100', s=s, *['--merge', '2']))
        quiet(m64.main, argv(ds='mini_imagenet', s=s))
        quiet(m64.main, argv(ds=None, s=s, *['--combine']))
        for ds in m64.DATASETS:
            recs10[(s, ds)] = json.load(open(os.path.join(OUT, f'E64_S{s}_{ds}_synthetic.json'), encoding='utf-8'))
    # every stored record against my own recomputation from the stored arrays; the arrays against a direct call
    for (s, ds), rec in recs10.items():
        z = np.load(os.path.join(OUT, f'e64_S{s}_{ds}_runs_synthetic.npz'))
        meta = json.loads(str(z['meta_json']))
        feat = np.load(os.path.join(FEAT, f'features_{ds}_cec.npz'))
        task = m64.e33s.build_task_general(feat, 'CL2N', 60, 5)
        mdl = e3s.make_model(CFG['settings'][s][1], CFG36['common']['device_params'][CFG['settings'][s][1]])
        g, info = m63.part_a_groups(CFG63, CFG61, WT, DTS, np.load(os.path.join(E61D, f'e61_S{s}_{ds}_runs_synthetic.npz')))
        my_cells = [dict(label='trig', cal='trig')] + [dict(label=f'{m}:{q}', cal=(('rule', q) + CAL_TEXT[m]) if m in CAL_TEXT else (m, q), policies=('S2', 'Hs'))
                                                                             for m in MODES for q in range(4)]
        direct, _ = fake_simulate(task, mdl, list(range(900, 910)), WT, [dict(g[2 * i], cells=my_cells) for i in range(len(info))])
        ok10 &= meta['cells'] == [c['label'] for c in my_cells] and meta['scenarios'] == CFG['scenarios'] and rec['seeds'] == list(range(900, 910))
        res_st = []
        for i, inf in enumerate(info):
            Rz = {k: z[f"{inf['label']}|{k}"] for k in list(s6.METRICS) + ['gain_nf']}
            ok10 &= all(np.array_equal(Rz[k], direct[i][k], equal_nan=True) for k in Rz)
            res_st.append(Rz)
        mine = my_statements(res_st, info)
        for inf in info:
            for mode in MODES:
                for sc in ('after_60s', 'all'):
                    ok10 &= same_entry(rec['statements'][inf['label']]['modes'][mode][sc], mine[inf['label']][mode][sc], inf['offsets'])
                ok10 &= same_avg(rec['statements'][inf['label']]['modes'][mode], mine[inf['label']][mode])
        ms = my_summary(mine, None)
        for mode in MODES:
            ok10 &= same_summary(rec['summary'][mode], ms[mode])
        ok10 &= rec['regression_e63']['ok'] and rec['regression_e63']['seeds'] == [900, 901] and rec['code_test'] is True and rec['counts_as_statement'] is False
        txt = open(os.path.join(OUT, f'E64_S{s}_{ds}_synthetic.txt'), encoding='utf-8').read().split('\n')
        ok10 &= txt[0] == f"E6.4 {'CIFAR-100' if ds == 'cifar100' else 'miniImageNet'}, CL2N + {CFG['settings'][s][1]} (SYNTHETIC FEATURES: code test, no statement) | plan {H}"
        for mode in MODES:
            for sc in ('after_60s', 'all'):
                y = rec['summary'][mode][sc]
                lo, hi = y['newest_lowest'], y['newest_highest']
                want_line = (f"{mode} | {sc} | {'/'.join(str(y['counts'][n]) for n in EQV)} of 22 | {my_f2(lo['mean'])} [{my_f2(lo['lo95'])}, {my_f2(lo['hi95'])}] "
                             f"({lo['scenario']}, {lo['phase']}, {my_fsec(lo['instant_s'])}) | {my_f2(hi['mean'])} [{my_f2(hi['lo95'])}, {my_f2(hi['hi95'])}] "
                             f"({hi['scenario']}, {hi['phase']}, {my_fsec(hi['instant_s'])}) | {y['n_estimates_newest']}")
                ok10 &= want_line in txt
                y = rec['summary'][mode]['average'][sc]
                want_line = f"{mode} | {sc} | {'/'.join(str(y['counts'][n]) for n in AVG)} of 22 | " + ' | '.join(
                    f"{my_f2(y[k]['mean'])} [{my_f2(y[k]['lo95'])}, {my_f2(y[k]['hi95'])}] ({y[k]['scenario']})" for k in ('newest_lowest', 'newest_highest', 'acc_all_lowest', 'acc_all_highest'))
                ok10 &= want_line in txt
            y = rec['summary'][mode]['transient']
            ok10 &= (f"{mode} | {y['n']} | " + ' | '.join(f"{my_f2(y[k]['mean'])} [{my_f2(y[k]['lo95'])}, {my_f2(y[k]['hi95'])}] ({y[k]['scenario']}, {my_fsec(y[k]['instant_s'])})"
                                                        for k in ('lowest', 'highest'))) in txt
    for s in (0, 1):
        st = json.load(open(os.path.join(OUT, f'E64_S{s}_statement_synthetic.json'), encoding='utf-8'))
        rr = {ds: recs10[(s, ds)] for ds in m64.DATASETS}
        cc = my_comb(rr)
        model_ = f"CL2N + {CFG['settings'][s][1]}"
        ok10 &= st['statement']['sentence'] == my_sentence(rr, model_, cc) and st['statement']['counts_as_statement'] is False and st['code_test'] is True
        ok10 &= st['statement']['label'] == CFG['statement']['label_code_test']
        lines = open(os.path.join(OUT, f'E64_S{s}_statement_synthetic.txt'), encoding='utf-8').read().rstrip('\n').split('\n')
        ok10 &= lines[0] == f'E6.4 statement, {model_}, both data sets (SYNTHETIC FEATURES: code test, no statement) | plan {H}' and lines[4:10] == my_table(rr, cc)
        ok10 &= lines[-1] == my_sentence(rr, model_, cc) and lines[-2] == CFG['statement']['label_code_test'] + ':'
    # blocked = unblocked (CIFAR-100 setting 0 once more, unblocked, in another folder)
    OUT2 = os.path.join(TMP, 'out2')
    quiet(m64.main, argv(ds='cifar100', s=0, out=OUT2))
    r2 = json.load(open(os.path.join(OUT2, 'E64_S0_cifar100_synthetic.json'), encoding='utf-8'))
    ok10 &= r2['statements'] == recs10[(0, 'cifar100')]['statements'] and r2['summary'] == recs10[(0, 'cifar100')]['summary']
    z1, z2 = np.load(os.path.join(OUT, 'e64_S0_cifar100_runs_synthetic.npz')), np.load(os.path.join(OUT2, 'e64_S0_cifar100_runs_synthetic.npz'))
    ok10 &= sorted(z1.files) == sorted(z2.files) and all(np.array_equal(z1[k], z2[k], equal_nan=True) for k in z1.files if k != 'meta_json')
    labs10 = {recs10[k]['statements'][x]['modes'][m][sc]['label'] for k in recs10 for x in CFG['scenarios'] for m in MODES for sc in ('after_60s', 'all')}
    ok10 &= labs10 == set(EQV)
    # a second call is refused
    ok10 &= 'already written' in str(refused(m64.main, argv(ds='mini_imagenet', s=0)))
    ok10 &= 'already written' in str(refused(m64.main, argv(ds=None, s=0, *['--combine'])))
    check('10 main() end to end (stand-in engine): arrays, records, summaries, text and statement = independent rebuilds; blocked = unblocked; second call refused', ok10,
          f'labels seen {sorted(labs10)}')

    # ------------------------------------------------------------ 10b the path of a real run, every input mapped to synthetic files
    RD = os.path.join(TMP, 'real')
    os.makedirs(RD)
    cfgF = copy.deepcopy(CFG)
    cfgF['frozen'] = '2026-01-01 00:00 JST (copy for the self-test)'
    HF = e3sim.canonical_sha256(cfgF)
    real_feat_dir = os.path.join(e3s.E1_DIR, 'features')
    loaded = []

    def mapped_npz(path):
        p = os.path.normpath(path)
        loaded.append(p)
        if p.startswith(os.path.normpath(real_feat_dir)):
            return np.load(os.path.join(FEAT, os.path.basename(p)))
        b = os.path.basename(p)
        if b.startswith('e61_'):
            return np.load(os.path.join(E61D, b.replace('_runs.npz', '_runs_synthetic.npz')))
        if b.startswith('e63_'):
            z = dict(np.load(os.path.join(REFD, b.replace('_runs.npz', '_runs_synthetic.npz'))))
            meta = json.loads(str(z['meta_json']))
            meta['config_sha256'] = BAD63[0] or CFG['depends_on']['configs']['e63']['canonical_sha256']
            meta['features_sha256'] = CFG36['features_sha256'][meta['dataset']]
            # the published file lists its devices in another order here (905-909, 900-904), so the regression rows are not 0, 1
            order = list(range(5, 10)) + list(range(5))
            meta['seeds'] = [900 + i for i in order]
            for k in list(z):
                if k != 'meta_json':
                    z[k] = z[k][order]
            z['meta_json'] = np.array(json.dumps(meta))
            return z
        if os.path.normpath(RD) in p:
            return np.load(p)
        raise RuntimeError(f'unexpected load {b}')

    BAD63 = [None]
    syn_hash = {}
    for ds in m64.DATASETS:
        syn_hash[e33sim.arrays_sha256(np.load(os.path.join(FEAT, f'features_{ds}_cec.npz')))] = CFG36['features_sha256'][ds]
    orig = (m64.load_plan, m64.load_npz, m64.file_sha256, e33sim.arrays_sha256, m64.check_seeds)
    m64.load_plan = lambda: cfgF
    m64.load_npz = mapped_npz
    m64.file_sha256 = lambda p: (CFG['depends_on']['e61_runs_sha256'] if 'e61_' in os.path.basename(p) else CFG['depends_on']['e63_runs_sha256'])[
        os.path.basename(p).split('_', 1)[1].replace('_runs.npz', '').replace('A', 'S', 1)] if os.path.basename(p).startswith(('e61_', 'e63_')) else orig[2](p)
    e33sim.arrays_sha256 = lambda z: syn_hash.get(orig[3](z), orig[3](z))
    m64.check_seeds = lambda cfg, cfg63, test: (list(range(900, 910)), [900, 901])          # the plan seeds replaced by code-test seeds here only
    try:
        for s in (0, 1):
            for ds in m64.DATASETS:
                quiet(m64.main, ['--plan_sha256', HF, '--setting', str(s), '--dataset', ds, '--results_dir', RD])
            quiet(m64.main, ['--plan_sha256', HF, '--setting', str(s), '--combine', '--results_dir', RD])
        BAD63[0] = '2' * 64                    # E6.3 arrays written under another plan: a real run must refuse them
        msg_bad63 = refused(m64.main, ['--plan_sha256', HF, '--setting', '0', '--dataset', 'cifar100', '--results_dir', os.path.join(TMP, 'real_bad63')])
    finally:
        m64.load_plan, m64.load_npz, m64.file_sha256, e33sim.arrays_sha256, m64.check_seeds = orig
    ok10b = any(p.startswith(os.path.normpath(real_feat_dir)) for p in loaded)       # the real path was asked for and served by a synthetic file
    for s in (0, 1):
        st = json.load(open(os.path.join(RD, f'E64_S{s}_statement.json'), encoding='utf-8'))
        ok10b &= st['statement']['counts_as_statement'] is True and st['statement']['label'] == CFG['statement']['label_real'] and st['code_test'] is False
        txt = open(os.path.join(RD, f'E64_S{s}_statement.txt'), encoding='utf-8').read()
        ok10b &= 'SYNTHETIC' not in txt and (CFG['statement']['label_real'] + ':') in txt
        for ds in m64.DATASETS:
            r = json.load(open(os.path.join(RD, f'E64_S{s}_{ds}.json'), encoding='utf-8'))
            ok10b &= r['code_test'] is False and r['counts_as_statement'] is False and 'SYNTHETIC' not in open(os.path.join(RD, f'E64_S{s}_{ds}.txt'), encoding='utf-8').read()
            ok10b &= r['statements'] == recs10[(s, ds)]['statements']
    ok10b &= not glob.glob(os.path.join(RD, '*synthetic*'))
    ok10b &= 'do not belong' in str(msg_bad63)
    check('10b the path of a real run (frozen copy of the plan, inputs mapped to synthetic files): real labels, counts_as_statement, no SYNTHETIC', ok10b)

    # ------------------------------------------------------------ 11 refusals
    def no_load(path):
        raise RuntimeError('a file was loaded')

    m64.load_npz = no_load
    # I test the DRAFT refusals on a draft copy of the plan, so that the check is the same before and after freezing
    c_draft = copy.deepcopy(CFG)
    c_draft['frozen'] = 'DRAFT (self-test copy)'
    HD = e3sim.canonical_sha256(c_draft)

    def on_draft(a):
        m64.load_plan = lambda: c_draft
        try:
            return refused(m64.main, a)
        finally:
            m64.load_plan = orig[0]

    try:
        r11 = dict(
            hash=refused(m64.main, argv(h='0' * 64)),
            draft=on_draft(['--plan_sha256', HD, '--setting', '0', '--dataset', 'cifar100', '--results_dir', os.path.join(TMP, 'none')]),
            draft_merge=on_draft(['--plan_sha256', HD, '--setting', '0', '--dataset', 'cifar100', '--merge', '2', '--results_dir', os.path.join(TMP, 'none')]),
            draft_combine=on_draft(['--plan_sha256', HD, '--setting', '0', '--combine', '--results_dir', os.path.join(TMP, 'none')]),
            outputs=refused(m64.main, argv(ds='mini_imagenet', s=1)),
            no_reference=refused(m64.main, ['--plan_sha256', H, '--setting', '0', '--dataset', 'cifar100', '--synthetic', FEAT, '--results_dir', TMP]),
            real_with_reference=refused(m64.main, ['--plan_sha256', H, '--setting', '0', '--dataset', 'cifar100', '--reference', REFD, '--results_dir', TMP]),
            block_n=refused(m64.main, argv(ds='cifar100', out=os.path.join(TMP, 'none'), *['--block', '1/3'])))
    finally:
        m64.load_npz = orig[1]
    ok11 = all(v is not None for v in r11.values()) and 'not the one given' in r11['hash'] and 'DRAFT' in r11['draft'] and 'DRAFT' in r11['draft_merge'] \
        and 'DRAFT' in r11['draft_combine'] and 'already written' in r11['outputs']
    # a changed pinned code file, a plan that differs from E6.3, seeds
    sha_orig = e33sim.sha256_lf
    e33sim.sha256_lf = lambda p: '0' * 64 if p.endswith('e63_sim.py') else sha_orig(p)
    try:
        ok11 &= 'pinned' in str(refused(m64.main, argv(out=os.path.join(TMP, 'none'))))
    finally:
        e33sim.sha256_lf = sha_orig

    def with_plan(mut, *extra, **kw):
        c = copy.deepcopy(CFG)
        mut(c)
        m64.load_plan = lambda: c
        try:
            return refused(m64.main, argv(*extra, h=e3sim.canonical_sha256(c), out=os.path.join(TMP, 'none'), **kw))
        finally:
            m64.load_plan = orig[0]

    r11b = dict(
        scen=with_plan(lambda c: c['scenarios'].reverse()),
        variant=with_plan(lambda c: c['modes']['rule_variants'].__setitem__('th0.25_d0.5_r1.05', [0.25, 1.1, True, 0.5])),
        e63variant=with_plan(lambda c: c['modes']['rule_variants'].__setitem__('th0.5_d10_r1.1', [0.5, 1.2, True, 10])),
        margin=with_plan(lambda c: c['common'].__setitem__('equivalence_margin_pp', 0.5)),
        scope=with_plan(lambda c: c['scopes'].__setitem__('after_s', 10.0)),
        used=with_plan(lambda c: c['common'].__setitem__('seeds', list(range(450, 480)))),
        e63seeds=with_plan(lambda c: c['common'].__setitem__('seeds', list(range(380, 410)))),
        codeseeds=with_plan(lambda c: c['common'].__setitem__('seeds', list(range(895, 905)))),
        repeated=with_plan(lambda c: c['common'].__setitem__('seeds', [460] * 2 + list(range(462, 490)))),
        reg=with_plan(lambda c: c['common'].__setitem__('seeds_regression', [360, 460])),
        reg_ct=with_plan(lambda c: c['common'].__setitem__('seeds_regression_code_test', [900, 911])),
        ct=with_plan(lambda c: c['common'].__setitem__('seeds_code_test', list(range(901, 911)))))
    ok11 &= all(v is not None for v in r11b.values()) and 'differs from E6.3' in r11b['scen'] and 'used before' in r11b['used'] and 'used before' in r11b['e63seeds'] \
        and 'regression seeds' in r11b['reg'] and '900-909' in r11b['ct'] and '900-909' in r11b['reg_ct']
    # real features in a code test (the hash of the synthetic files made to look like a published one: no real file is read)
    e33sim.arrays_sha256 = lambda z: CFG36['features_sha256']['cifar100']
    try:
        ok11 &= 'must not use the real feature' in str(refused(m64.main, argv(out=os.path.join(TMP, 'none'))))
    finally:
        e33sim.arrays_sha256 = orig[3]
    # a failed regression writes nothing
    OUT3 = os.path.join(TMP, 'out3')

    def fake_bad(task, model, seeds, wt, groups, log=None, gains_only=False):
        r, c = fake_simulate(task, model, seeds, wt, groups)
        if len(seeds) == 2:
            r[0]['newest'][0, 0, 2, 0] += 1e-9
        return r, c

    s63.simulate = fake_bad
    try:
        msg = refused(m64.main, argv(out=OUT3))
    finally:
        s63.simulate = fake_simulate
    ok11 &= 'regression check failed' in str(msg) and not (os.path.exists(OUT3) and os.listdir(OUT3))
    # blocks or records of another plan or kind of call
    OUT4 = os.path.join(TMP, 'out4')
    shutil.copytree(OUT, OUT4)
    os.remove(os.path.join(OUT4, 'E64_S0_cifar100_synthetic.json'))
    os.remove(os.path.join(OUT4, 'e64_S0_cifar100_runs_synthetic.npz'))
    os.remove(os.path.join(OUT4, 'E64_S0_cifar100_synthetic.txt'))
    os.remove(os.path.join(OUT4, 'E64_S0_statement_synthetic.json'))
    os.remove(os.path.join(OUT4, 'E64_S0_statement_synthetic.txt'))
    pb = os.path.join(OUT4, 'E64_S0_cifar100_block2of2_synthetic.json')
    b = json.load(open(pb, encoding='utf-8'))
    b['config_sha256'] = '1' * 64
    json.dump(b, open(pb, 'w', encoding='utf-8'))
    ok11 &= 'does not belong' in str(refused(m64.main, argv(ds='cifar100', out=OUT4, *['--merge', '2'])))
    pr = os.path.join(OUT4, 'E64_S1_mini_imagenet_synthetic.json')
    r = json.load(open(pr, encoding='utf-8'))
    r['code_test'] = False
    json.dump(r, open(pr, 'w', encoding='utf-8'))
    os.remove(os.path.join(OUT4, 'E64_S1_statement_synthetic.json'))
    os.remove(os.path.join(OUT4, 'E64_S1_statement_synthetic.txt'))
    ok11 &= 'does not belong' in str(refused(m64.main, argv(ds=None, s=1, out=OUT4, *['--combine'])))
    check('11 refusals (hash, DRAFT before any load, outputs, pins, plan against E6.3, seeds, real features in a code test, references, failed regression, foreign blocks and records)',
          ok11, '; '.join(f'{k}: {"refused" if v else "NOT REFUSED"}' for k, v in {**r11, **r11b}.items() if not v))
finally:
    s63.simulate = real_sim

# ---------------------------------------------------------------- 12 the plan
hits = []
for f in glob.glob(os.path.join(m64.EXP, '*', '*_config.json')):
    if os.path.basename(f) == 'e64_config.json':
        continue
    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, path + [k])
        elif isinstance(o, list):
            for v in o:
                walk(v, path)
        elif isinstance(o, int) and not isinstance(o, bool) and 460 <= o <= 489 and any('seed' in p.lower() for p in path):
            hits.append((os.path.basename(f), '/'.join(path), o))
    walk(json.load(open(f, encoding='utf-8')), [])
FROZEN_AT = re.compile(r'\d{4}-\d\d-\d\d \d\d:\d\d JST, ')     # the field of a frozen plan starts with its freezing time
ok12 = not hits and CFG['common']['seeds'] == list(range(460, 490)) and (str(CFG['frozen']).startswith('DRAFT') or FROZEN_AT.match(str(CFG['frozen'])) is not None)
kn = CFG['known_before_freezing']['D_on_the_E6_3_devices_combined']
lab63 = [c['label'] for c in m63.cells_of(CFG63['parts']['A']['modes'], CFG63)]
labels_k = {}
for s in (0, 1):
    for ds in m64.DATASETS:
        z = np.load(os.path.join(HERE, 'results', f'e63_A{s}_{ds}_runs.npz'))
        meta = json.loads(str(z['meta_json']))
        info = []
        for lab in meta['scenarios']:
            _, tb, ch = m63.scenario_history(idx[lab][0], WT)
            info.append(dict(label=lab, family=idx[lab][0]['family'], offsets=[float(x) for x in meta['offsets'][lab]], changes_rel=[c - tb for c in ch]))
        st = m64.run_statements([m64.res_from_npz(z, i['label'], 'scenario') for i in info], lab63, info, MODES[:2] + MODES[3:], CFG, CFG3)
        labels_k[(s, ds)] = st
for s, model_ in ((0, 'PCMLike'), (1, 'Hermes')):
    for m in MODES[:2] + MODES[3:]:
        parts = []
        for sc in ('after_60s', 'all'):
            per = [m64.combined_label(labels_k[(s, 'cifar100')][k]['modes'][m][sc]['label'], labels_k[(s, 'mini_imagenet')][k]['modes'][m][sc]['label'])
                   for k in CFG['scenarios']]
            parts.append('/'.join(str(per.count(n)) for n in EQV))
        ok12 &= kn[f'{model_} {m}'] == f'from 60 s {parts[0]}, all instants {parts[1]} (EQUIVALENT / NOT EQUIVALENT / NOT SHOWN of 22)'
        parts = []
        for sc in ('after_60s', 'all'):
            per = [m64.combined_label(labels_k[(s, 'cifar100')][k]['modes'][m]['average'][sc]['label'], labels_k[(s, 'mini_imagenet')][k]['modes'][m]['average'][sc]['label'], AVG)
                   for k in CFG['scenarios']]
            parts.append('/'.join(str(per.count(n)) for n in AVG))
        ok12 &= CFG['known_before_freezing']['A_on_the_E6_3_devices_combined'][f'{model_} {m}'] == \
            f'from 60 s {parts[0]}, all instants {parts[1]} (EQUIVALENT ON AVERAGE / NOT EQUIVALENT ON AVERAGE / NOT SHOWN of 22)'
check('12 the plan: seeds 460-489 in no other plan; frozen field a DRAFT or a freezing time; the known combined counts = recomputation from the published E6.3 arrays', ok12, str(hits[:3]))

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL CHECKS PASSED' if ok_all else '\nSOME CHECKS FAILED')
raise SystemExit(0 if ok_all else 1)
