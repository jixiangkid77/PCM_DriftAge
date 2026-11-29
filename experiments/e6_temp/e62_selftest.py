"""Self-tests of what E6.2 adds to E6.1 (synthetic arrays only; no features needed). The engine is that of E6.1, whose
own self-tests are in e61_selftest.py; here I test its use in the new range (reads 0.05 s apart, 2000 changes in 10 s)
and the sensor of part Q.

  1  scenarios: part V has the families S, R, E of E6.1 and G with 10 K (the scenarios of E6.1 with the same labels,
     histories and instants) with the ten variants, lg2018 only; family F: 24 rises (equal steps of at most 0.02 K, the
     rise ends at T0 + dT, 2 to 240 K per minute), the listed change of a rise is its last step, with a common instant
     1 s after it; part Q: after the scenarios of every history, four scenarios (one per sensor), E_a0 flat, the
     joint clock and the two variants under that sensor, the instants and the history of part V, the measured history
  2  the rule against an independent event-by-event simulation on fast rises (+40 K in 10 s, 60 s and 600 s, +20 K in
     30 s) for the ten variants: the triggers, the list of reads, the calibration in use at random instants
  3  the instants of a mode with the instant 0.002 s before a read: one before every read after the base, none at a
     read, every instant later than the read in use; with 0.1 s (E6.1) instants of a fast rise fall before the previous
     read of the mode, with 0.002 s none does
  4  T6.9 (rate_scan) on hand-made cells: all adequate; a failure at the shortest duration; a failure at a longer
     duration hides the shorter ones; the band of 0.45 / 0.55; the largest over the E_a0 variants and clock phases;
     the two scopes, the window after the end of the rise and the time of the largest excess
  5  the largest excess over the instants of the plan is not below the largest over a fine grid by more than 0.01 %:
     fast rises and a step (every 0.01 s for 30 s, then a grid of ratio 1.01), a daily sine of 10 K (every 20 s for
     2 days), for the ten variants and every clock phase; and the same for the modes of part Q (a step, a fast rise)
  6  the sensor: the quantiser (nearest code, both offsets; truncation is the other offset); the measured history
     equals the report evaluated at every poll (random histories with changes at integer and other times, ramps, a
     sine); by hand: a +40 K step at an integer second is seen 1 s later (at another time 1 to 2 s later), and on a
     slow ramp the quantisation delays the trigger to the instant computed from the codes, between the ideal theta
     and theta + q
  7  the trigger on the measured history against an independent event-by-event simulation of the rule with the
     sensor (the report at every poll, the trigger checked at every poll, the reference the measured temperature at
     the latest read): triggers equal for steps, ramps, fast rises and a sine, every sensor, both variants
  8  the path of part Q: with an ideal sensor (measured history = true history) simulate_cells_sensor equals
     e61_sim.simulate_cells bit for bit (every output, eleven modes, five histories); with a sensor the gain errors equal
     the path through the functions of E6 with the triggers of the measured history and the drift of the true history
     (1e-9 %), and the triggers are those of the measured history
  9  the schedule cache of simulate_cells: two scenarios of one history that share the key but not the measured
     history are refused (without the guard the second would get the triggers of the first); the wrapper is removed
     after use and cannot be stacked
 10  T6.10 (sensor_statements) on hand-made cells: the bracket variant (theta + q), BRACKETED at the tolerance, NOT
     BRACKETED above it with the cell, the part and the family, both scopes, the comparison with the ideal sensor
 11  reads less than 1 ms apart: a step 0.4 ms (1.5 ms) after an event of the joint clock gives a trigger 0.4 ms
     (1.5 ms) after that read; close_reads counts the pair below 1 ms (below 2 ms) with its gap, in the phase of that
     event only; the two reads are not merged (each is the calibration in use right after it); simulate_cells_sensor
     passes the counts of the schedule in use (also for a scenario that reuses the schedule of the previous one)
"""
import bisect
import copy
import sys
import numpy as np
import e62_simulation as m62
import e61_simulation as m61
import e61_sim as s61
import e6_sim as s6
import e3_simulation as e3sim
import pcm_model as pm

ok_all = True


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)


rng = np.random.default_rng(2)
DAY = 86400.0
cfg = e3sim.load_json(m62.HERE + '/e62_config.json')
cfg61 = e3sim.load_json(m62.HERE + '/e61_config.json')
cfg36 = e3sim.load_json(s6.e8s.E3_DIR + '/e36_config.json')
wt_plan = [d * DAY for d in cfg36['runs']['T']['write_days']]
VAR = {v: ('rule', float(x[0]), float(x[1]), bool(x[2]), float(x[3])) for v, x in cfg['cells']['variants'].items()}
QC = cfg['cells']['Q']
CONF = [(float(q), float(o)) for q, o in QC['configurations']]
assert (float(QC['poll_s']), float(QC['latency_s'])) == (m62.POLL_S, m62.LATENCY_S) == (1.0, 1.0)

# 1 scenarios
sc = m62.make_scenarios(cfg, wt_plan)
sc61 = {s['label']: s for s in m61.make_scenarios(cfg61, wt_plan)}
V = [s for s in sc if s['part'] == 'V']
old = [s for s in V if s['family'] != 'F']
same = all(s['label'] in sc61 and s['pieces'] == sc61[s['label']]['pieces'] and s['t_base'] == sc61[s['label']]['t_base'] and s['blind'] == sc61[s['label']]['blind']
           and np.array_equal(s['common'], sc61[s['label']]['common']) and ('common_restart' in s) == ('common_restart' in sc61[s['label']]) for s in old)
same &= all(np.array_equal(s['common_restart'], sc61[s['label']]['common_restart']) and s['pre'] == sc61[s['label']]['pre'] for s in old if s['family'] == 'G')
want_old = [l for l in sc61 if l.split(' ')[1] == 'lg2018' and not (l.startswith('G ') and ' 5 phase ' in l)]
same &= [s['label'] for s in old] == want_old
modes_ok = all([n for n, _ in s['modes']] == ['joint'] + list(VAR) and all(c == VAR[n] for n, c in s['modes'][1:]) for s in V)
F = [s for s in V if s['family'] == 'F']
K = len(wt_plan) - 1
f_ok = len(F) == 48 and len({s['hist'] for s in F}) == 24 and min(s['hist'] for s in F) == max(s['hist'] for s in old) + 1 and len(V) == 130
rates = set()
for s in F:
    P = s['pieces']
    tt, TT = np.array([x for x, _ in P[1:]]), np.array([x for _, x in P])
    t_on = wt_plan[K] + s['onset']
    f_ok &= bool(len(tt) == int(round(s['dT'] / 0.02)) and tt[0] == t_on and tt[-1] < t_on + s['duration'] and np.allclose(np.diff(tt), s['duration'] / len(tt), rtol=1e-6)
                 and abs(TT[-1] - (s6.T0 + s['dT'])) < 1e-9 and TT[0] == s6.T0 and np.abs(np.diff(TT)).max() <= 0.02 + 1e-9
                 and s['t_base'] == t_on and s['blind'] == [tt[-1]] and s['t_end'] == tt[-1] and s['pre'] is None and s['common'].min() > wt_plan[K] + 60.0
                 and s['common'].max() == t_on + 7 * DAY and np.abs(s['common'] - (tt[-1] + 1.0)).min() == 0.0 and np.abs(s['common'] - (tt[-1] + 30.0)).min() < 1e-9)
    rates.add(round(s['dT'] / s['duration'] * 60.0, 6))
dup = [(a['label'], b['label']) for a in F for b in old if b['family'] == 'R' and a['pieces'] == b['pieces'] and a['relax'] == b['relax'] and a['ea0'] == b['ea0']]
Qs = [s for s in sc if s['part'] == 'Q']
by = {s['label']: s for s in sc}
q_ok = len(Qs) == 4 * 65 and len({s['hist'] for s in sc}) == 65 and len(sc) == 390
for s in Qs:
    src = by[s['ideal']]
    q_ok &= bool(src['part'] == 'V' and src['ea0'] == ('flat', 0.21) and s['ea0'] == ('flat', 0.21) and s['pieces'] is src['pieces'] and s['common'] is src['common']
                 and s.get('common_restart') is src.get('common_restart') and s['pre'] == src['pre'] and s['blind'] == src['blind'] and s['hist'] == src['hist']
                 and s['label'] == m62.sensor_label(src['label'], *s['sensor']) and s['sensor'] in CONF
                 and [n for n, _ in s['modes']] == ['joint'] + [m62.sensor_mode(v, *s['sensor']) for v in QC['variants']]
                 and [c for _, c in s['modes'][1:]] == [VAR[v] for v in QC['variants']]
                 and s['measured'].pieces == m62.measured_pieces(s['pieces'], *s['sensor']))
hs = [s['hist'] for s in sc]
q_ok &= hs == sorted(hs) and all(len({s['sensor'] for s in Qs if s['hist'] == h}) == 4 for h in set(hs))
check('1 scenarios: part V (E6.1 families, G 10 K, F), part Q after every history', same and modes_ok and f_ok and q_ok and min(rates) == 2.0 and max(rates) == 240.0 and len(dup) == 4,
      f'{len(sc)} scenarios ({len(V)} part V, {len(Qs)} part Q), {max(s["hist"] for s in sc) + 1} histories; F rates {min(rates):g} to {max(rates):g} K/min; {len(dup)} scenarios of F repeat a ramp of R')


# 2 the rule against an event-by-event simulation on fast rises
def events(r, p, upto, d0=60.0):
    out = {d0} if upto >= d0 else set()
    m = 0
    while d0 * r ** (m + p) <= upto:
        out.add(d0 * r ** (m + p))
        m += 1
    return sorted(out)


def brute(P, t_ws, q, theta, r_r, d0, t_end, probes):
    p = s6.CLOCK_PHASES[q]
    J = np.array(sorted(tw + e for tw in t_ws for e in events(1.2, p, t_end - tw)))
    trig = []

    def latest(t):
        xs = [float(J[np.searchsorted(J, t, side='right') - 1])] if J[0] <= t else []
        g = [x for x in trig if x <= t]
        if g:
            xs.append(g[-1])
            ev = [e for e in events(r_r, p, t - g[-1], d0)]
            if ev:
                xs.append(g[-1] + ev[-1])
        return max(xs) if xs else None
    for c in [s for s, _ in P[1:] if s <= t_end]:
        last = latest(c)
        if last is not None and abs(s6.temp_at(P, c) - s6.temp_at(P, last)) > theta + 1e-9:
            trig.append(c)
    reads = list(J) + list(trig)
    for g, nxt in zip(trig, trig[1:] + [np.inf]):
        reads += [g + e for e in events(r_r, p, min(nxt, t_end) - g, d0)]
    return trig, [latest(t) for t in probes], sorted(set(reads))


t_ws = [k * 7 * DAY for k in range(4)]
t_on = t_ws[-1] + 600.0
agree_t, agree_l, agree_e, n_trig, n_reads = True, True, True, 0, 0
for dT, dur in ((40.0, 10.0), (40.0, 60.0), (40.0, 600.0), (20.0, 30.0)):
    P = s6.merged(s61.ramp_history(t_on, dT, dur))
    H = s61.History(P)
    t_end = t_on + dur + 3 * DAY
    probes = [float(x) for x in np.r_[np.sort(rng.uniform(t_on, t_on + dur + 30.0, 40)), np.sort(rng.uniform(t_on + dur, t_end, 20))]]
    for q in (0, 1, 3):
        for name, (_, theta, r_r, restart, d0) in VAR.items():
            tr = s61.triggers(H, t_ws, q, theta, r_r, restart, d0, t_end)
            bt, bl, br = brute(P, t_ws, q, theta, r_r, d0, t_end, probes)
            agree_t &= tr == bt
            n_trig += len(tr)
            for t, b in zip(probes, bl):
                got = s61.rule_times(t_ws, t, q, tr, r_r, restart, d0)
                agree_l &= all(abs(got[tw] - b) < 1e-6 for tw in t_ws)
            want = np.array([x for x in br if t_on <= x <= t_end])
            got = s61.enumerate_reads(t_ws, q, tr, r_r, restart, d0, t_on, t_end)
            agree_e &= len(got) == len(want) and bool(np.all(np.abs(got - want) < 1e-6)) and s61.count_reads(t_ws, t_on, t_end, q, tr, r_r, restart, d0) == len(want)
            n_reads += len(want)
check('2 the rule equals an event-by-event simulation on fast rises (triggers, list of reads, calibration in use)', agree_t and agree_l and agree_e and n_trig > 5000,
      f'{n_trig} triggers and {n_reads} reads compared; triggers {agree_t}, latest read {agree_l}, list of reads {agree_e}')

# 3 the instants of a mode 0.002 s before a read
assert s61.PRE_READ_S == 0.1
P = s6.merged(s61.ramp_history(t_on, 40.0, 10.0))
H = s61.History(P)
t_hi, t_min = t_on + 7 * DAY, t_ws[-1] + 60.0
common = np.array(sorted({a + 30.0 * 1.15 ** n for a in (t_on, t_on + 10.0) for n in range(71)} | {t_hi}))
common = common[(common > t_min) & (common <= t_hi)]
PRE = float(cfg['common']['pre_read_s'])
inst_ok, n_pre, behind = True, 0, {0.1: 0, PRE: 0}
for pre_s in (0.1, PRE):
    s61.PRE_READ_S = pre_s
    for q in range(s61.NQ):
        for name, (_, theta, r_r, restart, d0) in VAR.items():
            tr = s61.triggers(H, t_ws, q, theta, r_r, restart, d0, t_hi)
            R = s61.enumerate_reads(t_ws, q, tr, r_r, restart, d0, t_min, t_hi)
            inst, n_out = s61.mode_instants(common, R, t_min, t_on, t_hi)
            own = R[(R > t_on) & (R <= t_hi)]
            prev = R[np.searchsorted(R, own, side='left') - 1]
            behind[pre_s] += int((own - pre_s <= prev).sum())             # the instant "before" a read lies at or before the previous read
            if pre_s == PRE:
                kept = [x - pre_s for x in own if np.abs(R - (x - pre_s)).min() >= s61.NEAR_S]
                dist = np.abs(inst[:, None] - R[None, :]).min(1)
                i = np.searchsorted(R, inst, side='right') - 1
                inst_ok &= bool(dist.min() >= s61.NEAR_S and all(np.abs(inst - x).min() < 1e-9 for x in kept) and len(inst) + n_out == len(np.unique(np.r_[common, own - pre_s]))
                                and np.all(inst - R[i] > 0) and np.all(np.diff(inst) > 0))
                n_pre += len(kept)
s61.PRE_READ_S = 0.1
check('3 instants 0.002 s before every read (+40 K in 10 s): none at a read, each later than the read in use', PRE == 0.002 and inst_ok and n_pre > 5000 and behind[PRE] == 0 and behind[0.1] > 1000,
      f'{n_pre} instants before a read checked; instants at or before the previous read: {behind[0.1]} with 0.1 s, {behind[PRE]} with {PRE} s')

# 4 T6.9 on hand-made cells
Fc = cfg['cells']['F']


def hand(value, after=None, first=None, when=5.0):
    """cells for rate_scan: value(mode, relax, dT, onset, duration, ea0 index) -> the excess of the cell over all
    instants; `after` and `first` likewise for the two windows (default: the same value); the largest excess `when`
    seconds after the end of the rise."""
    cells = {}
    for s in F:
        ei = [tuple(e) for e in cfg['cells']['ea0']].index(s['ea0'])
        cells[s['label']] = {n: dict(excess=[0.0, value(*a), 0.0, -1.0], excess_after_60s=[(after or value)(*a), 0.0, 0.0, -1.0], excess_first_60s=[None, (first or value)(*a), 0.0, None],
                                     worst=dict(seconds_after_base=s['t_end'] - s['t_base'] + when)) for n, _ in s['modes'] for a in [(n, s['relax'], s['dT'], s['onset'], s['duration'], ei)]}
    return m62.rate_scan(cells, sc, cfg)


a = hand(lambda n, r, dT, on, d, ei: 0.1)
b = hand(lambda n, r, dT, on, d, ei: 0.5 if d == 10 else 0.1, after=lambda n, r, dT, on, d, ei: 0.1, when=-2.5)
c = hand(lambda n, r, dT, on, d, ei: 0.9 if (d == 120 and dT == 40 and on == 600 and ei == 1) else (0.46 if d == 30 else 0.1))
key = 'th0.5_d10_r1.1 | lg2018 | '
A, B_, C40, C20, CA = a[key + 'all rises'], b[key + 'all rises'], c[key + '+40 onset 10 min'], c[key + '+20 onset 10 min'], c[key + 'all rises']
r4 = (len(a) == 1 * 11 * 5 and all(v[s]['adequate_down_to_s'] == 10 and v[s]['first_not_adequate_s'] is None and v[s]['none_failing_down_to_s'] == 10 for v in a.values() for s in ('all', 'after_60s'))
      and all(v['all']['adequate_down_to_s'] == 30 and v['all']['first_not_adequate_s'] == 10 and v['all']['none_failing_down_to_s'] == 10 and v['all']['first_failing_s'] is None
              and v['after_60s']['adequate_down_to_s'] == 10 and v['after_60s']['first_not_adequate_s'] is None for v in b.values())
      and B_['largest_excess_per_duration_s']['10'] == 0.5 and B_['outside_the_60_s_after_the_end_per_duration_s']['10'] == 0.1 and B_['within_the_60_s_after_the_end_per_duration_s']['10'] == 0.5
      and B_['largest_at_s_after_the_end_per_duration_s']['10'] == -2.5 and A['largest_at_s_after_the_end_per_duration_s']['600'] == 5.0
      and C40['all']['adequate_down_to_s'] == 300 and C40['all']['first_not_adequate_s'] == 120 and C40['all']['first_failing_s'] == 120 and C40['largest_excess_per_duration_s']['120'] == 0.9
      and C20['all']['adequate_down_to_s'] == 60 and C20['all']['first_not_adequate_s'] == 30 and C20['all']['none_failing_down_to_s'] == 10
      and CA['all']['adequate_down_to_s'] == 300 and CA['all']['none_failing_down_to_s'] == 300 and CA['after_60s']['adequate_down_to_s'] == 300
      and list(CA['largest_excess_per_duration_s']) == ['600', '300', '120', '60', '30', '10'])
check('4 T6.9: the scan over the duration of the rise on hand-made cells', r4, f'{len(a)} scans (11 modes, lg2018, 4 rises and all rises)')

# 5 the instants of the plan against a fine grid
C, d, K = 20, 24, 3
sess = np.repeat(np.arange(K + 1), 5)
Pm = rng.standard_normal((C, d))
Pm /= np.linalg.norm(Pm, axis=1, keepdims=True)
task = dict(P=Pm, sess=sess, Q=Pm.copy(), L=np.arange(C))
wt = [k * 7 * DAY for k in range(K + 1)]
model = pm.PCMLikeModel()
seeds = [900, 901]
MODES = [('joint', ('joint',))] + list(VAR.items())
t_min = wt[K] + 60.0
s61.PRE_READ_S = float(cfg['common']['pre_read_s'])


def largest(sc_list, sensor=False):
    out = {}
    gen = m62.simulate_cells_sensor if sensor else s61.simulate_cells
    for s, r in gen(task, model, seeds, wt, sc_list, n_bridge=0):
        out[s['label']] = np.array([[float((r['cells'][(mi, q)]['sum_e'] - r['cells'][(mi, q)]['sum_b']).max()) / len(seeds) for q in range(s61.NQ)] for mi in range(len(s['modes']))])
    return out


plan, fine = [], []
for name, on, dT, dur, kind, ea0 in (('+40 K in 10 s, 10 min', 600.0, 40.0, 10.0, 'lg2018', ('flat', 0.21)), ('+40 K in 60 s, 10 min', 600.0, 40.0, 60.0, 'lg2018', ('ramp', 0.30, 0.04)),
                                     ('+20 K in 300 s, 1 h', 3600.0, 20.0, 300.0, 'lg2018', ('flat', 0.21)), ('+40 K in 30 s, 1 h', 3600.0, 40.0, 30.0, 'lg2018', ('ramp', 0.30, 0.04)),
                                     ('step +40 K, 10 min', 600.0, 40.0, 0.0, 'lg2018', ('flat', 0.21))):
    t_on = wt[K] + on
    t_hi = t_on + 7 * DAY
    pieces = s6.merged(s61.ramp_history(t_on, dT, dur)) if dur else s6.merged([(t_on, s6.T0 + dT)])
    com = np.array(sorted(m61.log_grid(cfg['cells']['grid'], [t_on, t_on + dur]) | {t_hi, t_on + dur + 1.0}))
    com = com[(com > t_min) & (com <= t_hi)]
    dense = np.array(sorted(set(t_on + 0.01 * np.arange(1, int((dur + 30.0) / 0.01)) + 0.0037) | {t_on + dur + 30.0 * 1.01 ** n for n in range(997)}))
    dense = dense[(dense > t_min) & (dense <= t_hi)]
    plan.append(dict(label=name, pieces=pieces, ea0=ea0, relax=kind, modes=MODES, t_base=t_on, t_hi=t_hi, common=com, pre=None))
    fine.append(dict(label=name, pieces=pieces, ea0=ea0, relax=kind, modes=MODES, t_base=t_on, t_hi=t_hi, instants={(mi, q): dense for mi in range(len(MODES)) for q in range(s61.NQ)}))
a, b = largest(plan), largest(fine)
d5 = {k: a[k] - b[k] for k in a}
low = min(float(v.min()) for v in d5.values())
worst = min(d5, key=lambda k: float(d5[k].min()))
check('5a largest excess over the instants of the plan against a fine grid (fast rises and a step, ten variants)', low > -0.01 and max(float(v.max()) for v in a.values()) > 1.0,
      f'plan minus fine grid: {low:+.4f} to {max(float(v.max()) for v in d5.values()):+.4f} % (lowest in {worst}, mode {MODES[int(np.argmin(d5[worst].min(1)))][0]}); '
      'largest excess per case: ' + ', '.join(f'{k}: {v.max():.2f}' for k, v in a.items()))
G = cfg['cells']['G']
sine = s6.merged(s61.sine_history(10.0, 225.0, wt[K] + 8 * DAY))
t_hg = wt[K] + 7 * DAY
com_r = np.array(sorted(m61.log_grid(cfg['cells']['grid'], [wt[K]]) | {t_hg} | {wt[K] + G['uniform_grid_s'] * (n + 1) for n in range(int(G['pre_read_within_s'] // G['uniform_grid_s']))}
                        | {wt[K] + G['pre_read_within_s'] + G['restart_modes_uniform_grid_later_s'] * (n + 1) for n in range(int((7 * DAY - G['pre_read_within_s']) // G['restart_modes_uniform_grid_later_s']))}))
com_r = com_r[(com_r > t_min) & (com_r <= t_hg)]
dense = wt[K] + 20.0 * np.arange(4, 8640) + 3.0
gp = [dict(label='sine', pieces=sine, ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=MODES, t_base=wt[K], t_hi=t_hg, common=com_r, common_restart=com_r,
           pre=(wt[K] + float(G['pre_read_within_s']), float(G['pre_read_min_gap_s'])))]
gf = [dict(label='sine', pieces=sine, ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=MODES, t_base=wt[K], t_hi=wt[K] + 2 * DAY, instants={(mi, q): dense for mi in range(len(MODES)) for q in range(s61.NQ)})]
a, b = largest(gp)['sine'], largest(gf)['sine']
check('5b the same under a daily sine of 10 K against an evaluation every 20 s for 2 days', float((a - b)[1:].min()) > -0.01 and float(a[1:].max()) > 0.05,
      f'plan minus fine grid (rule modes): {(a - b)[1:].min():+.4f} to {(a - b)[1:].max():+.4f} % (largest excess {a[1:].max():.2f} %); per mode {np.round((a - b).min(1), 4).tolist()}')
QM = [('joint', ('joint',))] + [(m62.sensor_mode(v, qq, oo), VAR[v]) for qq, oo in CONF for v in QC['variants']]
plan_q, fine_q = [], []
for s_p, s_f in ((plan[0], fine[0]), (plan[4], fine[4])):
    for qq, oo in CONF:
        mh = s61.History(m62.measured_pieces(s_p['pieces'], qq, oo))
        mm = [QM[0]] + [m for m in QM[1:] if m[0].endswith(f'_q{qq:g}_o{oo:g}')]
        plan_q.append(dict(s_p, label=f"{s_p['label']} q{qq:g} o{oo:g}", modes=mm, measured=mh))
        fine_q.append(dict(s_f, label=f"{s_p['label']} q{qq:g} o{oo:g}", modes=mm, measured=mh, instants={(mi, q): s_f['instants'][(0, 0)] for mi in range(len(mm)) for q in range(s61.NQ)}))
a, b = largest(plan_q, True), largest(fine_q, True)
d5 = {k: (a[k] - b[k])[1:] for k in a}
low = min(float(v.min()) for v in d5.values())
check('5c the same for the modes of part Q (+40 K step and +40 K in 10 s, 10 min, four sensors)', low > -0.01 and max(float(v[1:].max()) for v in a.values()) > 0.3,
      f'plan minus fine grid: {low:+.4f} to {max(float(v.max()) for v in d5.values()):+.4f} %; largest excess per case: ' + ', '.join(f'{k}: {v[1:].max():.2f}' for k, v in a.items()))
s61.PRE_READ_S = 0.1


# 6 the sensor
def q_nearest(T, q, o):
    """independent form of the quantiser: the nearer of the codes below and above (the upper one when equal)."""
    lo = o + q * np.floor((T - o) / q)
    hi = lo + q
    return hi if (T - lo) >= (hi - T) else lo


q6 = True
for qq, oo in CONF:
    for T in list(rng.uniform(250.0, 350.0, 2000)) + [s6.T0, s6.T0 + 40.0, s6.T0 - 20.0, oo + qq * 2386.5, oo + qq * 2386.0]:
        x = float(m62.quantise(T, qq, oo))
        q6 &= x == q_nearest(T, qq, oo) and abs(x - T) <= qq / 2 + 1e-12 and abs((x - oo) / qq - round((x - oo) / qq)) < 1e-12
    # truncation with offset o' = o - q/2 gives the same differences
    T = rng.uniform(280.0, 340.0, 500)
    tr = (oo - qq / 2) + qq * np.floor((T - (oo - qq / 2)) / qq)
    nq = m62.quantise(T, qq, oo)
    q6 &= bool(np.allclose(np.diff(tr), np.diff(nq), atol=1e-9, rtol=0))
codes_T0 = {f'q{qq:g} o{oo:g}': float(m62.quantise(s6.T0, qq, oo)) for qq, oo in CONF}
q6 &= codes_T0 == {'q0.125 o0': 298.125, 'q0.125 o0.0625': 298.1875, 'q0.25 o0': 298.25, 'q0.25 o0.125': 298.125}


def report_every_poll(P, qq, oo, k_lo, k_hi):
    """the report of every poll k in [k_lo, k_hi] (true temperature at k - 1 s, quantised)."""
    st = np.array([s for s, _ in P[1:]])
    T = np.array([x for _, x in P])
    k = np.arange(k_lo, k_hi + 1)
    return k.astype(float), np.array([q_nearest(x, qq, oo) for x in T[np.searchsorted(st, k - 1.0, side='right')]])


n_cmp, m6_ok = 0, True
hists6 = [s6.merged([(float(t), float(s6.T0 + rng.uniform(-20, 40))) for t in np.sort(rng.uniform(1000.0, 9000.0, 30))]),            # changes at other times
          s6.merged([(float(t), float(s6.T0 + rng.uniform(-20, 40))) for t in np.sort(rng.choice(np.arange(1000, 9000), 30, replace=False))]),   # at integer seconds
          s6.merged(s61.ramp_history(2000.0, 40.0, 10.0)), s6.merged(s61.ramp_history(2000.5, -20.0, 600.0)), s6.merged(s61.ramp_history(1999.0, 3.0, 7200.0))]
for P in hists6:
    for qq, oo in CONF:
        Hm = s61.History(m62.measured_pieces(P, qq, oo))
        kk, rep = report_every_poll(P, qq, oo, 0, 12000)
        m6_ok &= all(Hm.temp(t) == r and Hm.temp(t + 0.5) == r and Hm.temp(t + 0.999) == r for t, r in zip(kk, rep))
        m6_ok &= all(s in set(kk) for s in Hm.starts) and bool(np.all(np.diff([x for _, x in Hm.pieces]) != 0))
        n_cmp += len(kk)
sineP = s6.merged(s61.sine_history(10.0, 135.0, 30 * DAY))
st_s = np.array([s for s, _ in sineP[1:]])
for qq, oo in CONF:
    Hm = s61.History(m62.measured_pieces(sineP, qq, oo))
    k = np.arange(20 * DAY, 23 * DAY + 1)
    want = m62.quantise(np.array([x for _, x in sineP])[np.searchsorted(st_s, k - 1.0, side='right')], qq, oo)
    got = np.array([Hm.temp(float(t)) for t in k])
    m6_ok &= bool(np.array_equal(got, want))
    n_cmp += len(k)
check('6a the quantiser and the measured history (every poll evaluated)', q6 and m6_ok, f'{n_cmp} polls compared; codes of T0 = {s6.T0} K: {codes_T0}')
# by hand: a step at an integer second, a step at another time, the trigger 1 s later; a slow ramp
t_ws = [k * 7 * DAY for k in range(4)]
J0 = np.array(sorted(tw + e for tw in t_ws for e in events(1.2, 0.0, 30 * DAY)))
gap = [x for x, y in zip(J0[:-1], J0[1:]) if x > t_ws[-1] + 3600 and y - x > 4000][0]
t_s = float(np.ceil(gap)) + 10.0
hand_ok, notes = True, []
for qq, oo in CONF:
    for frac, lag in ((0.0, 1.0), (0.3, 1.7), (0.999, 1.001)):
        mp = m62.measured_pieces(s6.merged([(t_s + frac, s6.T0 + 40.0)]), qq, oo)
        hand_ok &= len(mp) == 2 and abs(mp[1][0] - (t_s + frac + lag)) < 1e-9 and mp[1][1] == float(m62.quantise(s6.T0 + 40.0, qq, oo)) and mp[0][1] == codes_T0[f'q{qq:g} o{oo:g}']
    Hm = s61.History(m62.measured_pieces(s6.merged([(t_s, s6.T0 + 40.0)]), qq, oo))
    Ht = s61.History(s6.merged([(t_s, s6.T0 + 40.0)]))
    for v in QC['variants']:
        _, th, r_r, rs, d0 = VAR[v]
        hand_ok &= s61.triggers(Hm, t_ws, 0, th, r_r, rs, d0, t_s + DAY) == [t_s + 1.0] and s61.triggers(Ht, t_ws, 0, th, r_r, rs, d0, t_s + DAY) == [t_s]
# slow ramp: +2 K over 2 h in 100 steps of 0.02 K every 72 s from t_s; the reference is T0 (the last read lies before t_s, the next joint read more than 4000 s later)
ramp = s6.merged(s61.ramp_history(t_s, 2.0, 7200.0))
first = lambda H, th: s61.triggers(H, t_ws, 0, th, 1.1, True, 10.0, t_s + 4000.0)[0] - t_s
ideal = {th: first(s61.History(ramp), th) for th in (0.25, 0.375, 0.5)}
HAND = {(0.125, 0.0): 1009.0, (0.125, 0.0625): 1225.0, (0.25, 0.0): 1657.0, (0.25, 0.125): 1225.0}   # from the codes: see below
for qq, oo in CONF:
    c0 = codes_T0[f'q{qq:g} o{oo:g}']
    level = c0 + qq * (np.floor(0.25 / qq + 1e-9) + 1) - qq / 2           # the true temperature at which the code reaches theta + q above c0
    i = int(np.ceil((level - s6.T0) / 0.02 - 1e-9)) - 1                    # the first step at or above it (step i has T0 + 0.02 (i + 1))
    want = 72.0 * i + 1.0                                                  # seen at the next poll, 1 s after the step
    got = first(s61.History(m62.measured_pieces(ramp, qq, oo)), 0.25)
    hand_ok &= got == want == HAND[(qq, oo)] and ideal[0.25] <= got <= ideal[0.25 + qq] + 1.0
    notes.append(f'q{qq:g} o{oo:g}: {got:g} s')
hand_ok &= ideal == {0.25: 864.0, 0.375: 1296.0, 0.5: 1800.0}
check('6b by hand: a +40 K step is seen 1 s after an integer second (1.7 s after x.3 s) and triggers then; a slow ramp (+2 K in 2 h) triggers at the instant given by the codes',
      hand_ok, f'first trigger after the onset: ideal theta 0.25 / 0.375 / 0.5 K: {ideal[0.25]:g} / {ideal[0.375]:g} / {ideal[0.5]:g} s; theta 0.25 K under the sensor: ' + ', '.join(notes))


# 7 the trigger on the measured history against an event-by-event simulation with the sensor
def brute_sensor(P, t_ws, q, theta, r_r, d0, qq, oo, k_lo, k_hi):
    """every poll k in [k_lo, k_hi]: the report of the poll, then the trigger check against the report held at the
    latest read of all sessions (joint clock of every session, the last trigger, its restart clock)."""
    p = s6.CLOCK_PHASES[q]
    J = np.array(sorted(tw + e for tw in t_ws for e in events(1.2, p, k_hi + 10 - tw)))
    kk, rep = report_every_poll(P, qq, oo, k_lo - 5, k_hi)
    first_rep = q_nearest(P[0][1], qq, oo)                                 # before the window: no change of the history yet
    held = lambda t: rep[int(np.floor(t)) - (k_lo - 5)] if np.floor(t) >= k_lo - 5 else first_rep
    trig, ev = [], []
    for k, m in zip(kk[5:], rep[5:]):
        xs = [float(J[np.searchsorted(J, k, side='right') - 1])]
        if trig:
            xs.append(trig[-1])
            i = bisect.bisect_right(ev, k)
            if i:
                xs.append(ev[i - 1])
        if abs(m - held(max(xs))) > theta + 1e-9:
            trig.append(float(k))
            ev = [k + e for e in events(r_r, p, k_hi - k + 10, d0)]
    return trig


n7, agree7 = 0, True
for P, k_lo, k_hi in ((s6.merged([(t_s, s6.T0 + 40.0)]), t_s - 50, t_s + 4000), (s6.merged([(t_s + 0.4, s6.T0 - 3.0)]), t_s - 50, t_s + 4000), (ramp, t_s - 50, t_s + 9000),
                      (s6.merged(s61.ramp_history(t_s, 40.0, 10.0)), t_s - 50, t_s + 3000), (s6.merged(s61.ramp_history(t_s + 0.25, 20.0, 120.0)), t_s - 50, t_s + 3000),
                      (s6.merged(s61.ramp_history(t_s, 40.0, 600.0)), t_s - 50, t_s + 4000)):
    for qq, oo in CONF:
        Hm = s61.History(m62.measured_pieces(P, qq, oo))
        for q in (0, 1, 3):
            for v in QC['variants']:
                _, th, r_r, rs, d0 = VAR[v]
                eng = [x for x in s61.triggers(Hm, t_ws, q, th, r_r, rs, d0, float(k_hi)) if k_lo <= x <= k_hi]
                bt = brute_sensor(P, t_ws, q, th, r_r, d0, qq, oo, int(k_lo), int(k_hi))
                agree7 &= eng == bt
                n7 += len(bt)
sine_w = s6.merged([(s, T) for s, T in sineP[1:] if 20 * DAY <= s <= 21 * DAY])
for qq, oo in CONF:
    Hm = s61.History(m62.measured_pieces(sine_w, qq, oo))
    for v in QC['variants']:
        _, th, r_r, rs, d0 = VAR[v]
        eng = s61.triggers(Hm, t_ws, 1, th, r_r, rs, d0, 21 * DAY + 100)
        bt = brute_sensor(sine_w, t_ws, 1, th, r_r, d0, qq, oo, int(20 * DAY - 10), int(21 * DAY + 100))
        agree7 &= eng == bt
        n7 += len(bt)
check('7 triggers on the measured history equal an event-by-event simulation of the rule with the sensor (check at every poll)', agree7 and n7 > 2000, f'{n7} triggers compared')

# 8 the path of part Q
s61.PRE_READ_S = float(cfg['common']['pre_read_s'])
sc8 = [dict(s, label='8 ' + s['label']) for s in (plan[0], plan[2], plan[4])]
sc8.append(dict(gp[0], label='8 sine', t_hi=wt[K] + 3 * DAY, common=com_r[com_r <= wt[K] + 3 * DAY], common_restart=com_r[com_r <= wt[K] + 3 * DAY]))
sc8.append(dict(label='8 R +40 in 10 min', pieces=s6.merged(s61.ramp_history(wt[K] + 3600.0, 40.0, 600.0)), ea0=('ramp', 0.30, 0.04), relax='lg2018', modes=MODES, t_base=wt[K] + 3600.0,
                t_hi=wt[K] + 3600.0 + 2 * DAY, common=plan[2]['common'][plan[2]['common'] <= wt[K] + 3600.0 + 2 * DAY], pre=None))
ideal8 = [dict(s, measured=s61.History(s['pieces'])) for s in sc8]
eq8, n8 = True, 0
for (s1, r1), (s2, r2) in zip(s61.simulate_cells(task, model, seeds, wt, sc8, keep=True), m62.simulate_cells_sensor(task, model, seeds, wt, ideal8, keep=True)):
    eq8 &= s1['label'] == s2['label'] and r1['cells'].keys() == r2['cells'].keys() and r1['checks'] == r2['checks']
    eq8 &= all(np.array_equal(r1[k], r2[k]) for k in ('reads', 'triggers', 'left_out'))
    for kc in r1['cells']:
        eq8 &= all(np.array_equal(r1['cells'][kc][x], r2['cells'][kc][x]) for x in ('inst', 'tc', 'sum_e', 'sum_b', 'sum_p', 'max_e', 'e', 'b', 'p'))
        n8 += r1['cells'][kc]['e'].size
# with a sensor: the gain errors through the functions of E6 with the triggers of the measured history and the drift of the true history
t_ws8 = [float(x) for x in wt]
qq, oo = 0.25, 0.0
mm = [('joint', ('joint',)), (m62.sensor_mode('th0.25_d10_r1.1', qq, oo), VAR['th0.25_d10_r1.1']), (m62.sensor_mode('th0.25_d10_r1.05', qq, oo), VAR['th0.25_d10_r1.05'])]
sens8 = [dict(s, label=s['label'] + ' sensor', modes=mm, measured=s61.History(m62.measured_pieces(s['pieces'], qq, oo))) for s in (sc8[2], sc8[1], sc8[4])]
worst8, n_b, trig_ok, moved = 0.0, 0, True, 0
arr0, _ = s61.e3s.program(model, task, seeds[0], None)
cols = np.arange(C)
ref = s61.e8s.cal_read('exact', arr0.weights_at(cols, np.full(C, s61.CAL), np.zeros((2, C, d))), None)[0]
GR = s61.es.groupings(sess, K, s61.es.block_ids(sess))
firsts = np.array([np.flatnonzero(sess == k)[0] for k in range(K + 1)])
tw_cols = np.asarray(wt, dtype=float)[sess]
for s, r in m62.simulate_cells_sensor(task, model, seeds, wt, sens8, keep=True):
    Ht = s61.History(s['pieces'])
    ea0 = s6.ea0_of(model, arr0.g_target, s['ea0'])
    trig_ok &= r['checks']['ok']
    for mi in (1, 2):
        _, th, r_r, rs, d0 = mm[mi][1]
        for q in (0, 2):
            trm = s61.triggers(s['measured'], t_ws8, q, th, r_r, rs, d0, s['t_hi'])
            trt = s61.triggers(Ht, t_ws8, q, th, r_r, rs, d0, s['t_hi'])
            moved += trm != trt
            cc = r['cells'][(mi, q)]
            for j in sorted(set(np.linspace(0, len(cc['inst']) - 1, 25).astype(int))):
                t_e = float(cc['inst'][j])
                tc = s61.rule_times(t_ws8, t_e, q, trm, r_r, rs, d0)
                trig_ok &= abs(max(tc.values()) - float(cc['tc'][j])) < 1e-6
                rd = {t: s61.readout_exact(arr0, ea0, Ht, tw_cols, t, s['relax']) for t in set(tc.values()) | {t_e}}
                g = s61.session_gains(ref, {tw: rd[tc[tw]] for tw in t_ws8}, t_ws8, tw_cols, GR, K)[firsts]
                gt = s61.session_gains(ref, {tw: rd[t_e] for tw in t_ws8}, t_ws8, tw_cols, GR, K)[firsts]
                worst8 = max(worst8, float(np.max(np.abs(((g[1:] / g[0]) / (gt[1:] / gt[0]) - 1.0) * 100.0 - cc['e'][0, j]))))
                n_b += 1
s61.PRE_READ_S = 0.1
check('8 the path of part Q: ideal sensor bit for bit equal to e61_sim.simulate_cells; with a sensor, triggers of the measured history and drift of the true history',
      eq8 and n8 > 100000 and worst8 < 1e-9 and trig_ok and moved > 0,
      f'{len(sc8)} scenarios x {len(MODES)} modes, {n8} gain errors bit for bit: {eq8}; with a sensor: {n_b} instants against the functions of E6, largest difference {worst8:.1e} %, '
      f'{moved} of 12 mode-phases with other triggers than the ideal sensor')

# 9 the schedule cache and the wrapper
s61.PRE_READ_S = float(cfg['common']['pre_read_s'])
base9 = dict(plan[4], label='9 step', t_hi=wt[K] + 600.0 + DAY, common=plan[4]['common'][plan[4]['common'] <= wt[K] + 600.0 + DAY])
m_a = s61.History(m62.measured_pieces(base9['pieces'], 0.25, 0.0))
m_b = s61.History(s6.merged([(wt[K] + 600.0 + 30.0, s6.T0 + 40.0)]))       # another measured history: the step seen 30 s late
mm9 = [('joint', ('joint',)), ('x', VAR['th0.25_d10_r1.1'])]
pair = [dict(base9, label='9 a', modes=mm9, measured=m_a), dict(base9, label='9 b', modes=mm9, measured=m_b)]
refused = False
try:
    list(m62.simulate_cells_sensor(task, model, seeds[:1], wt, pair, n_bridge=0))
except ValueError:
    refused = True
with m62.measured_schedule():                                                # the same list without the guard
    got9 = [r['cells'][(1, 0)]['tc'].copy() for _, r in s61.simulate_cells(task, model, seeds[:1], wt, pair, n_bridge=0)]
fixed = [dict(pair[0]), dict(pair[1], modes=[mm9[0], ('y', VAR['th0.25_d10_r1.1'])])]
got9b = [r['cells'][(1, 0)]['tc'].copy() for _, r in m62.simulate_cells_sensor(task, model, seeds[:1], wt, fixed, n_bridge=0)]
tr_a = s61.triggers(m_a, [float(x) for x in wt], 0, 0.25, 1.1, True, 10.0, base9['t_hi'])
tr_b = s61.triggers(m_b, [float(x) for x in wt], 0, 0.25, 1.1, True, 10.0, base9['t_hi'])
stacked = False
try:
    with m62.measured_schedule():
        with m62.measured_schedule():
            pass
except RuntimeError:
    stacked = True
restored = not getattr(s61.schedule, 'e62_wrapper', False)
s61.PRE_READ_S = 0.1
ok9 = refused and stacked and restored and np.array_equal(got9[0], got9[1]) and tr_a != tr_b and not np.array_equal(got9b[0], got9b[1])
check('9 the schedule cache: a shared key with another measured history is refused; the wrapper is removed after use and cannot be stacked', ok9,
      f'refused {refused}; without the guard the second scenario got the reads in use of the first: {np.array_equal(got9[0], got9[1])}; with distinct mode names they differ: '
      f'{not np.array_equal(got9b[0], got9b[1])}; stacked wrapper refused {stacked}; restored {restored}')

# 10 T6.10 on hand-made cells
tol = float(QC['bracket_tolerance_pct'])
mk = lambda x, y: dict(excess=[0.0, x, -1.0, 0.0], excess_after_60s=[y, 0.0, 0.0, -1.0])
cells10 = {}
for s in sc:
    if s['part'] == 'V':
        cells10[s['label']] = {n: mk(0.30, 0.20) for n, _ in s['modes']}
        for v in ('th0.375_d10_r1.1', 'th0.375_d10_r1.05', 'th0.5_d10_r1.1', 'th0.5_d10_r1.05'):
            cells10[s['label']][v] = mk(0.40, 0.30)
at = tol * (1.0 - 1e-9)                                                     # at the tolerance (exactly tol is not exact in floating point)
for s in Qs:
    cells10[s['label']] = {n: mk(0.40 + at, 0.30 + at) for n, _ in s['modes']}
bad_lab = m62.sensor_label('F lg2018 flat0.21 +40 in 10 s onset 10 min', 0.125, 0.0625)
cells10[bad_lab]['th0.25_d10_r1.05_q0.125_o0.0625'] = mk(0.40 + tol + 0.02, 0.30)
cells10[m62.sensor_label('G lg2018 flat0.21 10 phase 45', 0.25, 0.0)]['th0.25_d10_r1.1_q0.25_o0'] = mk(0.30, 0.30 + tol + 0.005)
for k in list(cells10):
    for n, x in cells10[k].items():
        x.update(excess_first_60s=[None] * 4, E=[0.0] * 4, baseline_E=[0.0] * 4, n_instants=[1] * 4, left_out=[0] * 4, label='', label_after_60s='', worst={}, worst_after_60s={},
                 worst_device_excess=0.0, reads_per_day=1.0, triggers_per_day=0.0, added_reads_per_day=0.0, excess_over_own_placebo=[0.0] * 4)
st10 = m62.sensor_statements(cells10, sc, cfg)
B10 = st10['bracket']
ok10 = (len(B10) == 4 * 2 * 2 and all(v['bracket_variant'] == ('th0.375' if '_q0.125_' in k else 'th0.5') + ('_d10_r1.1' if '_r1.1_' in k else '_d10_r1.05') for k, v in B10.items())
        and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['label'] == 'NOT BRACKETED' and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['largest_in'] == bad_lab
        and abs(B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['largest_exceedance'] - (tol + 0.02)) < 1e-12 and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['above'] == 1
        and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['per_part']['fast rises (F)']['label'] == 'NOT BRACKETED'
        and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['per_part']['cells of E6.1 (S, R, E, G)']['label'] == 'BRACKETED'
        and B10['th0.25_d10_r1.05_q0.125_o0.0625 | all']['per_family']['F']['above'] == 1 and B10['th0.25_d10_r1.05_q0.125_o0.0625 | after_60s']['label'] == 'BRACKETED'
        and B10['th0.25_d10_r1.1_q0.25_o0 | after_60s']['label'] == 'NOT BRACKETED' and B10['th0.25_d10_r1.1_q0.25_o0 | all']['label'] == 'BRACKETED'
        and B10['th0.25_d10_r1.1_q0.25_o0 | after_60s']['per_family']['G']['above'] == 1
        and sum(v['label'] == 'BRACKETED' for v in B10.values()) == 14 and all(v['cells'] == 65 for v in B10.values())
        and abs(B10['th0.25_d10_r1.1_q0.125_o0 | all']['against_the_ideal_sensor']['median'] - (0.10 + at)) < 1e-12
        and set(st10['counts']) == {'cells of E6.1 (S, R, E, G)', 'fast rises (F)'}
        and st10['counts']['fast rises (F)']['everywhere']['all']['lg2018 | th0.25_d10_r1.05_q0.125_o0.0625']['of'] == 24
        and st10['counts']['cells of E6.1 (S, R, E, G)']['everywhere']['all']['lg2018 | th0.25_d10_r1.1_q0.25_o0']['of'] == 41)
check('10 T6.10 on hand-made cells (bracket variant, tolerance, cell, part, family, scope)', ok10, f"{sum(v['label'] == 'BRACKETED' for v in B10.values())} of {len(B10)} BRACKETED as built")

# 11 reads less than 1 ms apart
s61.PRE_READ_S = float(cfg['common']['pre_read_s'])
t_ws11 = [float(x) for x in wt]
J11 = np.array(sorted(tw + e for tw in t_ws11 for e in events(1.2, 0.0, 30 * DAY)))
e11 = float([x for x in J11 if x > wt[K] + 3600.0][0])                   # an event of the joint clock, phase 0
ok11, notes11 = True, []
for dt, n1, n2 in ((0.0004, 1, 1), (0.0015, 0, 1)):
    sc11 = dict(label=f'11 step {dt * 1e3:g} ms after a read', pieces=s6.merged([(e11 + dt, s6.T0 + 40.0)]), ea0=('flat', 0.21), relax='lg2018',
                modes=[('joint', ('joint',)), ('th0.25_d10_r1.1', VAR['th0.25_d10_r1.1'])], t_base=e11 + dt, t_hi=e11 + dt + DAY, pre=None)
    sc11['common'] = np.array(sorted(t for t in m61.log_grid(cfg['cells']['grid'], [e11 + dt]) | {e11 + dt + DAY, e11 + dt + 1.0} if t_min < t <= e11 + dt + DAY))
    H11 = s61.History(sc11['pieces'])
    sch = s61.schedule(H11, t_ws11, t_min, sc11)
    cr = m62.close_reads(sch, t_ws11, t_min, sc11)
    ok11 &= cr[(1, 0)][0] == n1 and cr[(1, 0)][2] == n2 and all(cr[(1, q)][0] == 0 for q in (1, 2, 3)) and all(cr[(0, q)] == (0, None, 0) for q in range(s61.NQ))
    ok11 &= (cr[(1, 0)][1] is None) if n1 == 0 else abs(cr[(1, 0)][1] - dt) < 1e-6
    c = sch['cells'][(1, 0)]
    after = c['inst'] > e11 + dt
    ok11 &= bool(np.all(c['tc'][after] >= e11 + dt - 1e-9)) and sch['triggers'][1, 0] == 1 and e11 + dt in set(sch['UH'].tolist())
    notes11.append(f'{dt * 1e3:g} ms: {cr[(1, 0)]}')
    # through simulate_cells_sensor, with a second scenario that reuses the schedule (the other E_a0 variant)
    got = [(s['label'], r['close_reads'][(1, 0)]) for s, r in m62.simulate_cells_sensor(task, model, seeds[:1], wt, [sc11, dict(sc11, label=sc11['label'] + ' ramp', ea0=('ramp', 0.30, 0.04))], n_bridge=0)]
    ok11 &= [g for _, g in got] == [cr[(1, 0)], cr[(1, 0)]]
s61.PRE_READ_S = 0.1
check('11 reads less than 1 ms apart are counted (trigger 0.4 ms and 1.5 ms after a joint read), not merged, and passed with the schedule in use', ok11, '; '.join(notes11))

print('\nall self-tests passed' if ok_all else '\nSOME SELF-TESTS FAILED')
sys.exit(0 if ok_all else 1)
