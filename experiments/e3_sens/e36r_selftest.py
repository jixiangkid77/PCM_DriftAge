"""E3.6R self-test on synthetic arrays (no result file, no feature file, no number of the paper).

Every definition of the plan (e36r_config.json, field definitions) that e36r_reports.py computes is checked against
an answer known by construction:
   1  session sizes recovered from per-device accuracies (unequal sizes), and a corrupted array is refused
   2  older novel = query-weighted mean of the sessions 1 .. K-1; novel and all-class as weighted means
   3  harmonic mean; three-factor and two-factor decompositions are exact and give a factor that does not change 0
   4  share of older-novel queries predicted into the newest session from old_to_new and capture (against a count
      over synthetic queries with the definitions of e2_sim)
   5  difference relative to the control; worst over the offsets; Welch interval
   6  bilinear interpolation and its slope are exact on a plane
   7  statistics: st10 = e2_rules.paired; stn with the t table; tw = e9_sim.two_way
   8  the per-write table reads the write and offset axes of an E2-like array correctly (known differences)
   9  CNdr_run engine (e36r_sim): the 19 E3.6 policies equal e36_sim and my Hs, HCNd equal those of e36_sim; equal
      write times make the simultaneous array the staggered one; without drift and read noise a factor held on the
      clock equals the fresh one (the checks e36r_cndr.py runs before every run)
  10  SW (e36r_software): the software accuracy equals acc_nodrift of e36_sim; margins, assignments, flip and newest
      gains, bands and quantiles on a task with scores known by construction; the statement branches of CNdr_run
  11  R2C4: every row of the plan matches exactly one reads, state and area rule of the plan (items.R2C4), and the
      cell that e36r_reports.cost_cells gives the row is of that rule (its text, or the E4 part C fields it names)
Random numbers come from the code-test device seeds 900-909 only.
Usage:  python run_step.py e36r_selftest.py
"""
import json
import os
import numpy as np

import e36r_reports as rep        # first: it sets up the import paths
import e2_rules as er
import e9_sim as e9s
import e3_sim as e3s
import e3_simulation as e3sim
import e36_sim as e36s
import e36r_sim as s36r
import e36r_cndr as cndr
import e36r_software as sw

CFG = {'rules': {'t_quantiles_df9': {'0.95': 1.8331129326536335, '0.975': 2.2621571627409915}, 'equivalence_margin_pp': 1.0,
                 'Q1': {'metrics': ['acc_base', 'acc_novel', 'capture', 'to_younger']}}}
TQ = {'9': {'0.95': 1.8331129327, '0.975': 2.2621571628}, '99': {'0.95': 1.660391156, '0.975': 1.9842169516}}


def counts_family(rng, lead, sizes):
    sizes = np.asarray(sizes)
    c = rng.binomial(sizes, rng.uniform(0.05, 0.9, size=tuple(lead) + (len(sizes),)))
    return c, dict(acc_sess=c / sizes, acc_base=c[..., 0] / sizes[0], acc_novel=c[..., 1:].sum(-1) / sizes[1:].sum(), acc_all=c.sum(-1) / sizes.sum())


def checks():
    out = []
    rng = np.random.default_rng(900)
    # 1 session sizes
    sizes = [293, 28, 30, 17, 29, 11, 30, 26]
    _, A = counts_family(rng, (10, 2, 5, 7), sizes)
    n, c = rep.recover_sizes(A['acc_sess'], A['acc_base'], A['acc_novel'], A['acc_all'])
    out.append(('session sizes recovered from the accuracies (unequal sizes)', bool(c['ok'] and list(n) == sizes), str(c['sizes'])))
    bad = dict(A)
    bad['acc_novel'] = A['acc_novel'] + 1.0 / 7.0
    n2, c2 = rep.recover_sizes(bad['acc_sess'], bad['acc_base'], bad['acc_novel'], bad['acc_all'])
    out.append(('a corrupted novel accuracy is refused by the identity check', not c2['ok'], str(c2['novel_identity_queries'])))
    # 2 groups
    rng = np.random.default_rng(901)
    cnt, A = counts_family(rng, (10,), sizes)
    g = rep.groups_of(A['acc_sess'], np.asarray(sizes, dtype=float))
    K = len(sizes) - 1
    older = cnt[:, 1:K].sum(1) / sum(sizes[1:K])
    ok = (np.allclose(g['older'], older, rtol=0, atol=1e-15) and np.allclose(g['novel'], A['acc_novel'], atol=1e-15)
          and np.allclose(g['all'], A['acc_all'], atol=1e-15) and np.array_equal(g['newest'], A['acc_sess'][:, K]))
    out.append(('older novel, novel and all-class are query-weighted means of the sessions', bool(ok), ''))
    # 3 harmonic mean and decompositions
    ok_hm = abs(rep.hm(60.0, 20.0) - 30.0) < 1e-12
    rng = np.random.default_rng(902)
    x0 = [rng.uniform(40, 70, 10), rng.uniform(5, 30, 10), rng.uniform(5, 60, 10)]
    x1 = [rng.uniform(40, 70, 10), rng.uniform(5, 30, 10), rng.uniform(5, 60, 10)]
    f3 = rep.hm3(3500.0, 500.0)
    p3 = rep.shapley(f3, x0, x1)
    add3 = np.allclose(sum(p3), f3(*x1) - f3(*x0), rtol=0, atol=1e-12)
    pz = rep.shapley(f3, x0, [x1[0], x0[1], x0[2]])
    zero = np.allclose(pz[1], 0, atol=1e-13) and np.allclose(pz[2], 0, atol=1e-13) and np.allclose(pz[0], f3(x1[0], x0[1], x0[2]) - f3(*x0), atol=1e-12)
    p2 = rep.shapley(rep.hm, x0[:2], x1[:2])
    two = np.allclose(p2[0], 0.5 * ((rep.hm(x1[0], x0[1]) - rep.hm(x0[0], x0[1])) + (rep.hm(x1[0], x1[1]) - rep.hm(x0[0], x1[1]))), atol=1e-12)
    lin = rep.shapley(lambda a, b, c: 2 * a - 3 * b + c, x0, x1)
    linear = all(np.allclose(lin[i], k * (x1[i] - x0[i]), atol=1e-12) for i, k in enumerate((2, -3, 1)))
    cons = np.allclose(f3(*x0), rep.hm(x0[0], (3500 * x0[1] + 500 * x0[2]) / 4000), atol=1e-12)
    out.append(('harmonic mean; Shapley parts add up exactly, a fixed factor gets 0, two factors = mean of the two orders, linear case',
                bool(ok_hm and add3 and zero and two and linear and cons), ''))
    # 4 older-novel queries into the newest session, against a count over synthetic queries (e2_sim definitions)
    rng = np.random.default_rng(903)
    qsz = [600, 50, 50, 50, 50]
    K = len(qsz) - 1
    qs = np.repeat(np.arange(K + 1), qsz)
    sp = rng.integers(0, K + 1, size=(10, len(qs)))
    into_new = sp == K
    base_q, old_q, older_q = qs == 0, qs < K, (qs >= 1) & (qs < K)
    capture, old_to_new = into_new[:, base_q].mean(1), into_new[:, old_q].mean(1)
    direct = into_new[:, older_q].mean(1)
    got = rep.older_into_newest(old_to_new, capture, qsz[0], sum(qsz[1:K]))
    out.append(('older-novel queries into the newest session from old_to_new and capture equal the direct count', bool(np.allclose(got, direct, atol=1e-12)), ''))
    # 5 relative difference, worst over offsets, Welch
    d = dict(mean=-3.0, lo95=-4.0, hi95=-2.0)
    r = rep.rel_diff(d, 10.0)
    ok_rel = (abs(r['mean'] + 30) < 1e-12 and abs(r['lo95'] + 40) < 1e-12 and abs(r['margin_pct'] - 10) < 1e-12)
    wv = rep.worst([5.0, 3.0, 4.0, 3.0], ['a', 'b', 'c', 'd'])
    a, b = np.arange(10.0), np.arange(10.0) * 2 + 1
    wl = rep.welch(a, b, 2.0)
    se = np.sqrt(a.var(ddof=1) / 10 + b.var(ddof=1) / 10)
    ok_w = abs(wl['mean'] - (a.mean() - b.mean())) < 1e-12 and abs(wl['se'] - se) < 1e-12 and abs(wl['lo95'] - (wl['mean'] - 2 * se)) < 1e-12
    out.append(('relative difference, worst over the offsets (first smallest), Welch interval', bool(ok_rel and wv == dict(value=3.0, offset='b') and ok_w), ''))
    # 6 bilinear and slope on a plane
    G, H = np.arange(0.5, 1.81, 0.02), np.arange(0.5, 3.001, 0.025)
    gg, hh = np.meshgrid(G, H, indexing='ij')
    plane = (0.3 + 0.2 * gg + 0.15 * hh)[None, :, :, None] * np.ones((3, 1, 1, 2))
    v = rep.bilinear(plane, G, H, 1.0595, 1.0732)
    s = rep.slope_h(plane, G, H, 1.0595, 1.0732)
    out.append(('bilinear interpolation and its slope in h are exact on a plane',
                bool(np.allclose(v, 0.3 + 0.2 * 1.0595 + 0.15 * 1.0732, atol=1e-12) and np.allclose(s, 0.15, atol=1e-12)), ''))
    # 7 statistics
    rng = np.random.default_rng(904)
    x = rng.normal(2, 1, 10)
    s10 = rep.st10(x, CFG)
    p = er.paired(x, CFG)
    x100 = rng.normal(2, 1, 100)
    s100 = rep.stn(x100, TQ)
    se100 = x100.std(ddof=1) / 10
    y = rng.normal(0, 1, (50, 10)) + rng.normal(0, 1, (50, 1))
    t = rep.tw(y)
    t9 = e9s.two_way(y)
    ok = (all(s10[k] == p[k] for k in s10) and abs(s100['lo95'] - (x100.mean() - 1.9842169516 * se100)) < 1e-12
          and all(t[k] == t9[k] for k in t))
    out.append(('st10 = e2_rules.paired, stn uses the t table of n - 1, tw = e9_sim.two_way', bool(ok), ''))
    # 8 the per-write table on an E2-like array with known differences
    out.append(per_write_check())
    # 9 the engine of CNdr_run (write days, offsets and device parameters of the frozen plan of E3.6)
    c36 = e3sim.load_json(os.path.join(rep.HERE, 'e36_config.json'))
    wt = [d * e3s.DAY for d in c36['runs']['T']['write_days']]
    dts = [float(x) for x in c36['common']['eval_offsets_s']]
    q = cndr.quick_checks(wt, dts, c36['common']['device_params'])
    out.append(('CNdr_run engine: ' + '; '.join(n for n, _, _ in q), all(ok for _, ok, _ in q), ' | '.join(d for _, ok, d in q if not ok)))
    # 10 SW and the statement rule of CNdr_run
    out.append(software_check(wt, dts, c36['common']['device_params']))
    out.append(branch_check())
    out.append(r2c4_rules_check())
    return out


def rule_keys(row, rules, refresh):
    """the keys of a rule dict of items.R2C4 that name the row ('refresh rows with S2' names the refresh rows ending in /S2)."""
    hit = []
    for key in rules:
        if key in ('note', 'others'):
            continue
        for name in (x.strip() for x in key.split(',')):
            if name == row or (row in refresh and name.startswith('refresh rows with ') and row.endswith('/' + name.split()[-1])):
                hit.append(key)
                break
    return hit


def r2c4_rules_check():
    P = e3sim.load_json(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e36r_config.json'))['items']['R2C4']
    refresh = list(P['refresh_rows'])
    fields = ['per_eval_array_reads', 'cnd_array_reads_per_eval', 'reads_total', 'array_reads_per_weight', 'array_reads_one_read',
              'rule_state_bits_implemented', 'rule_state_bits_minimal', 's2c_state_bits_implemented', 's2c_state_bits_minimal', 'cnd_factor_bits',
              'cnd_register_area_um2', 's2c_register_area_um2_implemented', 's2c_register_area_um2_minimal']
    c4 = {f: 1000 + 7 * i for i, f in enumerate(fields)}
    e4 = dict(area_one_lane_um2=5000.0, area_per_additional_lane_um2=700.0)
    bad = []
    for row in list(P['rows']) + refresh:
        cells = dict(zip(('reads', 'state', 'area'), rep.cost_cells(row, c4, e4, refresh, 9, 'x', 'src4', 'src36')))
        for kind, rules in (('reads', P['reads_rules']), ('state', P['state_rules']), ('area', P['area_rules'])):
            keys = rule_keys(row, rules, refresh)
            if len(keys) > 1 or (not keys and 'others' not in rules):
                bad.append(f'{row} {kind}: rules {keys}')
                continue
            text = rules[keys[0]] if keys else rules['others']
            v, src = cells[kind]['value'], ' '.join(cells[kind]['src'])
            for lead in ('not applicable', 'none needed', 'not in the files'):
                if text.startswith(lead):
                    ok = isinstance(v, str) and v.startswith(lead)
                    break
            else:
                if text == 'none':
                    ok = v == 'none'
                else:
                    named = [f for f in fields + list(e4) if f in text]
                    ok = isinstance(v, dict) and bool(named) and all(f in src for f in named)
            if not ok:
                bad.append(f'{row} {kind}: {str(v)[:40]} against rule {text[:40]}')
    return ('R2C4: every row matches one reads / state / area rule of the plan, and its cell is of that rule', not bad, '; '.join(bad[:6]))


def software_check(wt, dts, device_params):
    task = s36r.synthetic_task(60, 5, len(wt) - 1, d=16, n_test=10, seed=908)
    r = e36s.simulate_last36(task, e3s.make_model('PCMLike', device_params['PCMLike']), [900], wt, dts, ['S0'])
    ok_acc = sw.software_accuracy(task) == [float(x) for x in r['acc_nodrift'][0]]
    # classes: 0, 1 base; 2 session 1 (older novel); 3 session 2 (newest); P = unit vectors, so the scores are the coordinates of Q
    t = dict(P=np.eye(4), sess=np.array([0, 0, 1, 2]), L=np.array([2, 2, 3, 3, 0, 1]),
             Q=np.array([[0.5, 0.1, 0.4, 0.2], [0.1, 0.2, 0.6, 0.3], [0.3, 0.1, 0.2, 0.25], [0.1, 0.1, 0.3, 0.5], [0.7, 0.1, 0.1, 0.1], [0.2, 0.1, 0.1, 0.4]]))
    S = dict(quantiles_pct=[0, 50, 100], flip_gain_edges=[1.0], newest_gain_limits=[1.0, 2.0, 2.5])
    st = sw.software_stats(t, S)
    o, n, v, b, on = st['older'], st['newest'], st['novel'], st['base'], st['older_vs_newest']
    cl = lambda a, e: a is not None and np.allclose(a, e, rtol=0, atol=1e-12)
    ok = [o['n'] == 2, o['correct'] == 0.5, o['assigned_to_base'] == 0.5, o['assigned_to_older_novel'] == 0.5, o['assigned_to_newest'] == 0.0,
          cl(o['margin_quantiles'], [-0.1, 0.15, 0.4]), o['share_margin_above_0'] == 0.5,
          o['flip_gain']['n_defined'] == 2, cl(o['flip_gain']['quantiles'], [1 / 3, (1.25 + 1 / 3) / 2, 1.25]),
          o['flip_gain']['shares'] == {'[-inf, 1)': 0.5, '[1, inf)': 0.5},
          n['assigned_to_base'] == 0.5, n['assigned_to_newest'] == 0.5, cl(n['margin_quantiles'], [-0.05, 0.175, 0.4]), cl(n['flip_gain']['quantiles'], [0.2, 0.7, 1.2]),
          v['n'] == 4, v['assigned_to_base'] == 0.5, v['correct'] == 0.5,
          on['assigned_to_newest'] == 0.0, cl(on['newest_gain_quantiles'], [2.0, 2.25, 2.5]), on['share_at_or_below'] == {'1': 0.0, '2': 0.5, '2.5': 1.0},
          b['n'] == 2, b['correct'] == 0.5, b['assigned_to_novel'] == 0.5, b['assigned_to_newest'] == 0.5,
          [p['n'] for p in st['per_session']] == [2, 2], cl([p['margin_median'] for p in st['per_session']], [0.15, 0.175])]
    return ('SW: software accuracy = acc_nodrift of e36_sim; margins, assignments, flip and newest gains, bands and quantiles known by construction',
            bool(ok_acc and all(ok)), f'accuracy {ok_acc}, {sum(ok)} of {len(ok)}')


def branch_check():
    A = cndr.branch_of({'a': 28, 'b': 28}, {'a': 22, 'b': 28}, {'a': 28, 'b': 28})
    B = cndr.branch_of({'a': 28, 'b': 28}, {'a': 28, 'b': 28}, {'a': 20, 'b': 28})
    C = cndr.branch_of({'a': 24, 'b': 28}, {'a': 20, 'b': 28}, {'a': 24, 'b': 22})
    D = cndr.branch_of({'a': 23, 'b': 28}, {'a': 20, 'b': 28}, {'a': 24, 'b': 28})
    return ('CNdr_run statement rule: the four branches on counts known by construction', (A, B, C, D) == ('A', 'B', 'C', 'D'), f'{A}{B}{C}{D}')


def per_write_check():
    rng = np.random.default_rng(905)
    pol = ['S1', 'S2', 'H', 'Hs']
    nS, nR, nP, nK, nJ = 10, 2, len(pol), 9, 7
    dn = ['1 min', '10 min', '1 h', '6 h', '1 day', '3 days', '7 days']
    sizes = [600, 50, 50, 50, 50, 50, 50, 50, 50]
    z = {m: np.full((nS, nR, nP, nK, nJ), np.nan) for m in ('acc_base', 'acc_novel', 'acc_all', 'capture', 'old_to_new', 'to_younger')}
    z['acc_sess'] = np.full((nS, nR, nP, nK, nJ, nK), np.nan)
    for k in range(nK):
        base = rng.integers(200, 400, size=(nS, nR, 1, 1, nJ)) / 600.0
        z['acc_base'][:, :, :, k] = np.broadcast_to(base[..., 0, :], (nS, nR, nP, nJ))
        z['acc_base'][:, :, pol.index('S1'), k] -= (k / 600.0) * 6 if k else 0     # H - S1 = k pp exactly in counts of 6 queries
        for m in ('acc_novel', 'capture', 'to_younger', 'acc_all', 'old_to_new'):
            z[m][:, :, :, k] = 0.2
        z['acc_sess'][:, :, :, k, :, :k + 1] = 0.3
        z['acc_sess'][:, :, pol.index('S2'), k, :, k] = 0.3 - k / 50.0 * 0.5 if k else 0.3          # S2 - Hs newest = -k pp
    z['acc_novel'][:, :, pol.index('S2'), 4, 0] += 0.05                                             # one test outside after write 5
    meta = dict(policies=pol, dt_names=dn, write_days=[7 * i for i in range(nK)])
    z['meta_json'] = np.array(json.dumps(meta))
    z51 = {f'CL2N_PCMLike_newest': np.zeros((nS, 2, nK - 1, nJ)), 'meta_json': np.array(json.dumps(dict(rows=['none/S2', 'control/S2'], dt_names=dn)))}
    z51['CL2N_PCMLike_newest'][:, 0] = 0.1
    cfg = {'items': {'Z5': {'datasets': ['cifar100'], 'offset': '1 h', 'test_metrics': CFG['rules']['Q1']['metrics'], 'e51_setting': 'CL2N_PCMLike'}},
           'depends_on': {'inputs': {'e2_cifar100_npz': {'path': 'a.npz'}, 'e51_cifar100_npz': {'path': 'b.npz'}}}}
    out, _ = rep.item_z5({'e2_cifar100_npz': z, 'e51_cifar100_npz': z51}, cfg, CFG, {'cifar100': sizes})
    rows = out['cifar100']['rows']
    ok = [abs(r['bias_H_minus_S1_base']['value']['mean'] - (r['write'] - 1)) < 1e-9 for r in rows]
    ok += [abs(r['newest_S2_minus_Hs']['value']['mean'] + (r['write'] - 1)) < 1e-9 for r in rows]
    ok += [r['tests_inside_margin']['value'] == (27 if r['write'] == 5 else 28) for r in rows]
    ok += [abs(r['newest_S2_minus_Hs_seeds_10_19']['value']['mean'] - 10.0) < 1e-9 for r in rows]
    ok.append(out['cifar100']['summary']['write_of_bias_max'] == 9 and out['cifar100']['summary']['writes_with_all_28_inside'] == 7)
    return ('per-write table: writes, offset and the 28 tests read from the right axes (known differences)', bool(all(ok)), f'{sum(ok)} of {len(ok)}')


if __name__ == '__main__':
    res = checks()
    for name, ok, detail in res:
        print(('PASS  ' if ok else 'FAIL  ') + name + ('' if ok else f' ({detail})'))
    print(f'{sum(ok for _, ok, _ in res)} of {len(res)} checks passed')
    raise SystemExit(0 if all(ok for _, ok, _ in res) else 1)
