"""E6.2: the temperature rule of E6.1 under fast changes, with an earlier first read, a finer restart clock, a threshold
between 0.25 and 0.5 K and a temperature sensor with quantisation and latency (plan frozen in e62_config.json).
Engine, gain error, labels and scopes are those of E6.1 (e61_sim.py and the functions of e61_simulation.py, both
unchanged and pinned). Relaxation form lg2018 only.

Part V (ideal sensor, as in E6.1):
  - variants: the full factorial theta 0.25 and 0.5 K x ratio of the restart clock 1.1 and 1.05 x first delay of the
    restart clock 10 s and 0.5 s, and theta 0.375 K with the first delay 10 s and both ratios (ten variants; two of
    them are variants of E6.1);
  - the families S, R, E of E6.1, G with the amplitude 10 K (16 phases), both E_a0 variants, and family F: linear rises
    of +20 and +40 K over 10 s to 10 min, starting 10 min and 1 h after the last write; the end of the rise is its
    listed change.
Part Q (sensor): the trigger of the rule is evaluated on the measured temperature, the drift on the true temperature.
The sensor is polled every second at t_k = k s (absolute time); poll k reports the true temperature at t_k - 1 s,
quantised to the nearest code o + n q; the report holds until the next poll; the reference of the trigger is the
measured temperature at the latest read. Four configurations (q = 0.125 and 0.25 K, offset o = 0 and q / 2), the
variants th0.25_d10_r1.1 and th0.25_d10_r1.05 next to the joint clock, the families S, R, E, G and F, E_a0 flat
0.21 eV. In e61_sim.simulate_cells the history given to e61_sim.schedule is used only for the triggers (and for the
list of reads that follows from them); while simulate_cells_sensor runs, a scenario that carries a measured history
has its schedule computed on that history, and the drift is computed on the true history as before.

Every mode is evaluated 0.002 s (E6.1: 0.1 s) before each of its reads: the constant PRE_READ_S of the engine is set to
the value of the plan after the regressions. The engine has no read noise and keys no read by its time, so two reads
of a mode less than 1 ms apart (a trigger next to an event of a clock) are two reads; their pairs are counted per
scenario, mode and clock phase, with the largest such gap, and reported (as E6.3 reports the reads it merges).

One call per data set and setting of the plan (0 = CL2N + PCMLike, 1 = CL2N + Hermes), standard split, the device
seeds of the plan. The temperature histories can be run in blocks (--block i/n, then --merge n), as in E6.1; all
scenarios of one history (both parts) are computed in one block.
Before the new numbers: (A, every call) the regression of E6.1 against E6 (noise-free gains of 37 cells, bit for
bit); (B, block 1 and the merge) cells of E6.1 with the device seeds and the instants of E6.1 (PRE_READ_S = 0.1 s),
computed through the path used below with an ideal sensor (the measured history is the true history), against the
arrays of E6.1, bit for bit on the stored float32 curves.

Usage:  python run_step.py --tag S0_cifar100_block1of4 e62_simulation.py --dataset cifar100 --setting 0 --block 1/4
        python run_step.py --tag S0_cifar100_merge e62_simulation.py --dataset cifar100 --setting 0 --merge 4
Outputs (results/):  e62_S<setting>_<dataset>_runs.npz, E62_S<setting>_<dataset>.json/.txt
"""
import argparse
import contextlib
import copy
import hashlib
import json
import os
import time
import numpy as np

import e61_simulation as m61        # first: it sets up the import paths
import e6_sim as s6
import e61_sim as s61
import e3_sim as e3s
import e33_sim as e33s
import e3_simulation as e3sim
import e33_simulation as e33sim

HERE = os.path.dirname(os.path.abspath(__file__))
say = e3sim.say
NQ = s61.NQ
DAY = e3s.DAY
ARRAYS = m61.ARRAYS
SCOPES = m61.SCOPES
E61_FAMILIES = ('S', 'R', 'E', 'G')
POLL_S, LATENCY_S = 1.0, 1.0        # the sensor of part Q (checked against the plan)


# ---------------------------------------------------------------- the sensor
def quantise(T, q, o):
    """The code nearest to T among o + n q (n integer); a temperature midway between two codes gets the upper one.
    (A sensor that truncates to the code below is this rule with the offset o - q / 2.)"""
    return o + q * np.floor((np.asarray(T, dtype=float) - o) / q + 0.5)


def measured_pieces(pieces, q, o, poll=POLL_S, latency=LATENCY_S):
    """The measured temperature of the sensor for a true history (pieces of e6_sim.merged): poll k at t_k = k * poll
    reports quantise(T(t_k - latency)), with T(t) the temperature of the piece in effect at t (a piece starting at t
    applies at t, as in e6_sim.temp_at); the report holds from t_k until the next poll. The report can change only at
    a poll that is the first to see a change c of the true history, k = ceil((c + latency) / poll); those polls and
    their neighbours (against rounding) are evaluated, which gives the same history as evaluating every poll.
    Returns pieces in the form of e6_sim.merged: (-inf, the report before the first change of the true history), then
    (t_k, report) at every poll at which the report changes."""
    H = s61.History(pieces)
    first = float(quantise(H.temps[0], q, o))
    out = [(-np.inf, first)]
    if H.constant:
        return out
    kc = np.ceil((H.starts + latency) / poll).astype(np.int64)
    k = np.unique(np.concatenate([kc - 1, kc, kc + 1]))
    t_k = k * float(poll)
    rep = quantise(H.temps[np.searchsorted(H.starts, t_k - latency, side='right')], q, o)
    prev = np.concatenate([[first], rep[:-1]])
    return out + [(float(t_k[i]), float(rep[i])) for i in np.flatnonzero(rep != prev)]


def check_schedule_keys(scenarios):
    """e61_sim.simulate_cells keeps the schedule of the previous scenario when the history object and the key (modes,
    base, end, instants, restriction) are the same; the measured history is not part of that key. Refuse a list in
    which two consecutive scenarios that would share a schedule have different measured histories."""
    prev = None
    for sc in scenarios:
        key = (id(sc['pieces']), tuple(sc['modes']), sc['t_base'], sc['t_hi'], id(sc.get('common')), id(sc.get('common_restart')), id(sc.get('instants')),
               sc.get('pre'))
        m = id(sc['measured']) if 'measured' in sc else None
        if prev is not None and prev[0] == key and prev[1] != m:
            raise ValueError(f"{sc['label']}: it would reuse the schedule of the previous scenario, which has another measured history")
        prev = (key, m)


CLOSE_S = (0.001, 0.002)            # gaps between two reads of a mode that are counted: 1 ms, and the instant before a read


def close_reads(sch, t_ws, t_min, sc):
    """Per mode and clock phase of a schedule: the pairs of consecutive reads of the mode (e61_sim.enumerate_reads, the
    list that schedule uses) less than 1 ms apart, the largest such gap, and the pairs less than 0.002 s apart. The
    engine evaluates every read at its own instant (no read noise, nothing is keyed by the time), so such reads are
    not merged; they are counted and reported."""
    t_lo = min(sc['t_base'], t_min)
    out = {}
    for (mi, q), c in sch['cells'].items():
        g = np.diff(s61.enumerate_reads(t_ws, q, c['trig'], *c['par'], t_lo, sc['t_hi']))
        g1 = g[(g > 0) & (g < CLOSE_S[0])]
        out[(mi, q)] = (int(len(g1)), float(g1.max()) if len(g1) else None, int(((g > 0) & (g < CLOSE_S[1])).sum()))
    return out


@contextlib.contextmanager
def measured_schedule():
    """While active, e61_sim.schedule (looked up by simulate_cells at call time) computes the schedule of a scenario
    that carries 'measured' (an e61_sim.History) on that history; any other scenario is unchanged. Every schedule gets
    the count of close reads (close_reads); the last schedule computed is in the state that the context yields."""
    orig = s61.schedule
    if getattr(orig, 'e62_wrapper', False):
        raise RuntimeError('the schedule wrapper is already active')
    state = dict(last=None)

    def schedule(H, t_ws, t_min, sc):
        res = orig(sc['measured'] if 'measured' in sc else H, t_ws, t_min, sc)
        res['e62_close_reads'] = close_reads(res, t_ws, t_min, sc)
        state['last'] = res
        return res
    schedule.e62_wrapper = True
    s61.schedule = schedule
    try:
        yield state
    finally:
        s61.schedule = orig


def simulate_cells_sensor(task, model, seeds, write_times, scenarios, **kw):
    """e61_sim.simulate_cells (unchanged) with the schedule of every scenario that carries 'measured' computed on the
    measured history (triggers and reads) and its drift on the true history ('pieces'). Each yielded result also has
    'close_reads' {(mode index, phase): (pairs < 1 ms, largest such gap in s or None, pairs < 0.002 s)} of the
    schedule in use (simulate_cells keeps a schedule while the key is unchanged; the last one computed is in use)."""
    check_schedule_keys(scenarios)
    with measured_schedule() as state:
        for sc, out in s61.simulate_cells(task, model, seeds, write_times, scenarios, **kw):
            sch = state['last']
            assert sch is not None and out['reads'] is sch['reads'], 'the schedule in use is not the last one computed'
            out['close_reads'] = sch['e62_close_reads']
            yield sc, out


def close_reads_of_cell(sc, out):
    """The counts of close_reads per mode of one scenario (summed over the clock phases; the largest gap over them)."""
    res = {}
    for mi, (name, _) in enumerate(sc['modes']):
        x = [out['close_reads'][(mi, q)] for q in range(NQ)]
        g = [v[1] for v in x if v[1] is not None]
        res[name] = dict(pairs_below_1ms=sum(v[0] for v in x), largest_gap_below_1ms_s=max(g) if g else None, pairs_below_2ms=sum(v[2] for v in x),
                         per_phase=[list(v) for v in x])
    return res


def close_reads_summary(cells, scenarios):
    """Per part (V, Q), group of families (those of E6.1, F) and mode: the pairs of reads less than 1 ms apart (all
    clock phases and cells), the largest gap among them and its cell, and the pairs less than 0.002 s apart."""
    out = {}
    for s in scenarios:
        grp = f"part {s['part']} | {'F' if s['family'] == 'F' else 'S, R, E, G'}"
        for name, x in cells[s['label']].items():
            c = x['reads_within_1ms']
            r = out.setdefault(f'{grp} | {name}', dict(cells=0, pairs_below_1ms=0, cells_with_such_pairs=0, largest_gap_below_1ms_s=None, largest_in='', pairs_below_2ms=0))
            r['cells'] += 1
            r['pairs_below_1ms'] += c['pairs_below_1ms']
            r['cells_with_such_pairs'] += c['pairs_below_1ms'] > 0
            r['pairs_below_2ms'] += c['pairs_below_2ms']
            if c['largest_gap_below_1ms_s'] is not None and (r['largest_gap_below_1ms_s'] is None or c['largest_gap_below_1ms_s'] > r['largest_gap_below_1ms_s']):
                r['largest_gap_below_1ms_s'], r['largest_in'] = c['largest_gap_below_1ms_s'], s['label']
    return out


def text_of_close(cs):
    L = ['  Reads of a mode less than 1 ms apart (not merged: every read is evaluated at its own instant; per part, families and mode: pairs of consecutive reads over all cells and '
         'clock phases, cells with such a pair, the largest gap and its cell; pairs less than 0.002 s apart):']
    for k, v in cs.items():
        g = '-' if v['largest_gap_below_1ms_s'] is None else f"{v['largest_gap_below_1ms_s'] * 1e3:.3f} ms in {v['largest_in']}"
        L.append(f"    {k:52s} {v['pairs_below_1ms']} pairs in {v['cells_with_such_pairs']} of {v['cells']} cells; largest {g}; below 2 ms {v['pairs_below_2ms']}")
    return '\n'.join(L)


# ---------------------------------------------------------------- scenarios
def sensor_mode(v, q, o):
    return f'{v}_q{q:g}_o{o:g}'


def sensor_label(label, q, o):
    return f'{label} [sensor q{q:g} o{o:g}]'


def make_scenarios(cfg, wt):
    """Part V: the scenarios of the families S, R, E, G as E6.1 builds them (with the relaxation forms, amplitudes and
    variants of this plan), then family F: a linear rise of dT over `duration` from the onset, then constant. The
    listed change of F is the end of the rise (its last step): the secondary scope leaves out the 60 s after it and
    keeps the rise itself and everything later. The log grid starts at the onset and at the end of the rise.
    Part Q: after the scenarios of part V of every history, one scenario per sensor configuration: the history, its
    instants and its E_a0 variant (flat 0.21 eV) from part V, the joint clock and the variants of part Q under that
    sensor, and the measured history. All scenarios of one history follow each other."""
    G = cfg['cells']
    out = m61.make_scenarios(cfg, wt)
    K = len(wt) - 1
    span = float(G['grid']['last_s'])
    t_min = wt[K] + s61.CAL
    hi = max(s['hist'] for s in out) + 1
    cal = lambda v: ('rule', float(G['variants'][v][0]), float(G['variants'][v][1]), bool(G['variants'][v][2]), float(G['variants'][v][3]))
    modes = [('joint', ('joint',))] + [(v, cal(v)) for v in G['F']['modes']]
    for on in G['F']['onsets_s']:
        for dT in G['F']['dT_K']:
            for dur in G['F']['durations_s']:
                t_on = wt[K] + float(on)
                ramp = s61.ramp_history(t_on, float(dT), float(dur))
                pieces, t_end = s6.merged(ramp), float(ramp[-1][0])
                common = np.array(sorted(t for t in m61.log_grid(G['grid'], [t_on, t_end]) | {t_on + span, t_end + float(cfg['common']['after_change_s'])}
                                         if t_min < t <= t_on + span))
                for r in G['relax']:
                    for e in G['ea0']:
                        out.append(dict(label=f'F {r} {m61.m6.vname(e)} {dT:+g} in {dur:g} s onset {on / 60:g} min', family='F', relax=r, ea0=tuple(e), pieces=pieces,
                                        common=common, pre=None, modes=modes, t_base=t_on, t_hi=t_on + span, blind=[t_end], hist=hi,
                                        dT=float(dT), duration=float(dur), onset=float(on), t_end=t_end))
                hi += 1
    for s in out:
        s['part'] = 'V'
    Q = G['Q']
    ea0_q = tuple(Q['ea0'])
    cache = {}
    full = []
    for h in range(hi):
        own = [s for s in out if s['hist'] == h]
        full += own
        src = [s for s in own if s['ea0'] == ea0_q and s['relax'] == Q['relax']]
        if src and src[0]['family'] in Q['families']:
            s0 = src[0]
            for q, o in Q['configurations']:
                q, o = float(q), float(o)
                key = (id(s0['pieces']), q, o)
                if key not in cache:
                    cache[key] = s61.History(measured_pieces(s0['pieces'], q, o, float(Q['poll_s']), float(Q['latency_s'])))
                sc = dict(s0)
                sc.update(label=sensor_label(s0['label'], q, o), part='Q', sensor=(q, o), ideal=s0['label'], measured=cache[key],
                          modes=[('joint', ('joint',))] + [(sensor_mode(v, q, o), cal(v)) for v in Q['variants']])
                full.append(sc)
    assert len({s['label'] for s in full}) == len(full) and len(full) == len(out) + sum(s['part'] == 'Q' for s in full)
    return full


# ---------------------------------------------------------------- statements
def rate_scan(cells, scenarios, cfg):
    """T6.9, over the cells of F (part V): per mode and relaxation form, per rise (dT, onset; both E_a0 variants) and
    over all rises, per duration: the largest excess over all instants, over the instants outside the 60 s after the
    end of the rise (the rise itself and everything later) and within those 60 s, and the time of the largest excess
    relative to the end of the rise (negative: during the rise). Per scope: the shortest duration such that it and
    every longer one is GAIN ADEQUATE in every cell (<= 0.45 %), with the first duration that is not; the same with 0.55 %."""
    F = cfg['cells']['F']
    band = [float(x) for x in cfg['common']['borderline_band_pct']]
    durs = sorted((float(d) for d in F['durations_s']), reverse=True)
    rises = [(float(dT), float(on)) for on in F['onsets_s'] for dT in F['dT_K']]
    groups = {f'{dT:+g} onset {on / 60:g} min': [(dT, on)] for dT, on in rises}
    groups['all rises'] = rises
    key = dict(all='excess', after_60s='excess_after_60s', first_60s='excess_first_60s')
    scenarios = [s for s in scenarios if s.get('part', 'V') == 'V']
    out = {}
    for r in cfg['cells']['relax']:
        for v in ['joint'] + list(F['modes']):
            for gname, members in groups.items():
                per = {k: {} for k in key}
                when = {}
                for d in durs:
                    scs = [s for s in scenarios if s['family'] == 'F' and s['relax'] == r and s['duration'] == d and (s['dT'], s['onset']) in members]
                    assert len(scs) == len(members) * len(cfg['cells']['ea0']), 'rate scan: a cell is missing'
                    for k, name in key.items():
                        vals = [x for s in scs for x in cells[s['label']][v][name] if x is not None]
                        per[k][f'{d:g}'] = float(max(vals)) if vals else None
                    top = max(scs, key=lambda s: max(cells[s['label']][v]['excess']))
                    when[f'{d:g}'] = float(cells[top['label']][v]['worst']['seconds_after_base'] - (top['t_end'] - top['t_base']))

                def down_to(k, lim):
                    best = None
                    for d in durs:
                        if per[k][f'{d:g}'] > lim:
                            return best, d
                        best = d
                    return best, None
                res = dict(largest_excess_per_duration_s=per['all'], outside_the_60_s_after_the_end_per_duration_s=per['after_60s'],
                           within_the_60_s_after_the_end_per_duration_s=per['first_60s'], largest_at_s_after_the_end_per_duration_s=when)
                for k in ('all', 'after_60s'):
                    res[k] = dict(adequate_down_to_s=down_to(k, band[0])[0], first_not_adequate_s=down_to(k, band[0])[1],
                                  none_failing_down_to_s=down_to(k, band[1])[0], first_failing_s=down_to(k, band[1])[1])
                out[f'{v} | {r} | {gname}'] = res
    return out


def text_of_rate(rs):
    L = ['  T6.9 duration of the rise (family F; per duration in s: the largest excess over all instants / outside the 60 s after the end of the rise / within them, and the time of the '
         'largest relative to the end of the rise in s; then, all instants: adequate down to | first above 0.45; none failing down to | first above 0.55; then the same outside the 60 s after the end):']
    f2 = lambda x: '-' if x is None else f'{x:.2f}'
    for k, v in rs.items():
        a, b, c, w = (v[n] for n in ('largest_excess_per_duration_s', 'outside_the_60_s_after_the_end_per_duration_s', 'within_the_60_s_after_the_end_per_duration_s',
                                     'largest_at_s_after_the_end_per_duration_s'))
        L.append(f"    {k:48s} " + '; '.join(f'{d} s: {f2(a[d])} / {f2(b[d])} / {f2(c[d])} at {w[d]:+.1f}' for d in a)
                 + ''.join(f" | {v[s]['adequate_down_to_s']} | {v[s]['first_not_adequate_s']}; {v[s]['none_failing_down_to_s']} | {v[s]['first_failing_s']}" for s in ('all', 'after_60s')))
    return '\n'.join(L)


def sensor_parts(scenarios):
    """The cells of part Q, split as part V: the families of E6.1 and F."""
    qs = [s for s in scenarios if s.get('part') == 'Q']
    return {'cells of E6.1 (S, R, E, G)': [s for s in qs if s['family'] in E61_FAMILIES], 'fast rises (F)': [s for s in qs if s['family'] == 'F']}


def sensor_statements(cells, scenarios, cfg):
    """T6.10, over the cells of part Q. counts: per part (families of E6.1, F), the counts, T6.5 labels and first-minute
    numbers of E6.1 (e61_simulation.statements, with the modes of part Q as the variants), both scopes. bracket: per
    configuration, variant and scope, over every cell of part Q: d = the excess of the cell under the sensor minus the
    excess of the ideal-sensor variant with theta + q (same ratio and first delay) in the same history and E_a0
    variant of part V; BRACKETED if d <= the tolerance in every cell, else NOT BRACKETED; the largest d and its cell;
    per part and per family the cells above the tolerance and the largest d; and the excess under the sensor minus that
    of the same variant with the ideal sensor (smallest, median, largest)."""
    Q, V = cfg['cells']['Q'], cfg['cells']['variants']
    tol = float(Q['bracket_tolerance_pct'])
    key = dict(all='excess', after_60s='excess_after_60s')
    parts = sensor_parts(scenarios)
    qs = [s for p in parts.values() for s in p]
    cq = copy.deepcopy(cfg)
    cq['cells']['variants'] = {sensor_mode(v, float(q), float(o)): list(V[v]) for q, o in Q['configurations'] for v in Q['variants']}
    cq['cells']['theta_scans'], cq['cells']['comparisons'] = {}, []
    out = dict(counts={name: m61.statements(cells, scs, cq) for name, scs in parts.items()}, bracket={})
    for q, o in Q['configurations']:
        q, o = float(q), float(o)
        mine = [s for s in qs if s['sensor'] == (q, o)]
        for v in Q['variants']:
            th, r, _, d0 = V[v]
            vb = f'th{float(th) + q:g}_d{float(d0):g}_r{float(r):g}'
            assert vb in V, f'the bracket variant {vb} is not in part V'
            m = sensor_mode(v, q, o)
            for scope in SCOPES:
                val = lambda lab, mode: max(cells[lab][mode][key[scope]])
                rows = [(val(s['label'], m) - val(s['ideal'], vb), val(s['label'], m) - val(s['ideal'], v), s) for s in mine]
                top = max(rows, key=lambda x: x[0])
                fam = {}
                for d, _, s in rows:
                    f = fam.setdefault(s['family'], dict(above=0, of=0, largest=-np.inf, largest_in=''))
                    f['of'] += 1
                    f['above'] += d > tol
                    if d > f['largest']:
                        f['largest'], f['largest_in'] = float(d), s['label']
                prt = {}
                for name, scs in parts.items():
                    labs = {s['label'] for s in scs}
                    sub = [x for x in rows if x[2]['label'] in labs]
                    t2 = max(sub, key=lambda x: x[0])
                    prt[name] = dict(label='BRACKETED' if t2[0] <= tol else 'NOT BRACKETED', cells=len(sub), above=sum(x[0] > tol for x in sub),
                                     largest_exceedance=float(t2[0]), largest_in=t2[2]['label'])
                same = np.array([x[1] for x in rows])
                out['bracket'][f'{m} | {scope}'] = dict(
                    label='BRACKETED' if top[0] <= tol else 'NOT BRACKETED', bracket_variant=vb, cells=len(rows), above=sum(x[0] > tol for x in rows),
                    largest_exceedance=float(top[0]), largest_in=top[2]['label'], per_part=prt, per_family=fam,
                    against_the_ideal_sensor=dict(variant=v, smallest=float(same.min()), median=float(np.median(same)), largest=float(same.max()),
                                                  largest_in=max(rows, key=lambda x: x[1])[2]['label']))
    return out


def text_of_sensor(st):
    L = [f'  T6.10 bracket (per mode under the sensor and scope: the label, the ideal-sensor variant with theta + q, cells above it by more than the tolerance of cells, '
         'the largest exceedance and its cell; per part; per family above/of (largest); the excess minus that of the same variant with the ideal sensor: smallest, median, largest):']
    for k, v in st['bracket'].items():
        a = v['against_the_ideal_sensor']
        L.append(f"    {k:44s} {v['label']:13s} against {v['bracket_variant']}: {v['above']} of {v['cells']}, largest {v['largest_exceedance']:+.3f} in {v['largest_in']}"
                 + ''.join(f" | {n}: {p['label']} {p['above']} of {p['cells']} ({p['largest_exceedance']:+.3f})" for n, p in v['per_part'].items())
                 + ' | ' + ', '.join(f"{f} {x['above']}/{x['of']} ({x['largest']:+.3f})" for f, x in v['per_family'].items())
                 + f" | against {a['variant']}: {a['smallest']:+.3f}, {a['median']:+.3f}, {a['largest']:+.3f}")
    return '\n'.join(L)


# ---------------------------------------------------------------- regression against E6.1
def e61_regression(task, model, wt, cfg61, z61, labels, modes):
    """Cells of E6.1 computed here (the scenarios, the instants and the device seeds of E6.1; the modes named in the
    plan) through simulate_cells_sensor with an ideal sensor (the measured history is a History of the true pieces),
    against the arrays of E6.1: the instants, the largest excess over the sessions, its session and the largest mean
    |e|, per mode and clock phase. Returns (the cells that differ, the number of mode-phase curves compared)."""
    assert s61.PRE_READ_S == float(cfg61['common']['pre_read_s']), 'the regression against E6.1 needs the instants of E6.1'
    meta = json.loads(str(z61['meta_json']))
    seeds = [int(x) for x in cfg61['common']['seeds']]
    assert meta['seeds'] == seeds
    by_label = {s['label']: s for s in m61.make_scenarios(cfg61, wt)}
    todo = []
    for lab in labels:
        sc = dict(by_label[lab])
        sc['modes'] = [mm for mm in sc['modes'] if mm[0] in modes]
        assert [mm[0] for mm in sc['modes']] == list(modes) and modes[0] == 'joint'
        sc['measured'] = s61.History(sc['pieces'])
        todo.append(sc)
    bad, n = [], 0
    for sc, out in simulate_cells_sensor(task, model, seeds, wt, todo):
        lab = sc['label']
        _, arrays = m61.cell_stats(sc, out, len(seeds), cfg61)
        names, n61 = meta['modes'][lab], z61[f'{lab}|n']
        pos = 0
        for mi, (name, _) in enumerate(sc['modes']):
            j = names.index(name)
            for q in range(NQ):
                lo = int(n61[:j].sum() + n61[j, :q].sum())
                cnt = int(arrays['n'][mi, q])
                same = cnt == int(n61[j, q]) and all(np.array_equal(arrays[k][pos:pos + cnt], z61[f'{lab}|{k}'][lo:lo + cnt]) for k in ('off', 'ex', 'sess', 'a'))
                same = same and np.array_equal(arrays['reads'][mi], z61[f'{lab}|reads'][j]) and np.array_equal(arrays['triggers'][mi], z61[f'{lab}|triggers'][j])
                if not same:
                    bad.append(f'{lab} | {name} | phase {q}')
                pos += cnt
                n += 1
        if not out['checks']['ok']:
            bad.append(f'{lab}: identity checks')
    return bad, n


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--setting', type=int, default=0)
    ap.add_argument('--block', default=None, help='i/n: run the i-th of n blocks of temperature histories and save its results')
    ap.add_argument('--merge', type=int, default=None, help='n: put the n blocks together and write the outputs')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (uses the code-test device seeds)')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    if args.block and args.merge:
        raise SystemExit('give --block or --merge, not both')
    t_all, c_all = time.time(), time.process_time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e62_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg61 = e3sim.load_json(os.path.join(HERE, 'e61_config.json'))
    cfg6 = e3sim.load_json(os.path.join(HERE, 'e6_config.json'))
    cfg36 = e3sim.load_json(os.path.join(s6.e8s.E3_DIR, 'e36_config.json'))
    say(f'e62_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    for name, c in (('e36', cfg36), ('e6', cfg6), ('e61', cfg61)):
        if e3sim.canonical_sha256(c) != dep[f'{name}_config_sha256']:
            raise SystemExit(f'{name}_config.json is not the frozen file named in e62_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e62_config.json: {pin}: stop')
    C, C36, Q = cfg['common'], cfg36['common'], cfg['cells']['Q']
    if (float(C['near_read_s']), float(C['sine_piece_s']), float(C['ramp_step_K'])) != (s61.NEAR_S, s61.SINE_PIECE_S, s61.RAMP_STEP_K):
        raise SystemExit('the constants of e61_sim.py are not those of the plan: stop')
    if (float(Q['poll_s']), float(Q['latency_s'])) != (POLL_S, LATENCY_S):
        raise SystemExit('the sensor of e62_simulation.py is not that of the plan: stop')
    if s61.PRE_READ_S != float(cfg61['common']['pre_read_s']):
        raise SystemExit('e61_sim.PRE_READ_S is not the value of E6.1 at the start: stop')
    test = args.synthetic is not None
    if not test and [args.dataset, args.setting] not in cfg['runs']:
        raise SystemExit(f'the plan has no run {args.dataset}, setting {args.setting}: stop')
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg36['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    tag = f'S{args.setting}'
    dts = [float(x) for x in C36['eval_offsets_s']]
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    rep, mod = cfg['settings'][args.setting]
    model = e3s.make_model(mod, C36['device_params'][mod])
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, setting=args.setting,
                  representation=rep, model=mod, code_test=test)
    task = e33s.build_task_general(feat, rep, 60, 5)
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    block_file = lambda i, n: os.path.join(out_dir, f'e62_{tag}_{args.dataset}_block{i}of{n}{sfx}.npz')
    blk = [int(x) for x in args.block.split('/')] if args.block else None
    if not test:
        # (A) the regression of E6.1 against E6, in every call
        z6 = np.load(os.path.join(HERE, 'results', f'e6_{tag}_{args.dataset}_runs.npz'))
        m6meta = json.loads(str(z6['meta_json']))
        if m6meta['config_sha256'] != dep['e6_config_sha256']:
            raise SystemExit('the E6 arrays were not written under the frozen E6 plan: stop')
        rows = [m6meta['seeds'].index(x) for x in C['seeds_regression_e6']]
        col = lambda lab: z6['gain_nf'][rows][:, m6meta['cells'].index(lab)]
        reg = m61.regression_scenarios(cfg6, wt, dts)
        r = s61.simulate_gains(task, model, C['seeds_regression_e6'], wt, [s for s, _, _ in reg], exact=True, keep_gains=True)
        bad, n = [], 0
        for sc, mm, trig in reg:
            if not np.array_equal(r[sc['label']]['g_trig'], col(trig)):
                bad.append(trig)
            n += 1
            for mi, pre in mm.items():
                for q in range(NQ):
                    n += 1
                    if not np.array_equal(r[sc['label']]['g'][:, mi, q], col(f'{pre}{q}')):
                        bad.append(f'{pre}{q}')
        record['regression'] = dict(ok=not bad and r['checks']['ok'], mismatching=bad, e6_cells=n, seeds=C['seeds_regression_e6'], checks=r['checks'])
        say(f"regression A (noise-free gains of {n} cells of E6, {rep} + {mod}, device seeds {C['seeds_regression_e6']}): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad[:5])}")
        if bad or not r['checks']['ok']:
            raise SystemExit('regression check failed: stop. No new number was written.')
        # (B) cells of E6.1 through the path used below, in block 1 and in the merge
        if args.merge or (blk and blk[0] == 1):
            z61 = np.load(os.path.join(HERE, 'results', f'e61_{tag}_{args.dataset}_runs.npz'))
            m61meta = json.loads(str(z61['meta_json']))
            if m61meta['config_sha256'] != dep['e61_config_sha256'] or m61meta['features_sha256'] != fhash:
                raise SystemExit('the E6.1 arrays were not written under the frozen E6.1 plan and these features: stop')
            R61 = dep['regression_e61']
            bad, n = e61_regression(task, model, wt, cfg61, z61, R61['cells'], R61['modes'])
            record['regression_e61'] = dict(ok=not bad, mismatching=bad, cells=R61['cells'], modes=R61['modes'], curves=n, seeds=cfg61['common']['seeds'])
            say(f"regression B ({len(R61['cells'])} cells of E6.1, modes {R61['modes']}, {n} mode-phase curves, device seeds of E6.1, ideal sensor through the "
                f"path of part Q): {'IDENTICAL' if not bad else 'DIFFERENT ' + str(bad[:5])}")
            if bad:
                raise SystemExit('regression check against E6.1 failed: stop. No new number was written.')
    s61.PRE_READ_S = float(C['pre_read_s'])          # from here on the instants of this plan
    scenarios = make_scenarios(cfg, wt)
    labels = [s['label'] for s in scenarios]
    n_hist = max(s['hist'] for s in scenarios) + 1
    t0, c0 = time.time(), time.process_time()
    cells, checks, R = {}, {}, {}
    if args.merge:
        n = args.merge
        parts = [np.load(block_file(i, n)) for i in range(1, n + 1)]
        metas = [json.loads(str(p['meta_json'])) for p in parts]
        for i, mz in enumerate(metas, 1):
            want = [s['label'] for s in scenarios if s['hist'] % n == i - 1]
            if (mz['config_sha256'], mz['features_sha256'], mz['scenarios'], mz['block'], mz['setting'], mz['seeds'], mz['pre_read_s']) != (cfg_hash, fhash, want, [i, n], args.setting, seeds, s61.PRE_READ_S):
                raise SystemExit(f'block {i} was not written under this plan, features, scenarios, device seeds and setting: stop')
            cells.update(mz['cells'])
            checks.update(mz['checks'])
        if not test and not (metas[0]['regression_e61'] or {}).get('ok'):
            raise SystemExit('block 1 has no passed regression B: stop')
        for lab in labels:
            p = parts[scenarios[labels.index(lab)]['hist'] % n]
            for k in ARRAYS:
                R[f'{lab}|{k}'] = p[f'{lab}|{k}']
        cells = {lab: cells[lab] for lab in labels}
        record['run_in_blocks'] = dict(n=n, histories=n_hist, wall_time_s=[mz['wall_time_s'] for mz in metas], cpu_time_s=[mz['cpu_time_s'] for mz in metas],
                                       block_files_sha256=[hashlib.sha256(open(block_file(i, n), 'rb').read()).hexdigest() for i in range(1, n + 1)],
                                       regression_e61_block_1=metas[0]['regression_e61'])
        say(f'merged {n} blocks: {len(labels)} scenarios of {n_hist} temperature histories')
    else:
        todo = scenarios
        if not args.block and os.path.exists(os.path.join(out_dir, f'e62_{tag}_{args.dataset}_runs{sfx}.npz')):
            raise SystemExit('this run has already written its results: it is not run again: stop')
        if args.block:
            i, n = blk
            if not 1 <= i <= n <= n_hist:
                raise SystemExit('--block i/n needs 1 <= i <= n <= number of temperature histories')
            todo = [s for s in scenarios if s['hist'] % n == i - 1]
            if os.path.exists(block_file(i, n)):
                raise SystemExit(f'block {i} of {n} has already written its results: it is not run again: stop')
            say(f'block {i} of {n}: {len(todo)} scenarios of {len({s["hist"] for s in todo})} temperature histories')
        for sc, out in simulate_cells_sensor(task, model, seeds, wt, todo, log=say):
            if not out['checks']['ok']:
                raise SystemExit(f"identity checks failed in {sc['label']}: {out['checks']}: stop")
            cells[sc['label']], arrays = m61.cell_stats(sc, out, len(seeds), cfg)
            for name, x in close_reads_of_cell(sc, out).items():
                cells[sc['label']][name]['reads_within_1ms'] = x
            checks[sc['label']] = out['checks']
            for k in ARRAYS:
                R[f"{sc['label']}|{k}"] = arrays[k]
            say(f"  {sc['label']}: done ({time.time() - t0:.0f} s, CPU {time.process_time() - c0:.0f} s)")
        if args.block:
            mz = dict(config_sha256=cfg_hash, features_sha256=fhash, scenarios=[s['label'] for s in todo], block=[i, n], setting=args.setting, seeds=seeds,
                      pre_read_s=s61.PRE_READ_S, cells=cells, checks=checks, wall_time_s=time.time() - t0, cpu_time_s=time.process_time() - c0,
                      regression=record.get('regression'), regression_e61=record.get('regression_e61'))
            np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(mz)), **R)
            say(f'block {i} of {n} written; identity checks passed')
            say(f'\ntotal wall time {time.time() - t_all:.0f} s, CPU {time.process_time() - c_all:.0f} s')
            return dict(valid=True)
    ck = list(checks.values())
    record['identity_checks'] = dict(ok=all(c['ok'] for c in ck), scenarios=len(ck), direct_readout_vs_read_path=max(c['direct_readout_vs_read_path'] for c in ck),
                                     cells_vs_e6_path_pct=max(c['cells_vs_e6_path_pct'] for c in ck), n_compared_with_e6_path=sum(c['n_bridged'] for c in ck),
                                     n_rule_times_checked=sum(c['n_rule_times_checked'] for c in ck))
    say(f"identity checks (direct readout against the read path of E6; weights against e6_sim; the cells against the path through the functions of E6, "
        f"{record['identity_checks']['n_compared_with_e6_path']} evaluations): {'all passed' if record['identity_checks']['ok'] else 'FAILED'}")
    pv = [s for s in scenarios if s['part'] == 'V']
    part = {'cells of E6.1 (S, R, E, G)': [s for s in pv if s['family'] in E61_FAMILIES], 'fast rises (F)': [s for s in pv if s['family'] == 'F']}
    st = {name: m61.statements(cells, scs, cfg) for name, scs in part.items()}
    st['T6.9'] = rate_scan(cells, pv, cfg)
    st['T6.10'] = sensor_statements(cells, scenarios, cfg)
    st['reads_within_1_ms'] = close_reads_summary(cells, scenarios)
    st['counts_as_statement'] = bool(not test)
    record['cells'] = cells
    record['statements'] = st
    record['scenarios'] = labels
    record['pre_read_s'] = s61.PRE_READ_S
    record['wall_time_s'] = sum(record['run_in_blocks']['wall_time_s']) if args.merge else time.time() - t0
    record['cpu_time_s'] = sum(record['run_in_blocks']['cpu_time_s']) if args.merge else time.process_time() - c0
    text = [f'E6.2 {args.dataset}, {tag} ({rep} + {mod}){" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {seeds[0]}-{seeds[-1]}; {len(scenarios)} scenarios of {n_hist} temperature histories ({len(pv)} of part V, {len(scenarios) - len(pv)} of part Q); '
            f'reference temperature {s6.T0} K; budget {C["gain_budget_pct"]} %, borderline band {C["borderline_band_pct"]} %; every mode is evaluated {s61.PRE_READ_S} s before each of its reads.', '',
            'Statements (pre-specified; the combination over the four runs is made by the rule of the plan).' if st['counts_as_statement'] else 'Code test (not a statement).']
    for name, scs in part.items():
        text += ['', f'== part V: {name}', m61.text_of(st[name], cells, scs)]
    text += ['', text_of_rate(st['T6.9'])]
    for name, scs in sensor_parts(scenarios).items():
        text += ['', f'== part Q (sensor): {name}', m61.text_of(st['T6.10']['counts'][name], cells, scs)]
    text += ['', text_of_sensor(st['T6.10']), '', text_of_close(st['reads_within_1_ms'])]
    record['valid'] = True
    meta = dict(dataset=args.dataset, setting=args.setting, seeds=seeds, scenarios=labels, modes={s['label']: [n for n, _ in s['modes']] for s in scenarios},
                t_base={s['label']: s['t_base'] for s in scenarios}, t_hi={s['label']: s['t_hi'] for s in scenarios}, listed_changes={s['label']: list(s['blind']) for s in scenarios},
                sensor={s['label']: list(s['sensor']) for s in scenarios if s['part'] == 'Q'}, ideal={s['label']: s['ideal'] for s in scenarios if s['part'] == 'Q'},
                clock_phases=list(s6.CLOCK_PHASES), write_times=wt, config_sha256=cfg_hash, features_sha256=fhash, pre_read_s=s61.PRE_READ_S,
                arrays=('per scenario: <scenario>|n [mode, clock phase] = number of evaluation instants; |off, |ex, |sess, |a: the instants of every mode and clock phase one after '
                        'the other (mode by mode, phase by phase): seconds after the base, the largest excess over the sessions (%), its session, the largest mean |e| over the sessions (%); '
                        '|reads, |triggers, |left_out [mode, clock phase]'))
    np.savez_compressed(os.path.join(out_dir, f'e62_{tag}_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(meta), **R)
    with open(os.path.join(out_dir, f'E62_{tag}_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E62_{tag}_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n'.join(text))
    say(f'\ntotal wall time {time.time() - t_all:.0f} s, CPU {time.process_time() - c_all:.0f} s')
    return record


if __name__ == '__main__':
    main()
