"""E3.9: session slots and the merging of old sessions (plan in e39_config.json; item Z22 of the revision plan).

The recalibration unit of the manuscript keeps one gain per session in 16 session slots, while the condition with one
class per session has 41 sessions. E3.9 simulates what the unit has to do when a session arrives and every slot is in
use: merge two groups of old sessions into one slot. The rule (every choice is justified in e39_config.json, field design):
  merge   among the adjacent pairs of groups (adjacent in programming order, so that a slot still covers consecutive
          columns), I merge the pair whose union spans the smallest ratio of ages (time since programming at the
          arrival, oldest member over youngest member); a tie goes to the younger pair (with any t_0 > 0 its Eq. (4)
          bound is the smaller one). Ages are taken without the t_0 of a device model, because the unit knows only the
          programming instants. The arriving session takes the freed slot, so the newest session is never merged.
  gain    a merged group has one gain, measured on all its columns as for one session: the reference and the read-out
          are summed over its columns (e2_sim.gain_of with the merged groups).
  clock   a merged group keeps the logarithmic clock of its youngest member (the programming instant and clock index of
          that member's slot); the merge itself triggers one calibration of the merged group at the arrival instant.
Policies, all evaluated after the last write (session K) with the reads and random streams of e36_sim.simulate_last36:
  S2_m<n>          gains of the n slots measured at the evaluation                       control Hs_m<n>
  S2r1.2_p0_m<n>   gains of the n slots on the per-session clock (ratio 1.2, phase 0)    control Hs_m<n>
  Hs_m<n>          simultaneous write, the same groups, gains measured at the evaluation
  references       S0, S1, S2, H, Hs, S2r1.2_p0 (one slot per session) from e36_sim.simulate_last36, unchanged
Labels of a cell (plan field labels), from 35 intervals (90 %): the 28 tests of the E2 Q1 form and the newest-session
accuracy at the 7 offsets (in the 41-session condition the newest five sessions together, 500 test images), against
no merging. ADEQUATE: every interval inside +-1 pp; NOT ADEQUATE: some interval entirely outside +-1 pp (either side);
NOT SHOWN otherwise. Primary contrast S2_m<n> - S2 (gains measured at the evaluation: the merging error alone);
secondary S2r1.2_p0_m<n> - S2r1.2_p0 (the per-session clock of the manuscript).
With n >= K + 1 nothing is merged and the three policies equal S2, Hs and S2r1.2_p0 bit for bit: only the reads of merged
groups are new, and only they use new random streams (391: the calibration at a merge, 392: clock reads of merged
groups). e39_selftest.py checks this on synthetic data before every run, and every run checks it again on its own
features with n = K + 1 (R3).

Before any new number the run reproduces published numbers bit for bit, otherwise it stops and writes nothing:
  R1  (CIFAR-100 only) the 41-session condition, CL2N + PCMLike, device seeds 0-9: the 9 closed-loop policies of
      E3 part S (grid point c1) equal results/e3_cifar100_S.npz
  R2  the standard split (9 sessions), CL2N + PCMLike and CL2N + Hermes, device seeds 0-9: S0, S1, S2, S2c, S3, H, Hs,
      Hc, F and S2r1.2_p0 equal the E2 result file e2_<dataset>_CL2N_<model>.npz at the last session
New numbers use the 30 device seeds of the plan (350-359 and 400-419). Code tests (--synthetic) use synthetic features and the device seeds 900-909, and
check the regression code on synthetic reference files written by the frozen engines (--reference).

Usage:  python run_step.py --tag cifar100 e39_simulation.py --dataset cifar100
        python run_step.py --tag mini_imagenet e39_simulation.py --dataset mini_imagenet
Outputs (results/): e39_<dataset>_runs.npz (every per-seed array), E39_<dataset>.json, E39_<dataset>.txt
"""
import argparse
import json
import math
import os
import time
from fractions import Fraction
import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es
import e2_rules as er
import e3_rules as r3
import e33_sim as e33s
import e36_sim as e36s
import fscil_sim as fs
import e3_simulation as e3sim      # helpers (E3 code, unchanged)
import e33_simulation as e33sim    # LF-normalized file hash, array hash (E3.3 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = e3s.DAY
CAL_DELAY = e3s.CAL_DELAY
READ_MODELS = e3s.READ_MODELS
METRICS = list(e3s.METRICS)
KEYS = METRICS + ['acc_sess']
CLOCK_RATIO, CLOCK_PHASE = e36s.CLOCK_RATIO, e36s.CLOCK_PHASE
STREAM_MERGE_CAL, STREAM_MERGED_CLOCK = 391, 392       # new streams; the streams of E1-E3.6 are untouched
REF_POLICIES = ['S0', 'S1', 'S2', 'H', 'Hs', 'S2r1.2_p0']
E3_S_POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']   # order of e3_simulation.run_part_S
R1_POLICIES = E3_S_POLICIES[:9]                        # the closed-loop policies (the open-loop ones need e3_sim tables)
R2_POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'S2r1.2_p0']
REF_OF = {'S2_m': 'S2', 'Hs_m': 'Hs', 'S2r1.2_p0_m': 'S2r1.2_p0'}
LABELS = ('ADEQUATE', 'NOT ADEQUATE', 'NOT SHOWN')
say = e3sim.say


# ---------------------------------------------------------------- the merge rule (depends only on the write times)
def merge_schedule(write_times, n_slots):
    """Groups of sessions under the merge rule with n_slots slots.

    Returns dict(groups_after, events, final, formed_at): groups_after[k] lists the groups (first, last) right after
    session k was written (session k in its own slot); events has one (k, first, last, span) per merge at the arrival
    of session k, span = age of the oldest member / age of the youngest member of the merged group at that instant;
    formed_at maps a merged group to the arrival at which it was formed. Spans are compared as exact fractions."""
    n_slots = int(n_slots)
    if n_slots < 2:
        raise ValueError('at least two slots are needed: the newest session and one group of older sessions')
    if any(b <= a for a, b in zip(write_times, write_times[1:])):
        raise ValueError('write times must increase')
    groups, after, events, formed = [], [], [], {}
    for k, t in enumerate(write_times):
        if len(groups) == n_slots:
            now = Fraction(t)
            best = None
            for i in range(len(groups) - 1):
                span = (now - Fraction(write_times[groups[i][0]])) / (now - Fraction(write_times[groups[i + 1][1]]))
                if best is None or span <= best[0]:           # a tie goes to the younger pair (the later i)
                    best = (span, i)
            span, i = best
            merged = (groups[i][0], groups[i + 1][1])
            groups[i:i + 2] = [merged]
            formed[merged] = k
            events.append((k, merged[0], merged[1], float(span)))
        groups.append((k, k))
        after.append(list(groups))
    return dict(groups_after=after, events=events, final=list(groups), formed_at=formed, n_slots=n_slots)


def session_groups(groups, n_sessions):
    """Group index of every session 0..n_sessions-1 (groups are (first, last) of consecutive sessions)."""
    out = np.full(n_sessions, -1, dtype=np.int64)
    for gi, (a, b) in enumerate(groups):
        out[a:b + 1] = gi
    assert (out >= 0).all(), 'every session must be in one group'
    return out


def eq4_errors(write_times, groups, t, n_cols, mu, t0):
    """Eq. (4) of the manuscript applied to a merged group: the gain of session s is ((a_s + t0) / (60 s + t0))^mu, and
    the gain of a group is measured on all its columns, i.e. it is the harmonic mean of its members' gains weighted by
    their reference read-outs (here: every column weighs the same). Returns (merged gain / own gain - 1 for every
    session written up to t, the bound ((a_old + t0) / (a_young + t0))^mu - 1 of every group)."""
    n_cols = np.asarray(n_cols, dtype=float)
    ages = t - np.asarray(write_times[:len(n_cols)], dtype=float)
    f = ((ages + t0) / (CAL_DELAY + t0)) ** (-mu)            # expected drift factor against the reference read
    err = np.zeros(len(n_cols))
    bound = np.zeros(len(groups))
    for gi, (a, b) in enumerate(groups):
        g_group = n_cols[a:b + 1].sum() / (n_cols[a:b + 1] * f[a:b + 1]).sum()
        err[a:b + 1] = g_group * f[a:b + 1] - 1.0
        bound[gi] = ((ages[a] + t0) / (ages[b] + t0)) ** mu - 1.0
    return err, bound


def slots_needed(write_times, eps, mu, t0):
    """Slots that keep the Eq. (4) bound of merging, ((a_old + t0) / (a_young + t0))^mu - 1, within eps.
      formula  2 + floor(ln((A + t0) / (D + t0)) / ln rho), rho = (1 + eps)^(1 / mu): one slot for the newest session, and
               groups of log-width ln rho over the log-age range of the old sessions at the last write (A: oldest age,
               D: youngest age of an old session)
      cover    1 + the fewest groups of consecutive old sessions at the last write with every bound within eps (greedy
               from the youngest, which is optimal for points on a line): a lower bound for any merge rule
      rule     the fewest slots for which the merge rule of E3.9 keeps the bound within eps at every merge"""
    rho = (1.0 + eps) ** (1.0 / mu)
    tK = float(write_times[-1])
    ages = sorted(tK - float(w) for w in write_times[:-1])
    formula = 2 + int(math.floor(math.log((ages[-1] + t0) / (ages[0] + t0)) / math.log(rho) + 1e-12))
    n, i = 0, 0
    while i < len(ages):
        lo = ages[i]
        n += 1
        while i < len(ages) and (ages[i] + t0) <= rho * (lo + t0) * (1 + 1e-12):
            i += 1
    rule = len(write_times)                                   # with one slot per session nothing is merged
    for s in range(2, len(write_times)):
        if bound_ok(write_times, merge_schedule(write_times, s)['events'], mu, t0, eps):
            rule = s
            break
    return dict(eps=eps, mu=mu, t0=t0, rho=rho, formula=formula, cover=1 + n, rule=rule)


def bound_ok(write_times, events, mu, t0, eps):
    """Every merge of the schedule keeps the Eq. (4) bound within eps (ages at the arrival, with t0)."""
    for k, a, b, _ in events:
        t = float(write_times[k])
        if ((t - write_times[a] + t0) / (t - write_times[b] + t0)) ** mu - 1.0 > eps * (1 + 1e-12):
            return False
    return True


def merged_names(slot_counts):
    return [f'{p}{n}' for n in slot_counts for p in ('S2_m', 'Hs_m', 'S2r1.2_p0_m')]


def _spec(name):
    for p, tim, scen in (('S2r1.2_p0_m', 'clock', 'S'), ('S2_m', 'eval', 'S'), ('Hs_m', 'eval', 'H')):
        if name.startswith(p):
            return tim, scen, int(name[len(p):])
    raise ValueError(name)


# ---------------------------------------------------------------- simulation of the merged policies after the last write
def simulate_merged(task, model, seeds, write_times, dts, slot_counts, log=None):
    """Merged policies for every slot count, after the last write. Same arrays as e36_sim.simulate_last36 for the
    policies (metric -> (seeds, read models, policies, offsets), acc_sess -> (..., offsets, K + 1)), plus
      merge_gain_error_eval   (seeds, slot counts, offsets, K + 1): merged gain / own gain - 1 of every session, both
                              measured at the evaluation with the separate calibration read (IND)
      merge_gain_error_clock  (seeds, slot counts, offsets, K + 1): held merged gain on the clock / own gain measured at
                              the evaluation - 1 (IND); for an unmerged session it is the clock_gain_error of E3.6
      merge_gain_error_nf     (seeds, slot counts, K + 1 writes, offsets, K + 1): the same without read noise, at the 7
                              offsets after every write, with the groups in use after that write
      merge_gain_error_nf_h   the same in the simultaneously written array (every column written at the first write
                              time, same devices, same groups): the part of the error that does not come from the ages
                              (a session gain of a session with few columns also corrects the drift of its own devices)
      drift_factor_nf         (seeds, offsets, K + 1): read-out / reference of every session without read noise after
                              the last write (no merging), for the fit of mu_eff"""
    K = len(write_times) - 1
    slot_counts = [int(n) for n in slot_counts]
    sched = {n: merge_schedule(write_times, n) for n in slot_counts}
    names = merged_names(slot_counts)
    specs = [_spec(p) for p in names]
    nS, nR, nP, nJ, nN = len(seeds), len(READ_MODELS), len(names), len(dts), len(slot_counts)
    res = {m: np.full((nS, nR, nP, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), np.nan)
    res['merge_gain_error_eval'] = np.full((nS, nN, nJ, K + 1), np.nan)
    res['merge_gain_error_clock'] = np.full((nS, nN, nJ, K + 1), np.nan)
    res['merge_gain_error_nf'] = np.full((nS, nN, K + 1, nJ, K + 1), np.nan)
    res['merge_gain_error_nf_h'] = np.full((nS, nN, K + 1, nJ, K + 1), np.nan)
    res['drift_factor_nf'] = np.full((nS, nJ, K + 1), np.nan)
    res['merged_reads'] = np.zeros((nS, nN), dtype=np.int64)    # distinct reads of merged groups used after the last write
    wt = np.asarray(write_times, dtype=float)
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)
        W_ref = arr.weights_at(np.arange(C), np.full(C, CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        REF = {'IND': np.abs(W_ref).mean(1), 'SAME': ref_same}
        qsess = sess[L]
        k = K                                                               # the only evaluated session
        cols = np.where(sess <= k)[0]
        Ck = len(cols)
        qm = qsess <= k
        Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
        base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
        n_q_sess = np.bincount(qs, minlength=k + 1).astype(float)
        sc = sess[cols]
        new_cols = sc == k
        nb = sc > 0
        sess_idx = [np.where(sc == jj)[0] for jj in range(k + 1)]
        grp = {}
        for n in slot_counts:
            final = sched[n]['final']
            s2g = session_groups(final, K + 1)
            gid = s2g[sc]
            grp[n] = dict(final=final, s2g=s2g, gid=gid, n_groups=len(final),
                          idx=[np.where(gid == gi)[0] for gi in range(len(final))])
        cache, used = {}, {n: set() for n in slot_counts}
        for j, dt in enumerate(dts):
            t_eval = write_times[k] + dt
            z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
            W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
            Y_S = Qk @ W_S.T
            abs_S = np.abs(W_S).mean(1)
            zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
            absc_S = np.abs(arr.weights_at(cols, t_eval - t_write[cols], zc)).mean(1)
            W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
            Y_H = Y_S.copy()
            if nb.any():
                Y_H[:, nb] = Qk @ W_H[nb].T
            abs_H = np.abs(W_H).mean(1)
            absc_H = absc_S.copy()
            if nb.any():
                absc_H[nb] = np.abs(arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]), zc[:, nb])).mean(1)
            abs_clk = {}
            for n in slot_counts:
                a_n = np.empty(Ck)
                for gi, (first, last) in enumerate(grp[n]['final']):
                    idx = grp[n]['idx'][gi]
                    if first == last:                                   # never merged: the clock read of S2r1.2_p0
                        key_m, age_cal = es.clock_index(t_eval - write_times[first], CLOCK_RATIO, CLOCK_PHASE)
                        key = ('s', first, key_m)
                        if key not in cache:
                            cj = cols[sess_idx[first]]
                            zl = fs.rng_for(seed, e36s.CLOCK_STREAM, first, key_m).standard_normal((2, len(cj), d))
                            cache[key] = np.abs(arr.weights_at(cj, np.full(len(cj), age_cal), zl)).mean(1)
                    else:                                               # merged: clock of the youngest member, or the merge read
                        key_m, age_cal = es.clock_index(t_eval - write_times[last], CLOCK_RATIO, CLOCK_PHASE)
                        t_cal = write_times[last] + age_cal
                        k_form = sched[n]['formed_at'][(first, last)]
                        if t_cal >= write_times[k_form]:
                            key, stream, wa, wb = ('c', n, last, key_m), STREAM_MERGED_CLOCK, key_m, 1000 * n + last
                        else:
                            t_cal = write_times[k_form]
                            key, stream, wa, wb = ('f', n, k_form), STREAM_MERGE_CAL, k_form, n
                        if key not in cache:
                            cg = cols[idx]
                            zm = fs.rng_for(seed, stream, wa, wb).standard_normal((2, len(cg), d))
                            cache[key] = np.abs(arr.weights_at(cg, t_cal - t_write[cg], zm)).mean(1)
                        used[n].add(key)
                    a_n[idx] = cache[key]
                abs_clk[n] = a_n
            for ri_m, rm in enumerate(READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = ({'S': abs_S, 'H': abs_H} if rm == 'SAME' else {'S': absc_S, 'H': absc_H})
                for pi, (tim, scen, n) in enumerate(specs):
                    GRm = {'session': (grp[n]['gid'], grp[n]['n_groups'])}
                    Y = Y_S if scen == 'S' else Y_H
                    g = es.gain_of('session', ref, abs_clk[n] if tim == 'clock' else ro_eval[scen], GRm)
                    Yg = Y * g
                    pr = Yg.argmax(1)
                    ok = pr == Lk
                    sp = sc[pr]
                    res['acc_base'][si, ri_m, pi, j] = ok[base_q].mean()
                    res['acc_all'][si, ri_m, pi, j] = ok.mean()
                    res['acc_sess'][si, ri_m, pi, j, :k + 1] = np.bincount(qs, weights=ok, minlength=k + 1) / n_q_sess
                    res['acc_novel'][si, ri_m, pi, j] = ok[novel_q].mean()
                    into_new = new_cols[pr]
                    res['capture'][si, ri_m, pi, j] = into_new[base_q].mean()
                    res['old_to_new'][si, ri_m, pi, j] = into_new[old_q].mean()
                    res['to_younger'][si, ri_m, pi, j] = (sp > qs)[old_q].mean()
            ref_i = REF['IND'][cols]
            g_own = fs._group_factor(ref_i, absc_S, sc, k + 1)
            for ni, n in enumerate(slot_counts):
                gid, ng, s2g = grp[n]['gid'], grp[n]['n_groups'], grp[n]['s2g']
                res['merge_gain_error_eval'][si, ni, j] = fs._group_factor(ref_i, absc_S, gid, ng)[s2g] / g_own - 1.0
                res['merge_gain_error_clock'][si, ni, j] = fs._group_factor(ref_i, abs_clk[n], gid, ng)[s2g] / g_own - 1.0
        for ni, n in enumerate(slot_counts):
            res['merged_reads'][si, ni] = len(used[n])
        # the whole schedule without read noise: the groups in use after every write, 7 offsets after it
        z0 = np.zeros((2, C, d))
        r60 = np.abs(arr.weights_at(np.arange(C), np.full(C, CAL_DELAY), z0)).mean(1)
        for kk in range(K + 1):
            ck = np.where(sess <= kk)[0]
            sk = sess[ck]
            for j, dt in enumerate(dts):
                t = write_times[kk] + dt
                rt = np.abs(arr.weights_at(ck, t - t_write[ck], z0[:, :len(ck)])).mean(1)
                rt_h = np.abs(arr.weights_at(ck, np.full(len(ck), t - write_times[0]), z0[:, :len(ck)])).mean(1)
                g_s = fs._group_factor(r60[ck], rt, sk, kk + 1)
                g_s_h = fs._group_factor(r60[ck], rt_h, sk, kk + 1)
                if kk == K:
                    res['drift_factor_nf'][si, j] = 1.0 / g_s
                for ni, n in enumerate(slot_counts):
                    groups = sched[n]['groups_after'][kk]
                    s2g = session_groups(groups, kk + 1)
                    g_g = fs._group_factor(r60[ck], rt, s2g[sk], len(groups))
                    g_g_h = fs._group_factor(r60[ck], rt_h, s2g[sk], len(groups))
                    res['merge_gain_error_nf'][si, ni, kk, j, :kk + 1] = g_g[s2g] / g_s - 1.0
                    res['merge_gain_error_nf_h'][si, ni, kk, j, :kk + 1] = g_g_h[s2g] / g_s_h - 1.0
        if log is not None:
            log(f'  seed {seed}: done')
    return res, names, sched


def combine(res_a, names_a, res_b, names_b):
    """One result dict with the policies of both runs (same seeds, offsets and sessions)."""
    out = {m: np.concatenate([res_a[m], res_b[m]], axis=2) for m in KEYS}
    return out, list(names_a) + list(names_b)


# ---------------------------------------------------------------- regression (published numbers, bit for bit)
def regression_c41(task, model, seeds, wt, dts, ref_dir, fhash, dep, cfg3):
    """R1: e36_sim.simulate_last36 on the 41-session condition = E3 part S, grid point c1 (9 closed-loop policies)."""
    t0 = time.time()
    dec = e3sim.load_json(os.path.join(ref_dir, 'E3_decision_cifar100.json'))
    file_seeds = dec.get('seeds', cfg3['common']['seeds'])
    ok_meta = bool(dec.get('config_sha256') == dep['e3_config_sha256'] and dec.get('features_sha256') == fhash
                   and dec.get('validity', {}).get('verdicts_allowed') is True and list(file_seeds) == list(seeds))
    r = e36s.simulate_last36(task, model, seeds, wt, dts, R1_POLICIES)
    bad, n = [], 0
    with np.load(os.path.join(ref_dir, 'e3_cifar100_S.npz')) as z:
        for m in KEYS + ['gain_group']:
            b = z[f'c1_{m}'] if m == 'gain_group' else z[f'c1_{m}'][:, :, :len(R1_POLICIES)]
            n += b.size
            if r[m].shape != b.shape or not np.array_equal(r[m], b, equal_nan=True):
                bad.append(m)
    return dict(ok=bool(ok_meta and not bad), file_matches=ok_meta, mismatching=bad, values=int(n), seconds=round(time.time() - t0, 1))


def regression_std9(task, model, seeds, wt, dts, ref_dir, dataset, rep, mod, fhash, dep, gain_dir=None):
    """R2: e36_sim.simulate_last36 on the standard split at the last session (10 policies). The 6 metrics and the
    per-session accuracy must equal the published E2 file in ref_dir, and gain_group the file of the same E2 plan, features
    and seeds in gain_dir (default ref_dir): the published files were written on another platform (Windows, numpy 2.0.1),
    where the continuous gain_group differs in the last bits (the accuracies do not), and the Linux rerun of E2 in
    results_linux holds it bit for bit. The largest relative difference to the gain_group of ref_dir is reported."""
    t0 = time.time()
    K = len(wt) - 1
    r = e36s.simulate_last36(task, model, seeds, wt, dts, R2_POLICIES)
    bad, n, ok_meta, rel = [], 0, True, None

    def meta_ok(z):
        meta = json.loads(str(z['meta_json']))
        names2 = [p[0] if isinstance(p, list) else p for p in meta['policies']]
        return names2, bool(meta.get('config_sha256') == dep['e2_config_sha256'] and meta.get('features_sha256') == fhash
                            and list(meta.get('seeds', [])) == list(seeds) and all(p in names2 for p in R2_POLICIES))
    with np.load(os.path.join(ref_dir, f'e2_{dataset}_{rep}_{mod}.npz')) as z:
        names2, ok = meta_ok(z)
        ok_meta = ok_meta and ok
        if ok:
            for m in KEYS:
                for p in R2_POLICIES:
                    b = z[m][:, :, names2.index(p), K]
                    n += b.size
                    if r[m][:, :, R2_POLICIES.index(p)].shape != b.shape or not np.array_equal(r[m][:, :, R2_POLICIES.index(p)], b, equal_nan=True):
                        bad.append(f'{m}/{p}')
            b = z['gain_group'][:, K]
            if b.shape == r['gain_group'].shape:
                rel = float(np.nanmax(np.abs(r['gain_group'] / b - 1.0)))
    with np.load(os.path.join(gain_dir or ref_dir, f'e2_{dataset}_{rep}_{mod}.npz')) as z:
        _, ok = meta_ok(z)
        ok_meta = ok_meta and ok
        if ok:
            b = z['gain_group'][:, K]
            n += b.size
            if r['gain_group'].shape != b.shape or not np.array_equal(r['gain_group'], b, equal_nan=True):
                bad.append('gain_group')
    return dict(ok=bool(ok_meta and not bad), file_matches=ok_meta, mismatching=bad, values=int(n), seconds=round(time.time() - t0, 1),
                gain_group_largest_relative_difference_to_ref_dir=rel)


def identity_r3(res_ref, res_m, names_m, n_all):
    """R3: with as many slots as sessions the merged policies equal the references bit for bit, every gain error of
    merging is 0, and the held gain error equals the clock_gain_error of e36_sim."""
    bad = []
    for pfx, base in REF_OF.items():
        a = names_m.index(f'{pfx}{n_all}')
        b = REF_POLICIES.index(base)
        bad += [f'{pfx}{n_all}/{m}' for m in KEYS if not np.array_equal(res_m[m][:, :, a], res_ref[m][:, :, b], equal_nan=True)]
    ni = res_m['merge_gain_error_eval'].shape[1] - 1                    # n_all is the last slot count
    nf = [res_m[k][:, ni] for k in ('merge_gain_error_nf', 'merge_gain_error_nf_h')]
    if not (np.all(res_m['merge_gain_error_eval'][:, ni] == 0.0) and all(np.all(x[~np.isnan(x)] == 0.0) for x in nf)):
        bad.append('gain error of merging is not 0 without merging')
    if not np.array_equal(res_m['merge_gain_error_clock'][:, ni], res_ref['clock_gain_error'], equal_nan=True):
        bad.append('held gain error differs from the clock_gain_error of e36_sim')
    return bad


# ---------------------------------------------------------------- statistics and descriptions
def paired_n(d, cfg3):
    """Mean, SE, 90 % and 95 % intervals of a paired difference over the devices (pp). For 10 devices I use
    e2_rules.paired with the quantiles of e3_config.json, as every earlier experiment; for another number n of devices
    the same expression with the t quantiles of this plan for n - 1 degrees of freedom (cfg3['plan_t_quantiles'], added
    by main). Every value must be finite."""
    d = np.asarray(d, dtype=float)
    if not np.all(np.isfinite(d)):
        raise SystemExit('a difference is not finite: stop')
    n = len(d)
    if n == 10:
        return er.paired(d, cfg3)
    q = cfg3.get('plan_t_quantiles', {}).get(str(n - 1))
    if q is None:
        raise SystemExit(f'the plan has no t quantile for {n} devices: stop')
    mean, se = float(d.mean()), float(d.std(ddof=1) / np.sqrt(n))
    t90, t95 = float(q['0.95']), float(q['0.975'])
    return dict(mean=mean, se=se, lo90=mean - t90 * se, hi90=mean + t90 * se, lo95=mean - t95 * se, hi95=mean + t95 * se, n=n)


def stat(d, cfg3):
    """paired_n rounded to 4 decimals (as e36_simulation.stat for 10 devices)."""
    st = paired_n(d, cfg3)
    return {k: round(float(st[k]), 4) for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}


def q1_block(res, names, cfg3, a, b, dn):
    """The 28 tests of the E2 Q1 form for a - b (IND): e3_rules.q1_block for 10 devices; for another number of devices
    the same block (same fields) with paired_n."""
    if res[r3.Q1_METRICS[0]].shape[0] == 10:
        return r3.q1_block(res, names, cfg3, a, b, dn)
    m = r3.margin(cfg3)
    tests = []
    for metric in r3.Q1_METRICS:
        D = r3.diff(res, names, a, res, names, b, metric, 'IND')
        for j, name in enumerate(dn):
            st = paired_n(D[:, j], cfg3)
            tests.append(dict(metric=metric, offset=name, equivalent=er.equivalent(st, m), **st))
    failing = [t for t in tests if not t['equivalent']]
    top = max(tests, key=lambda t: abs(t['mean']))
    return dict(contrast=f'{a} - {b}', read_model='IND', verdict='EQUIVALENT' if not failing else 'NOT EQUIVALENT',
                reading=None if not failing else er.classify_failures(failing, m),
                r_max=float(abs(top['mean'])), r_max_test=f"{top['metric']} {top['offset']}",
                r_max_ci_excludes_0=bool(top['lo90'] > 0 or top['hi90'] < 0), n_failing=len(failing), tests=tests, failing=failing)


def newest(res, names, pol, k_last=1, n_img=None, rm=0):
    """Accuracy (fraction) on the test images of the last k_last sessions together: the per-session accuracies weighted
    by their numbers of test images n_img (k_last = 1: the newest session, as acc_sess[..., -1])."""
    acc = res['acc_sess'][:, rm, names.index(pol)]                        # (seeds, offsets, sessions)
    if k_last == 1:
        return acc[..., -1]
    w = np.asarray(n_img, dtype=float)[-k_last:]
    return (acc[..., -k_last:] * w).sum(-1) / w.sum()


def inside(st, m):
    return bool(st['lo90'] > -m and st['hi90'] < m)


def largest_named(ivs):
    """((largest |mean|, its name, its signed mean), (farthest 90 % bound from 0, its name, that bound with its sign, the
    signed mean of its interval)) over the named intervals ivs [(name, interval)]. I compare the values at the 4 decimals
    that are reported, and at a tie I name the first interval in the order of ivs (the 28 tests, then the newest
    sessions), so that a tie hidden by rounding does not pick a name; of the two bounds of one interval I take the lower
    one when both lie equally far from 0."""
    top_name, top_s = max(ivs, key=lambda x: round(abs(x[1]['mean']), 4))
    far_name, far_s = max(ivs, key=lambda x: round(max(abs(x[1]['lo90']), abs(x[1]['hi90'])), 4))
    far_b = far_s['lo90'] if abs(far_s['lo90']) >= abs(far_s['hi90']) else far_s['hi90']
    return (abs(top_s['mean']), top_name, top_s['mean']), (abs(far_b), far_name, far_b, far_s['mean'])


def largest_outside(ivs, m):
    """The interval with the largest |mean| among the named intervals ivs that lie entirely outside +-m (the first in the
    order of ivs at a tie of the 4 reported decimals): its name, signed mean and 90 % bounds; None if none lies outside.
    This is the interval a NOT ADEQUATE sentence names: the interval with the farthest bound can cross the margin."""
    out = [(n, s) for n, s in ivs if outside(s, m)]
    if not out:
        return None
    name, s = max(out, key=lambda x: round(abs(x[1]['mean']), 4))
    return dict(at=name, mean=round(float(s['mean']), 4), lo90=round(float(s['lo90']), 4), hi90=round(float(s['hi90']), 4))


def check_plan_statistics(cfg, cfg3):
    """The statistics of the plan against e3_config.json: the t quantiles for 10 devices and the margin; else stop."""
    if {k: float(v) for k, v in cfg['statistics']['t_quantiles']['9'].items()} != {k: float(v) for k, v in cfg3['rules']['t_quantiles_df9'].items()}:
        raise SystemExit('the t quantiles of the plan for 10 devices are not those of e3_config.json: stop')
    if not float(cfg['statistics']['margin_pp']) == float(cfg3['rules']['equivalence_margin_pp']) == float(r3.margin(cfg3)):
        raise SystemExit('the margin of the plan is not that of e3_config.json: stop')


def seed_ranges(seeds):
    """'350-359, 400-419 (30 devices)': the runs of consecutive seeds, in the order given, and their number."""
    runs, start = [], 0
    for i in range(1, len(seeds) + 1):
        if i == len(seeds) or seeds[i] != seeds[i - 1] + 1:
            runs.append(f'{seeds[start]}-{seeds[i - 1]}' if i - 1 > start else f'{seeds[start]}')
            start = i
    return ', '.join(runs) + f' ({len(seeds)} devices)'


def outside(st, m):
    """the 90 % interval lies entirely outside +-m, on either side (as E7)"""
    return bool(st['hi90'] < -m or st['lo90'] > m)


def label_of(intervals, m):
    """ADEQUATE: every interval inside +-m; NOT ADEQUATE: some interval entirely outside +-m; NOT SHOWN otherwise."""
    if all(inside(s, m) for s in intervals):
        return 'ADEQUATE'
    return 'NOT ADEQUATE' if any(outside(s, m) for s in intervals) else 'NOT SHOWN'


def adequacy(res, names, cfg3, a, b, dn, k_last, n_img):
    """The pre-specified reading of a merged policy a against its reference b without merging (IND): the 28 tests of the
    E2 Q1 form and the newest-session difference (the last k_last sessions together) at the 7 offsets, 35 intervals,
    labelled by label_of, with the size: counts inside and entirely outside, the largest |mean| and the 90 % bound
    farthest from 0 (each with its interval and its sign; the bound with the mean of its interval) and, among the
    intervals entirely outside, the one with the largest |mean| (outside_largest; None if none)."""
    m = cfg3['rules']['equivalence_margin_pp']
    blk = q1_block(res, names, cfg3, a, b, dn)
    nw = [paired_n((newest(res, names, a, k_last, n_img) - newest(res, names, b, k_last, n_img))[:, j] * 100, cfg3) for j in range(len(dn))]
    ivs = [(f"{t['metric']} {t['offset']}", t) for t in blk['tests']] + [(f'newest {dn[j]}', s) for j, s in enumerate(nw)]
    top, far = largest_named(ivs)
    return dict(contrast=f'{a} - {b}', label=label_of([s for _, s in ivs], m), intervals=len(ivs),
                inside=int(sum(inside(s, m) for _, s in ivs)), entirely_outside=int(sum(outside(s, m) for _, s in ivs)),
                tests_inside=int(sum(inside(t, m) for t in blk['tests'])), newest_inside=int(sum(inside(s, m) for s in nw)), newest_sessions=int(k_last),
                largest_abs_mean=round(top[0], 4), largest_abs_mean_at=top[1], largest_abs_mean_signed=round(float(top[2]), 4),
                farthest_bound=round(far[0], 4), farthest_bound_at=far[1], farthest_bound_signed=round(float(far[2]), 4),
                farthest_bound_interval_mean=round(float(far[3]), 4), outside_largest=largest_outside(ivs, m),
                r_max_28=round(blk['r_max'], 4), r_max_28_test=blk['r_max_test'], reading=blk['reading'],
                tests=[dict(metric=t['metric'], offset=t['offset'], **{x: round(float(t[x]), 4) for x in ('mean', 'se', 'lo90', 'hi90')}) for t in blk['tests']],
                newest=[{x: round(float(s[x]), 4) for x in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')} for s in nw])


def cost(res, names, cfg3, a, b, dn, k_last=1, n_img=None):
    """Paired differences a - b (pp, IND) at the 7 offsets: all-class and base accuracy, the newest-session accuracy of
    the label (the last k_last sessions together) and the accuracy of the single newest session."""
    out = {}
    for mname in ('acc_all', 'acc_base', 'newest', 'newest_single'):
        if mname == 'newest':
            D = newest(res, names, a, k_last, n_img) - newest(res, names, b, k_last, n_img)
        elif mname == 'newest_single':
            D = newest(res, names, a) - newest(res, names, b)
        else:
            D = res[mname][:, 0, names.index(a)] - res[mname][:, 0, names.index(b)]
        out[mname] = [stat(D[:, j] * 100, cfg3) for j in range(len(dn))]
    return out


def control(res, names, cfg3, a, b, dn):
    blk = q1_block(res, names, cfg3, a, b, dn)
    return dict(contrast=f'{a} - {b}', tests_inside=28 - blk['n_failing'], r_max=round(blk['r_max'], 4), r_max_test=blk['r_max_test'],
                reading=blk['reading'])


def fit_mu(drift_factor, write_times, dts, t0):
    """mu_eff by least squares through the origin of ln B on ln((a_0 + t0) / (a_s + t0)), B = drift factor of session s /
    that of the base session (mean over the devices), sessions 1..K, 7 offsets after the last write (as E2 rule R2)."""
    K = len(write_times) - 1
    B = (drift_factor[:, :, 1:] / drift_factor[:, :, :1]).mean(0)       # (offsets, K)
    X = np.array([[math.log((write_times[K] + dt - write_times[0] + t0) / (write_times[K] + dt - write_times[s] + t0))
                   for s in range(1, K + 1)] for dt in dts])
    Y = np.log(B)
    return float((X * Y).sum() / (X * X).sum())


def schedule_info(write_times, sched, dts, mu, t0, n_cols):
    """The groups after the last write, the merges and the Eq. (4) errors of the schedule (design only)."""
    K = len(write_times) - 1
    ev = sched['events']
    worst = max(ev, key=lambda e: e[3]) if ev else None
    pred_last, bound_last, pred_hist = [], [], 0.0
    for kk in range(K + 1):
        for dt in dts:
            e, bd = eq4_errors(write_times, sched['groups_after'][kk], write_times[kk] + dt, n_cols[:kk + 1], mu, t0)
            pred_hist = max(pred_hist, float(np.abs(e).max()))
            if kk == K:
                pred_last.append(round(float(np.abs(e).max()) * 100, 4))
                bound_last.append(round(float(bd.max()) * 100, 4))
    return dict(final_groups=[list(g) for g in sched['final']], merges=len(ev),
                worst_merge=None if worst is None else dict(at_write=worst[0], group=[worst[1], worst[2]], span=round(worst[3], 6),
                                                              bound_pct=round((((write_times[worst[0]] - write_times[worst[1]] + t0) /
                                                                                (write_times[worst[0]] - write_times[worst[2]] + t0)) ** mu - 1) * 100, 4)),
                eq4_after_last_write_pct=pred_last, eq4_bound_after_last_write_pct=bound_last,
                eq4_largest_over_schedule_pct=round(pred_hist * 100, 4))


def _largest(e, K, dn):
    """|e| in % of (seeds, writes, offsets, sessions): largest over the sessions; mean and largest over the devices."""
    per_dev = np.nanmax(np.abs(e) * 100, axis=3)                          # (seeds, writes, offsets)
    mean_dev = per_dev.mean(0)
    kk, jj = np.unravel_index(int(np.argmax(mean_dev)), mean_dev.shape)
    return dict(after_last_write=dict(mean_over_devices=[round(float(v), 4) for v in mean_dev[K]],
                                      largest_over_devices=[round(float(v), 4) for v in per_dev[:, K].max(0)]),
                whole_schedule=dict(mean_over_devices=round(float(mean_dev.max()), 4), at=f'write {int(kk)}, {dn[int(jj)]}',
                                    largest_over_devices=round(float(per_dev.max()), 4)))


def gain_error_info(res_m, ni, K, dn):
    """Simulated gain errors of merging (%) for slot count index ni (largest over the sessions): without read noise in
    the staggered array, in the simultaneous array with the same groups, and their ratio (the part due to the ages);
    measured with the calibration read at the evaluation (IND): fresh merged gain, held merged gain on the clock."""
    e_s, e_h = res_m['merge_gain_error_nf'][:, ni], res_m['merge_gain_error_nf_h'][:, ni]
    ev = np.nanmax(np.abs(res_m['merge_gain_error_eval'][:, ni]) * 100, axis=2)      # (seeds, offsets)
    ck = np.nanmax(np.abs(res_m['merge_gain_error_clock'][:, ni]) * 100, axis=2)
    return dict(noise_free=_largest(e_s, K, dn), noise_free_simultaneous=_largest(e_h, K, dn),
                noise_free_age_part=_largest((1.0 + e_s) / (1.0 + e_h) - 1.0, K, dn),
                measured_fresh=dict(mean_over_devices=[round(float(v), 4) for v in ev.mean(0)], largest=round(float(ev.max()), 4)),
                measured_held=dict(mean_over_devices=[round(float(v), 4) for v in ck.mean(0)], largest=round(float(ck.max()), 4)))


def describe(res, names, res_ref, res_m, sched, cond, wt, dts, dn, slots, cfg, cfg3, model, mu_pub):
    K = len(wt) - 1
    n_cols = np.bincount(cond['sess'], minlength=K + 1)
    k_last, n_img = cond['k_last'], cond['n_img']
    j_dec = dts.index(float(cfg['common']['decision_offset_s']))
    mu_fit = fit_mu(res_m['drift_factor_nf'], wt, dts, model.t_0)
    out = dict(software_pct=[round(float(v), 3) for v in res_ref['acc_nodrift'].mean(0) * 100],
               n_clipped=[int(v) for v in res_ref['n_clipped']],
               s0_s1_mismatch=int(res_ref['s0_s1_pred_mismatch'].sum()),
               bias_H_minus_S1_base=[stat((res['acc_base'][:, 0, names.index('H'), j] - res['acc_base'][:, 0, names.index('S1'), j]) * 100, cfg3) for j in range(len(dn))],
               no_merging=dict(S2_Hs=control(res, names, cfg3, 'S2', 'Hs', dn), clock_Hs=control(res, names, cfg3, 'S2r1.2_p0', 'Hs', dn),
                               held_clock_gain_error_pct=dict(mean_abs=round(float(np.nanmean(np.abs(res_ref['clock_gain_error']))) * 100, 4),
                                                              largest=round(float(np.nanmax(np.abs(res_ref['clock_gain_error']))) * 100, 4))),
               mu_eff_fit=round(mu_fit, 5), mu_eff_published=mu_pub, t0=model.t_0)
    mus = [('fit', mu_fit)] + ([('published', mu_pub)] if mu_pub is not None else [])
    out['slots_needed_eps_1pct'] = {name: slots_needed(wt, cfg['slot_formula']['eps'], mu, model.t_0) for name, mu in mus}
    out['slots'] = {}
    for ni, n in enumerate(slots):
        a_p, a_s, c_h = f'S2_m{n}', f'S2r1.2_p0_m{n}', f'Hs_m{n}'          # primary: gains at the evaluation; secondary: clock
        out['slots'][str(n)] = dict(
            schedule={name: schedule_info(wt, sched[n], dts, mu, model.t_0, n_cols) for name, mu in mus},
            gain_error_pct=gain_error_info(res_m, ni, K, dn),
            primary=adequacy(res, names, cfg3, a_p, 'S2', dn, k_last, n_img),
            secondary=adequacy(res, names, cfg3, a_s, 'S2r1.2_p0', dn, k_last, n_img),
            cost_primary=cost(res, names, cfg3, a_p, 'S2', dn, k_last, n_img),
            cost_secondary=cost(res, names, cfg3, a_s, 'S2r1.2_p0', dn, k_last, n_img),
            against_control=dict(primary=control(res, names, cfg3, a_p, c_h, dn), secondary=control(res, names, cfg3, a_s, c_h, dn)),
            grouping_only=dict(q1=control(res, names, cfg3, c_h, 'Hs', dn), cost=cost(res, names, cfg3, c_h, 'Hs', dn, k_last, n_img)),
            merged_reads=[int(v) for v in res_m['merged_reads'][:, ni]])
    out['decision_offset'] = dn[j_dec]
    out['newest_sessions_for_label'] = int(k_last)
    out['test_images_newest_for_label'] = int(np.asarray(n_img)[-k_last:].sum())
    return out


def text_block(title, d, dn, j):
    L = [title, f"  software (no PCM): base {d['software_pct'][0]:.2f}, novel {d['software_pct'][1]:.2f}, all {d['software_pct'][2]:.2f} %"]
    b = d['bias_H_minus_S1_base'][j]
    L.append(f"  H - S1 base accuracy at {dn[j]}: {b['mean']:+.2f} [{b['lo95']:+.2f}, {b['hi95']:+.2f}] pp")
    nm = d['no_merging']
    L.append(f"  no merging: S2 - Hs {nm['S2_Hs']['tests_inside']} of 28 inside +-1 pp (largest |mean| {nm['S2_Hs']['r_max']:.2f}); "
             f"S2r1.2_p0 - Hs {nm['clock_Hs']['tests_inside']} of 28 (largest |mean| {nm['clock_Hs']['r_max']:.2f}); "
             f"held clock gain error mean {nm['held_clock_gain_error_pct']['mean_abs']:.2f} %, largest {nm['held_clock_gain_error_pct']['largest']:.2f} %")
    pub = f", published {d['mu_eff_published']}" if d['mu_eff_published'] is not None else ''
    sn = ', '.join(f"{k} mu: formula {v['formula']}, cover {v['cover']}, rule {v['rule']}" for k, v in d['slots_needed_eps_1pct'].items())
    L.append(f"  mu_eff fitted to the noise-free gains of this run {d['mu_eff_fit']:.4f}{pub}; slots for a merging error within 1 % by Eq. (4): {sn}")
    for n, s in d['slots'].items():
        sch = s['schedule']['fit']
        wm = sch['worst_merge']
        L.append(f"  {n} slots: groups {' '.join(f'{a}-{b}' if a != b else f'{a}' for a, b in sch['final_groups'])}; {sch['merges']} merges"
                 + (f", widest at write {wm['at_write']} (sessions {wm['group'][0]}-{wm['group'][1]}, span {wm['span']:.3f}, Eq. (4) bound {wm['bound_pct']:.2f} %)" if wm else ''))
        ge = s['gain_error_pct']

        def nfx(x):
            return (f"{x['after_last_write']['mean_over_devices'][j]:.3f} | {x['after_last_write']['largest_over_devices'][j]:.3f} at {dn[j]} after the last write, "
                    f"{x['whole_schedule']['mean_over_devices']:.3f} ({x['whole_schedule']['at']}) | {x['whole_schedule']['largest_over_devices']:.3f} over the schedule")
        L.append(f"    gain error of merging without read noise, largest over the sessions (mean | largest over devices, %): staggered {nfx(ge['noise_free'])}; "
                 f"age part {nfx(ge['noise_free_age_part'])}; simultaneous write, same groups {nfx(ge['noise_free_simultaneous'])}")
        L.append(f"    Eq. (4) with this mu (column-weighted): {sch['eq4_after_last_write_pct'][j]:.3f} % at {dn[j]} after the last write, "
                 f"{sch['eq4_largest_over_schedule_pct']:.3f} % over the schedule; measured (IND) at {dn[j]}: fresh merged gain "
                 f"{ge['measured_fresh']['mean_over_devices'][j]:.3f} %, held merged gain {ge['measured_held']['mean_over_devices'][j]:.3f} % (mean over devices)")
        for key, nm_ in (('primary', 'primary, gains measured at the evaluation'), ('secondary', 'secondary, per-session clock')):
            a = s[key]
            c = s['cost_' + key]
            nwl = 'newest-session' if a['newest_sessions'] == 1 else f"newest-{a['newest_sessions']}-sessions"
            L.append(f"    {nm_}: {a['contrast']}: {a['inside']} of {a['intervals']} intervals inside +-1 pp, {a['entirely_outside']} entirely outside "
                     f"({a['tests_inside']} of 28 tests, {a['newest_inside']} of 7 {nwl} inside) -> {a['label']} (largest |mean| {a['largest_abs_mean_signed']:+.4f} pp, "
                     f"{a['largest_abs_mean_at']}; farthest 90 % bound {a['farthest_bound_signed']:+.4f} pp, {a['farthest_bound_at']} (mean {a['farthest_bound_interval_mean']:+.4f})"
                     + (f"; entirely outside, largest |mean| {a['outside_largest']['mean']:+.4f} [{a['outside_largest']['lo90']:+.4f}, {a['outside_largest']['hi90']:+.4f}] pp, "
                        f"{a['outside_largest']['at']}" if a['outside_largest'] else '') + "); "
                     f"at {dn[j]}: all {c['acc_all'][j]['mean']:+.2f} [{c['acc_all'][j]['lo95']:+.2f}, {c['acc_all'][j]['hi95']:+.2f}], "
                     f"base {c['acc_base'][j]['mean']:+.2f}, {nwl} {c['newest'][j]['mean']:+.2f}, newest session alone {c['newest_single'][j]['mean']:+.2f} pp")
            ac = s['against_control'][key]
            L.append(f"      against the simultaneous write with the same groups: {ac['contrast']}: {ac['tests_inside']} of 28 inside +-1 pp "
                     f"(largest |mean| {ac['r_max']:.2f} pp, {ac['r_max_test']})")
        go = s['grouping_only']
        L.append(f"    grouping alone (simultaneous write): {go['q1']['contrast']}: {go['q1']['tests_inside']} of 28 inside +-1 pp "
                 f"(largest |mean| {go['q1']['r_max']:.2f} pp, {go['q1']['r_max_test']}); all-class at {dn[j]} {go['cost']['acc_all'][j]['mean']:+.2f} pp")
    return '\n'.join(L)


# ---------------------------------------------------------------- statements
def statements(runs, cfg, dataset):
    """Labels of every cell and the statements of the plan (primary contrast: gains measured at the evaluation)."""
    S = cfg['statements']
    cells = {rid: {n: r['slots'][n]['primary']['label'] for n in r['slots']} for rid, r in runs.items()}
    cells2 = {rid: {n: r['slots'][n]['secondary']['label'] for n in r['slots']} for rid, r in runs.items()}
    prim = S['primary_cell']
    out = dict(cells=cells, cells_secondary=cells2)
    rid = f"{prim['condition']}_{prim['representation']}_{prim['device_model']}"
    if dataset == prim['dataset'] and rid in runs:
        sl = runs[rid]['slots'][str(prim['slots'])]
        out['primary_cell'] = dict(dataset=dataset, run=rid, slots=prim['slots'], label=sl['primary']['label'], secondary_label=sl['secondary']['label'],
                                   secondary_size=dict(inside=sl['secondary']['inside'], of=sl['secondary']['intervals'],
                                                       largest_abs_mean=sl['secondary']['largest_abs_mean'], at=sl['secondary']['largest_abs_mean_at'],
                                                       largest_abs_mean_signed=sl['secondary']['largest_abs_mean_signed']))
    by_n = {}
    for rid_, c in cells.items():
        for n, lab in c.items():
            by_n.setdefault(n, []).append(lab == 'ADEQUATE')
    out['every_cell_of_this_run'] = {n: bool(all(v)) for n, v in by_n.items()}
    return out


def combined(out_dir, cfg_hash, sfx):
    """The two data sets together, if both runs wrote their outputs under this plan."""
    labs, labs2 = {}, {}
    for ds in ('cifar100', 'mini_imagenet'):
        p = os.path.join(out_dir, f'E39_{ds}{sfx}.json')
        if not os.path.exists(p):
            return None
        rec = e3sim.load_json(p)
        if rec.get('config_sha256') != cfg_hash or not rec.get('valid'):
            return None
        labs[ds], labs2[ds] = rec['statements']['cells'], rec['statements']['cells_secondary']
    every, every2 = {}, {}
    for L, E in ((labs, every), (labs2, every2)):
        for ds, cells in L.items():
            for rid, c in cells.items():
                for n, lab in c.items():
                    E.setdefault(n, []).append(lab == 'ADEQUATE')
    return dict(datasets=list(labs), every_tested_cell={n: bool(all(v)) for n, v in every.items()},
                every_tested_cell_secondary={n: bool(all(v)) for n, v in every2.items()})


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--synthetic', default=None, help='code test only: folder with a synthetic feature file (uses the code-test device seeds)')
    ap.add_argument('--reference', default=None, help='code test only: folder with synthetic reference files for the regression checks')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e39_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e39_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"]}')
    dep = cfg['depends_on']
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    check_plan_statistics(cfg, cfg3)
    cfg3s = dict(cfg3, plan_t_quantiles=cfg['statistics']['t_quantiles'])      # the statistics of the plan's devices
    got = dict(e2_config_sha256=e3sim.canonical_sha256(e3sim.load_json(os.path.join(e3s.E2_DIR, 'e2_config.json'))),
               e3_config_sha256=e3sim.canonical_sha256(cfg3),
               e33_config_sha256=e3sim.canonical_sha256(e3sim.load_json(os.path.join(HERE, 'e33_config.json'))),
               e36_config_sha256=e3sim.canonical_sha256(e3sim.load_json(os.path.join(HERE, 'e36_config.json'))))
    if any(got[k] != dep[k] for k in got):
        raise SystemExit('e2/e3/e33/e36_config.json is not the frozen file named in e39_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e39_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    if not test and args.reference is not None:
        raise SystemExit('--reference is for code tests only: stop')
    if not test and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no run on the real features: stop')
    if not test and args.dataset not in cfg['datasets']:
        raise SystemExit(f'the plan has no run on {args.dataset}: stop')
    C = cfg['common']
    if (float(C['clock_ratio']), float(C['clock_phase'])) != (float(CLOCK_RATIO), float(CLOCK_PHASE)) or \
            [int(x) for x in C['streams_new']] != [STREAM_MERGE_CAL, STREAM_MERGED_CLOCK]:
        raise SystemExit('the constants of e39_simulation.py are not those of the plan: stop')
    feat = np.load(os.path.join(args.synthetic or os.path.join(e3s.E1_DIR, 'features'), f'features_{args.dataset}_cec.npz'))
    fhash = e33sim.arrays_sha256(feat)
    if test == (fhash == cfg['features_sha256'][args.dataset]):
        raise SystemExit('the real features need no --synthetic and a code test must not use them: stop')
    sfx = '_synthetic' if test else ''
    say(f'features: features_{args.dataset}_cec.npz | SHA-256 of arrays {fhash} | ' + ('SYNTHETIC: code test' if test else 'the published features'))
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    seeds_reg = [int(x) for x in (C['seeds_code_test'] if test else C['seeds_regression'])]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    j_dec = dts.index(float(C['decision_offset_s']))
    import e39_selftest
    quick = e39_selftest.quick_checks(C['device_params'])
    say(f'engine identity checks on synthetic tasks: {sum(ok for _, ok, _ in quick)} of {len(quick)} passed'
        + ''.join(f'\n  FAILED: {n} ({d})' for n, ok, d in quick if not ok))
    if not all(ok for _, ok, _ in quick):
        raise SystemExit('engine identity check failed: stop. No new number was written.')
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    if os.path.exists(os.path.join(out_dir, f'E39_{args.dataset}{sfx}.json')):
        raise SystemExit('this run has already written its results: it is not run again: stop')

    def model_of(name):
        return e3s.make_model(name, C['device_params'][name])

    base = {rep: e33s.build_task_general(feat, rep, 60, 5) for rep in sorted({s[0] for s in cfg['settings']})}
    conds = {}
    for cid, cc in cfg['conditions'].items():
        conds[cid] = {}
        for rep in base:
            task = base[rep] if cc['classes_per_session'] == 5 else e3s.regroup_sessions(base[rep], cc['classes_per_session'])
            conds[cid][rep] = task
        conds[cid]['wt'] = e3s.write_times_for(int(conds[cid][list(base)[0]]['sess'].max()), cc['interval_days'])
    # ---------------------------------------------------------------- regression R1, R2 (published numbers, bit for bit)
    record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, features_sha256=fhash, dataset=args.dataset, code_test=test,
                  seeds=seeds, seeds_regression=seeds_reg, engine_identity_checks=[dict(name=n, ok=bool(ok), detail=d) for n, ok, d in quick])
    reg = {}
    if not test or args.reference is not None:
        ref_e3 = args.reference or os.path.join(HERE, 'results')
        ref_e2 = args.reference or os.path.join(e3s.E2_DIR, 'results')
        ref_e2_gain = args.reference or os.path.join(e3s.E2_DIR, 'results_linux')
        if args.dataset == 'cifar100':
            reg['R1 c41 CL2N PCMLike'] = regression_c41(conds['c41']['CL2N'], model_of('PCMLike'), seeds_reg, conds['c41']['wt'], dts, ref_e3, fhash, dep, cfg3)
        for rep, mod, _ in cfg['settings']:
            reg[f'R2 std9 {rep} {mod}'] = regression_std9(conds['std9'][rep], model_of(mod), seeds_reg, conds['std9']['wt'], dts, ref_e2,
                                                          args.dataset, rep, mod, fhash, dep, gain_dir=ref_e2_gain)
        for k, v in reg.items():
            say(f"{k}: device seeds {seeds_reg[0]}-{seeds_reg[-1]}, {v['values']} values against the {'synthetic reference' if test else 'published'} file: "
                f"{'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'][:5]) + ('' if v['file_matches'] else ' (file of another plan, features or seeds)')} ({v['seconds']:.0f} s)")
        if not all(v['ok'] for v in reg.values()):
            raise SystemExit('regression check failed: stop. No new number was written.')
    else:
        say('regression checks skipped (code test without --reference)')
    record['regression'] = reg
    # ---------------------------------------------------------------- the runs (device seeds of the plan)
    runs, arrays, text = {}, {}, []
    mu_pub_all = cfg['slot_formula']['mu_eff_published']
    for cid, cc in cfg['conditions'].items():
        wt = conds[cid]['wt']
        K = len(wt) - 1
        slots = [int(n) for n in cc['slots']]
        for rep, mod, role in cfg['settings']:
            t0 = time.time()
            task = conds[cid][rep]
            model = model_of(mod)
            r_ref = e36s.simulate_last36(task, model, seeds, wt, dts, REF_POLICIES)
            r_m, names_m, sched = simulate_merged(task, model, seeds, wt, dts, slots + [K + 1])
            bad = identity_r3(r_ref, r_m, names_m, K + 1)
            if bad:
                raise SystemExit(f'R3 identity failed in {cid} {rep} {mod}: {bad[:5]}: stop. No new number was written.')
            keep = [p for p in names_m if _spec(p)[2] != K + 1]
            sel = [names_m.index(p) for p in keep]
            r_keep = {m: r_m[m][:, :, sel] for m in KEYS}
            res, names = combine(r_ref, REF_POLICIES, r_keep, keep)
            rid = f'{cid}_{rep}_{mod}'
            mu_pub = mu_pub_all.get(f'{args.dataset} {rep} {mod}')
            cond = dict(sess=task['sess'], k_last=int(cc['newest_sessions_for_label']),
                        n_img=np.bincount(task['sess'][task['L']], minlength=K + 1))
            runs[rid] = dict(condition=cid, what=cc['what'], representation=rep, device_model=mod, role=role, n_sessions=K + 1,
                             last_write_day=wt[-1] / DAY, **describe(res, names, r_ref, r_m, sched, cond, wt, dts, dn, slots, cfg, cfg3s, model, mu_pub))
            for m in KEYS:
                arrays[f'{rid}_{m}'] = res[m]
            for m in ('merge_gain_error_eval', 'merge_gain_error_clock', 'merge_gain_error_nf', 'merge_gain_error_nf_h', 'drift_factor_nf', 'merged_reads'):
                arrays[f'{rid}_{m}'] = r_m[m]
            for m in ('clock_gain_error', 'gain_group', 'acc_nodrift', 'n_clipped'):
                arrays[f'{rid}_{m}'] = r_ref[m]
            arrays[f'{rid}_policies'] = np.array(names)
            text.append(text_block(f'[{cid}] {cc["what"]} | {rep} + {mod} ({role})', runs[rid], dn, j_dec))
            say(f'{rid}: done, R3 identity passed ({time.time() - t0:.0f} s)')
    st = statements(runs, cfg, args.dataset)
    st['counts_as_statement'] = not test
    record.update(valid=True, runs=runs, statements=st, wall_time_s=round(time.time() - t_all, 1))
    os.makedirs(out_dir, exist_ok=True)
    np.savez_compressed(os.path.join(out_dir, f'e39_{args.dataset}_runs{sfx}.npz'), meta_json=json.dumps(e3sim.jsonable(dict(
        dataset=args.dataset, read_models=list(READ_MODELS), metrics=METRICS, dt_names=dn, seeds=seeds, config_sha256=cfg_hash,
        features_sha256=fhash, slot_counts={cid: cc['slots'] for cid, cc in cfg['conditions'].items()},
        keys='<condition>_<representation>_<model>_<array>; <...>_policies lists the policy axis of the metric arrays; merge_gain_error_* and '
             'merged_reads have the slot counts of the condition and then K + 1 (no merging, identity R3) on their second axis'))), **arrays)
    with open(os.path.join(out_dir, f'E39_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    head = [f'E3.9 {args.dataset}{" (SYNTHETIC FEATURES: code test, no statement)" if test else ""} | plan {cfg_hash}',
            f'Device seeds: {seed_ranges(seeds)}; intervals over the device seeds only; read model IND unless stated; '
            f"+-{float(cfg['statistics']['margin_pp']):g} pp margin, 90 % intervals.",
            'Regression: ' + ('; '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT'}" for k, v in reg.items()) if reg else 'skipped') +
            '; R3 identity (as many slots as sessions = no merging): passed in every run', '']
    lab = ['Labels (primary: gains measured at the evaluation, S2_m<n> - S2 | secondary: per-session clock, S2r1.2_p0_m<n> - S2r1.2_p0): ' + '; '.join(
        f'{rid}: ' + ', '.join(f"{n} slots {v} | {st['cells_secondary'][rid][n]}" for n, v in c.items()) for rid, c in st['cells'].items())]
    if 'primary_cell' in st:
        pc = st['primary_cell']
        lab.append(f"Primary cell ({pc['run']}, {pc['slots']} slots): {pc['label']}; secondary label {pc['secondary_label']} "
                   f"({pc['secondary_size']['inside']} of {pc['secondary_size']['of']} inside, largest |mean| {pc['secondary_size']['largest_abs_mean_signed']:+.4f} pp, "
                   f"{pc['secondary_size']['at']})")
    txt = '\n'.join(head) + '\n' + '\n\n'.join(text) + '\n\n' + '\n'.join(lab)
    comb = combined(out_dir, cfg_hash, sfx)
    if comb is not None:
        txt += '\nBoth data sets: ' + ', '.join(f"{n} slots adequate in every tested cell: {'yes' if v else 'no'} (secondary: "
                                                f"{'yes' if comb['every_tested_cell_secondary'][n] else 'no'})" for n, v in comb['every_tested_cell'].items())
        record['statements']['both_datasets'] = comb
        with open(os.path.join(out_dir, f'E39_{args.dataset}{sfx}.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E39_{args.dataset}{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.9 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, runs=runs, statements=st)


if __name__ == '__main__':
    main()
