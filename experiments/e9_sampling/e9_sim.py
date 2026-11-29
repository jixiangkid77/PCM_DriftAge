"""E9 engine (NumPy only): resampled FSCIL episodes on frozen features, and the two-way summary over episodes and devices.

An episode keeps the 60 base classes and all test images and redraws what the standard split fixes by convention:
  - the order of the 40 novel classes (which 5 classes arrive in which session), and
  - the 5 support images of every novel class, drawn without replacement from its 500 training images.
Episode 0 is the standard split itself and uses the published feature file unchanged, so its numbers are those of
E2-E3.6 bit for bit; it is a reference and never enters a mean, an interval or a count. Every random episode
(1, 2, ...) takes its support features from the E9.1 file (all training images of the
novel classes). The drift simulation is e36_sim.simulate_last36, unchanged; I only build the class vectors.

Classes are relabelled so that the classes of session k are 60 + 5(k-1) ... 60 + 5k - 1, which is the order
e33_sim.build_task_general expects; test labels are relabelled with the same map.
"""
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E3_DIR = os.path.normpath(os.path.join(HERE, '..', 'e3_sens'))
if E3_DIR not in sys.path:
    sys.path.insert(0, E3_DIR)
import e3_sim as e3s                # noqa: E402  first: it puts ../e1_fscil and ../e2_comp on the path
import e33_sim as e33s              # noqa: E402

N_BASE, WAY, SHOT, N_SESS, N_CLASSES = 60, 5, 5, 8, 100
STREAM_ORDER, STREAM_SHOTS = 1, 2   # purposes of the episode random streams


def episode_rng(base_seed, episode, purpose):
    """Independent stream per (episode, purpose); the entropy always has 3 words."""
    return np.random.default_rng(np.random.SeedSequence([int(base_seed), int(episode), int(purpose)]))


def draw_episode(episode, base_seed, novel_labels):
    """Class order (original labels of the novel classes, session by session) and the support rows in the E9.1 file."""
    order = N_BASE + episode_rng(base_seed, episode, STREAM_ORDER).permutation(N_CLASSES - N_BASE)
    r = episode_rng(base_seed, episode, STREAM_SHOTS)
    rows = np.empty((N_CLASSES - N_BASE, SHOT), dtype=np.int64)
    for i, c in enumerate(range(N_BASE, N_CLASSES)):          # drawn in the original class order, whatever the session
        idx = np.where(novel_labels == c)[0]
        rows[i] = np.sort(r.choice(idx, size=SHOT, replace=False))
    return order, rows


def episode_features(feat, novel, episode, base_seed):
    """Feature dict in the E1.1 layout for one episode, and a record of what was drawn."""
    if episode == 0:
        return {k: feat[k] for k in ('train_base_feats', 'train_base_labels', 'session_feats', 'session_labels',
                                     'test_feats', 'test_labels')}, dict(order=list(range(N_BASE, N_CLASSES)), standard=True)
    order, rows = draw_episode(episode, base_seed, novel['novel_train_labels'])
    new_label = np.arange(N_CLASSES)
    new_label[order] = N_BASE + np.arange(N_CLASSES - N_BASE)
    sf = np.empty((N_SESS, WAY * SHOT, feat['session_feats'].shape[2]), dtype=np.float32)
    sl = np.empty((N_SESS, WAY * SHOT), dtype=np.int64)
    for k in range(N_SESS):
        for w in range(WAY):
            c = int(order[k * WAY + w])
            sf[k, w * SHOT:(w + 1) * SHOT] = novel['novel_train_feats'][rows[c - N_BASE]]
            sl[k, w * SHOT:(w + 1) * SHOT] = new_label[c]
    out = dict(train_base_feats=feat['train_base_feats'], train_base_labels=feat['train_base_labels'],
               session_feats=sf, session_labels=sl, test_feats=feat['test_feats'],
               test_labels=new_label[feat['test_labels']])
    return out, dict(order=[int(c) for c in order], standard=False,
                     support_index=novel['novel_train_index'][rows].tolist())


def build_task(feat_ep, representation):
    return e33s.build_task_general(feat_ep, representation, N_BASE, WAY)


def standard_split_from_novel(feat, novel):
    """The standard split with the support features taken from the E9.1 file (to measure the re-extraction difference)."""
    where = {int(v): i for i, v in enumerate(novel['novel_train_index'])}
    pos = np.array([where[int(v)] for v in feat['session_index'].reshape(-1)])
    out = {k: feat[k] for k in ('train_base_feats', 'train_base_labels', 'session_labels', 'test_feats', 'test_labels')}
    out['session_feats'] = novel['novel_train_feats'][pos].reshape(feat['session_feats'].shape)
    return out


T90 = (6.3137515147, 2.9199855804, 2.3533634348, 2.1318467863, 2.0150483733, 1.9431802805, 1.8945786051, 1.8595480375, 1.8331129327)
T95 = (12.7062047362, 4.3026527297, 3.1824463053, 2.7764451052, 2.5705818356, 2.4469118511, 2.3646242516, 2.3060041352, 2.2621571628)


def two_way(y, reference=None):
    """Mean of y[episode, device] over the random episodes with an interval that covers both sources of variation.
    Crossed random effects y = mu + a_e + b_s + e_es. Var(mean) = (MS_e + MS_s - MS_r) / (E S), estimated from the
    three mean squares; if that is not positive I use the larger of MS_e and MS_s alone. The t quantile has
    df = min(9, Satterthwaite df) rounded down (at least 1): 9 is the number of devices minus one, and the smaller
    value is used when both components are small, where 9 would be slightly too many.
    reference: y of the standard split on the same devices (1-D); reported next to the summary, never part of it."""
    y = np.asarray(y, dtype=float)
    E, S = y.shape
    m = y.mean()
    re, cs = y.mean(1), y.mean(0)
    ms_e = S * re.var(ddof=1)
    ms_s = E * cs.var(ddof=1)
    ms_r = ((y - re[:, None] - cs[None, :] + m) ** 2).sum() / ((E - 1) * (S - 1))
    v = (ms_e + ms_s - ms_r) / (E * S)
    fallback = bool(v <= 0)
    if fallback:
        v = max(ms_e, ms_s) / (E * S)
        df = float(E - 1 if ms_e >= ms_s else S - 1)
    else:
        df = float((ms_e + ms_s - ms_r) ** 2 / (ms_e ** 2 / (E - 1) + ms_s ** 2 / (S - 1) + ms_r ** 2 / ((E - 1) * (S - 1))))
    df_used = int(max(1, min(9, np.floor(df + 1e-9))))
    t90, t95 = T90[df_used - 1], T95[df_used - 1]
    se = float(np.sqrt(v))
    q = np.percentile(re, [0, 25, 50, 75, 100])
    out = dict(mean=float(m), se=se, lo90=float(m - t90 * se), hi90=float(m + t90 * se), lo95=float(m - t95 * se),
               hi95=float(m + t95 * se), df_satterthwaite=df, df_used=df_used, fallback=fallback,
               sd_episode=float(np.sqrt(max((ms_e - ms_r) / S, 0.0))), sd_device=float(np.sqrt(max((ms_s - ms_r) / E, 0.0))),
               sd_residual=float(np.sqrt(ms_r)),
               episode_means=dict(min=float(q[0]), q25=float(q[1]), median=float(q[2]), q75=float(q[3]), max=float(q[4])),
               n_episodes=int(E))
    if reference is not None:
        r0 = float(np.mean(reference))
        out['standard_split'] = r0
        out['standard_split_percentile'] = float((re < r0).mean() * 100)
    return out
