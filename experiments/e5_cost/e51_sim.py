"""E5.1 engine (NumPy only): refresh schedules on top of read-time compensation, evaluated after every write.

A refresh reprograms columns that are already in the array, which restarts their time since programming. I model
it as policy F of the E2 engine models a rewrite: the column keeps its programmed conductances and drift
exponents and only its age restarts (no new programming error is drawn, and the class vector is assumed to be
available for rewriting). So the numbers show what restarting the age can buy at best, against its programming cost.

Schedules (which sessions are reprogrammed at the write of session k):
  none    never (the rule of the paper)
  age28   every session whose columns are 28 days old or older
  every4  all columns at every 4th write (k = 4, 8)
  every2  all columns at every 2nd write (k = 2, 4, 6, 8)
  base    the base session at every write
  full    all columns at every write
Compensations, applied to every schedule with the reads of the IND model (a separate calibration read at the
evaluation time; reference read 60 s after programming):
  S2   one gain per write session, mean |w| against the reference
  CNd  1 / L2 norm of every column
Controls: all columns written at day 0 with the same two compensations (Hs, HCNd), and for the schedule 'full'
also one global gain, which is policy F. Random streams are those of e2_sim.simulate, so after the last write
none/S2, none/CNd, Hs, HCNd and F equal the E3.6 run T bit for bit (checked by e51_simulation.py).
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E3_DIR = os.path.normpath(os.path.join(HERE, '..', 'e3_sens'))
if E3_DIR not in sys.path:
    sys.path.insert(0, E3_DIR)
import e3_sim as e3s                # noqa: E402  first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es                 # noqa: E402
import e32_sim as e32s              # noqa: E402
import fscil_sim as fs              # noqa: E402

SCHEDULES = ('none', 'age28', 'every4', 'every2', 'base', 'full')
ROWS = [(s, c) for s in SCHEDULES for c in ('S2', 'CNd')] + [('control', 'S2'), ('control', 'CNd'), ('full', 'global')]
METRICS = ('acc_all', 'acc_base', 'acc_novel', 'newest')
DAY = e3s.DAY


def last_programmed(schedule, k, write_times):
    """Write index at which each session 0..k was last programmed, after the write of session k."""
    lp = np.arange(k + 1)
    if schedule == 'none':
        return lp
    if schedule == 'full':
        return np.full(k + 1, k)
    if schedule in ('every2', 'every4'):
        kk = (k // int(schedule[5:])) * int(schedule[5:])
        if kk > 0:
            lp[:kk + 1] = np.maximum(lp[:kk + 1], kk)
        return lp
    if schedule == 'base':
        lp[0] = k
        return lp
    if schedule == 'age28':
        for kk in range(1, k + 1):                      # the rule is applied at every write in turn
            old = (write_times[kk] - np.asarray(write_times)[lp[:kk + 1]]) >= 28 * DAY
            lp[:kk + 1][old] = kk
        return lp
    raise ValueError(schedule)


def programmed_columns(schedule, write_times, n_cols):
    """Columns programmed in total up to and including each write k = 0..K (first writes and refreshes)."""
    K = len(write_times) - 1
    tot, out = 0, []
    for k in range(K + 1):
        if k == 0:
            tot += int(n_cols[0])
        else:
            prev, cur = last_programmed(schedule, k - 1, write_times), last_programmed(schedule, k, write_times)
            tot += int(n_cols[k]) + int(sum(n_cols[j] for j in range(k) if cur[j] != prev[j]))
        out.append(tot)
    return out


def simulate_refresh(task, model, seeds, write_times, dts, log=None):
    """res[metric][seed, row, k - 1, offset] for the rows of ROWS and the writes k = 1..K."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    res = {m: np.full((len(seeds), len(ROWS), K, len(dts)), np.nan) for m in METRICS}
    res['n_clipped'] = np.zeros(len(seeds), dtype=np.int64)
    qsess = sess[L]
    for si, seed in enumerate(seeds):
        arr, res['n_clipped'][si] = e3s.program(model, task, seed, None)
        W_ref = arr.weights_at(np.arange(C), np.full(C, es.CAL_DELAY),
                               fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref_all = np.abs(W_ref).mean(1)
        blocks = es.block_ids(sess)
        for k in range(1, K + 1):
            cols = np.where(sess <= k)[0]
            sc = sess[cols]
            qm = qsess <= k
            Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
            GR = es.groupings(sc, k, blocks[cols])
            ref = ref_all[cols]
            for j, dt in enumerate(dts):
                t_eval = wt[k] + dt
                z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, len(cols), d))
                zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, len(cols), d))
                cache = {}

                def reads(key, age):
                    if key not in cache:
                        Wc = arr.weights_at(cols, age, zc)
                        cache[key] = (Qk @ arr.weights_at(cols, age, z).T, np.abs(Wc).mean(1), np.linalg.norm(Wc, axis=1))
                    return cache[key]
                for ri, (sched, comp) in enumerate(ROWS):
                    if sched == 'control':
                        key, age = 'control', np.full(len(cols), t_eval - wt[0])
                    else:
                        lp = last_programmed(sched, k, wt)
                        key, age = tuple(lp), t_eval - wt[lp[sc]]
                    Y, absc, l2c = reads(key, age)
                    if comp == 'S2':
                        g = es.gain_of('session', ref, absc, GR)
                    elif comp == 'CNd':
                        g = e32s.cos_gain(l2c)
                    else:
                        g = es.gain_of('global', ref, absc, GR)
                    ok = (Y * g).argmax(1) == Lk
                    res['acc_all'][si, ri, k - 1, j] = ok.mean()
                    res['acc_base'][si, ri, k - 1, j] = ok[qs == 0].mean()
                    res['acc_novel'][si, ri, k - 1, j] = ok[qs >= 1].mean()
                    res['newest'][si, ri, k - 1, j] = ok[qs == k].mean()
        if log is not None:
            log(f'  seed {seed}: done')
    return res
