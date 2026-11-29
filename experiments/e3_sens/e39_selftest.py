"""E3.9 self-test on synthetic data (no real features, no result of the paper; device seeds 900-909 only).

quick_checks() is run by e39_simulation.py before every run (a few seconds):
  1. the merge rule on hand-worked schedules (9 weekly sessions with 4, 7, 8 and 9 slots, a three-way tie), and the
     structure of every schedule (consecutive groups, at most n slots, the newest session alone, groups only grow)
  2. with as many slots as sessions the merged policies equal S2, Hs and S2r1.2_p0 of e36_sim.simulate_last36 bit for
     bit, every gain error of merging is 0 and the held gain error is the clock_gain_error of E3.6 (identity R3;
     41-session and 9-session layouts, PCMLike and Hermes)
  3. e36_sim.simulate_last36 equals e3_sim.simulate_last for the 9 closed-loop policies of E3 part S on a 41-session
     task (the identity the regression R1 relies on)
  4. no drift and no read noise: merging changes no prediction and every gain error of merging is exactly 0
  5. one drift exponent for all devices, no programming or read noise: the noise-free gain error of merging equals the
     closed form f_s * sum(w) / sum(w f) - 1 over the group (w: reference read-outs, f: drift factors), and is 0 in the
     simultaneous array; eq4_errors and slots_needed on hand-worked examples
  6. the three labels on constructed arrays (ADEQUATE, NOT ADEQUATE: an interval entirely outside +-1 pp, NOT SHOWN: an
     interval across the margin) and the newest-session accuracy of the last k sessions together (weighted by images);
     the statistics of the plan's devices: for 10 devices exactly e2_rules.paired and e3_rules.q1_block, for 30 devices
     the t interval with the 29-df quantiles of the plan, and a stop without a quantile or with a value that is not finite
Full test (python run_step.py e39_selftest.py), in addition:
  7. one held merged gain recomputed independently from explicit reads (random streams, clock of the youngest member,
     calibration at the merge)
  8. the regression code on synthetic reference files written by the frozen engines (e3_sim.simulate_last with the
     open-loop tables, as E3 part S; e2_sim.simulate, as E2): IDENTICAL; one changed value, another seed list or other
     features: not identical
  9. end to end on synthetic features: the driver writes its outputs (suffix _synthetic) with a label for every cell; it
     does not run twice; it stops without writing anything when a reference value differs; it refuses the real
     features while the plan is a draft, and a code test whose features carry the published hash
  10. the seed header (runs of consecutive seeds and their number), the name of the largest |mean| and of the farthest
     bound at a tie hidden by rounding (the first interval at the reported 4 decimals), and the stops of the plan's
     statistics (another margin or another t quantile than e3_config.json)
Prints PASS or FAIL per check; exit status 1 if any check fails. The numbers produced here have no meaning for results.
"""
import contextlib
import copy
import io
import json
import math
import os
import shutil
import tempfile
import numpy as np

import e3_sim as e3s             # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es
import e33_sim as e33s
import e36_sim as e36s
import fscil_sim as fs
import e33_selftest as st33
import e32_selftest as st32
import e3_simulation as e3sim
import e33_simulation as e33sim
import e39_simulation as s39

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = e3s.DAY
DTS = [60.0, 600.0, 3600.0, 21600.0, 86400.0, 259200.0, 604799.0]
DN = ['1 min', '10 min', '1 h', '6 h', '1 day', '3 days', '7 days']
SEEDS_TEST = list(range(900, 910))
WT9 = [7 * k * DAY for k in range(9)]
WT41 = [7 * k * DAY for k in range(41)]


def _structure_ok(write_times, n):
    sc = s39.merge_schedule(write_times, n)
    prev = None
    for k, groups in enumerate(sc['groups_after']):
        cover = [s for a, b in groups for s in range(a, b + 1)]
        if cover != list(range(k + 1)) or len(groups) > n or groups[-1] != (k, k):
            return False
        if prev is not None:                       # every group of write k-1 lies inside one group of write k
            for a, b in prev:
                if not any(x <= a and b <= y for x, y in groups):
                    return False
        prev = groups
    return True


def quick_checks(device_params):
    out = []
    # 1. the merge rule
    s4, s7, s8, s9 = (s39.merge_schedule(WT9, n) for n in (4, 7, 8, 9))
    ev4 = [(k, a, b, round(sp, 6)) for k, a, b, sp in s4['events']]
    ok = (s4['final'] == [(0, 3), (4, 5), (6, 7), (8, 8)]
          and ev4 == [(4, 0, 1, round(4 / 3, 6)), (5, 2, 3, 1.5), (6, 4, 5, 2.0), (7, 0, 3, 1.75), (8, 6, 7, 2.0)]
          and s7['events'] == [(7, 0, 1, 7 / 6), (8, 2, 3, 1.2)]
          and s8['final'] == [(0, 1)] + [(k, k) for k in range(2, 9)] and s8['events'] == [(8, 0, 1, 8 / 7)]
          and s9['events'] == [] and s9['final'] == [(k, k) for k in range(9)])
    struct = all(_structure_ok(wt, n) for wt, ns in ((WT9, (2, 3, 4, 8, 9, 12)), (WT41, (2, 5, 8, 16, 32, 41))) for n in ns)
    try:
        s39.merge_schedule(WT9, 1)
        refuses = False
    except ValueError:
        refuses = True
    out.append(('merge rule: hand-worked schedules (9 weekly sessions, 4/7/8/9 slots; the three-way tie at write 6 and the tie at '
                'write 8 go to the youngest pair), structure of every schedule, fewer than 2 slots refused', ok and struct and refuses,
                f'4 slots {s4["final"]} {ev4}; structure {struct}'))
    # 2. identity R3 on synthetic tasks
    bad = []
    for way, ns, slots in ((5, 8, [4, 8]), (1, 40, [8, 16, 32])):
        task = st33.synthetic_task_split(60, way, ns, d=16, n_test=10)
        wt = e3s.write_times_for(ns, 7)
        K = len(wt) - 1
        for mod in ('PCMLike', 'Hermes'):
            model = e3s.make_model(mod, device_params[mod])
            rr = e36s.simulate_last36(task, model, [SEEDS_TEST[0]], wt, DTS, s39.REF_POLICIES)
            rm, names, _ = s39.simulate_merged(task, model, [SEEDS_TEST[0]], wt, DTS, slots + [K + 1])
            bad += [f'{ns + 1} sessions {mod}: {b}' for b in s39.identity_r3(rr, rm, names, K + 1)]
    out.append(('identity R3: as many slots as sessions = S2, Hs, S2r1.2_p0 of simulate_last36 (every array); gain errors of merging 0; '
                'held gain error = clock_gain_error of E3.6 (9 and 41 sessions, PCMLike and Hermes)', not bad, ', '.join(bad[:3])))
    # 3. simulate_last36 = simulate_last on the 41-session condition (what R1 relies on)
    task41 = st33.synthetic_task_split(60, 1, 40, d=16, n_test=10, seed=8)
    model = e3s.make_model('PCMLike', device_params['PCMLike'])
    ra = e3s.simulate_last(task41, model, [SEEDS_TEST[1]], WT41, DTS, s39.R1_POLICIES)
    rb = e36s.simulate_last36(task41, model, [SEEDS_TEST[1]], WT41, DTS, s39.R1_POLICIES)
    bad = [m for m in s39.KEYS + ['gain_group', 's0_s1_pred_mismatch', 'n_clipped', 'acc_nodrift'] if not np.array_equal(ra[m], rb[m], equal_nan=True)]
    out.append(('e36_sim.simulate_last36 = e3_sim.simulate_last for the 9 closed-loop policies of E3 part S (41 sessions, every array)', not bad, ', '.join(bad)))
    # 4. no drift, no read noise
    still = e3s.make_model('PCMLike', device_params['PCMLike'], drift_scale=0.0, read_noise_scale=0.0)
    task9 = st33.synthetic_task_split(60, 5, 8, d=16, n_test=10, seed=9)
    rr = e36s.simulate_last36(task9, still, [SEEDS_TEST[2]], WT9, DTS, s39.REF_POLICIES)
    rm, names, _ = s39.simulate_merged(task9, still, [SEEDS_TEST[2]], WT9, DTS, [2, 4, 9])
    bad = [f'{p}/{m}' for p in names for m in s39.KEYS
           if not np.array_equal(rm[m][:, :, names.index(p)], rr[m][:, :, s39.REF_POLICIES.index(s39.REF_OF[p.rstrip('0123456789')])], equal_nan=True)]
    zero = all(np.all(np.nan_to_num(rm[k]) == 0.0) for k in ('merge_gain_error_eval', 'merge_gain_error_clock', 'merge_gain_error_nf', 'merge_gain_error_nf_h'))
    out.append(('no drift, no read noise: merged policies (2, 4, 9 slots) give the predictions of S2, Hs, S2r1.2_p0; every gain error of merging is 0',
                not bad and zero, ', '.join(bad[:3]) + ('' if zero else ' gain error not 0')))
    # 5. closed form with one exponent and no noise; eq4_errors and slots_needed by hand
    nu, t0 = 0.0573, float(device_params['PCMLike']['t_0'])
    ideal = e3s.make_model('PCMLike', device_params['PCMLike'], mu=nu, sig=0.0, read_noise_scale=0.0, prog_noise_scale=0.0)
    rm, names, sched = s39.simulate_merged(task41, ideal, [SEEDS_TEST[3]], WT41, DTS, [8, 16])
    arr, _ = e3s.program(ideal, task41, SEEDS_TEST[3], None)
    C, d = task41['P'].shape
    w = np.abs(arr.weights_at(np.arange(C), np.full(C, s39.CAL_DELAY), np.zeros((2, C, d)))).mean(1)
    sess = task41['sess']
    dev, dev_h = 0.0, 0.0
    for ni, n in enumerate((8, 16)):
        for kk in (20, 40):
            for j, dt in enumerate(DTS):
                t = WT41[kk] + dt
                f = ((t - np.asarray(WT41[:kk + 1]) + t0) / (s39.CAL_DELAY + t0)) ** (-nu)     # sessions written up to kk
                for a, b in sched[n]['groups_after'][kk]:
                    cs = np.where((sess >= a) & (sess <= b))[0]
                    gG = w[cs].sum() / (w[cs] * f[sess[cs]]).sum()
                    want = gG * f[a:b + 1] - 1.0
                    dev = max(dev, float(np.abs(rm['merge_gain_error_nf'][0, ni, kk, j, a:b + 1] - want).max()))
                    dev_h = max(dev_h, float(np.abs(rm['merge_gain_error_nf_h'][0, ni, kk, j, a:b + 1]).max()))
    wt3 = [0.0, 7 * DAY, 14 * DAY]
    tt = 14 * DAY + 60.0
    e, bd = s39.eq4_errors(wt3, [(0, 1), (2, 2)], tt, [60, 5, 5], 0.05, 20.0)
    f0, f1 = ((tt + 20.0) / 80.0) ** -0.05, ((tt - 7 * DAY + 20.0) / 80.0) ** -0.05
    gG = 65.0 / (60 * f0 + 5 * f1)
    hand_e = np.array([gG * f0 - 1, gG * f1 - 1, 0.0])
    hand_b = np.array([((tt + 20.0) / (tt - 7 * DAY + 20.0)) ** 0.05 - 1, 0.0])
    sn9 = s39.slots_needed(WT9, 0.01, 0.0557, 0.0)
    rho = 1.01 ** (1 / 0.0557)
    hand_formula = 2 + math.floor(math.log(8) / math.log(rho))
    ok = (dev < 1e-12 and dev_h < 1e-12 and np.abs(e - hand_e).max() < 1e-15 and np.abs(bd - hand_b).max() < 1e-15
          and sn9['formula'] == hand_formula == 13 and sn9['cover'] == 8 and sn9['rule'] == 8)
    out.append(('one exponent, no noise: noise-free gain error of merging = closed form (staggered), 0 (simultaneous); eq4_errors and '
                'slots_needed (9 weekly sessions, 1 %: formula 13, cover 8, rule 8) by hand', ok,
                f'max dev {dev:.2e}, simultaneous {dev_h:.2e}, eq4 {np.abs(e - hand_e).max():.1e}, slots {sn9}'))
    # 6. the three labels and the newest sessions together, on constructed arrays
    nS, K5, pols = 10, 5, ['A', 'B', 'C', 'D', 'E']
    jit = np.linspace(-0.001, 0.001, nS)[:, None, None, None]
    fake = {m: np.full((nS, 2, len(pols), 7), 0.5) + jit for m in s39.METRICS}
    fake['acc_sess'] = np.full((nS, 2, len(pols), 7, K5 + 1), 0.5) + jit[..., None]
    fake['acc_base'][:, :, pols.index('B')] += 0.002                                         # 0.2 pp everywhere
    fake['acc_novel'][:, :, pols.index('C'), 3] += 0.02                                     # 2 pp at one offset
    fake['capture'][:, :, pols.index('D'), 1] += 0.009 + np.linspace(-0.003, 0.003, nS)[:, None]   # 0.9 +- 0.3 pp
    fake['acc_sess'][:, :, pols.index('E'), :, -1] += 0.04                                  # 4 pp on the newest session alone
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    img = [100] * (K5 + 1)
    labs = {p: s39.adequacy(fake, pols, cfg3, p, 'A', DN, 1, img) for p in 'BCDE'}
    lab5 = s39.adequacy(fake, pols, cfg3, 'E', 'A', DN, 5, img)
    pooled = copy.deepcopy(fake)
    pooled['acc_sess'][:, :, 0, :, 3:] = [0.2, 0.4, 0.6]
    p3 = s39.newest(pooled, pols, 'A', 3, [100, 100, 100, 100, 200, 300])
    ok = ([labs[p]['label'] for p in 'BCDE'] == ['ADEQUATE', 'NOT ADEQUATE', 'NOT SHOWN', 'NOT ADEQUATE']
          and labs['C']['entirely_outside'] == 1 and labs['D']['entirely_outside'] == 0 and labs['D']['inside'] == 34
          and lab5['label'] == 'ADEQUATE' and abs(lab5['newest'][0]['mean'] - 0.8) < 1e-9 and np.allclose(p3, 280.0 / 600.0, rtol=0, atol=1e-15)
          and np.array_equal(s39.newest(fake, pols, 'E'), fake['acc_sess'][:, 0, 4, :, -1]))
    # NOT ADEQUATE from a narrow test entirely outside (-1.1 pp at 1 h) while a wider newest-session interval across the
    # margin (-0.95 pp) has the bound farthest from 0: the sentence names the interval entirely outside
    pols2 = pols + ['F']
    fake2 = {m: np.concatenate([fake[m], fake[m][:, :, :1]], axis=2) for m in fake}
    fake2['acc_novel'][:, :, 5, 2] -= 0.011
    fake2['acc_sess'][:, :, 5, 2, -1] += -0.0095 + np.linspace(-0.012, 0.012, nS)[:, None]
    labF = s39.adequacy(fake2, pols2, cfg3, 'F', 'A', DN, 1, img)
    ol = labF['outside_largest']
    ok = (ok and labF['label'] == 'NOT ADEQUATE' and ol is not None and ol['at'] == 'acc_novel 1 h' and abs(ol['mean'] + 1.1) < 1e-9 and ol['hi90'] < -1
          and labF['farthest_bound_at'] == 'newest 1 h' and labF['farthest_bound_signed'] < -1.1 and abs(labF['farthest_bound_interval_mean'] + 0.95) < 1e-6
          and labF['farthest_bound_signed'] == labF['newest'][2]['lo90'] and labs['D']['outside_largest'] is None and labs['B']['largest_abs_mean_signed'] > 0
          and labs['C']['outside_largest']['at'] == 'acc_novel 6 h' and abs(labs['C']['outside_largest']['mean'] - 2.0) < 1e-9)
    # two intervals entirely outside (-1.2 pp at 10 min, +1.5 pp at 1 day) and a wider newest-session interval across the margin with the
    # largest |mean| (-1.8 pp at 1 h): the sentence names the later outside interval, not the first outside one nor the largest overall
    pols3 = pols + ['G']
    fake3 = {m: np.concatenate([fake[m], fake[m][:, :, :1]], axis=2) for m in fake}
    fake3['acc_novel'][:, :, 5, 1] -= 0.012
    fake3['acc_novel'][:, :, 5, 4] += 0.015
    fake3['acc_sess'][:, :, 5, 2, -1] += -0.018 + np.linspace(-0.025, 0.025, nS)[:, None]
    labG = s39.adequacy(fake3, pols3, cfg3, 'G', 'A', DN, 1, img)
    og = labG['outside_largest']
    ok = (ok and labG['label'] == 'NOT ADEQUATE' and labG['entirely_outside'] == 2 and og is not None and og['at'] == 'acc_novel 1 day'
          and abs(og['mean'] - 1.5) < 1e-9 and labG['largest_abs_mean_at'] == 'newest 1 h' and abs(labG['largest_abs_mean_signed'] + 1.8) < 1e-6
          and labG['newest'][2]['hi90'] > -1)
    out.append(('three labels on constructed intervals (ADEQUATE; NOT ADEQUATE: one interval entirely outside +-1 pp; NOT SHOWN: one interval '
                'across the margin); newest sessions together weighted by their test images; the interval a NOT ADEQUATE sentence names '
                '(largest |mean| among those entirely outside) when a wider interval across the margin has the farthest bound, and when two '
                'intervals lie outside and one across the margin has the largest |mean|', ok,
                f"{[labs[p]['label'] for p in 'BCDE']}, newest-5 {lab5['label']} {lab5['newest'][0]['mean']}, pooled {float(p3.ravel()[0])}, "
                f"F {labF['label']} outside {ol}, farthest {labF['farthest_bound_at']} {labF['farthest_bound_signed']}; G outside {og}"))
    # 6b. the statistics of the plan's devices: 10 devices exactly as e2_rules / e3_rules; 30 devices the t interval with
    # the quantiles of the plan (29 df); a number of devices without a quantile in the plan stops
    import e2_rules as er
    import e3_rules as r3
    tq29 = {'0.95': 1.6991270265334972, '0.975': 2.045229642132703}
    cfg3s = dict(cfg3, plan_t_quantiles={'9': cfg3['rules']['t_quantiles_df9'], '29': tq29})
    x10 = np.linspace(-0.7, 1.3, 10) ** 2 - 0.4
    x30 = np.cos(np.arange(30) * 0.7) * 0.8 + 0.1
    p10, p30 = s39.paired_n(x10, cfg3s), s39.paired_n(x30, cfg3s)
    se30 = x30.std(ddof=1) / math.sqrt(30)
    ok_p = (p10 == er.paired(x10, cfg3) and abs(p30['lo90'] - (x30.mean() - tq29['0.95'] * se30)) < 1e-15
            and abs(p30['hi95'] - (x30.mean() + tq29['0.975'] * se30)) < 1e-15 and p30['n'] == 30)
    try:
        s39.paired_n(np.arange(5.0), cfg3s)
        ok_p = False
    except SystemExit:
        pass
    try:
        s39.paired_n(np.array([0.0] * 9 + [np.nan]), cfg3s)
        ok_p = False
    except SystemExit:
        pass
    q10 = s39.q1_block(fake, pols, cfg3s, 'C', 'A', DN)
    ok_q = q10 == r3.q1_block(fake, pols, cfg3, 'C', 'A', DN)
    rep3 = {m: np.concatenate([fake[m], fake[m] * 0.999 + 0.0004, fake[m] * 1.001 - 0.0003], axis=0) for m in fake}   # 30 devices
    q30 = s39.q1_block(rep3, pols, cfg3s, 'C', 'A', DN)
    hand = []
    for metric in r3.Q1_METRICS:
        D = r3.diff(rep3, pols, 'C', rep3, pols, 'A', metric, 'IND')
        hand += [(float(D[:, j].mean()), float(D[:, j].mean() - tq29['0.95'] * D[:, j].std(ddof=1) / math.sqrt(30))) for j in range(7)]
    ok_q = ok_q and len(q30['tests']) == 28 and all(abs(t['mean'] - h[0]) < 1e-12 and abs(t['lo90'] - h[1]) < 1e-12 for t, h in zip(q30['tests'], hand))
    ok_q = ok_q and q30['n_failing'] == sum(not er.equivalent(t, 1.0) for t in q30['tests']) and q30['r_max'] == max(abs(t['mean']) for t in q30['tests'])
    out.append(('statistics: 10 devices = e2_rules.paired and e3_rules.q1_block exactly; 30 devices = t interval with the 29-df quantiles of the '
                'plan (28 tests by hand); no quantile in the plan or a value that is not finite: stop', ok_p and ok_q,
                f'paired {ok_p}, q1 block {ok_q}'))
    return out


# ---------------------------------------------------------------- full test
results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f'  ({detail})' if detail and not ok else ''), flush=True)


def independent_held_gain(device_params):
    """Check 7: one held merged gain from explicit reads."""
    task = st33.synthetic_task_split(60, 1, 40, d=16, n_test=10, seed=12)
    model = e3s.make_model('PCMLike', device_params['PCMLike'])
    seed, n, j = SEEDS_TEST[4], 8, 2
    rm, names, sched = s39.simulate_merged(task, model, [seed], WT41, DTS, [n])
    arr, _ = e3s.program(model, task, seed, None)
    C, d = task['P'].shape
    sess = task['sess']
    t_write = np.asarray(WT41)[sess]
    ref = np.abs(arr.weights_at(np.arange(C), np.full(C, s39.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))).mean(1)
    t_eval = WT41[-1] + DTS[j]
    zc = fs.rng_for(seed, es.STREAM_CALREAD, 40, j).standard_normal((2, C, d))
    now = np.abs(arr.weights_at(np.arange(C), t_eval - t_write, zc)).mean(1)
    checked, dev, kinds = 0, 0.0, set()
    for a, b in sched[n]['final']:
        if a == b:
            continue
        cs = np.where((sess >= a) & (sess <= b))[0]
        k_form = sched[n]['formed_at'][(a, b)]
        age = t_eval - WT41[b]
        m = int(np.floor(np.log(age / 60.0) / np.log(1.2) + 1e-9))
        t_cal = WT41[b] + 60.0 * 1.2 ** m
        if t_cal >= WT41[k_form]:
            z = fs.rng_for(seed, s39.STREAM_MERGED_CLOCK, m + 1, 1000 * n + b).standard_normal((2, len(cs), d))
            kinds.add('clock')
        else:
            t_cal = WT41[k_form]
            z = fs.rng_for(seed, s39.STREAM_MERGE_CAL, k_form, n).standard_normal((2, len(cs), d))
            kinds.add('merge')
        held = ref[cs].sum() / np.abs(arr.weights_at(cs, t_cal - t_write[cs], z)).mean(1).sum()
        for s in range(a, b + 1):
            c_s = np.where(sess == s)[0]
            own = ref[c_s].sum() / now[c_s].sum()
            dev = max(dev, abs(rm['merge_gain_error_clock'][0, 0, j, s] - (held / own - 1.0)))
            checked += 1
    check(f'one held merged gain per merged group recomputed from explicit reads ({checked} sessions; reads of kind {sorted(kinds)})',
          checked > 0 and dev < 1e-13, f'max dev {dev:.2e}')


def write_references(folder, feat_path, device_params, seeds, dataset='cifar100'):
    """Synthetic reference files in the layouts of E3 part S (CIFAR-100 only, as published) and E2, written by the frozen engines."""
    import e1_2_g0_simulation as e12
    feat = np.load(feat_path)
    fhash = e33sim.arrays_sha256(feat)
    if dataset == 'cifar100':
        model = e3s.make_model('PCMLike', device_params['PCMLike'])
        task = e3s.regroup_sessions(e12.build_task(feat, 'CL2N'), 1)
        mu_nom = round(e3s.weighted_mean_mu(model, task), 4)
        ol = e3s.open_loop_tables(model, model, task, WT41, DTS, mu_nom)
        r = e3s.simulate_last(task, model, seeds, WT41, DTS, s39.E3_S_POLICIES, ol=ol)
        np.savez_compressed(os.path.join(folder, 'e3_cifar100_S.npz'), **{f'c1_{m}': r[m] for m in s39.KEYS + ['gain_group']})
        cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
        with open(os.path.join(folder, 'E3_decision_cifar100.json'), 'w', encoding='utf-8') as f:
            json.dump(dict(note='SYNTHETIC SELF-TEST FILE (not a result)', config_sha256=e3sim.canonical_sha256(cfg3), features_sha256=fhash,
                           validity=dict(verdicts_allowed=True), seeds=list(seeds)), f)
    e2_hash = e3sim.canonical_sha256(e3sim.load_json(os.path.join(e3s.E2_DIR, 'e2_config.json')))
    task9 = e12.build_task(feat, 'CL2N')
    for mod in ('PCMLike', 'Hermes'):
        m_ = e3s.make_model(mod, device_params[mod])
        r2, pol = es.simulate(lambda s: task9, m_, seeds, WT9, DTS, [1.2], [0], log=lambda *a: None)
        meta = dict(note='SYNTHETIC SELF-TEST FILE (not a result)', policies=[p[0] for p in pol], seeds=list(seeds), config_sha256=e2_hash,
                    features_sha256=fhash)
        np.savez_compressed(os.path.join(folder, f'e2_{dataset}_CL2N_{mod}.npz'), meta_json=json.dumps(meta),
                            **{m: r2[m] for m in s39.KEYS + ['gain_group']})
    return fhash


def regression_logic(tmp, device_params):
    """Check 8."""
    feat_dir, ref_dir = os.path.join(tmp, 'features'), os.path.join(tmp, 'reference')
    os.makedirs(feat_dir)
    os.makedirs(ref_dir)
    feat = st32.synthetic_features(16, n_train=6, n_test=4)
    np.savez(os.path.join(feat_dir, 'features_cifar100_cec.npz'), **feat)
    fhash = write_references(ref_dir, os.path.join(feat_dir, 'features_cifar100_cec.npz'), device_params, SEEDS_TEST)
    cfg = e3sim.load_json(os.path.join(HERE, 'e39_config.json'))
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    dep = cfg['depends_on']
    f = np.load(os.path.join(feat_dir, 'features_cifar100_cec.npz'))
    task9 = e33s.build_task_general(f, 'CL2N', 60, 5)
    task41 = e3s.regroup_sessions(task9, 1)
    models = {m: e3s.make_model(m, device_params[m]) for m in ('PCMLike', 'Hermes')}
    r1 = s39.regression_c41(task41, models['PCMLike'], SEEDS_TEST, WT41, DTS, ref_dir, fhash, dep, cfg3)
    r2 = [s39.regression_std9(task9, models[m], SEEDS_TEST, WT9, DTS, ref_dir, 'cifar100', 'CL2N', m, fhash, dep) for m in models]
    check(f"regression on synthetic reference files written by the frozen engines: R1 {r1['values']} values, R2 {sum(x['values'] for x in r2)} values identical",
          r1['ok'] and all(x['ok'] for x in r2), f'{r1} {r2}')
    bad_dir = os.path.join(tmp, 'reference_changed')
    shutil.copytree(ref_dir, bad_dir)
    with np.load(os.path.join(bad_dir, 'e3_cifar100_S.npz')) as z:
        arrs = {k: z[k].copy() for k in z.files}
    arrs['c1_acc_base'][3, 0, 2, 4] += 1e-12
    np.savez_compressed(os.path.join(bad_dir, 'e3_cifar100_S.npz'), **arrs)
    with np.load(os.path.join(bad_dir, 'e2_cifar100_CL2N_Hermes.npz')) as z:
        arrs = {k: z[k].copy() for k in z.files}
    meta = json.loads(str(arrs['meta_json']))
    arrs['acc_sess'][0, 1, meta['policies'].index('S2r1.2_p0'), 8, 6, 3] += 0.01
    np.savez_compressed(os.path.join(bad_dir, 'e2_cifar100_CL2N_Hermes.npz'), **arrs)
    q1 = s39.regression_c41(task41, models['PCMLike'], SEEDS_TEST, WT41, DTS, bad_dir, fhash, dep, cfg3)
    q2 = s39.regression_std9(task9, models['Hermes'], SEEDS_TEST, WT9, DTS, bad_dir, 'cifar100', 'CL2N', 'Hermes', fhash, dep)
    q3 = s39.regression_std9(task9, models['PCMLike'], SEEDS_TEST[::-1], WT9, DTS, ref_dir, 'cifar100', 'CL2N', 'PCMLike', fhash, dep)
    q4 = s39.regression_c41(task41, models['PCMLike'], SEEDS_TEST, WT41, DTS, ref_dir, 'f' * 64, dep, cfg3)
    check('a changed value is found (R1: acc_base; R2: acc_sess of S2r1.2_p0); another seed list or other features: not identical',
          (not q1['ok'] and q1['mismatching'] == ['acc_base'] and not q2['ok'] and q2['mismatching'] == ['acc_sess/S2r1.2_p0']
           and not q3['ok'] and not q3['file_matches'] and not q4['ok'] and not q4['file_matches']), f'{q1} {q2} {q3} {q4}')
    return feat_dir, ref_dir, bad_dir


def run_main(argv, patch=None):
    """Run the driver in this process; returns (outcome, printed text). patch(cfg) may change the loaded plan."""
    buf = io.StringIO()
    orig = s39.e3sim.load_json

    def load(path):
        obj = orig(path)
        if patch is not None and os.path.basename(path) == 'e39_config.json':
            obj = patch(copy.deepcopy(obj))
        return obj
    s39.e3sim.load_json = load
    try:
        with contextlib.redirect_stdout(buf):
            try:
                out = s39.main(argv)
            except SystemExit as ex:
                out = ('stopped', str(ex))
    finally:
        s39.e3sim.load_json = orig
    return out, buf.getvalue()


def end_to_end(tmp, feat_dir, ref_dir, bad_dir):
    """Check 9."""
    res_dir = os.path.join(tmp, 'out')
    out, txt = run_main(['--dataset', 'cifar100', '--synthetic', feat_dir, '--reference', ref_dir, '--results_dir', res_dir])
    files = [f'e39_cifar100_runs_synthetic.npz', 'E39_cifar100_synthetic.json', 'E39_cifar100_synthetic.txt']
    ok = isinstance(out, dict) and out.get('valid') and all(os.path.exists(os.path.join(res_dir, f)) for f in files)
    cfg = e3sim.load_json(os.path.join(HERE, 'e39_config.json'))
    n_cells = sum(len(c['slots']) for c in cfg['conditions'].values()) * len(cfg['settings'])
    if ok:
        rec = e3sim.load_json(os.path.join(res_dir, 'E39_cifar100_synthetic.json'))
        labels = [v for c in rec['statements']['cells'].values() for v in c.values()]
        ok = (len(labels) == n_cells and set(labels) <= set(s39.LABELS) and rec['statements']['counts_as_statement'] is False
              and rec['config_sha256'] == e3sim.canonical_sha256(cfg) and all(v['ok'] for v in rec['regression'].values()) and len(rec['regression']) == 3
              and 'IDENTICAL' in txt and 'R3 identity passed' in txt and 'SYNTHETIC' in txt)
    check(f'end to end on synthetic features: outputs written with the suffix _synthetic, {n_cells} labelled cells, regression R1/R2 identical, R3 passed', ok,
          str(out)[:300] if not isinstance(out, dict) else '')
    again, _ = run_main(['--dataset', 'cifar100', '--synthetic', feat_dir, '--reference', ref_dir, '--results_dir', res_dir])
    check('a run that wrote its outputs is not run again', isinstance(again, tuple) and 'already written' in again[1], str(again))
    res_bad = os.path.join(tmp, 'out_bad')
    stop, _ = run_main(['--dataset', 'cifar100', '--synthetic', feat_dir, '--reference', bad_dir, '--results_dir', res_bad])
    check('a reference value that differs: the driver stops and writes nothing',
          isinstance(stop, tuple) and 'regression check failed' in stop[1] and not os.path.exists(res_bad), str(stop))
    real, _ = run_main(['--dataset', 'cifar100'], patch=lambda c: dict(c, frozen='DRAFT (self-test)'))
    check('the real features are refused while the plan is a draft (before they are loaded)', isinstance(real, tuple) and 'not frozen' in real[1], str(real))
    fh = e33sim.arrays_sha256(np.load(os.path.join(feat_dir, 'features_cifar100_cec.npz')))
    fake, _ = run_main(['--dataset', 'cifar100', '--synthetic', feat_dir, '--results_dir', os.path.join(tmp, 'out_fake')],
                       patch=lambda c: dict(c, features_sha256=dict(c['features_sha256'], cifar100=fh)))
    check('a code test whose features carry the published hash is refused', isinstance(fake, tuple) and 'must not use them' in fake[1], str(fake))


def header_names_stops(cfg):
    check('seed header: runs of consecutive seeds and their number',
          s39.seed_ranges(list(range(350, 360)) + list(range(400, 420))) == '350-359, 400-419 (30 devices)'
          and s39.seed_ranges(SEEDS_TEST * 3) == '900-909, 900-909, 900-909 (30 devices)', s39.seed_ranges(SEEDS_TEST * 3))
    iv = lambda m, lo, hi: dict(mean=m, lo90=lo, hi90=hi)                                      # noqa: E731
    # the second interval has the larger unrounded |mean| and bound: a comparison without rounding would name it
    tie = [('acc_base 1 h', iv(-0.6999999999999995, -0.8999999999999995, -0.5)), ('newest 1 h', iv(0.7000000000000001, 0.5, 0.9000000000000001))]
    (t, tn, ts), (f, fn, fb, fm) = s39.largest_named(tie)
    (t2, tn2, _), _ = s39.largest_named([tie[0], ('newest 1 h', iv(0.70006, 0.5, 0.9))])
    check('names at a tie hidden by rounding: the first interval, with its sign (the lower bound); a larger value at 4 decimals: that one',
          tn == 'acc_base 1 h' and fn == 'acc_base 1 h' and ts < 0 and fb < 0 and fm < 0 and tn2 == 'newest 1 h', f'{tn} {fn} {ts} {fb} {tn2}')
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    stops = []
    for change in (lambda c: c['statistics'].update(margin_pp=0.5), lambda c: c['statistics']['t_quantiles']['9'].update({'0.95': 1.9})):
        c = copy.deepcopy(cfg)
        change(c)
        try:
            s39.check_plan_statistics(c, cfg3)
            stops.append(None)
        except SystemExit as e:
            stops.append(str(e))
    try:
        s39.check_plan_statistics(cfg, cfg3)
        ok_plan = True
    except SystemExit:
        ok_plan = False
    check('statistics of the plan: another margin or t quantile stops, the plan itself passes',
          ok_plan and stops[0] is not None and 'margin' in stops[0] and stops[1] is not None and 't quantiles' in stops[1], str(stops))


if __name__ == '__main__':
    cfg = e3sim.load_json(os.path.join(HERE, 'e39_config.json'))
    dp = cfg['common']['device_params']
    print('quick checks (also run before every run of e39_simulation.py)')
    for name, ok, detail in quick_checks(dp):
        check(name, ok, detail)
    print('7. independent recomputation')
    independent_held_gain(dp)
    print('10. seed header, names at a tie, statistics of the plan')
    header_names_stops(cfg)
    tmp = tempfile.mkdtemp(prefix='e39_selftest_')
    try:
        print('8. regression code on synthetic reference files')
        feat_dir, ref_dir, bad_dir = regression_logic(tmp, dp)
        print('9. end to end on synthetic features')
        end_to_end(tmp, feat_dir, ref_dir, bad_dir)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f'{sum(results)} of {len(results)} checks passed')
    raise SystemExit(0 if all(results) else 1)
