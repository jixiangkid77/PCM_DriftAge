"""E0.2 step 4 (done 2026-09-25): real-data probe of programming-age heterogeneity.

Omniglot stand-in (MLP embedding) + analytic PCM drift model. Illustrative device
parameters; NOT the paper benchmark.
Setup: 100 unseen evaluation classes; 60 base classes written at day 0 (10-shot prototypes),
then 8 weekly sessions x 5 classes (5-shot prototypes); 10 query images per class.
Prototypes are stored as differential PCM pairs (G+, G-), programming noise 1 % of Gmax,
per-device drift exponent nu ~ N(mu, sd^2) (clipped at 0), each column drifts from its own
write time, t0 = 20 s. Evaluation after the 9th write (day 56).
Policies: S0 none; S1 global GDC; S2 per-session factor recalibrated at evaluation time;
S2c per-column factor recalibrated at evaluation time; S3 all sessions recalibrated once
60 s after the newest write; H = control where all 100 columns are written at day 0 (+ GDC).
'base->newest' = fraction of base-class queries classified into the newest session.
"""
import os, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
d = np.load(os.path.join(DATA, 'omni28.npz')); Xb, Xe, ye = d['Xb'], d['Xe'], d['ye']
import sys
EMB = sys.argv[1] if len(sys.argv) > 1 else 'embed_mlp.npz'   # optional: alternative embedding file in data/
print('embedding file:', EMB)
e = np.load(os.path.join(DATA, EMB)); W1, b1, W2, b2 = e['W1'], e['b1'], e['W2'], e['b2']
def feat(X): return np.maximum(np.maximum(X @ W1 + b1, 0) @ W2 + b2, 0)
MU_BG = feat(Xb).mean(0)
def emb(X, center):
    f = feat(X) - (MU_BG if center else 0.0)
    return f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-12)
t0, day = 20.0, 86400.0
wt_session = np.array([0.0] + [7*k*day for k in range(1, 9)])      # base + 8 weekly sessions
T_last = wt_session[-1]
DTS = [(60, '1 min'), (3600, '1 h'), (day, '1 day'), (7*day - 1, '7 days')]
SIG_P = 0.01                                                          # programming noise (fraction of Gmax)

def run(seed, mu, sd, center):
    rng = np.random.default_rng(seed)
    cls = rng.choice(np.unique(ye), 100, replace=False)
    sess = np.array([0]*60 + [k for k in range(1, 9) for _ in range(5)])
    P, Q, L = [], [], []
    for k, c in enumerate(cls):
        idx = rng.permutation(np.where(ye == c)[0])
        shots = 10 if sess[k] == 0 else 5
        p = emb(Xe[idx[:shots]], center).mean(0); P.append(p / np.linalg.norm(p))
        Q.append(emb(Xe[idx[10:20]], center)); L += [k]*10
    P = np.stack(P); Q = np.vstack(Q); L = np.array(L)
    wclip = np.abs(P[:60]).max()
    Wc = np.clip(P, -wclip, wclip) / wclip
    Gp_t, Gm_t = np.maximum(Wc, 0), np.maximum(-Wc, 0)
    def prog(Gt):
        G = np.clip(Gt + rng.normal(0, SIG_P, Gt.shape), 0, 1)
        return np.where(Gt > 0, G, 0.0)                               # unused side stays RESET (0)
    Gp0, Gm0 = prog(Gp_t), prog(Gm_t)
    Np = np.maximum(rng.normal(mu, sd, Gp0.shape), 0); Nm = np.maximum(rng.normal(mu, sd, Gm0.shape), 0)
    wt_col = wt_session[sess]
    def G_at(t, wt):
        a = np.maximum(t - wt[:, None], t0) / t0
        return Gp0 * a**(-Np), Gm0 * a**(-Nm)
    def ssum(Gp, Gm, groups):                                         # all-ones-input magnitude per group
        tot = (Gp + Gm).sum(1)
        return np.array([tot[groups == g].sum() for g in np.unique(groups)])
    def evaluate(Gp, Gm, gain_col):
        S = Q @ (Gp - Gm).T * gain_col[None, :]
        pred = S.argmax(1)
        base_q = sess[L] == 0
        return dict(base=(pred[base_q] == L[base_q]).mean(), novel=(pred[~base_q] == L[~base_q]).mean(),
                    all=(pred == L).mean(), capture=(sess[pred[base_q]] == 8).mean())
    out = {}
    out['no drift'] = evaluate(Gp0, Gm0, np.ones(100))
    # references measured 20 s after each session's write (aihwkit-style, all-ones input)
    ref_g = np.array([ssum(*G_at(wt_session[g] + t0, wt_col), sess)[g] for g in range(9)])
    ref_c = np.array([(lambda Gp, Gm: (Gp + Gm).sum(1))(*G_at(wt_col[c] + t0, wt_col))[c] for c in range(100)])
    Gp_cal, Gm_cal = G_at(T_last + 60, wt_col)
    f_once = ref_g / ssum(Gp_cal, Gm_cal, sess)
    for dt, name in DTS:
        t = T_last + dt
        Gp, Gm = G_at(t, wt_col)
        s_g = ssum(Gp, Gm, sess)
        out[('S0', name)] = evaluate(Gp, Gm, np.ones(100))
        out[('S1', name)] = evaluate(Gp, Gm, np.full(100, ref_g.sum() / s_g.sum()))
        out[('S2', name)] = evaluate(Gp, Gm, (ref_g / s_g)[sess])
        out[('S2c', name)] = evaluate(Gp, Gm, ref_c / (Gp + Gm).sum(1))
        out[('S3', name)] = evaluate(Gp, Gm, f_once[sess])
        # P1 world: every column written at day 0, same devices; global GDC at the same absolute time
        wt0 = np.zeros(100); Gp_h, Gm_h = G_at(t, wt0)
        ref_h = (lambda Gp, Gm: (Gp + Gm).sum())(*G_at(t0, wt0))
        out[('H', name)] = evaluate(Gp_h, Gm_h, np.full(100, ref_h / (Gp_h + Gm_h).sum()))
    return out

def summarize(mu, sd, center, seeds=range(5)):
    runs = [run(s, mu, sd, center) for s in seeds]
    def agg(key, m): v = np.array([r[key][m] for r in runs]) * 100; return f"{v.mean():5.1f}±{v.std():3.1f}"
    print(f"\n=== {'centered (bipolar)' if center else 'raw ReLU (unipolar)'} embedding | mu_nu={mu}, sd_nu={sd} | 5 seeds, % ===")
    print(f"no drift (programming noise only): base {agg('no drift','base')}  novel {agg('no drift','novel')}  all {agg('no drift','all')}")
    print(f"{'after newest write':>18} | {'policy':<34} | {'base acc':>9} | {'novel acc':>9} | {'all acc':>9} | {'base->newest':>12}")
    names = {'S0': 'S0 no compensation', 'S1': 'S1 global GDC', 'S2': 'S2 per-session, recal at eval',
             'S2c': 'S2c per-column, recal at eval', 'S3': 'S3 recal once 60 s after write', 'H': 'H  P1 world (all day 0) + GDC'}
    for dt, name in DTS:
        for p in ['S0', 'S1', 'S2', 'S2c', 'S3', 'H']:
            k = (p, name)
            print(f"{name:>18} | {names[p]:<34} | {agg(k,'base'):>9} | {agg(k,'novel'):>9} | {agg(k,'all'):>9} | {agg(k,'capture'):>12}")

for center in (True, False):
    for mu, sd in ((0.05, 0.02), (0.10, 0.03)):
        summarize(mu, sd, center)
