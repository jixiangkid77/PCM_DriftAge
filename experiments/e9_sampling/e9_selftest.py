"""E9 self-test on synthetic data (no real features, no result of the paper).

  1. episode 0 gives the class vectors of e1_2_g0_simulation.build_task (both representations)
  2. an episode is a relabelling: base class vectors and queries unchanged, every class keeps its test images,
     every support image belongs to the class it is used for, 5 distinct images per class
  3. episodes are reproducible and differ from each other; class order and support draws use separate streams
  4. two_way(): on data built from known episode, device and residual effects the mean and the three standard
     deviations are recovered, and with one source removed the interval reduces to the one-way interval
Usage:  python e9_selftest.py
"""
import numpy as np

import e9_sim as e9s
import e1_2_g0_simulation as e12


def synthetic_files(d=16, n_train=6, n_test=4, n_novel_train=12, seed=3):
    """Feature file and novel-class training file in the layouts of E1.1 and E9.1 (synthetic, not real data)."""
    r = np.random.default_rng(seed)
    C = 100
    M = np.abs(r.normal(0, 1, (C, d))) + 0.2 * r.random((C, d))

    def draw(c, n):
        return np.abs(M[c] + r.normal(0, 0.9, (n, d))).astype(np.float32)
    nf = np.concatenate([draw(c, n_novel_train) for c in range(60, C)])
    nl = np.repeat(np.arange(60, C), n_novel_train)
    ni = 1000 + r.permutation(len(nl))                     # arbitrary positions in a training split
    pos = np.array([[np.where(nl == c)[0][:5] for c in range(60 + 5 * k, 65 + 5 * k)] for k in range(8)]).reshape(8, 25)
    feat = dict(train_base_feats=np.concatenate([draw(c, n_train) for c in range(60)]),
                train_base_labels=np.repeat(np.arange(60), n_train), session_feats=nf[pos], session_labels=nl[pos],
                session_index=ni[pos], test_feats=np.concatenate([draw(c, n_test) for c in range(C)]),
                test_labels=np.repeat(np.arange(C), n_test))
    return feat, dict(novel_train_feats=nf, novel_train_labels=nl, novel_train_index=ni)


def checks():
    out = []
    feat, novel = synthetic_files()
    f0, _ = e9s.episode_features(feat, novel, 0, 1)
    bad = [f'{rep}/{k}' for rep in ('CL2N', 'L2') for k in ('P', 'sess', 'Q', 'L')
           if not np.array_equal(e9s.build_task(f0, rep)[k], e12.build_task(feat, rep)[k])]
    out.append(('episode 0 = e1_2_g0_simulation.build_task', not bad, ', '.join(bad)))

    f1, rec = e9s.episode_features(feat, novel, 1, 1)
    t0, t1 = e9s.build_task(f0, 'CL2N'), e9s.build_task(f1, 'CL2N')
    order = np.array(rec['order'])
    sup = np.array(rec['support_index'])
    where = {int(v): i for i, v in enumerate(novel['novel_train_index'])}
    lab_of = np.array([[novel['novel_train_labels'][where[int(v)]] for v in row] for row in sup])
    ok = (np.array_equal(t1['P'][:60], t0['P'][:60]) and np.array_equal(t1['Q'], t0['Q'])
          and sorted(order.tolist()) == list(range(60, 100))
          and all((t1['L'][feat['test_labels'] == c] == 60 + i).all() for i, c in enumerate(order))
          and all((lab_of[c - 60] == c).all() and len(set(sup[c - 60].tolist())) == 5 for c in range(60, 100)))
    # the class vector of new class 60 + i is built from the drawn images of original class order[i]
    c = int(order[0])
    rows = [where[int(v)] for v in sup[c - 60]]
    Fb = feat['train_base_feats'].astype(np.float64)
    v = e12.l2n(e12.l2n(novel['novel_train_feats'][rows].astype(np.float64) - Fb.mean(0)).mean(0))
    ok = ok and np.allclose(t1['P'][60], v, atol=1e-12)
    out.append(('an episode is a relabelling with freshly drawn support images', bool(ok), ''))

    f1b, recb = e9s.episode_features(feat, novel, 1, 1)
    _, rec2 = e9s.episode_features(feat, novel, 2, 1)
    _, rec1s = e9s.episode_features(feat, novel, 1, 2)
    o1, s1 = e9s.draw_episode(1, 1, novel['novel_train_labels'])
    ok = (rec == recb and np.array_equal(f1['session_feats'], f1b['session_feats']) and rec['order'] != rec2['order']
          and rec['support_index'] != rec2['support_index'] and rec['order'] != rec1s['order']
          and np.array_equal(o1, order))
    out.append(('episodes are reproducible and distinct', bool(ok), ''))

    r = np.random.default_rng(5)
    E, S = 400, 10
    a, b = r.normal(0, 2.0, (E, 1)), r.normal(0, 1.0, (1, S))
    y = 5.0 + a + b + r.normal(0, 0.5, (E, S))
    st = e9s.two_way(y, y[0])
    ok = (abs(st['mean'] - y.mean()) < 1e-12 and abs(st['sd_episode'] - 2.0) < 0.2 and abs(st['sd_residual'] - 0.5) < 0.05
          and 0.5 < st['sd_device'] < 1.7 and not st['fallback'])
    y1 = np.repeat(5.0 + b + 0 * a[:1], 3, axis=0)        # no episode effect, no residual: only devices vary
    s1w = e9s.two_way(y1 + 0.0)
    one_way = float(y1[0].std(ddof=1) / np.sqrt(S))
    ok = ok and abs(s1w['se'] - one_way) < 1e-9 and s1w['df_used'] == 9 and st['df_used'] == 9 and 'standard_split' in st
    out.append(('two_way recovers known components and reduces to the one-way interval', bool(ok), f"{st['sd_episode']:.2f} {st['sd_device']:.2f} {st['sd_residual']:.2f}"))
    return out


if __name__ == '__main__':
    res = checks()
    for name, ok, detail in res:
        print(('PASS  ' if ok else 'FAIL  ') + name + (f' ({detail})' if detail else ''))
    print(f'{sum(ok for _, ok, _ in res)} of {len(res)} checks passed')
    raise SystemExit(0 if all(ok for _, ok, _ in res) else 1)
