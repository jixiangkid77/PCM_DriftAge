"""E4 Part A run-time estimate on FAKE features of the real sizes (100 classes, 100 queries per class, d = 64 and 512;
2 device seeds). Not a result; helper outside the pinned code."""
import sys, time, json, numpy as np
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e4_parta_sim as ea
es = ea.es
sys.path.insert(0, es.E1_DIR)
import pcm_model as pm
cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'e4_config.json')))
A, R = cfg['part_a'], cfg['rule']
DAY = es.DAY
wt = [d * DAY for d in [0, 7, 14, 21, 28, 35, 42, 49, 56]]
dts = [60., 600., 3600., 21600., 86400., 259200., 604799.]
for d in (64, 512):
    rng = np.random.default_rng(1)
    C = 100
    P = rng.standard_normal((C, d)); P /= np.linalg.norm(P, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
    L = np.repeat(np.arange(C), 100)
    Q = P[L] + rng.standard_normal((len(L), d)); Q /= np.linalg.norm(Q, axis=1, keepdims=True)
    task = dict(P=P, sess=sess, Q=Q, L=L.astype(np.int64))
    model = pm.PCMLikeModel()
    t0 = time.time()
    ea.simulate(lambda s: task, model, [0, 1], wt, dts, A['F_G_candidates'], A['I_G'], A['phases'], A['ratio'], 0,
                R['clock_ratio_num'], R['clock_ratio_den'], R['clock_entries'], log=lambda m: None)
    dt = time.time() - t0
    print(f'fake task d={d}: 2 seeds in {dt:.1f} s -> 10 seeds x 4 settings ~ {dt * 5 * 4 / 60:.1f} min')
