"""Self-tests of the E6.3 engine and driver (synthetic arrays only; no features needed).

  1  rule_calibration_times against e61_sim.rule_times (the times) and e6_sim.calibration_times('joint') without a
     trigger (times and sources), random write times, instants and trigger lists, every clock phase, with and without
     restart, several ratios and first delays; the source is 'own' exactly when the session's own clock event is in use
  2  at a constant temperature the rule equals the joint clock bit for bit (every metric, the gains with and without
     read noise); the gains-only path gives the noise-free gains of the full path bit for bit (also under a ramp)
  3  pairing: a history whose only piece equals T0 (merged away) gives the arrays of the constant-temperature group
     bit for bit (the score read noise is keyed by the index of the instant)
  4  the noise-free excess of E6.3 (excess_nf on the gains of this engine) equals that of E6.1 (simulate_cells, its
     errors e and baseline b per device in double precision) at given instants under a +40 K step, a +20 K ramp in 2 h
     and a daily sine of 10 K, for the two rule variants of the plan and theta 2 K / ratio 1.2 / first delay 60 s,
     every clock phase: largest difference 1e-9 %
  5  worst_instants: the instant of the largest excess per mode and clock phase, and the largest outside (c, c + 60 s]
     of every listed change c, read from arrays laid out as E6.1 stores them
  6  a_cell / a_direct on constructed arrays (30 devices): a direct effect of the temperature shared by the mode and
     recalibration cancels in the primary contrast (ADEQUATE) but not in the total or direct contrasts (NOT ADEQUATE);
     a calibration loss gives NOT ADEQUATE; a wide interval gives NOT SHOWN; the age contrast uses the controls;
     largest_abs returns the interval of the largest absolute mean with its sign, metric and instant; a_pair (the rule
     against the per-session clock under the same history) is the plain paired difference of the two cells, with the
     lowest and the highest mean of every metric, the four means at that instant, each mode against recalibration at
     that instant (three cells, the clock not equal to recalibration) and the intervals above and below the margin
     counted apart; a_summary takes the lowest and highest of it over scenarios and phases and gives N
  7  every scenario of the plan has the temperature history, base and listed changes of E6.1 (make_scenarios)
  8  stat: for 10 devices exactly e8_simulation.stat; for 30 devices the paired t interval with the quantiles of the
     plan (29 df), rounded to 1e-4; a non-finite difference stops
  9  part J on the small task at T0: Hs is the same array under the joint and the per-session clock, J1 equals the
     difference of the within-clock age effects, J2 / J3 labels and counts are consistent; the cell labels mode:phase;
     the estimates of J2 / J3 over the phases recomputed from the per-phase entries, and on constructed entries whose
     extremes lie in three different phases (every field compared)
"""
import json
import os
import numpy as np

import e6_simulation as m6          # first: it sets up the import paths
import e6_sim as s6
import e61_sim as s61
import e61_simulation as m61
import e63_sim as s63
import e63_simulation as m63
import e3_simulation as e3sim
import e3_sim as e3s
import pcm_model as pm

ok_all = True
DAY = 86400.0
rng = np.random.default_rng(3)
NQ = s61.NQ


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}")


# 1 rule_calibration_times
same_t, same_src, same_joint, n = True, True, True, 0
for trial in range(300):
    K = int(rng.integers(1, 6))
    t_ws = sorted(float(x) for x in rng.uniform(0, 40 * DAY, K + 1))
    t_last = t_ws[-1]
    trigs = sorted(float(x) for x in rng.uniform(t_last - 2 * DAY, t_last + 5 * DAY, int(rng.integers(0, 6))))
    r_r, restart, d0 = [(1.1, True, 10.0), (1.2, True, 60.0), (1.05, True, 0.5), (1.2, False, 60.0)][trial % 4]
    for _ in range(10):
        t_e = t_last + 60.0 + float(np.exp(rng.uniform(np.log(1.0), np.log(6 * DAY))))
        for q in range(NQ):
            got = s63.rule_calibration_times(q, t_ws, t_e, trigs, r_r, restart, d0)
            ref = s61.rule_times(t_ws, t_e, q, trigs, r_r, restart, d0)
            same_t &= all(got[tw][0] == ref[tw] for tw in t_ws)
            for tw in t_ws:
                key, age = s6.last_event(t_e - tw, q)
                same_src &= (got[tw][1][0] == 'own') == (got[tw][0] == tw + age and got[tw][1] == ('own', key))
            if not trigs:
                j = s6.calibration_times('joint', q, t_ws, t_e, [], None)
                same_joint &= all(got[tw] == j[tw] for tw in t_ws)
            n += 1
check('1 rule_calibration_times equals e61_sim.rule_times and, without a trigger, e6_sim joint (times and sources)', same_t and same_src and same_joint, f'{n} cases')

# small task (as the self-test of E6.1)
C, d, K = 20, 24, 3
sess = np.repeat(np.arange(K + 1), 5)
Pm = rng.standard_normal((C, d))
Pm /= np.linalg.norm(Pm, axis=1, keepdims=True)
Qm = np.repeat(Pm, 3, axis=0) + 0.35 * rng.standard_normal((3 * C, d))
task = dict(P=Pm, sess=sess, Q=Qm, L=np.repeat(np.arange(C), 3))
wt = [k * 7 * DAY for k in range(K + 1)]
t_on = wt[K] + 3600.0
model = pm.PCMLikeModel()
seeds = [900, 901, 902]
VARS = {'th0.25_d10_r1.1': (0.25, 1.1, True, 10.0), 'th0.5_d10_r1.1': (0.5, 1.1, True, 10.0), 'th2_r1.2': (2.0, 1.2, True, 60.0)}


def cells(names):
    out = [dict(label='trig', cal='trig')]
    for nm in names:
        for q in range(NQ):
            cal = ('joint', q) if nm == 'joint' else ('rule', q) + VARS[nm]
            out.append(dict(label=f'{nm}{q}', cal=cal, policies=('S2', 'Hs')))
    return out


offs = sorted({60.0, 600.0, 3600.0, 21600.0, 86400.0} | {30.0 * 1.15 ** k for k in range(0, 60, 4)})
# 2 constant temperature: rule = joint
g0 = dict(hist=[], t_base=t_on, ea0=('flat', 0.21), relax='lg2018', offsets=offs, cells=cells(['joint', 'th0.25_d10_r1.1', 'th2_r1.2']))
(r0,), ch0 = s63.simulate(task, model, seeds, wt, [g0])
lab = [c['label'] for c in g0['cells']]
eq = True
for nm in ('th0.25_d10_r1.1', 'th2_r1.2'):
    for q in range(NQ):
        a, b = lab.index(f'{nm}{q}'), lab.index(f'joint{q}')
        for k in list(s6.METRICS) + ['gain', 'gain_nf']:
            eq &= bool(np.array_equal(r0[k][:, a], r0[k][:, b], equal_nan=True))
ramp_raw = s61.ramp_history(t_on, 20.0, 7200.0)
g_r = dict(hist=ramp_raw, t_base=t_on, ea0=('ramp', 0.3, 0.04), relax='lg2018', offsets=offs, cells=cells(['joint', 'th0.25_d10_r1.1']))
(rr,), chr_ = s63.simulate(task, model, seeds, wt, [g_r])
(r0g, rrg), _ = s63.simulate(task, model, seeds, wt, [g0, g_r], gains_only=True)
go = bool(np.array_equal(r0g['gain_nf'], r0['gain_nf'])) and bool(np.array_equal(rrg['gain_nf'], rr['gain_nf']))
moved = float(np.nanmax(np.abs(rr['gain_nf'] - r0['gain_nf'][:, :len(g_r['cells'])])))         # the first cells of g0 are those of g_r
check('2 constant temperature: rule = joint bit for bit; gains-only = full path (also under a ramp)', eq and go and ch0['ok'] and chr_['ok'] and moved > 0,
      f'the ramp moves the gains (largest change {moved:.2e})')

# 3 pairing
g_same = dict(g0, hist=[(t_on, s6.T0)])
(ra, rb), _ = s63.simulate(task, model, seeds, wt, [g_same, g0])
pair = all(np.array_equal(ra[k], rb[k], equal_nan=True) for k in list(s6.METRICS) + ['gain', 'gain_nf'])
check('3 a history equal to T0 gives the constant-temperature arrays bit for bit (paired by the index of the instant)', pair)

# 4 the noise-free excess against E6.1
worst, nn, largest = 0.0, 0, 0.0
hists = {'step +40': [(t_on, s6.T0 + 40.0)], 'ramp +20 in 2 h': ramp_raw,
         'sine 10 phase 225': s61.sine_history(10.0, 225.0, wt[K] + 8 * DAY)}
for hname, raw in hists.items():
    t_base = wt[K] if hname.startswith('sine') else t_on
    Hm = s6.merged(raw)
    trig1 = s61.triggers(s61.History(Hm), [float(x) for x in wt], 1, 0.25, 1.1, True, 10.0, t_base + 2 * DAY)
    pre = [x - 0.1 for x in s61.enumerate_reads([float(x) for x in wt], 1, trig1, 1.1, True, 10.0, t_base, t_base + 7200.0)]
    inst = sorted({t_base + x + 0.123 for x in offs if t_base + x > wt[K] + 60.0} | {x for x in pre if x > wt[K] + 60.0})   # no instant at a read
    names = list(VARS)
    modes61 = [('joint', ('joint',))] + [(nm, ('rule',) + VARS[nm]) for nm in names]
    sc = [dict(label=hname, pieces=Hm, ea0=('flat', 0.21), relax='lg2018', modes=modes61, t_base=t_base, t_hi=t_base + 7 * DAY,
               instants={(mi, q): inst for mi in range(len(modes61)) for q in range(NQ)})]
    (_, o61), = list(s61.simulate_cells(task, model, seeds, wt, sc, keep=True))
    ga = dict(hist=raw, t_base=t_base, ea0=('flat', 0.21), relax='lg2018', offsets=[x - t_base for x in inst], cells=cells(names))
    gb = dict(hist=[], t_base=t_base, ea0=('flat', 0.21), relax='lg2018', offsets=[x - t_base for x in inst], cells=cells(['joint']))
    (Ra, Rb), _ = s63.simulate(task, model, seeds, wt, [ga, gb], gains_only=True)
    la, lb = [c['label'] for c in ga['cells']], [c['label'] for c in gb['cells']]
    for mi, nm in enumerate(names, start=1):
        for q in range(NQ):
            c = o61['cells'][(mi, q)]
            ex61 = (np.abs(c['e']).mean(0) - np.abs(c['b']).mean(0)).max(1)
            mine = m63.excess_nf(Ra, Rb, la.index(f'{nm}{q}'), la.index('trig'), lb.index(f'joint{q}'), lb.index('trig'))
            worst = max(worst, float(np.abs(mine - ex61).max()))
            largest = max(largest, float(ex61.max()))
            nn += len(inst)
check('4 noise-free excess of E6.3 = E6.1 (simulate_cells) under a step, a ramp and a daily sine, 3 rule variants, 4 phases', worst < 1e-9 and largest > 0.5 and o61['checks']['ok'],
      f'{nn} values, largest excess {largest:.2f} %, largest difference {worst:.1e} %')

# 5 worst_instants
modes = ['joint', 'a', 'b']
n_ = np.array([[5, 4, 6, 3], [7, 5, 5, 6], [4, 4, 4, 4]])
off_l, ex_l, expect = [], [], {}
for mi, m in enumerate(modes):
    for q in range(NQ):
        o = np.sort(rng.uniform(0, 7200, n_[mi, q]))
        if m == 'a' and q == 2:
            o[1] = 1000.0 + 30.0                         # inside (1000, 1060]: excluded from the secondary pick
        e = rng.uniform(0, 1, n_[mi, q]).astype(np.float32)
        if m == 'a' and q == 2:
            e[1] = 9.0
        off_l.append(o)
        ex_l.append(e)
        keep = ~((o > 1000.0) & (o <= 1060.0))
        expect[(m, q)] = [float(o[int(np.argmax(e))]), float(o[keep][int(np.argmax(e[keep]))])]
z = {'meta_json': np.array(json.dumps({'modes': {'X': modes}})), 'X|n': n_, 'X|off': np.concatenate(off_l), 'X|ex': np.concatenate(ex_l)}
got = m63.worst_instants(z, 'X', ['a', 'b'], 60.0, [1000.0])
wi = got == {k: v for k, v in expect.items() if k[0] in ('a', 'b')} and got[('a', 2)][0] == 1030.0 and got[('a', 2)][1] != 1030.0
check('5 worst_instants: largest excess per mode and phase, and outside 60 s after a listed change', wi)

# 6 a_cell and a_direct (constructed arrays, 30 devices)
cfg3 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e3_config.json'))
cfg = e3sim.load_json(os.path.join(m63.HERE, 'e63_config.json'))
POL = list(s6.POLICIES)
n_seed, n_i = 30, 3
V = np.linspace(-1.0, 1.0, n_seed)
V = (V - V.mean()) / V.std(ddof=1)                        # fixed deviations over the devices: mean 0, sd 1


def group(d_mode, d_trig, spread):
    """Two cells (0: the mode, 1: recalibration); S2 and Hs shifted together (no age effect)."""
    R = {m: np.full((n_seed, 2, len(POL), n_i), 0.5) for m in s6.METRICS}
    for m in s6.METRICS:
        for p in ('S2', 'Hs'):
            R[m][:, 0, POL.index(p)] += d_mode / 100.0 + spread / 100.0 * V[:, None]
            R[m][:, 1, POL.index(p)] += d_trig / 100.0
    return R


R0 = group(0.0, 0.0, 0.0)
js = list(range(n_i))
shared = m63.a_cell(group(-3.0, -3.0, 0.05), R0, 0, 1, 0, 1, cfg, cfg3, js, 1.0)        # direct effect -3 pp, no calibration loss
direct = m63.a_direct(group(-3.0, -3.0, 0.05), R0, 1, 1, cfg, cfg3, js, 1.0)
loss = m63.a_cell(group(-3.0, 0.0, 0.05), R0, 0, 1, 0, 1, cfg, cfg3, js, 1.0)            # calibration loss -3 pp
wide = m63.a_cell(group(-0.9, 0.0, 1.0), R0, 0, 1, 0, 1, cfg, cfg3, js, 1.0)             # -0.9 pp, sd 1 over 30 devices
ok6 = (shared['label'] == 'ADEQUATE' and shared['reported']['total']['accuracy']['outside'] == 4 * n_i and direct['label'] == 'NOT ADEQUATE'
       and loss['label'] == 'NOT ADEQUATE' and abs(loss['primary']['newest_worst']['mean'] + 3.0) < 1e-9 and loss['primary']['age']['inside'] == 4 * n_i
       and wide['label'] == 'NOT SHOWN' and shared['reported']['age_effect_in_history']['inside'] == 4 * n_i)
# largest_abs keeps the sign: a gain of +2 pp at one instant of one metric beats a loss of -1.5 pp elsewhere
d_la = {'acc_base': [dict(mean=-1.5, lo90=0, hi90=0, lo95=0, hi95=0)] * 2, 'newest': [dict(mean=0.1, lo90=0, hi90=0, lo95=0, hi95=0), dict(mean=2.0, lo90=0, hi90=0, lo95=0, hi95=0)]}
la = m63.largest_abs(d_la, [4, 7])
ok6 = ok6 and la['metric'] == 'newest' and la['instant_index'] == 7 and la['mean'] == 2.0 and abs(loss['primary']['largest_abs_accuracy']['mean'] + 3.0) < 1e-9
# a_pair: cell 0 is 3 pp below cell 1 under the same history at every instant and metric
pr = m63.a_pair(group(-3.0, 0.0, 0.05), 0, 1, 1, cfg, cfg3, js, 1.0)
ok6 = ok6 and abs(pr['lowest']['newest']['mean'] + 3.0) < 1e-9 and abs(pr['lowest']['acc_all']['mean'] + 3.0) < 1e-9 \
    and pr['accuracy'] == dict(inside=0, above=0, below=4 * n_i, of=4 * n_i) and abs(pr['largest_abs_accuracy']['mean'] + 3.0) < 1e-9 and 'label' not in pr
# a_pair keeps both signs: at instant 1 the newest session is 3 pp lower while the base classes are 2 pp higher; at
# instant 2 all classes are 4 pp higher
S2 = POL.index('S2')
RP = group(0.0, 0.0, 0.05)
RP['newest'][:, 0, S2, 1] -= 0.03
RP['acc_base'][:, 0, S2, 1] += 0.02
RP['acc_all'][:, 0, S2, 2] += 0.04
pr2 = m63.a_pair(RP, 0, 1, 1, cfg, cfg3, js, 1.0)
lo_n, hi_b, hi_a = pr2['lowest']['newest'], pr2['highest']['acc_base'], pr2['highest']['acc_all']
ok6 = ok6 and lo_n['instant_index'] == 1 and abs(lo_n['mean'] + 3.0) < 1e-9 and abs(lo_n['means_at_this_instant']['acc_base'] - 2.0) < 1e-9 \
    and hi_b['instant_index'] == 1 and abs(hi_b['means_at_this_instant']['newest'] + 3.0) < 1e-9 and hi_a['instant_index'] == 2 and abs(hi_a['mean'] - 4.0) < 1e-9 \
    and pr2['accuracy'] == dict(inside=4 * n_i - 3, above=2, below=1, of=4 * n_i) and pr2['largest_abs_accuracy']['metric'] == 'acc_all' \
    and set(pr2['lowest']) == set(pr2['highest']) == set(m63.MET4) and abs(lo_n['rule_minus_recalibration']['newest'] + 3.0) < 1e-9 \
    and abs(lo_n['rule_minus_recalibration']['acc_base'] - 2.0) < 1e-9 and lo_n['clock_minus_recalibration'] == {m: 0.0 for m in m63.MET4}
# three cells (rule, clock, recalibration), the clock not equal to recalibration: at instant 1 the rule is 3 pp lower in
# the newest session; the clock is 2 pp higher in the newest session everywhere; recalibration is 1 pp higher in every
# metric everywhere. Lowest newest rule - clock: -5 pp at instant 1, where rule - recalibration is -4 (newest) and
# -1 (base) and clock - recalibration +1 (newest) and -1 (base)
R3c = {m: np.full((n_seed, 3, len(POL), n_i), 0.5) for m in s6.METRICS}
for m in s6.METRICS:
    R3c[m][:, 0, S2] += 0.05 / 100.0 * V[:, None]
    R3c[m][:, 2, S2] += 0.01
R3c['newest'][:, 0, S2, 1] -= 0.03
R3c['newest'][:, 1, S2, :] += 0.02
pr3 = m63.a_pair(R3c, 0, 1, 2, cfg, cfg3, js, 1.0)
l3 = pr3['lowest']['newest']
ok6 = ok6 and l3['instant_index'] == 1 and abs(l3['mean'] + 5.0) < 1e-9 and abs(l3['rule_minus_recalibration']['newest'] + 4.0) < 1e-9 \
    and abs(l3['clock_minus_recalibration']['newest'] - 1.0) < 1e-9 and abs(l3['rule_minus_recalibration']['acc_base'] + 1.0) < 1e-9 \
    and abs(l3['clock_minus_recalibration']['acc_base'] + 1.0) < 1e-9 and abs(pr3['highest']['newest']['mean'] + 2.0) < 1e-9
# a_summary over constructed statements (2 scenarios; instants 10, 20, 30 s, the second one inside 60 s of a change):
# in every rule cell at phase q the newest session differs by shift x (q + 1) pp at the last instant and all classes by
# -shift x (q + 1) / 2 pp; the lowest and highest of A3 over scenarios and phases, the summed counts and N
PA = cfg['parts']['A']
prim = m63.a_cell(group(-1.0, 0.0, 0.05), R0, 0, 1, 0, 1, cfg, cfg3, js, 1.0)
js2 = [0, 2]
stA = {}
for slab, shift in (('s1', -5.0), ('s2', 6.0)):
    cells = {'trig': {sc: m63.a_direct(group(0.0, 0.0, 0.05), R0, 1, 1, cfg, cfg3, jj, 1.0) for sc, jj in (('all', js), ('after_60s', js2))}}
    for mname in PA['modes']:
        for q in ([] if mname == 'trig' else range(NQ)):
            x = {}
            for sc, jj in (('all', js), ('after_60s', js2)):
                x[sc] = dict(m63.a_cell(group(-1.0, 0.0, 0.05), R0, 0, 1, 0, 1, cfg, cfg3, jj, 1.0))
                if mname in PA['rule_variants']:
                    RQ = group(0.0, 0.0, 0.05)
                    RQ['newest'][:, 0, S2, 2] += shift * (q + 1) / 100.0
                    RQ['acc_all'][:, 0, S2, 2] -= shift * (q + 1) / 200.0
                    x[sc]['rule_minus_clock'] = m63.a_pair(RQ, 0, 1, 1, cfg, cfg3, jj, 1.0)
            cells[m63.lab_of(mname, q)] = x
    stA[slab] = dict(family='S', offsets_s=[10.0, 20.0, 30.0], secondary_instants=js2, cells=cells)
summ = m63.a_summary(stA, cfg)
for sc, ni in (('all', 3), ('after_60s', 2)):
    ok6 = ok6 and summ[f'{sc} | trig']['n_estimates'] == 2 * ni and summ[f'{sc} | clock']['n_estimates'] == 2 * NQ * ni
    for v in PA['rule_variants']:
        y = summ[f'{sc} | {v}']['rule_minus_clock']
        ok6 = ok6 and y['n_estimates'] == 2 * NQ * ni \
            and (y['lowest']['newest']['scenario'], y['lowest']['newest']['cell'], y['lowest']['newest']['instant_s']) == ('s1', m63.lab_of(v, NQ - 1), 30.0) \
            and abs(y['lowest']['newest']['mean'] + 5.0 * NQ) < 1e-9 and abs(y['lowest']['newest']['means_at_this_instant']['acc_all'] - 2.5 * NQ) < 1e-9 \
            and (y['highest']['newest']['scenario'], abs(y['highest']['newest']['mean'] - 6.0 * NQ) < 1e-9) == ('s2', True) \
            and (y['lowest']['acc_all']['scenario'], abs(y['lowest']['acc_all']['mean'] + 3.0 * NQ) < 1e-9) == ('s2', True) \
            and (y['highest']['acc_all']['scenario'], abs(y['highest']['acc_all']['mean'] - 2.5 * NQ) < 1e-9) == ('s1', True) \
            and abs(y['largest_abs_accuracy']['mean'] - 6.0 * NQ) < 1e-9 \
            and y['accuracy'] == dict(inside=2 * NQ * (4 * ni - 2), above=2 * NQ, below=2 * NQ, of=2 * NQ * 4 * ni)
check('6 a_cell / a_direct / a_pair / a_summary: a shared direct effect cancels in the primary contrast only; loss -> NOT ADEQUATE; wide -> NOT SHOWN; '
      'largest |mean| with its sign; paired rule - clock with both signs (lowest and highest per metric, the four means at that instant, above / below '
      'counted apart); the summary over scenarios and phases and N', ok6, f"{shared['label']} / {direct['label']} / {loss['label']} / {wide['label']}")

# 7 the scenarios of the plan against E6.1
cfg61 = e3sim.load_json(os.path.join(m63.HERE, 'e61_config.json'))
cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
wt36 = [x * e3s.DAY for x in cfg36['runs']['T']['write_days']]
sc61 = {s['label']: s for s in m61.make_scenarios(cfg61, wt36)}
same, nsc = True, 0
for spec in cfg['parts']['A']['scenarios']:
    hist, t_base, changes = m63.scenario_history(spec, wt36)
    for ea0 in cfg['parts']['A']['ea0']:
        ref = sc61[f"{spec['family']} lg2018 {m6.vname(ea0)} {spec['e61_name']}"]
        same &= s6.merged(hist) == ref['pieces'] and t_base == ref['t_base'] and [float(c) for c in changes] == [float(c) for c in ref['blind']]
        nsc += 1
check('7 the temperature histories of the plan are those of E6.1 (pieces, base, listed changes)', same, f'{nsc} scenarios')

# 8 stat
x10, x30 = rng.standard_normal(10), rng.standard_normal(30)
a10, b10 = m63.stat(x10, cfg, cfg3), m6.st_of(x10, cfg3)
a30 = m63.stat(x30, cfg, cfg3)
se = x30.std(ddof=1) / np.sqrt(30)
t90, t95 = cfg['common']['t_quantiles']['29']['0.95'], cfg['common']['t_quantiles']['29']['0.975']
ref30 = {k: round(float(v), 4) for k, v in dict(mean=x30.mean(), se=se, lo90=x30.mean() - t90 * se, hi90=x30.mean() + t90 * se, lo95=x30.mean() - t95 * se, hi95=x30.mean() + t95 * se).items()}
try:
    m63.stat(np.array([1.0, np.nan] + [0.0] * 8), cfg, cfg3)
    stops = False
except SystemExit:
    stops = True
check('8 stat: 10 devices = e8_simulation.stat; 30 devices = t interval with 29 df of the plan; NaN stops', a10 == b10 and a30 == ref30 and stops)

# 9 part J on the small task
gJ = dict(hist=[], t_base=wt[K], ea0=('flat', 0.21), relax='lg2018', offsets=[60.0, 600.0, 3600.0, 21600.0, 86400.0, 259200.0, 604800.0],
          cells=m63.cells_of(['trig', 'clock', 'joint'], cfg, policies=('S1', 'H', 'S2', 'Hs', 'CNd', 'HCNd', 'F')))
(RJ,), chJ = s63.simulate(task, model, list(range(900, 910)), wt, [gJ])          # 10 devices: the statistics of the plan
labs = [c['label'] for c in gJ['cells']]
dn = ['1 min', '10 min', '1 h', '6 h', '1 day', '3 days', '7 days']
stJ = m63.j_statements(RJ, labs, cfg, cfg3, dn, 1.0)
c = labs.index
v = lambda lab, p, mtr, j: RJ[mtr][:, c(lab), POL.index(p), j] * 100
did = [m6.st_of((v('joint:1', 'S2', mtr, j) - v('joint:1', 'Hs', mtr, j)) - (v('clock:1', 'S2', mtr, j) - v('clock:1', 'Hs', mtr, j)), cfg3)['mean']
       for mtr in m63.Q1 for j in range(7)]
j1 = [t['mean'] for mtr in m63.Q1 for t in stJ['J1']['joint:1']['per_metric'][mtr]]
cons = all(stJ[k][f'joint:{q}']['inside'] + stJ[k][f'joint:{q}']['outside'] <= stJ[k][f'joint:{q}']['of'] for k in ('J1', 'J2', 'J3') for q in range(NQ))
lab_ok = labs == ['trig'] + [f'clock:{q}' for q in range(NQ)] + [f'joint:{q}' for q in range(NQ)] and m63.split_lab('th0.25_d10_r1.1:2') == ('th0.25_d10_r1.1', 2)
# over_phases: recomputed from the per-phase entries
ovp = True
for k in ('J2', 'J3'):
    ph = [stJ[k][f'joint:{q}'] for q in range(NQ)]
    o = stJ[k]['over_phases']
    nw = [p['newest_worst']['mean'] for p in ph]
    aw = [p['all_class_worst']['mean'] for p in ph]
    la_ = [abs(p['largest_abs']['mean']) for p in ph]
    ovp &= (o['newest_worst']['phase'] == nw.index(min(nw)) and o['newest_worst']['mean'] == min(nw)
            and o['all_class_worst']['phase'] == aw.index(min(aw)) and o['all_class_worst']['mean'] == min(aw)
            and o['largest_abs']['phase'] == la_.index(max(la_)) and abs(o['largest_abs']['mean']) == max(la_)
            and o['newest_worst']['instant_index'] == ph[o['newest_worst']['phase']]['newest_worst']['instant_index']
            and o['newest_1h_range'] == [min(p['newest_1h']['mean'] for p in ph), max(p['newest_1h']['mean'] for p in ph)]
            and o['all_class_1h_range'] == [min(p['all_class_1h']['mean'] for p in ph), max(p['all_class_1h']['mean'] for p in ph)])
# over_phases on constructed per-phase entries: the newest-session worst in phase 3, the all-class worst in phase 1, the
# largest |mean| in phase 2 (negative, so a lost sign is seen); every field of the picked entries, intervals and instants included
ivc = lambda mu, k: dict(mean=mu, lo90=mu - 0.1, hi90=mu + 0.1, lo95=mu - 0.2, hi95=mu + 0.2, instant_index=k)
phc = [dict(newest_worst=ivc(-0.5, 1), all_class_worst=ivc(-0.2, 2), largest_abs=dict(metric='newest', **ivc(0.6, 3)), newest_1h=ivc(0.1, 2), all_class_1h=ivc(0.05, 2)),
       dict(newest_worst=ivc(-0.4, 4), all_class_worst=ivc(-0.9, 0), largest_abs=dict(metric='acc_all', **ivc(-0.9, 0)), newest_1h=ivc(-0.3, 2), all_class_1h=ivc(0.2, 2)),
       dict(newest_worst=ivc(-0.7, 5), all_class_worst=ivc(-0.1, 6), largest_abs=dict(metric='newest', **ivc(-1.4, 5)), newest_1h=ivc(0.4, 2), all_class_1h=ivc(-0.1, 2)),
       dict(newest_worst=ivc(-1.2, 6), all_class_worst=ivc(-0.3, 1), largest_abs=dict(metric='newest', **ivc(-1.2, 6)), newest_1h=ivc(0.0, 2), all_class_1h=ivc(0.0, 2))]
oc = m63.over_phases(phc)
ovp &= (oc == dict(newest_worst=dict(phase=3, **phc[3]['newest_worst']), all_class_worst=dict(phase=1, **phc[1]['all_class_worst']),
                   largest_abs=dict(phase=2, **phc[2]['largest_abs']), newest_1h_range=[-0.3, 0.4], all_class_1h_range=[-0.1, 0.2]))
check('9 part J: Hs equal under both clocks, J1 = difference of the within-clock age effects, counts consistent, labels mode:phase; J2 / J3 over the phases',
      chJ['ok'] and np.allclose(did, j1, atol=1e-9) and cons and lab_ok and stJ['J1']['run_label'] in m63.EQV and stJ['J3']['run_label'] in m63.EQV and ovp,
      f"J1 {stJ['J1']['run_label']}, J2 {stJ['J2']['run_label']}, J3 {stJ['J3']['run_label']}; J2 newest worst {stJ['J2']['over_phases']['newest_worst']['mean']} (phase {stJ['J2']['over_phases']['newest_worst']['phase']})")

print('\nE6.3 self-test:', 'ALL PASSED' if ok_all else 'SOME FAILED')
raise SystemExit(0 if ok_all else 1)
