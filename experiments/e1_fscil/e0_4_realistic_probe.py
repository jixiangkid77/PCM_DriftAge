"""E0.4: Omniglot probe with the measurement-fitted PCM models (feasibility signal before E1).

Same staggered schedule as E0.2 / E1: base classes written on day 0, then 8 weekly sessions of 5 classes;
evaluated 1 min ... 7 days after every write. Device models: aihwkit PCMLikeNoiseModel (main) and
HermesNoiseModel (cross-check), re-implemented in pcm_model.py and validated in E0.3.
Variants:
  unseen     the E0.2 design: 100 evaluation classes the extractor never saw (60 base 10-shot, 40 novel
             5-shot, 10 queries each); class and image selection identical to E0.2 for seeds 0-4
  seen-base  FSCIL-like: 60 background classes the extractor was trained on (prototype = mean of their
             15 training images, queries = their 5 held-out images) + 40 unseen evaluation classes
             (5-shot, 10 queries each); addresses the E0.2 caveat that real FSCIL base classes are better separated
Representations: centered (subtract the mean background feature, then L2; bipolar) and raw (L2 only; unipolar).
Also runs the E0.2 illustrative model through the same code (link to E0.2).
Stand-in data and extractor: feasibility evidence only, NOT a paper result.
"""
import os
import numpy as np
import pcm_model as pm
import fscil_sim as fs

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
DAY = fs.DAY
WRITE_TIMES = [7 * DAY * k for k in range(9)]
DTS = [60.0, 600.0, 3600.0, 6 * 3600.0, DAY, 3 * DAY, 7 * DAY - 1]
DT_NAMES = ['1 min', '10 min', '1 h', '6 h', '1 day', '3 days', '7 days']
J1H = DT_NAMES.index('1 h')
SEEDS = list(range(10))

d = np.load(os.path.join(DATA, 'omni28.npz'))
Xb, yb, Xe, ye = d['Xb'], d['yb'], d['Xe'], d['ye']
pos = np.zeros(len(yb), dtype=int)
for c in np.unique(yb):
    pos[yb == c] = np.arange((yb == c).sum())


def extractor(fname):
    e = np.load(os.path.join(DATA, fname))
    W1, b1, W2, b2 = e['W1'], e['b1'], e['W2'], e['b2']
    return lambda X: np.maximum(np.maximum(X @ W1 + b1, 0) @ W2 + b2, 0)


def l2n(F):
    return F / (np.linalg.norm(F, axis=-1, keepdims=True) + 1e-12)


def make_unseen(center):
    feat = extractor('embed_mlp.npz')
    mu = feat(Xb).mean(0) if center else 0.0
    FE = l2n(feat(Xe) - mu)

    def task(seed):
        rng = np.random.default_rng(seed)                 # same draws as E0.2
        cls = rng.choice(np.unique(ye), 100, replace=False)
        sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
        P, Q, L = [], [], []
        for k, c in enumerate(cls):
            idx = rng.permutation(np.where(ye == c)[0])
            shots = 10 if sess[k] == 0 else 5
            P.append(l2n(FE[idx[:shots]].mean(0))); Q.append(FE[idx[10:20]]); L += [k] * 10
        return dict(P=np.array(P), sess=sess, Q=np.vstack(Q), L=np.array(L))
    return task


def make_seen_base(center):
    feat = extractor('embed_mlp_heldout15.npz')
    mu = feat(Xb[pos < 15]).mean(0) if center else 0.0
    FB, FE = l2n(feat(Xb) - mu), l2n(feat(Xe) - mu)

    def task(seed):
        rng = np.random.default_rng(1000 + seed)
        base = rng.choice(np.unique(yb), 60, replace=False)
        novel = rng.choice(np.unique(ye), 40, replace=False)
        sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
        P, Q, L = [], [], []
        for k, c in enumerate(base):
            m = yb == c
            P.append(l2n(FB[m & (pos < 15)].mean(0))); Q.append(FB[m & (pos >= 15)]); L += [k] * 5
        for k, c in enumerate(novel, start=60):
            idx = rng.permutation(np.where(ye == c)[0])
            P.append(l2n(FE[idx[:5]].mean(0))); Q.append(FE[idx[5:15]]); L += [k] * 10
        return dict(P=np.array(P), sess=sess, Q=np.vstack(Q), L=np.array(L))
    return task


def pm_se(v):
    v = np.asarray(v) * 100
    return f'{v.mean():5.1f}±{v.std(ddof=1) / np.sqrt(len(v)):3.1f}'


HEADLINE = []


def run(variant, center, model, label):
    task = (make_unseen if variant == 'unseen' else make_seen_base)(center)
    rep = 'centered' if center else 'raw'
    print(f'\n=== {variant} | {rep} | {model.describe()} | {len(SEEDS)} seeds (mean ± standard error, %) ===')
    res = fs.simulate(task, model, SEEDS, WRITE_TIMES, DTS, primary=(8, J1H), keep_margins=False, log=lambda *a: None)
    nd = res['acc_nodrift'][:, 8]
    print(f'software, no PCM (all 100 classes): base {pm_se(nd[:, 0])}  novel {pm_se(nd[:, 1])}  all {pm_se(nd[:, 2])}'
          f'  | clipped devices per seed: {res["n_clipped"].mean():.1f}')
    print(f'{"after 9th write":>15} | {"policy":<4} | {"base acc":>9} | {"novel acc":>9} | {"all acc":>9} | {"base->newest":>12}')
    for j, name in enumerate(DT_NAMES):
        for p in fs.POLICIES:
            pi = fs.POLICIES.index(p)
            print(f'{name:>15} | {p:<4} | {pm_se(res["acc_base"][:, pi, 8, j]):>9} | {pm_se(res["acc_novel"][:, pi, 8, j]):>9} | '
                  f'{pm_se(res["acc_all"][:, pi, 8, j]):>9} | {pm_se(res["capture"][:, pi, 8, j]):>12}')
    iH, iS1 = fs.POLICIES.index('H'), fs.POLICIES.index('S1')
    row = []
    for j in range(len(DTS)):
        diff = (res['acc_base'][:, iH, 8, j] - res['acc_base'][:, iS1, 8, j]) * 100
        row.append((diff.mean(), diff.std(ddof=1) / np.sqrt(len(diff))))
    cap = (res['capture'][:, iS1, 8, J1H] - res['capture'][:, iH, 8, J1H]) * 100
    print(f'G0-style (9th write + 1 h): base accuracy H - S1 = {row[J1H][0]:+.1f} pp (SE {row[J1H][1]:.2f}); '
          f'base->newest S1 - H = {cap.mean():+.1f} pp (SE {cap.std(ddof=1) / np.sqrt(len(cap)):.2f}); '
          f'S0/S1 prediction mismatches: {int(res["s0_s1_pred_mismatch"].sum())}')
    mname = f'SimpleDrift (E0.2), mu {model.mu}, sd {model.sd}' if isinstance(model, pm.SimpleDriftModel) else model.name
    HEADLINE.append((label, variant, rep, mname, row, res['acc_nodrift'][:, 8, 0].mean() * 100))


for center in (True, False):
    run('unseen', center, pm.SimpleDriftModel(0.05, 0.02), 'link to E0.2')
for variant in ('unseen', 'seen-base'):
    for center in (True, False):
        run(variant, center, pm.PCMLikeModel(), 'main')
        run(variant, center, pm.HermesModel(), 'cross-check')

print('\n=== headline: base-class accuracy drop H - S1 (pp, mean ± SE over 10 seeds) after the 9th write ===')
print(f'{"role":<13} | {"variant":<9} | {"repr.":<8} | {"device model":<34} | {"sw base %":>9} | ' + ' | '.join(f'{n:>11}' for n in DT_NAMES))
for label, variant, rep, mname, row, swb in HEADLINE:
    print(f'{label:<13} | {variant:<9} | {rep:<8} | {mname:<34} | {swb:>9.1f} | ' + ' | '.join(f'{m:+6.1f}±{s:3.1f}' for m, s in row))
