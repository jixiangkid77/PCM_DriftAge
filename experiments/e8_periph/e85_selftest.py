"""Self-tests of e85_sim.py and e85_simulation.py (random arrays and hand-made result arrays only; no features needed;
device seeds of the code tests).

  1  the readout: with ticks and truncation it is the expression of e83_irdrop (and equals column_currents_linear with
     its ticks bit for bit); rounding toward zero equals rounding to the nearest tick after the shift of half a tick
     toward zero except at some ties (exact multiples of a tick; no other current differs); on uniform
     fractional parts the mean error of rounding toward zero is half a tick toward zero, as the shift alone; rounding
     to the nearest tick has a mean error of zero; without both nothing changes; a zero current stays zero in every
     readout; below one tick truncation and the split both give 0; the counts of zero and sub-tick currents
  2  the engine against e83_sim.simulate_ir on a random task (device seeds 900, 901): S ideal, Q ideal, P0, P0 v0.4,
     P0 noADC and IR015 through the factorial cells, bit for bit (six metrics, session gain, largest output, checks)
  3  the half step: the tile without ticks, truncation and offset equals Qn @ W + sign(Qn) @ W / 126
  4  the Yates effects recover the effects of a hand-made 2 x 2 x 2 table exactly
  5  the labels of an effect and of T10 on hand-made intervals: every label reachable; intervals that separate the
     90 % and the 95 % interval (90 % excludes 0 but 95 % does not: UNRESOLVED; 90 % inside the margin but 95 % not:
     NEGLIGIBLE); SYSTEMATIC TRUNCATION only with the cells T0 R0 V0 and T1 R0 V1 NEGLIGIBLE; with R PRESENT and
     either cell PRESENT: TRUNCATION AND OTHER FACTORS, with a cell only UNRESOLVED: TRUNCATION; OTHER FACTORS NOT
     EXCLUDED; with R PRESENT of the sign opposite to F and another effect or a cell PRESENT: UNRESOLVED
  6  the readings on hand-made result arrays (standard split and episodes). S1, H and Hs carry cell-specific values,
     every cell an offset pattern with mean 0 over the 7 offsets and S ideal an S2 - Hs of its own, so an index from
     the wrong policies, from one offset or against the wrong reference is wrong; on a part without NEGLIGIBLE no
     label of any metric (effects, cells, F) may be NEGLIGIBLE; I check the cell indices and effects against the designed values, the label of the full effect
     (NEGLIGIBLE only on the parts in factorial.negligible_parts) and T10: only R; R and T; only T; nothing; the hand
     cases (a) and (b) of the pre-freeze review, whose cell T1 R0 V1 or T0 R0 V0 is PRESENT (TRUNCATION AND OTHER
     FACTORS, never SYSTEMATIC TRUNCATION), and case (b) with that cell only UNRESOLVED on part E (TRUNCATION; OTHER
     FACTORS NOT EXCLUDED); and on part E a case whose
     variance is dominated by the episodes (the two-way interval of T is UNRESOLVED, an interval over the device
     means would call it PRESENT)
  7  the driver can never do the real run from here: I replace its regression, run_part and simulate_factorial by
     stubs that raise and give it a temporary results folder. On the draft it must stop at the DRAFT guard, on the
     frozen plan at the stub (after loading the real features, before any device seed of the plan is used); nothing
     may be written in the experiment tree or in the temporary folder
  8  the labels of T10 against the plan: every label is named in statements.T10, and none contains a phrase of
     wording.forbidden ("tile adds no age effect", "no tile effect")
  9  the refusals of part E in blocks (synthetic mode, dummy feature files and a temporary results folder; run_part
     and simulate_factorial replaced by stubs): --block is refused when the final part-E file exists and when the
     block file exists; without either the driver reaches the stub
"""
import os
import re
import shutil
import tempfile
import numpy as np
import e85_simulation as m85
import e85_sim as s85
import e83_sim as s83
import e83_irdrop as ir
import e3_sim as e3s
import e3_simulation as e3sim

ok_all = True


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)


HERE = m85.HERE
cfg = e3sim.load_json(os.path.join(HERE, 'e85_config.json'))
cfg3 = e3sim.load_json(os.path.join(m85.e8s.E3_DIR, 'e3_config.json'))
cfg36 = e3sim.load_json(os.path.join(m85.e8s.E3_DIR, 'e36_config.json'))
POL = m85.POL
f, tick = s85.ADC_FREQUENCY, s85.TICK
rng = np.random.default_rng(5)

# 1 the readout
I = np.concatenate([rng.uniform(-300.0, 300.0, 200000), np.arange(-20, 21) * tick, (np.arange(-20, 20) + 0.5) * tick, [0.0]])
a = s85.readout(I, True, True)
b = s85.readout(s85.readout(I, False, True), True, False)
expr = np.array_equal(a, np.trunc(I / 100.0 * f) * 100.0 / f)
dc = s85.decomposition_check(I)
k_tie = np.arange(-20, 21)
ties = k_tie * tick
d_tie = s85.readout(ties, True, True) != s85.readout(s85.readout(ties, False, True), True, False)
planted = np.zeros(I.size, bool)
planted[200000:200041] = True                                            # I planted the 41 exact multiples of a tick above
d_other = int((a != b)[~planted].sum())                                  # I expect no difference away from the ties
ties_ok = d_other == 0 and 0 < int(d_tie.sum()) < k_tie.size
gp, gm = rng.uniform(0.1, 25.0, (64, 10)), rng.uniform(0.1, 25.0, (64, 10))
x = np.round(rng.uniform(-1, 1, (50, 64)) * 63) / 63
q_on = ir.column_currents_linear(x, gp, gm, 0.0, time_steps=s83.TIME_STEPS)
q_off = ir.column_currents_linear(x, gp, gm, 0.0, time_steps=s83.TIME_STEPS, adc_quantization=False)
frozen = np.array_equal(q_on, s85.readout(q_off, True, True))
u = rng.uniform(0.0, 1.0, 1000000)
pos = (rng.integers(5, 50, u.size) + u) * tick                            # I use many ticks with a uniform fractional part
e_tr = float(np.mean(s85.readout(pos, True, True) - pos) / tick)
e_tr_neg = float(np.mean(s85.readout(-pos, True, True) + pos) / tick)
e_sh = float(np.mean(s85.readout(pos, False, True) - pos) / tick)
e_ro = float(np.mean(s85.readout(pos, True, False) - pos) / tick)
none = np.array_equal(s85.readout(I, False, False), I)
zero_kept = all(s85.readout(np.array([0.0]), t_, r_)[0] == 0.0 for t_ in (False, True) for r_ in (False, True))
sub = I[(np.abs(I) < tick) & (I != 0)]                                   # below one tick np.trunc gives 0, and I expect the split to as well
sub_ok = np.all(s85.readout(sub, True, True) == 0.0) and np.all(s85.readout(s85.readout(sub, False, True), True, False) == 0.0)
counts = dc['zero'] == 2 and dc['below_one_tick'] == int(((np.abs(I) < tick) & (I != 0)).sum()) and dc['below_one_tick'] > 2   # I planted two zeros (0 and 0 * tick)
check('1 the readout', expr and frozen and none and dc['differing'] <= 41 and dc['largest_ticks'] <= 1.0 + 1e-9 and ties_ok and abs(e_tr + 0.5) < 2e-3
      and abs(e_tr_neg - 0.5) < 2e-3 and abs(e_sh + 0.5) < 1e-12 and abs(e_ro) < 2e-3 and zero_kept and sub_ok and counts,
      f"tick {tick:.4f}; rounding toward zero against the nearest tick after the shift: {dc['differing']} of {dc['n']} differ (of the 41 planted exact multiples of a tick "
      f"{int(d_tie.sum())} differ, at k = {k_tie[d_tie].tolist()}; other currents differing: {d_other}); mean error in ticks: toward zero {e_tr:+.4f} (negative currents {e_tr_neg:+.4f}), shift {e_sh:+.4f}, "
      f"nearest {e_ro:+.4f}; e83_irdrop with ticks {frozen}; zero kept by every readout {zero_kept}; below one tick ({dc['below_one_tick']} currents) truncation and split "
      f"both 0: {sub_ok}; zero currents counted {dc['zero']}")

# 2 the engine against e83_sim.simulate_ir
d, nq = 16, 300
P = rng.standard_normal((100, d))
P /= np.linalg.norm(P, axis=1, keepdims=True)
L = rng.integers(0, 100, nq)
Q = P[L] + 0.5 * rng.standard_normal((nq, d)) / np.sqrt(d)
task = dict(P=P, sess=np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)]), Q=Q, L=L)
model = e3s.make_model('PCMLike', cfg36['common']['device_params']['PCMLike'])
dts = [float(x) for x in cfg36['common']['eval_offsets_s']]
wt = [x * e3s.DAY for x in cfg36['runs']['T']['write_days']]
old = [dict(label='S ideal', score='ideal'), dict(label='Q ideal', score='Qideal'), dict(label='P0', score='tile', r_s=0.0), dict(label='P0 v0.4', score='tile', r_s=0.0, v_read=0.4),
       dict(label='P0 noADC', score='tile', r_s=0.0, adc=False), dict(label='IR015', score='tile', r_s=0.15)]
new = [cfg['cells']['S ideal'], cfg['cells']['Q ideal'], cfg['cells']['T1 R1 V1'], cfg['cells']['T1 R1 V0'], cfg['cells']['T0 R0 V1'],
       dict(score='tile', ticks=True, trunc=True, v_read=0.4005, r_s=0.15)]
ra = s83.simulate_ir(task, model, [900, 901], wt, dts, old)
rb = s85.simulate_factorial(task, model, [900, 901], wt, dts, new)
same = all(np.array_equal(ra[k], rb[k], equal_nan=True) for k in m85.KEYS) and np.array_equal(ra['max_out'], rb['max_out']) and \
    all(ra['checks'][k] == rb['checks'][k] for k in ('ok', 'half_step', 'superposition', 'loop'))
check('2 the engine against e83_sim.simulate_ir (random task, device seeds 900-901)', same and rb['checks']['decomposition']['differing'] == 0,
      f"S ideal, Q ideal, P0, P0 v0.4, P0 noADC, IR015 bit for bit: {same}; decomposition on the first read: {rb['checks']['decomposition']}")

# 3 the half step
arr, _ = e3s.program(model, task, 900, None)
age = wt[-1] + 3600.0 - np.asarray(wt)[task['sess']]
z = np.random.default_rng(1).standard_normal((2, 100, d))
G = model.drift_and_read(arr.g_prog, arr.nu, age[None, :, None], z)
Wn = (G[0] - G[1]) / arr.scale
Qn, qmax = s83.prepare_queries(Q)
scale = float(arr.scale[0, 0])
c = cfg['cells']['T0 R0 V0']
Iq = s85.readout(ir.column_currents_linear(Qn, G[0].T, G[1].T, c['r_s'], time_steps=s83.TIME_STEPS, v_read=c['v_read'], adc_quantization=False), c['ticks'], c['trunc'])
yn = Iq / scale / s83.NORM
want = Qn @ Wn.T + np.sign(Qn) @ Wn.T / 126.0
rel = float(np.abs(yn - want).max() / np.abs(want).max())
check('3 the half step alone (T0 R0 V0)', rel < 1e-12, f'largest relative difference {rel:.1e}')

# 4 Yates
code = m85.codes_of(cfg)
eff_true = dict(zip(m85.EFFECTS, rng.standard_normal(7)))
mu = 0.37
vals = {cc: mu + sum(eff_true[k] / 2.0 * np.prod([code[cc][m85.FACTORS.index(ch)] for ch in k]) for k in m85.EFFECTS) + np.zeros(10) for cc in code}
got = m85.yates(vals, code)
err = max(float(np.abs(got[k] - eff_true[k]).max()) for k in m85.EFFECTS)
check('4 Yates effects of a hand-made table', err < 1e-12, f'largest error {err:.1e}')

# 5 labels
iv = lambda m, h90, h95: dict(mean=m, lo90=m - h90, hi90=m + h90, lo95=m - h95, hi95=m + h95)
lab = m85.effect_label
SYS = cfg['factorial']['systematic_cells']
cases = {'inside the margin': lab(iv(0.02, 0.05, 0.06), 0.1) == 'NEGLIGIBLE', 'inside, both intervals': lab(iv(0.07, 0.02, 0.025), 0.1) == 'NEGLIGIBLE',
         'PRESENT +': lab(iv(0.4, 0.1, 0.12), 0.1) == 'PRESENT', 'PRESENT -': lab(iv(-0.4, 0.1, 0.12), 0.1) == 'PRESENT',
         'wide': lab(iv(0.1, 0.15, 0.2), 0.1) == 'UNRESOLVED',
         '90 % excludes 0, 95 % does not': lab(iv(0.15, 0.13, 0.17), 0.1) == 'UNRESOLVED',
         '90 % excludes 0, 95 % does not (negative)': lab(iv(-0.15, 0.13, 0.17), 0.1) == 'UNRESOLVED',
         '90 % inside the margin, 95 % not': lab(iv(0.05, 0.04, 0.06), 0.1) == 'NEGLIGIBLE',
         'no NEGLIGIBLE on the part': lab(iv(0.02, 0.05, 0.06), 0.1, False) == 'UNRESOLVED', 'PRESENT without NEGLIGIBLE': lab(iv(0.4, 0.1, 0.12), 0.1, False) == 'PRESENT'}
full = dict(iv(0.5, 0.1, 0.12), label='PRESENT')
E0 = {k: iv(0.0, 0.03, 0.04) for k in m85.EFFECTS}
L0 = {k: 'NEGLIGIBLE' for k in m85.EFFECTS}
C0 = {cc: 'NEGLIGIBLE' for cc in SYS}
t10 = lambda fl, eff, labs, cl=C0: m85.t10_label(fl, eff, labs, cl, SYS)
e1, l1 = dict(E0, R=iv(0.5, 0.1, 0.12)), dict(L0, R='PRESENT')
e2, l2 = dict(e1, T=iv(0.3, 0.1, 0.12)), dict(l1, T='PRESENT')
e3, l3 = dict(e1, TV=iv(0.1, 0.15, 0.2)), dict(l1, TV='UNRESOLVED')
e4, l4 = dict(E0, R=iv(-0.5, 0.1, 0.12)), dict(L0, R='PRESENT')
e5, l5 = dict(E0, R=iv(0.2, 0.25, 0.3)), dict(L0, R='UNRESOLVED')
got5 = {'only R': t10(full, e1, l1), 'R and T': t10(full, e2, l2), 'R, TV unresolved': t10(full, e3, l3),
        'R, half step alone PRESENT': t10(full, e1, l1, dict(C0, **{SYS[0]: 'PRESENT'})), 'R, nearest tick UNRESOLVED': t10(full, e1, l1, dict(C0, **{SYS[1]: 'UNRESOLVED'})),
        'R, nearest tick PRESENT': t10(full, e1, l1, dict(C0, **{SYS[1]: 'PRESENT'})), 'R, half step alone UNRESOLVED': t10(full, e1, l1, dict(C0, **{SYS[0]: 'UNRESOLVED'})),
        'R of the other sign, T PRESENT': t10(full, dict(e4, T=iv(0.3, 0.1, 0.12)), dict(l4, T='PRESENT')),
        'R of the other sign, a cell PRESENT': t10(full, e4, l4, dict(C0, **{SYS[1]: 'PRESENT'})),
        'nothing but F': t10(full, E0, L0), 'R of the other sign': t10(full, e4, l4), 'R unresolved': t10(full, e5, l5),
        'F UNRESOLVED': t10(dict(full, label='UNRESOLVED'), e1, l1), 'F NEGLIGIBLE': t10(dict(full, label='NEGLIGIBLE'), e1, l1)}
want5 = {'only R': 'SYSTEMATIC TRUNCATION', 'R and T': 'TRUNCATION AND OTHER FACTORS', 'R, TV unresolved': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED',
         'R, half step alone PRESENT': 'TRUNCATION AND OTHER FACTORS', 'R, nearest tick UNRESOLVED': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED',
         'R, nearest tick PRESENT': 'TRUNCATION AND OTHER FACTORS', 'R, half step alone UNRESOLVED': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED',
         'R of the other sign, T PRESENT': 'UNRESOLVED', 'R of the other sign, a cell PRESENT': 'UNRESOLVED',
         'nothing but F': 'NOT THE TRUNCATION', 'R of the other sign': 'UNRESOLVED', 'R unresolved': 'UNRESOLVED',
         'F UNRESOLVED': 'FULL EFFECT NOT PRESENT', 'F NEGLIGIBLE': 'FULL EFFECT NOT PRESENT'}
cases.update({f'T10 {k}': got5[k] == want5[k] for k in want5})
reach = set(got5.values()) == set(m85.T10_LABELS)
check('5 labels of an effect and of T10', all(cases.values()) and reach,
      f"{sum(cases.values())} of {len(cases)} cases; every label of T10 reached: {reach}" + ('' if all(cases.values()) else '; failing: ' + ', '.join(k for k, v in cases.items() if not v)))


# 6 the readings on hand-made result arrays
def hand(eff, shape, base=0.0, sd=0.01, ep_sd=None, seed=0, cell_ep_sd=None):
    """Result arrays of the cells of part S (or E). The to_younger index of a design cell (mean over the 7 offsets of
    S2 - Hs on the cell minus S2 - Hs on Q ideal, pp) is base + the designed effects, with base the index of T0 R0 V0;
    small noise on every read. S1, H and Hs carry cell-specific values (up to +-0.5 pp), every cell an offset
    pattern of S2 (up to +-0.3 pp) with mean 0 over the 7 offsets, and S ideal an S2 - Hs 0.4 pp above that of
    Q ideal. ep_sd {effect: sd}: on part E an episode
    component of that effect, the same in every device of an episode, centred and scaled exactly. cell_ep_sd {cell:
    sd}: on part E such a component on that cell alone (its index stays unresolved, the effects keep their means).
    Every other metric and policy is the same in every cell."""
    g = np.random.default_rng(100 + seed)
    labels = cfg['parts']['S']['cells']
    lead = shape[:-1]
    R = {k: np.full(lead + (len(labels), len(POL), 7), 0.4) for k in m85.s81.METRICS}
    R['session_gain'] = np.ones(lead + (len(labels), 7, 9))
    c000 = code['T0 R0 V0']
    term = lambda cc, k: (np.prod([code[cc][m85.FACTORS.index(ch)] for ch in k]) - np.prod([c000[m85.FACTORS.index(ch)] for ch in k])) / 2.0
    ep = {}
    if ep_sd and len(lead) == 2:
        for k, s_ in ep_sd.items():
            a_ = g.standard_normal(lead[0])
            a_ = (a_ - a_.mean()) / a_.std(ddof=1) * s_
            ep[k] = a_[:, None, None]                                       # I shape it [episode, device, offset]
    want = {}
    ty = R['to_younger']
    for i, cc in enumerate(labels):
        hs = 0.10 + 0.005 * g.uniform(-1, 1)
        ty[..., i, POL.index('Hs'), :] = hs
        ty[..., i, POL.index('H'), :] = 0.10 + 0.005 * g.uniform(-1, 1)
        ty[..., i, POL.index('S1'), :] = 0.30 + 0.005 * g.uniform(-1, 1)
        pat = g.standard_normal(7)
        pat = 0.3 * (pat - pat.mean()) / np.abs(pat - pat.mean()).max()
        add = 0.4 if cc == 'S ideal' else 0.0                               # I set S ideal apart from the reference Q ideal
        if cc in code:
            want[cc] = base + sum(eff.get(k, 0.0) * term(cc, k) for k in m85.EFFECTS)
            add = want[cc] + sum(ep[k] * term(cc, k) for k in ep)
            if cell_ep_sd and cc in cell_ep_sd and len(lead) == 2:
                a_ = g.standard_normal(lead[0])
                add = add + ((a_ - a_.mean()) / a_.std(ddof=1) * cell_ep_sd[cc])[:, None, None]
        ty[..., i, POL.index('S2'), :] = hs + (0.30 + add + pat + sd * g.standard_normal(lead + (7,))) / 100.0
    return R, labels, want


cases6 = (('only R', {'R': 0.5}, 0.0, None, ('S', 'E')), ('R and T', {'R': 0.5, 'T': 0.3}, 0.0, None, ('S', 'E')), ('only T', {'T': 0.4}, 0.0, None, ('S', 'E')),
          ('nothing', {}, 0.0, None, ('S', 'E')), ('case (a)', {'R': 0.40, 'T': 0.07, 'TR': -0.07}, 0.0, None, ('S', 'E')),
          ('case (b)', {'R': 0.20}, 0.20, None, ('S', 'E')), ('episodes dominate', {'R': 0.5, 'T': 0.12}, 0.0, {'T': 0.6}, ('E',)),
          ('case (b), cell UNRESOLVED', {'R': 0.20}, 0.05, None, ('E',)))
CELL_EP = {'case (b), cell UNRESOLVED': {'T0 R0 V0': 0.3}}                  # part E: the half step alone 0.05 with an unresolved interval
NP = cfg['factorial']['negligible_parts']
want_neg = {'only R': 'SYSTEMATIC TRUNCATION', 'R and T': 'TRUNCATION AND OTHER FACTORS', 'only T': 'NOT THE TRUNCATION', 'nothing': 'FULL EFFECT NOT PRESENT',
            'case (a)': 'TRUNCATION AND OTHER FACTORS', 'case (b)': 'TRUNCATION AND OTHER FACTORS', 'episodes dominate': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED',
            'case (b), cell UNRESOLVED': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED'}
want_non = dict(want_neg, **{'only R': 'TRUNCATION; OTHER FACTORS NOT EXCLUDED', 'only T': 'UNRESOLVED'})
res6, bad6, worst = {}, [], 0.0
for n_, (tag, eff, base, ep_sd, parts) in enumerate(cases6):
    for part in parts:
        shape = (10, 1) if part == 'S' else (50, 10, 1)                    # on part E I use two-way intervals over episodes and devices
        Rh, labels, want_idx = hand(eff, shape, base=base, ep_sd=ep_sd, seed=n_, cell_ep_sd=CELL_EP.get(tag))
        FRall = m85.factorial_readings(Rh, labels, cfg, cfg3, part)
        FR = FRall['to_younger']
        if part not in NP:                                                  # no NEGLIGIBLE anywhere on such a part
            negl = [f'{mt} {grp} {k}' for mt, o in FRall.items() for grp in ('effect_labels', 'cell_labels') for k, v in o[grp].items() if v == 'NEGLIGIBLE']
            negl += [f'{mt} full' for mt, o in FRall.items() if o['full']['label'] == 'NEGLIGIBLE']
            if negl:
                bad6.append(f'{tag} {part}: NEGLIGIBLE on a part without it: {negl[:3]}')
        res6[(tag, part)] = FR['T10']
        if FR['T10'] != (want_neg if part in NP else want_non)[tag]:
            bad6.append(f'{tag} {part}: T10 {FR["T10"]}')
        dev = max(max(abs(FR['cells'][cc]['mean'] - want_idx[cc]) for cc in code), max(abs(FR['effects'][k]['mean'] - eff.get(k, 0.0)) for k in m85.EFFECTS))
        worst = max(worst, dev)
        if dev > 0.01:
            bad6.append(f'{tag} {part}: index or effect off by {dev:.3f} pp')
        if tag == 'nothing':
            fl = 'NEGLIGIBLE' if part in NP else 'UNRESOLVED'
            if FR['full']['label'] != fl:
                bad6.append(f'{tag} {part}: full effect {FR["full"]["label"]}, not {fl}')
        if tag == 'episodes dominate' and FR['effect_labels']['T'] != 'UNRESOLVED':
            bad6.append(f'{tag}: T {FR["effect_labels"]["T"]} {FR["effects"]["T"]["lo90"]:+.3f} {FR["effects"]["T"]["hi90"]:+.3f}')
        if tag.startswith('case') and FR['T10'] == 'SYSTEMATIC TRUNCATION':
            bad6.append(f'{tag} {part}: SYSTEMATIC TRUNCATION')
        cl = {'case (a)': ('T1 R0 V1', 'PRESENT'), 'case (b)': ('T0 R0 V0', 'PRESENT'), 'case (b), cell UNRESOLVED': ('T0 R0 V0', 'UNRESOLVED')}.get(tag)
        if cl and FR['cell_labels'][cl[0]] != cl[1]:
            bad6.append(f'{tag} {part}: cell {cl[0]} {FR["cell_labels"][cl[0]]}, not {cl[1]}')
check('6 the readings of T10 on hand-made result arrays (standard split and episodes)', not bad6,
      f'NEGLIGIBLE on parts {NP}; largest error of a cell index or effect {worst:.4f} pp; ' + '; '.join(f'{t} {p}: {v}' for (t, p), v in res6.items())
      + ('' if not bad6 else ' | FAILING: ' + '; '.join(bad6)))


# 7 the driver can never do the real run from here
class GuardStop(Exception):
    pass


def stub(*a, **k):
    raise GuardStop('guard failed: the driver reached a stub')


def snapshot(root):
    out = {}
    for dp, dn, fn in os.walk(root):
        for name in dn + fn:
            p = os.path.join(dp, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
    return out


tree = os.path.normpath(os.path.join(HERE, '..'))
saved = (m85.regression, m85.run_part, s85.simulate_factorial)
m85.regression, m85.run_part, s85.simulate_factorial = stub, stub, stub
tmp = tempfile.mkdtemp(prefix='e85_check7_')
before = snapshot(tree)
try:
    m85.main(['--dataset', 'cifar100', '--part', 'S', '--results_dir', tmp])
    stop = 'the driver returned'
except GuardStop:
    stop = 'stub'
except SystemExit as e:
    stop = str(e)
finally:
    m85.regression, m85.run_part, s85.simulate_factorial = saved
after = snapshot(tree)
changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
in_tmp = os.listdir(tmp)
shutil.rmtree(tmp)
draft = str(cfg['frozen']).startswith('DRAFT')
stop_ok = stop.startswith('the plan is not frozen') if draft else stop == 'stub'
check('7 the self-test cannot do the real run (stubs, temporary results folder)', stop_ok and not changed and not in_tmp,
      f"plan {'DRAFT' if draft else 'frozen'}; the driver stopped at: \"{stop}\"; files changed in the tree: {changed or 'none'}; files in the temporary folder: {in_tmp or 'none'}")

# 8 the labels of T10 against the plan
T10t = cfg['statements']['T10']['text']
forb = [q.lower() for q in re.findall(r'"([^"]+)"', cfg['wording']['forbidden'])]
named = all(x in T10t for x in m85.T10_LABELS)
clean = [x for x in m85.T10_LABELS if any(q in x.lower() for q in forb)]
need = all(q in forb for q in ('tile adds no age effect', 'no tile effect'))
check('8 the labels of T10 against the plan', named and not clean and need,
      f'every label named in statements.T10: {named}; labels containing a forbidden phrase: {clean or "none"}; "tile adds no age effect" and "no tile effect" forbidden: {need}')


# 9 the refusals of part E in blocks
tmp9 = tempfile.mkdtemp(prefix='e85_check9_')
for name in ('features_cifar100_cec.npz', 'features_cifar100_cec_novel_train.npz'):
    np.savez(os.path.join(tmp9, name), x=np.zeros(3))                     # I only need files the driver can load and hash
final9 = os.path.join(tmp9, 'e85_E_cifar100_runs_synthetic.npz')
block9 = os.path.join(tmp9, 'e85_E_cifar100_block1of2_synthetic.npz')


def call9():
    saved9 = (m85.run_part, s85.simulate_factorial)
    m85.run_part, s85.simulate_factorial = stub, stub
    try:
        m85.main(['--dataset', 'cifar100', '--part', 'E', '--block', '1/2', '--synthetic', tmp9, '--results_dir', tmp9])
        return 'the driver returned'
    except GuardStop:
        return 'stub'
    except SystemExit as e:
        return str(e)
    finally:
        m85.run_part, s85.simulate_factorial = saved9


before9 = snapshot(tree)
open(final9, 'wb').close()
r_final = call9()
os.remove(final9)
open(block9, 'wb').close()
r_block = call9()
os.remove(block9)
r_none = call9()
left9 = sorted(set(os.listdir(tmp9)) - {'features_cifar100_cec.npz', 'features_cifar100_cec_novel_train.npz'})
shutil.rmtree(tmp9)
changed9 = sorted(k for k in set(before9) | set(snapshot(tree)) if before9.get(k) != snapshot(tree).get(k))
ok9 = r_final.startswith('part E has already written its final results') and r_block.startswith('block 1 of 2 has already written') and r_none == 'stub'
check('9 the refusals of part E in blocks', ok9 and not left9 and not changed9,
      f'final file present: "{r_final}"; block file present: "{r_block}"; neither: "{r_none}"; files left: {left9 or "none"}; changed in the tree: {changed9 or "none"}')

print('\nall self-tests passed' if ok_all else '\nSOME SELF-TESTS FAILED')
