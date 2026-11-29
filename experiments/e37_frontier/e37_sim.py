"""E3.7 engine (NumPy only): the accuracies of the E3.6 policies with one extra gain on the columns of all novel
sessions. Ideal periphery, exact calibration reads (read model IND), evaluation after the last write.

With a novel gain of 1 the predictions are those of e36_sim.simulate_last36 for S1, H, S2, Hs and F (checked against
the E3.6 result files). A novel gain g multiplies the scores of every column of sessions 1..K after the policy's own
compensation: it is the simplest deliberate trade of base against novel accuracy, one constant for the whole array,
set by the designer and independent of time.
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
import fscil_sim as fs              # noqa: E402

CAL_DELAY = e3s.CAL_DELAY
POLICIES = ('S1', 'H', 'S2', 'Hs', 'F')
METRICS = ('acc_base', 'acc_novel', 'acc_all', 'newest')


def simulate_frontier(task, model, seeds, write_times, dts, gains, log=None):
    """res[metric][seed, policy, gain, offset] and res['acc_sess'][seed, policy, gain, offset, session] (fractions)."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    assert int(sess.max()) == K, 'one write time per session is needed'
    qs = sess[L]
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    novel = (sess > 0)[None, :]
    res = {m: np.full((len(seeds), len(POLICIES), len(gains), len(dts)), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((len(seeds), len(POLICIES), len(gains), len(dts), K + 1), np.nan)
    n_sess = np.array([(qs == k).sum() for k in range(K + 1)])
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref = np.abs(Wref).mean(1)
        for j, dt in enumerate(dts):
            t_eval = wt[K] + dt
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0]), 'F': np.full(C, float(dt))}
            Y = {s: Q @ arr.weights_at(cols, age[s], z).T for s in age}
            cur = {s: np.abs(arr.weights_at(cols, age[s], zc)).mean(1) for s in age}
            g = {'S1': es.gain_of('global', ref, cur['S'], GR), 'H': es.gain_of('global', ref, cur['H'], GR),
                 'S2': es.gain_of('session', ref, cur['S'], GR), 'Hs': es.gain_of('session', ref, cur['H'], GR),
                 'F': es.gain_of('global', ref, cur['F'], GR)}
            for pi, p in enumerate(POLICIES):
                Yp = Y['S' if p in ('S1', 'S2') else ('F' if p == 'F' else 'H')] * g[p]
                for gi, gn in enumerate(gains):
                    ok = (np.where(novel, Yp * gn, Yp) if gn != 1.0 else Yp).argmax(1) == L
                    per = np.array([ok[qs == k].sum() for k in range(K + 1)])
                    res['acc_sess'][si, pi, gi, j] = per / n_sess
                    res['acc_base'][si, pi, gi, j] = per[0] / n_sess[0]
                    res['acc_novel'][si, pi, gi, j] = per[1:].sum() / n_sess[1:].sum()
                    res['acc_all'][si, pi, gi, j] = per.sum() / n_sess.sum()
                    res['newest'][si, pi, gi, j] = per[K] / n_sess[K]
        if log is not None:
            log(f'  seed {seed}: done')
    return res


def gain_at_base(base_curve, gains, base_point):
    """The novel gain at which a curve (one base accuracy per gain) has the base accuracy base_point, by linear
    interpolation. Base accuracy falls as the gain rises; where two gains give the same base accuracy the smaller
    gain is kept. Returns (gain, inside the range of the curve, number of places where the curve rises)."""
    base_curve, gains = np.asarray(base_curve, dtype=float), np.asarray(gains, dtype=float)
    o = np.lexsort((gains, base_curve))
    b, g = base_curve[o], gains[o]
    keep = np.r_[True, np.diff(b) > 0]
    b, g = b[keep], g[keep]
    return float(np.interp(base_point, b, g)), bool(b[0] <= base_point <= b[-1]), int((np.diff(base_curve) > 0).sum())
