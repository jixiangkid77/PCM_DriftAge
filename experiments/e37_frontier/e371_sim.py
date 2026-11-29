"""E3.7.1 engine (NumPy only): S2 with two deliberate gains, S1 with one, and the family between S2 and S1.
Ideal periphery, exact calibration reads, evaluation after the last write of the task.

Gains (positive constants chosen by the designer, applied to the scores after the compensation of the policy)
  g   on every column of the novel sessions 1..K
  h   in addition on the columns of the newest session K (a boost if above 1)
  s   strength of the age profile: S2 scores times (global gain / session gain) ** s per column. s = 0 is S2, s = 1 is
      S1 exactly (the same floating-point product), so the bias is one member of a family of per-session gains on S2;
      unlike g and h its profile is set by the drift and changes with time

A positive gain on a group of columns commutes with the maximum over that group. So for every query I keep the
largest score and whether its class is right for three groups (base, novel sessions before the newest, newest
session); the prediction under any (g, h) is then the largest of (m_base, g m_older, g h m_newest), with ties going
to the earlier group as numpy.argmax does over columns ordered by session. simulate() checks this against the full
argmax on a few pairs. With g = h = 1 and s in {0, 1} the predictions are those of e37_sim / e36_sim.
"""
import numpy as np

import e37_sim as s37               # first: it sets up the import paths
import e3_sim as e3s
import e2_sim as es
import fscil_sim as fs


def truncate(task, k):
    """The task after session k: its columns and the test queries of the classes seen so far."""
    keep_c = task['sess'] <= k
    new = np.cumsum(keep_c) - 1
    keep_q = keep_c[task['L']]
    return dict(P=task['P'][keep_c], sess=task['sess'][keep_c], Q=task['Q'][keep_q], L=new[task['L'][keep_q]])


def groups_of(Yp, sess, L, K):
    """Per query: largest score and correctness of the best class in the base columns, in the novel sessions before
    the newest, and in the newest session."""
    out = []
    for m in (sess == 0, (sess > 0) & (sess < K), sess == K):
        idx = np.where(m)[0]
        if len(idx) == 0:
            out += [np.full(len(L), -np.inf), np.zeros(len(L), dtype=bool)]
            continue
        a = Yp[:, idx].argmax(1)
        out += [Yp[np.arange(len(L)), idx[a]], idx[a] == L]
    return dict(mb=out[0], cb=out[1], mo=out[2], co=out[3], mn=out[4], cn=out[5])


def grid_acc(grp, G, H, qs, K, mask=None):
    """Accuracy per session [g, h, session] of the classifier with gains g and h, for the queries in mask."""
    m = np.ones(len(qs), dtype=bool) if mask is None else mask
    onehot = (qs[m][:, None] == np.arange(K + 1)[None, :]).astype(np.float64)
    n = onehot.sum(0)
    mb, mo, mn, cb, co, cn = (grp[k][m] for k in ('mb', 'mo', 'mn', 'cb', 'co', 'cn'))
    Ha = np.asarray(H, dtype=float)
    out = np.empty((len(G), len(Ha), K + 1))
    for gi, g in enumerate(G):
        a = g * mo
        win_n = ((g * Ha)[None, :] * mn[:, None]) > np.maximum(mb, a)[:, None]
        win_o = (a > mb)[:, None] & ~win_n
        ok = np.where(win_n, cn[:, None], np.where(win_o, co[:, None], cb[:, None])).astype(np.float64)
        out[gi] = (onehot.T @ ok).T / n
    return out


def pair_acc(grp, g, h, qs, K, mask=None):
    """Accuracy per session at one pair (g, h)."""
    return grid_acc(grp, [float(g)], [float(h)], qs, K, mask)[0, 0]


def simulate(task, model, seeds, write_times, dts, strengths, only=None, check_pairs=((1.0, 1.0), (0.9, 1.4), (1.16, 1.0), (1.3, 0.7), (0.6, 2.5), (1.7, 1.05)), log=None):
    """For every device seed and every offset index in only (default: all): grp[(seed index, position)] = groups of S2
    and of S1; A[seed, s, position, session] the family; H0[seed, (H, Hs), position, session] the controls;
    shortcut_mismatches: predictions that differ between the three-group rule and the full argmax on check_pairs
    (first device, first offset; must be 0). The random streams are indexed by the offset number, so an offset has
    the same draws whatever the selection."""
    K = len(write_times) - 1
    wt = np.asarray(write_times, dtype=float)
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    fs.check_task(task)
    C, d = P.shape
    assert int(sess.max()) == K, 'one write time per session is needed'
    assert np.all(np.diff(sess) >= 0), 'columns must be ordered by session'
    qs = sess[L]
    cols = np.arange(C)
    GR = es.groupings(sess, K, es.block_ids(sess))
    n_sess = np.array([(qs == k).sum() for k in range(K + 1)])
    onehot = (qs[:, None] == np.arange(K + 1)[None, :]).astype(np.float64)
    per_session = lambda Yc: ((Yc.argmax(1) == L).astype(np.float64) @ onehot) / n_sess
    only = list(range(len(dts))) if only is None else list(only)
    out = dict(grp={}, A=np.full((len(seeds), len(strengths), len(only), K + 1), np.nan), H0=np.full((len(seeds), 2, len(only), K + 1), np.nan),
               qs=qs, K=K, shortcut_mismatches=0)
    for si, seed in enumerate(seeds):
        arr, _ = e3s.program(model, task, seed, None)
        t_write = wt[sess]
        Wref = arr.weights_at(cols, np.full(C, s37.CAL_DELAY), fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        ref = np.abs(Wref).mean(1)
        for pos, j in enumerate(only):
            t_eval = wt[K] + dts[j]
            z = fs.rng_for(seed, es.STREAM_READ, K, j).standard_normal((2, C, d))
            zc = fs.rng_for(seed, es.STREAM_CALREAD, K, j).standard_normal((2, C, d))
            age = {'S': t_eval - t_write, 'H': np.full(C, t_eval - wt[0])}
            Y = {s: Q @ arr.weights_at(cols, age[s], z).T for s in age}
            cur = {s: np.abs(arr.weights_at(cols, age[s], zc)).mean(1) for s in age}
            g1 = np.broadcast_to(es.gain_of('global', ref, cur['S'], GR), (C,))
            g2 = np.broadcast_to(es.gain_of('session', ref, cur['S'], GR), (C,))
            Y1, Y2 = Y['S'] * g1, Y['S'] * g2
            out['grp'][(si, pos)] = dict(S1=groups_of(Y1, sess, L, K), S2=groups_of(Y2, sess, L, K))
            if si == 0 and pos == 0:
                for g, h in check_pairs:
                    c = np.where(sess > 0, g, 1.0) * np.where(sess == K, h, 1.0)
                    for Yp, key in ((Y2, 'S2'), (Y1, 'S1')):
                        out['shortcut_mismatches'] += int(np.abs(per_session(Yp * c) - pair_acc(out['grp'][(si, pos)][key], g, h, qs, K)).max() > 0)
            for ai, s in enumerate(strengths):
                out['A'][si, ai, pos] = per_session(Y['S'] * (g2 ** (1.0 - s) * g1 ** s))
            out['H0'][si, 0, pos] = per_session(Y['H'] * es.gain_of('global', ref, cur['H'], GR))
            out['H0'][si, 1, pos] = per_session(Y['H'] * es.gain_of('session', ref, cur['H'], GR))
        if log is not None:
            log(f'  seed {seed}: done')
    return out


def summarise(acc_sess, weights):
    """base, novel (all novel sessions), older (novel sessions before the newest), newest, all-class from per-session
    values [..., session]; weights: number of test queries per session."""
    w = np.asarray(weights, dtype=float)
    older = (acc_sess[..., 1:-1] * w[1:-1]).sum(-1) / w[1:-1].sum() if acc_sess.shape[-1] > 2 else np.full(acc_sess.shape[:-1], np.nan)
    return dict(base=acc_sess[..., 0], newest=acc_sess[..., -1], novel=(acc_sess[..., 1:] * w[1:]).sum(-1) / w[1:].sum(), older=older,
                all=(acc_sess * w).sum(-1) / w.sum())


def match_two(S2, G, H, base_point, newest_point):
    """S2[g, h, session] of one device and offset. For every h the gain g at which S2 has the base accuracy
    base_point; then, along h, the first h at which the newest-session accuracy of these matched points reaches
    newest_point. Linear interpolation; a point between grid values stands for the classifier that uses the
    neighbouring grid pairs at random with the interpolation weights, whose accuracies are exactly the interpolated
    ones. status: 'ok'; 'below' (the newest-session accuracy is already above the target at the smallest h);
    'not reached' (it stays below the target for every h whose base accuracy can be matched); 'base' (the base
    accuracy cannot be matched at the smallest h)."""
    G, H = np.asarray(G, dtype=float), np.asarray(H, dtype=float)
    rows, ok_g = [], []
    for hi in range(len(H)):
        ge, ins, _ = s37.gain_at_base(S2[:, hi, 0], G, base_point)
        rows.append(np.r_[ge, [np.interp(ge, G, S2[:, hi, k]) for k in range(S2.shape[-1])]])
        ok_g.append(ins)
    rows, ok_g = np.array(rows), np.array(ok_g)               # rows[h, 1 + sessions]
    nw = rows[:, -1]
    res = dict(g=np.nan, h=np.nan, sess=np.full(S2.shape[-1], np.nan), falls=0)
    if not ok_g[0]:
        return dict(res, status='base')
    last = len(H) if ok_g.all() else int(np.argmin(ok_g))    # the h values up to the first one whose base cannot be matched
    if nw[0] > newest_point:
        return dict(res, status='below')
    up = np.where(nw[:last] >= newest_point)[0]
    if len(up) == 0:
        return dict(res, status='not reached', falls=int((np.diff(nw[:last]) < 0).sum()))
    i = int(up[0])
    if i == 0:
        he = float(H[0])
    else:
        he = float(H[i - 1] + (newest_point - nw[i - 1]) / (nw[i] - nw[i - 1]) * (H[i] - H[i - 1]))
    at = np.array([np.interp(he, H, rows[:, c]) for c in range(rows.shape[1])])
    return dict(status='ok', g=float(at[0]), h=he, sess=at[1:], falls=int((np.diff(nw[:i + 1]) < 0).sum()))
