"""E3.5.1: the random episodes of E9 on the second backbone (C-FSCIL ResNet-12 + FC 512, CIFAR-100); plan in
e351_config.json.

E3.5 ran the C-FSCIL backbone on the standard split only. There the bias did little harm (software novel-class
accuracy 6.83 %, S1 - H all-class accuracy -0.54 pp at 1 h), and the post-run review of E3.5 asked whether that is a
property of the backbone or of the split. E3.5.1 answers it with the design of E9, unchanged:
  episodes    episode 0 = the standard split (a reference, never part of a mean, an interval or a count); the random
              episodes 1-50 are those of E9 (e9_sim.draw_episode with the episode_base_seed of e9_config.json: the same
              class order and the same 5 support images of every class), represented by the C-FSCIL features of
              E3.5 step 2 (all 500 training images of each novel class)
  devices     10 device seeds of the plan, crossed with the episodes
  engine      e9_sim.episode_features and build_task, e36_sim.simulate_last36 with the 19 policies, evaluation after
              the last write at the 7 offsets, the 4 settings of E3.5 (CL2N + PCMLike carries the statements)
  statistics  e9_simulation.evaluate (V1-V4 of E9 with the two-way intervals of e9_sim.two_way), B1-B3 of E3.5 on
              the episode means, the per-episode rules of E3.5 as counts, and the harm report that E3.6R defines for
              E3.5 (software accuracy, bias, S1 - H all-class accuracy, HM, the newest session relative to its control),
              with the S1 - H and S2 - S1 components (base, novel, all-class, HM, newest) that show the harm structure
  routing     where the queries go at 1 h for S1, H, S2 and the software classifier (e351_routing.py): novel queries
              into base classes, the wrong newest-session queries by destination (E7.1), the older-novel queries by
              destination; every recomputed prediction is checked against the engine (RT, every episode and device)
Before any new number, every run (also every block and the merge) reproduces published arrays bit for bit, otherwise
it stops and writes nothing:
  R1  episode 0 through this path, the 4 settings, the device seeds of E3.5 (30-39): every array of
      results/e35_cifar100_runs.npz
  R2  this path with the CEC features of E9: episode 1 and two of the E9 device seeds, every array of
      e9_sampling/results/e9_cifar100_runs.npz at those rows
  D   the class order and the support images of every random episode are those recorded in the E9 runs file
  RT1, RT2  the routing predictions of R1 and R2 give the accuracies and shares of the E3.5 and E9 arrays at 1 h (IND;
      S1, H, S2; software: acc_nodrift) bit for bit
The novel-class training features are used only if the plan is frozen, every check of their manifest holds, their
checkpoint is the one of step 1 and my own checks on the arrays pass (input_checks).

Usage:  python run_step.py --tag regression e351_simulation.py --regressions_only    (allowed while the plan is a DRAFT:
                                                                                      R1, R2 and D only, nothing written)
        python run_step.py --tag cifar100 e351_simulation.py                           (one run)
        python run_step.py --tag cifar100_block1of4 e351_simulation.py --block 1/4     (or in blocks of episodes ...)
        python run_step.py --tag cifar100_merge e351_simulation.py --merge 4           (... and the merge)
Code test:  python e351_simulation.py --synthetic <folder> --reference <folder> --results_dir <folder>
            [--test_episodes 6] [--block i/n | --merge n]   (synthetic features, device seeds 900-909, no statements)
Outputs (results/):  e351_cifar100_runs.npz, E351_summary_cifar100.json, E351_summary_cifar100.txt
                     (blocks: e351_cifar100_block<i>of<n>.npz)
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
E9_DIR = os.path.join(EXP, 'e9_sampling')
for _p in (HERE, E9_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import e9_sim as e9s                # noqa: E402  first: it puts ../e3_sens (and so ../e1_fscil, ../e2_comp) on the path
import e3_sim as e3s                # noqa: E402
import e36_sim as e36s              # noqa: E402
import e3_simulation as e3sim       # noqa: E402  helpers (E3 code, unchanged)
import e33_simulation as e33sim     # noqa: E402  LF-normalized file hash (E3.3 code, unchanged)
import e9_simulation as e9sim       # noqa: E402  evaluate(), contrast(), text_block() (E9 code, unchanged)
import e35_simulation as e35sim     # noqa: E402  statements() of E3.5 (unchanged), applied per episode
import e351_routing as rt           # noqa: E402  predictions and routing of S1, H, S2 and the software classifier

DATASET = 'cifar100'
DAY = e3s.DAY
POL = list(e36s.E36_POLICIES)
KEYS = list(e3s.METRICS) + ['acc_sess']
RUN_KEYS = KEYS + ['acc_nodrift', 'n_clipped']                                   # the arrays E9 saved per episode
ROUTE_KEYS = ['route_novel_to_base', 'route_newest_wrong', 'route_older_into', 'route_base_into']   # new in E3.5.1
E35_KEYS = KEYS + ['gain_group', 'clock_gain_error', 'acc_nodrift', 'n_clipped']  # the arrays E3.5 saved
IND = e3s.READ_MODELS.index('IND')
say = e3sim.say
N_BASE, N_CLASSES = e9s.N_BASE, e9s.N_CLASSES


# ---------------------------------------------------------------- small helpers
def arrays_sha256(d):
    """SHA-256 of the arrays of a feature file in sorted key order (the hash of E3.5, E9 and the extraction scripts)."""
    h = hashlib.sha256()
    for k in sorted(d):
        h.update(np.ascontiguousarray(d[k]).tobytes())
    return h.hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def load_arrays(path):
    """All arrays of an npz file in memory, so that every episode shares one copy of the base and test features."""
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def meta_of(z):
    return json.loads(str(z['meta_json']))


def pct(a):
    return np.asarray(a, dtype=float) * 100


def hm(b, n):
    """harmonic mean of base and novel accuracy (e2_rules.harmonic_mean), elementwise."""
    b, n = np.asarray(b, dtype=float), np.asarray(n, dtype=float)
    with np.errstate(divide='ignore', invalid='ignore'):
        return np.where(b + n > 0, 2 * b * n / (b + n), 0.0)


def rel_diff(d, ctrl_mean):
    """a difference (two-way statistic, pp) relative to the control's own mean accuracy, in % (E3.6R relative_difference)."""
    if not ctrl_mean > 0:
        return None
    out = {k: 100 * d[k] / ctrl_mean for k in ('mean', 'lo90', 'hi90', 'lo95', 'hi95')}
    out['margin_pct'] = 100.0 / ctrl_mean
    return out


def quartiles(v):
    v = np.asarray([x for x in v if x is not None and np.isfinite(x)], dtype=float)
    if not len(v):
        return None
    q = np.percentile(v, [0, 25, 50, 75, 100])
    return dict(min=float(q[0]), q25=float(q[1]), median=float(q[2]), q75=float(q[3]), max=float(q[4]), n=int(len(v)))


def tw_ref(y):
    """two-way statistic over the random episodes (rows 1..) with the standard split (row 0) as the reference."""
    return e9s.two_way(y[1:], y[0])


# ---------------------------------------------------------------- inputs
def input_paths(cfg, args):
    """Paths of the inputs: the plan's files, or in a code test the synthetic files and references of two folders."""
    if args.synthetic:
        S, Rf = args.synthetic, args.reference
        return dict(feat=os.path.join(S, 'features_cifar100_cfscil.npz'), man1=os.path.join(S, 'e35_1_manifest_cifar100.json'),
                    novel=os.path.join(S, 'features_cifar100_cfscil_novel_train.npz'), man2=os.path.join(S, 'e35_2_manifest_cifar100.json'),
                    cec=os.path.join(S, 'features_cifar100_cec.npz'), cec_novel=os.path.join(S, 'features_cifar100_cec_novel_train.npz'),
                    e35_runs=os.path.join(Rf, 'e35_cifar100_runs_reference.npz'), e9_runs=os.path.join(Rf, 'e9_cifar100_runs_reference.npz'))
    return {k: os.path.join(EXP, *v['path'].split('/')) for k, v in cfg['depends_on']['inputs'].items()}


def input_checks(man2, man1, novel, feat, cec_novel, cfg, novel_hash, feat_hash, test=False, file_sha=None):
    """Conditions on the novel-class training features of E3.5 step 2 (all must hold) and reported values.
    The first group re-reads the checks of the manifest exactly as e35_2_extract_novel_train.py decides them; the
    second group repeats the essential ones on the arrays themselves. In a code test the hash pinned by the plan is
    not asked for (main() checks separately that a code test does not use the pinned file)."""
    N = cfg['novel_features']
    tol, cos_min, it = float(N['feature_tol']), float(N['mean_cos_min']), int(N['ckpt_train_iter'])
    c = man2.get('checks', {}) if isinstance(man2.get('checks'), dict) else {}
    mt = man2.get('tolerances', {}) if isinstance(man2.get('tolerances'), dict) else {}
    num = lambda x, default: float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else default   # noqa: E731
    need = {
        'manifest: 500 images per class': c.get('all_classes_have_500') is True,
        'manifest: finite features': c.get('all_finite') is True,
        'manifest: index equals E9.1': c.get('index_equals_e91') is True,
        'manifest: labels equal E9.1': c.get('labels_equal_e91') is True,
        'manifest: published shots inside the extracted set': c.get('published_shots_inside_extracted_set') is True,
        'manifest: published shot labels': c.get('published_shot_labels_equal') is True,
        'manifest: published shot features within FEATURE_TOL': num(c.get('published_shot_features_max_abs_diff'), np.inf) <= tol,
        'manifest: published class means within MEAN_COS_MIN': num(c.get('published_class_mean_cosine_min'), -np.inf) >= cos_min,
        'manifest: official data md5': man2.get('data_md5_matches_official') is True,
        'manifest: tolerances are those of the plan': num(mt.get('FEATURE_TOL'), None) == tol and num(mt.get('MEAN_COS_MIN'), None) == cos_min,
        'manifest: checkpoint SHA-256 equals that of the step-1 manifest': bool(man2.get('ckpt_sha256')) and man2.get('ckpt_sha256') == man1.get('ckpt_sha256'),
        'manifest: checkpoint iteration': man2.get('ckpt_train_iter') == it and man1.get('ckpt_train_iter') == it,
        'manifest: array hash equals the file': man2.get('features_sha256_of_arrays') == novel_hash,
        'step-1 manifest: array hash equals the standard features': man1.get('features_sha256_of_arrays') == feat_hash,
        'manifest: published features file SHA-256 equals the file': bool(file_sha) and man2.get('published_features_sha256') == file_sha.get('feat'),
        'manifest: E9.1 file SHA-256 equals the file': bool(file_sha) and man2.get('e91_file_sha256') == file_sha.get('cec_novel'),
    }
    pinned = N.get('sha256_of_arrays')
    if not test:
        need['plan: array hash (if pinned)'] = pinned is None or pinned == novel_hash
    F, L, I = novel.get('novel_train_feats'), novel.get('novel_train_labels'), novel.get('novel_train_index')
    shapes = (F is not None and L is not None and I is not None and F.dtype == np.float32 and list(F.shape) == list(N['shape'])
              and L.dtype == np.int64 and I.dtype == np.int64 and L.shape == (F.shape[0],) and I.shape == (F.shape[0],) and len(novel) == 3)
    need['arrays: names, shapes and types'] = bool(shapes)
    info = {}
    if shapes:
        need['arrays: finite'] = bool(np.isfinite(F).all())
        cnt = np.bincount(L, minlength=N_CLASSES) if L.min() >= 0 else np.zeros(N_CLASSES, dtype=np.int64)
        need['arrays: 500 images of each novel class, no other class'] = bool(L.min() >= N_BASE and L.max() < N_CLASSES and (cnt[N_BASE:] == N['per_class']).all())
        need['arrays: index and labels equal the E9.1 file'] = bool(np.array_equal(I, cec_novel['novel_train_index']) and np.array_equal(L, cec_novel['novel_train_labels']))
        where = {int(v): i for i, v in enumerate(I)}
        s_idx, s_lab, s_feat = feat['session_index'], feat['session_labels'], feat['session_feats']
        inside = all(int(v) in where for v in s_idx.reshape(-1))
        need['arrays: the standard support images are inside'] = bool(inside)
        if inside:
            pos = np.array([where[int(v)] for v in s_idx.reshape(-1)])
            mine = F[pos].reshape(s_feat.shape)
            diff = float(np.abs(mine.astype(np.float64) - s_feat.astype(np.float64)).max())
            cos = []
            for k in range(s_lab.shape[0]):
                for cl in np.unique(s_lab[k]):
                    a = mine[k][s_lab[k] == cl].astype(np.float64).mean(0)
                    b = s_feat[k][s_lab[k] == cl].astype(np.float64).mean(0)
                    cos.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
            need['arrays: standard support labels'] = bool((L[pos].reshape(s_lab.shape) == s_lab).all())
            need['arrays: standard support features within FEATURE_TOL of the step-1 file'] = diff <= tol
            need['arrays: standard class means, cosine >= MEAN_COS_MIN'] = min(cos) >= cos_min
            info.update(standard_support_max_abs_diff=diff, standard_class_mean_cosine_min=min(cos),
                        standard_support_bitwise_equal=bool(np.array_equal(mine, s_feat)))
    info.update(manifest_shot_max_abs_diff=c.get('published_shot_features_max_abs_diff'), manifest_class_mean_cosine_min=c.get('published_class_mean_cosine_min'),
                manifest_bitwise_equal=c.get('published_shot_features_bitwise_equal'), manifest_versions=man2.get('versions'),
                ckpt_sha256=man2.get('ckpt_sha256'))
    return {k: bool(v) for k, v in need.items()}, info


# ---------------------------------------------------------------- the episode path
def simulate_episode(feat, novel, episode, base_seed, rep, model, seeds, wt, dts):
    """One episode on the devices `seeds`: the E9 builder, then e36_sim.simulate_last36 with the 19 policies."""
    fe, rec = e9s.episode_features(feat, novel, episode, base_seed)
    task = e9s.build_task(fe, rep)
    return e36s.simulate_last36(task, model, seeds, wt, dts, POL), rec, task


def route_checked(task, model, seeds, wt, dts, j, res):
    """routing arrays of one episode, every recomputed prediction checked against `res` (arrays of the engine)."""
    out, bad = rt.route_seeds(task, model, seeds, wt, dts, j, res=res, read_index=IND, pol_index={p: POL.index(p) for p in POL})
    return {f'route_{k}': v for k, v in out.items()}, bad


def run_episodes(feat, novel, eps, settings, seeds, model_of, wt, dts, base_seed, log=None, j_route=None):
    """The episodes `eps` x devices for every setting; arrays <repr>_<model>_<array> with axes (episode, device, ...).
    With j_route (offset index) also the routing arrays; a prediction that does not reproduce the engine stops the run."""
    feats_ep, draws = [], []
    for e in eps:
        fe, rec = e9s.episode_features(feat, novel, e, base_seed)
        feats_ep.append(fe)
        draws.append(rec)
    R, times = {}, {}
    for rep, mod, _ in settings:
        t0 = time.time()
        for i in range(len(eps)):
            task, model = e9s.build_task(feats_ep[i], rep), model_of(mod)
            r = e36s.simulate_last36(task, model, seeds, wt, dts, POL)
            if j_route is not None:
                ro, bad = route_checked(task, model, seeds, wt, dts, j_route, r)
                if bad:
                    raise SystemExit(f'routing predictions differ from the engine ({rep} + {mod}, episode {eps[i]}): {bad[:5]}: stop. No new number was written.')
                r = dict(r, **ro)
            for k in RUN_KEYS + (ROUTE_KEYS if j_route is not None else []):
                key = f'{rep}_{mod}_{k}'
                if key not in R:
                    R[key] = np.empty((len(eps),) + np.shape(r[k]))      # float64, as in the E9 runs file
                R[key][i] = r[k]
        times[f'{rep}_{mod}'] = time.time() - t0
        if log:
            log(f'{rep} + {mod}: {len(eps)} episodes done ({times[f"{rep}_{mod}"]:.0f} s)')
    return R, draws, times


def setting_arrays(R, rep, mod):
    return {k: R[f'{rep}_{mod}_{k}'] for k in RUN_KEYS + ROUTE_KEYS if f'{rep}_{mod}_{k}' in R}


# ---------------------------------------------------------------- regressions (before any new number)
def regression_e35(feat, ref, seeds, settings, model_of, wt, dts, expect, j_route):
    """R1: episode 0 through this path equals the E3.5 arrays at the rows of `seeds`, every saved array, every setting."""
    meta = meta_of(ref)
    meta_ok = bool(all(meta.get(k) == v for k, v in expect.items()) and meta.get('policies') == POL
                   and all(s in meta.get('seeds', []) for s in seeds))
    out = {}
    if not meta_ok:
        return {'R1 meta': dict(ok=False, mismatching=['meta'], seeds=seeds)}
    rows = [meta['seeds'].index(s) for s in seeds]
    for rep, mod, _ in settings:
        r, _, task = simulate_episode(feat, None, 0, 0, rep, model_of(mod), seeds, wt, dts)
        bad = [k for k in E35_KEYS if not np.array_equal(np.asarray(r[k]), ref[f'{rep}_{mod}_{k}'][rows], equal_nan=True)]
        out[f'R1 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, seeds=list(seeds), arrays=len(E35_KEYS))
        pub = {k: ref[f'{rep}_{mod}_{k}'][rows] for k in KEYS + ['acc_nodrift']}       # the published arrays themselves
        _, bad = route_checked(task, model_of(mod), seeds, wt, dts, j_route, pub)
        out[f'RT1 {rep} {mod}'] = dict(ok=not bad, mismatching=bad[:10], seeds=list(seeds))
    return out


def regression_e9(feat, novel, ref, episode, seeds, settings, model_of, wt, dts, base_seed, expect, j_route):
    """R2: this path with the features of the E9 file equals its arrays at (episode, rows of `seeds`), every setting."""
    meta = meta_of(ref)
    meta_ok = bool(all(meta.get(k) == v for k, v in expect.items()) and meta.get('policies') == POL
                   and meta.get('episode_base_seed') == base_seed and all(s in meta.get('seeds', []) for s in seeds)
                   and 0 < episode <= int(meta.get('n_episodes', -1)))
    out = {}
    if not meta_ok:
        return {'R2 meta': dict(ok=False, mismatching=['meta'], episode=episode, seeds=seeds)}
    rows = [meta['seeds'].index(s) for s in seeds]
    for rep, mod, _ in settings:
        r, rec, task = simulate_episode(feat, novel, episode, base_seed, rep, model_of(mod), seeds, wt, dts)
        bad = [k for k in RUN_KEYS if not np.array_equal(np.asarray(r[k]), ref[f'{rep}_{mod}_{k}'][episode][rows], equal_nan=True)]
        d = meta['draws'][episode]
        if rec['order'] != d['order'] or rec['support_index'] != d['support_index']:
            bad.append('draws')
        out[f'R2 {rep} {mod}'] = dict(ok=not bad, mismatching=bad, episode=episode, seeds=list(seeds), arrays=len(RUN_KEYS))
        pub = {k: ref[f'{rep}_{mod}_{k}'][episode][rows] for k in KEYS + ['acc_nodrift']}
        _, bad = route_checked(task, model_of(mod), seeds, wt, dts, j_route, pub)
        out[f'RT2 {rep} {mod}'] = dict(ok=not bad, mismatching=bad[:10], episode=episode, seeds=list(seeds))
    return out


def check_draws(novel, meta9, base_seed, episodes):
    """D: class order and support images of every random episode equal the draws recorded with the E9 arrays."""
    bad = []
    for e in episodes:
        order, rows = e9s.draw_episode(e, base_seed, novel['novel_train_labels'])
        rec = meta9['draws'][e]
        if [int(c) for c in order] != rec['order'] or novel['novel_train_index'][rows].tolist() != rec['support_index']:
            bad.append(int(e))
    return dict(ok=not bad and len(episodes) > 0, episodes=[int(episodes[0]), int(episodes[-1])] if len(episodes) else [], mismatching=bad)


def run_regressions(cfg, P, test, feat, cec, cec_novel, novel_for_draws, settings, model_of, wt, dts, hashes, j_route):
    """R1, RT1, R2, RT2 and D; returns the record (every check with ok and the mismatching arrays)."""
    G = cfg['regression']
    base_seed = int(cfg['common']['episode_base_seed'])
    z35, z9 = np.load(P['e35_runs'], allow_pickle=False), np.load(P['e9_runs'], allow_pickle=False)
    if test:
        s1, e2, s2 = [int(x) for x in G['code_tests']['R1_seeds']], int(G['code_tests']['R2_episode']), [int(x) for x in G['code_tests']['R2_seeds']]
        x35 = dict(features_sha256=hashes['feat'])
        x9 = dict(features_sha256=hashes['cec'], novel_features_sha256=hashes['cec_novel'])
    else:
        s1, e2, s2 = [int(x) for x in G['R1']['seeds']], int(G['R2']['episode']), [int(x) for x in G['R2']['seeds']]
        x35 = dict(config_sha256=cfg['depends_on']['configs']['e35']['canonical_sha256'], features_sha256=hashes['feat'])
        x9 = dict(config_sha256=cfg['depends_on']['configs']['e9']['canonical_sha256'], features_sha256=hashes['cec'],
                  novel_features_sha256=hashes['cec_novel'])
    reg = regression_e35(feat, z35, s1, settings, model_of, wt, dts, x35, j_route)
    reg.update(regression_e9(cec, cec_novel, z9, e2, s2, settings, model_of, wt, dts, base_seed, x9, j_route))
    m9 = meta_of(z9)
    n_draw = int(m9.get('n_episodes', 0))
    eps = list(range(1, n_draw + 1))
    reg['D draws'] = check_draws(novel_for_draws, m9, base_seed, eps) if eps and m9.get('episode_base_seed') == base_seed \
        else dict(ok=False, episodes=[], mismatching=['meta'])
    return reg


def regressions_text(reg):
    return 'regression: ' + ', '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'])}" for k, v in reg.items())


# ---------------------------------------------------------------- statements and the harm report
def b2_outcome(labels):
    """B2 on the episodes from the E9 labels of S1 - H and S3 - Hs."""
    if all(x == 'NOT EQUIVALENT ON AVERAGE' for x in labels):
        return 'REPLICATED ON AVERAGE'
    if any(x == 'EQUIVALENT ON AVERAGE' for x in labels):
        return 'NOT REPLICATED ON AVERAGE'
    return 'NOT DECIDED'


def b3_outcome(b1, removal, thr):
    if b1 != 'REPLICATED ON AVERAGE':
        return 'NOT EVALUATED'
    return 'REPLICATED ON AVERAGE' if all(np.isfinite(v) and v >= thr for v in removal.values()) else 'NOT REPLICATED ON AVERAGE'


H1_LABELS = {'a': 'SMALL ON AVERAGE', 'b': 'SMALL ON AVERAGE', 'c': 'HARM NOT SMALL ON AVERAGE', 'd': 'ALL-CLASS GAIN ON AVERAGE',
             'e': 'NOT SHOWN SMALL'}


def h1_outcome(st, margin):
    """H1 reading (a label of descriptive numbers, not a verdict) of S1 - H all-class accuracy at 1 h ("harm" means
    all-class accuracy), by its two-way 90 % interval and the range of the episode means. One case of a partition:
      a  interval inside +-margin and the standard split inside [min, max] of the episode means
      b  interval inside +-margin and the standard split above (or below) every episode mean (direction)
      c  hi90 <= -margin (S1 loses all-class accuracy beyond the margin) and -margin < standard split < 0 (the
         standard split shows a small harm); otherwise the premise of the case-c sentence fails: case e
      d  lo90 >= +margin (S1 gains all-class accuracy beyond the margin)
      e  otherwise
    Returns dict(case, label, direction, c_guard); direction is 'above' / 'below' for case b, else None; c_guard is
    True when case c fell to e by the guard."""
    lo, hi = st['lo90'], st['hi90']
    direction, c_guard = None, False
    if lo > -margin and hi < margin:
        ss, em = st['standard_split'], st['episode_means']
        if ss > em['max']:
            case, direction = 'b', 'above'
        elif ss < em['min']:
            case, direction = 'b', 'below'
        else:
            case = 'a'
    elif hi <= -margin:
        case = 'c'
        if not -margin < st['standard_split'] < 0:
            case, c_guard = 'e', True
    elif lo >= margin:
        case = 'd'
    else:
        case = 'e'
    return dict(case=case, label=H1_LABELS[case], direction=direction, c_guard=c_guard)


H1_HIGHER_LOWER = {'above': 'higher', 'below': 'lower'}


def is_sentence_setting(rep, mod, cfg):
    """True only for the setting for which the plan writes the H1 sentence (the primary setting)."""
    return f'{rep}_{mod}' == cfg['harm_report']['H1_reading']['sentence_setting']


def h1_sentence(h1, H, st, sentence_setting):
    """the one sentence the plan prescribes for the case, filled with the numbers of st (the two-way statistic of
    S1 - H all-class at 1 h); None for case e and for every setting other than the one named in the plan."""
    t = H['H1_reading']['sentences'][h1['case']]
    if t is None or not sentence_setting:
        return None
    em = st['episode_means']
    return t.format(mean=st['mean'], lo90=st['lo90'], hi90=st['hi90'], min=em['min'], max=em['max'], ss=st['standard_split'],
                    pct=st['standard_split_percentile'], higher_lower=H1_HIGHER_LOWER.get(h1['direction'], ''))


B1_FROM_V1 = {'PRESENT ON AVERAGE': 'REPLICATED ON AVERAGE', 'BELOW THE THRESHOLD ON AVERAGE': 'NOT REPLICATED ON AVERAGE',
              'NOT DECIDED': 'NOT DECIDED'}


def harm_report(R, cfg, cfg3, dn, j_dec, R9=None, sentence=False):
    """The quantities of the E3.6R item for E3.5, on the episodes (IND; statistics two-way over the random episodes x
    devices, the standard split as the reference). R9: the E9 arrays of the same setting (CEC, the same episodes)."""
    H = cfg['harm_report']
    margin = cfg3['rules']['equivalence_margin_pp']
    acc = lambda Z, key, p, j: pct(Z[key][:, :, IND, POL.index(p), j])          # noqa: E731
    newest = lambda Z, p, j: pct(Z['acc_sess'][:, :, IND, POL.index(p), j, -1])  # noqa: E731
    out = {}
    sw = pct(R['acc_nodrift'])
    assert np.array_equal(sw, np.repeat(sw[:, :1], sw.shape[1], axis=1)), 'software accuracy differs between devices'
    out['software_pct'] = {name: tw_ref(sw[:, :, i]) for i, name in enumerate(('base', 'novel', 'all'))}
    out['software_pct']['HM'] = tw_ref(hm(sw[:, :, 0], sw[:, :, 1]))
    out['software_per_episode_pct'] = {name: sw[:, 0, i].tolist() for i, name in enumerate(('base', 'novel', 'all'))}
    out['bias_H_minus_S1_base_1h'] = tw_ref(acc(R, 'acc_base', 'H', j_dec) - acc(R, 'acc_base', 'S1', j_dec))   # = V1, repeated here
    y = acc(R, 'acc_all', 'S1', j_dec) - acc(R, 'acc_all', 'H', j_dec)
    s = tw_ref(y)
    em = y[1:].mean(1)
    h1 = h1_outcome(s, margin)
    s.update(H1=h1['label'], H1_case=h1['case'], H1_direction=h1['direction'], H1_c_guard=h1['c_guard'],
             H1_sentence=h1_sentence(h1, H, s, sentence),
             share_of_episode_means_inside_margin=float((np.abs(em) < margin).mean()),
             share_of_episode_means_at_or_below_minus_margin=float((em <= -margin).mean()))
    out['S1_minus_H_all_1h'] = s
    out['S1_minus_H_all_by_offset'] = [tw_ref(acc(R, 'acc_all', 'S1', j) - acc(R, 'acc_all', 'H', j)) for j in range(len(dn))]
    hm_of = lambda Z, p: hm(acc(Z, 'acc_base', p, j_dec), acc(Z, 'acc_novel', p, j_dec))   # noqa: E731
    out['HM_1h'] = {p: dict(per_device=tw_ref(hm_of(R, p)),
                            of_means=float(hm(acc(R, 'acc_base', p, j_dec)[1:].mean(), acc(R, 'acc_novel', p, j_dec)[1:].mean())))
                    for p in H['policies_hm']}
    out['HM_1h_S1_minus_H'] = tw_ref(hm_of(R, 'S1') - hm_of(R, 'H'))
    rel = {}
    for a, b in H['newest_pairs']:
        rows = []
        for j, on in enumerate(dn):
            d, C = newest(R, a, j) - newest(R, b, j), newest(R, b, j)
            sd, sc = tw_ref(d), tw_ref(C)
            dm, cm = d[1:].mean(1), C[1:].mean(1)
            ep = [float(100 * x / c) if c > 0 else None for x, c in zip(dm, cm)]
            rows.append(dict(offset=on, control=sc, difference_pp=sd, relative=rel_diff(sd, sc['mean']),
                             episode_relative_pct=quartiles(ep), episodes_with_zero_control=int(sum(v is None for v in ep))))
        rel[f'{a} - {b}'] = rows
    out['newest_relative'] = rel
    # the components that show the structure of the harm (two-way, pp): base, novel, all-class, newest, HM
    comp = {}
    for a, b in H['component_pairs']:
        comp[f'{a} - {b}'] = dict(base=tw_ref(acc(R, 'acc_base', a, j_dec) - acc(R, 'acc_base', b, j_dec)),
                                  novel=tw_ref(acc(R, 'acc_novel', a, j_dec) - acc(R, 'acc_novel', b, j_dec)),
                                  all=tw_ref(acc(R, 'acc_all', a, j_dec) - acc(R, 'acc_all', b, j_dec)),
                                  newest=tw_ref(newest(R, a, j_dec) - newest(R, b, j_dec)),
                                  HM=tw_ref(hm_of(R, a) - hm_of(R, b)))
    out['components_1h'] = comp
    out['levels_components_1h'] = {p: dict(base=tw_ref(acc(R, 'acc_base', p, j_dec)), novel=tw_ref(acc(R, 'acc_novel', p, j_dec)),
                                           newest=tw_ref(newest(R, p, j_dec)), HM=tw_ref(hm_of(R, p)))
                                   for p in H['component_levels']}
    if 'route_novel_to_base' in R:
        out['routing_1h'] = routing_report(R, H)
    if R9 is not None:                    # the same at 1 h on the CEC features (E9: the same episodes, devices 20-29)
        E = min(R['acc_all'].shape[0], R9['acc_all'].shape[0])
        Z = {k: v[:E] for k, v in R9.items()}
        sw9 = pct(Z['acc_nodrift'])
        cec = dict(episodes=int(E - 1), software_pct={name: tw_ref(sw9[:, :, i]) for i, name in enumerate(('base', 'novel', 'all'))})
        cec['software_pct']['HM'] = tw_ref(hm(sw9[:, :, 0], sw9[:, :, 1]))
        cec['software_cfscil_minus_cec_per_episode_pp'] = {name: quartiles(sw[1:E, 0, i] - sw9[1:E, 0, i]) for i, name in enumerate(('base', 'novel', 'all'))}
        cec['bias_H_minus_S1_base_1h'] = tw_ref(acc(Z, 'acc_base', 'H', j_dec) - acc(Z, 'acc_base', 'S1', j_dec))
        cec['S1_minus_H_all_1h'] = tw_ref(acc(Z, 'acc_all', 'S1', j_dec) - acc(Z, 'acc_all', 'H', j_dec))
        cec['HM_1h'] = {p: dict(per_device=tw_ref(hm_of(Z, p))) for p in H['policies_hm']}
        cec['components_1h'] = {f'{a} - {b}': dict(base=tw_ref(acc(Z, 'acc_base', a, j_dec) - acc(Z, 'acc_base', b, j_dec)),
                                                   novel=tw_ref(acc(Z, 'acc_novel', a, j_dec) - acc(Z, 'acc_novel', b, j_dec)),
                                                   all=tw_ref(acc(Z, 'acc_all', a, j_dec) - acc(Z, 'acc_all', b, j_dec)),
                                                   HM=tw_ref(hm_of(Z, a) - hm_of(Z, b)))
                                for a, b in H['component_pairs']}
        cec['newest_relative_1h'] = {}
        for a, b in H['newest_pairs']:
            sd, sc = tw_ref(newest(Z, a, j_dec) - newest(Z, b, j_dec)), tw_ref(newest(Z, b, j_dec))
            cec['newest_relative_1h'][f'{a} - {b}'] = dict(control=sc, difference_pp=sd, relative=rel_diff(sd, sc['mean']))
        out['cec_same_episodes'] = cec
    return out


def routing_report(R, H):
    """where the queries go at 1 h (IND), %, two-way over the random episodes x devices, standard split as reference."""
    P = list(rt.ROUTE_POLICIES)
    out = {}
    for pi, p in enumerate(P):
        out[p] = dict(novel_to_base=tw_ref(pct(R['route_novel_to_base'][:, :, pi])),
                      newest_wrong={g: tw_ref(pct(R['route_newest_wrong'][:, :, pi, gi])) for gi, g in enumerate(rt.GROUPS)},
                      older_into={g: tw_ref(pct(R['route_older_into'][:, :, pi, gi])) for gi, g in enumerate(rt.GROUPS)},
                      base_into={g: tw_ref(pct(R['route_base_into'][:, :, pi, gi])) for gi, g in enumerate(rt.GROUPS)})
    diffs = {}
    for a, b in H['routing_differences']:
        ia, ib = P.index(a), P.index(b)
        diffs[f'{a} - {b}'] = dict(
            novel_to_base=tw_ref(pct(R['route_novel_to_base'][:, :, ia] - R['route_novel_to_base'][:, :, ib])),
            newest_wrong_base=tw_ref(pct(R['route_newest_wrong'][:, :, ia, 0] - R['route_newest_wrong'][:, :, ib, 0])),
            older_into_base=tw_ref(pct(R['route_older_into'][:, :, ia, 0] - R['route_older_into'][:, :, ib, 0])))
    out['differences'] = diffs
    return out


def evaluate351(R, cfg, cfg3, dn, j_dec, primary, R9=None, setting=None):
    """Everything of one setting. R[k][0] is the standard split (reference only), R[k][1:] the random episodes.
    setting: (representation, device model); the H1 sentence is written only if it is the setting that the plan names
    (harm_report.H1_reading.sentence_setting), decided here."""
    sentence = setting is not None and is_sentence_setting(setting[0], setting[1], cfg)
    S = cfg['statements']
    v3_names = [f'{a} - {c}' for a, c in S['V3']['pairs']]
    b2_names = [f'{a} - {c}' for a, c in S['B2']['pairs']]
    cfg9 = dict(statements=dict(V1=S['V1'], V3=dict(S['V3'], pairs=list(S['V3']['pairs']) + list(S['B2']['pairs'])), V4=S['V4']),
                reported=cfg['reported'])
    d = e9sim.evaluate(R, cfg9, cfg3, dn, j_dec, primary)          # V1-V4, levels and software of E9, unchanged
    q1 = d.pop('V3')
    d['V3'] = {k: q1[k] for k in v3_names}
    E = R['acc_all'].shape[0] - 1
    st = {}
    b1 = B1_FROM_V1[d['V1_bias_1h']['outcome']]
    st['B1'] = dict(outcome=b1, V1=d['V1_bias_1h']['outcome'], note='the V1 rule (lower end of the two-way 95 % interval above 2 pp)')
    st['B2'] = dict(outcome=b2_outcome([q1[k]['outcome'] for k in b2_names]), tests={k: q1[k] for k in b2_names})
    thr = cfg3['parts']['S']['removal_threshold']
    ref_name = ' - '.join(S['B3']['reference'])
    cand = {p: f'{p} - {S["B3"]["control"]}' for p in S['B3']['policies']}
    assert ref_name in q1 and all(v in q1 for v in cand.values()), 'B3 needs its pairs among the two-way Q1 blocks'
    r_ref = q1[ref_name]['largest_abs_mean']
    removal = {p: float(1.0 - q1[v]['largest_abs_mean'] / r_ref) if r_ref > 0 else float('nan') for p, v in cand.items()}
    st['B3'] = dict(outcome=b3_outcome(b1, removal, thr), removal=removal, threshold=thr,
                    r_max={k: q1[k]['largest_abs_mean'] for k in [ref_name] + list(cand.values())})
    # the per-episode rules of E3.5 on the 10 devices of each episode (descriptions: they depend on the power of 10 devices)
    per = [e35sim.statements({k: R[k][e] for k in KEYS}, cfg3, dn, j_dec) for e in range(E + 1)]
    cnt = lambda f: dict(count=int(sum(bool(f(p)) for p in per[1:])), of=E, standard_split=bool(f(per[0])))   # noqa: E731
    st['per_episode_rules_of_E35'] = dict(
        B1=cnt(lambda p: p['B1']['replicated']), B2=cnt(lambda p: p['B2']['replicated']), B3=cnt(lambda p: p['B3']['replicated'] is True),
        all=cnt(lambda p: p['all_replicated']),
        removal={q: dict(episodes=quartiles([p['B3']['removal'][q] for p in per[1:]]), standard_split=per[0]['B3']['removal'][q],
                         share_at_or_above_threshold=float(np.mean([p['B3']['removal'][q] >= thr for p in per[1:]])))
                 for q in S['B3']['policies']})
    d['statements_E35'] = st
    d['harm_report'] = harm_report(R, cfg, cfg3, dn, j_dec, R9, sentence)
    return d


def evaluate_settings(R, R9_of, settings, cfg, cfg3, dn, j_dec, test):
    """the loop of main() over the settings: R holds <repr>_<model>_<array>; R9_of(rep, mod) the CEC arrays."""
    out, text = {}, []
    for rep, mod, role in settings:
        primary = role == 'primary'
        d = evaluate351(setting_arrays(R, rep, mod), cfg, cfg3, dn, j_dec, primary and not test, R9_of(rep, mod), setting=(rep, mod))
        out[f'{rep}_{mod}'] = dict(representation=rep, device_model=mod, role=role, **d)
        text.append(text_of(f'[{rep} + {mod}] ({role}{"; statements count" if primary and not test else "; reported only"})', d, dn, j_dec))
    return out, text


# ---------------------------------------------------------------- text
def f2(s, lo='lo95', hi='hi95', d=2):
    return 'n/a' if s is None else f"{s['mean']:+.{d}f} [{s[lo]:+.{d}f}, {s[hi]:+.{d}f}]"


def lv(s, d=2):
    return f"{s['mean']:.{d}f} [{s['lo95']:.{d}f}, {s['hi95']:.{d}f}]"


def text_of(title, d, dn, j):
    L = [e9sim.text_block(title, d, dn, j)]
    st = d['statements_E35']
    b2 = st['B2']['tests']
    pe = st['per_episode_rules_of_E35']
    L.append(f"  B1 bias present (V1 rule): {st['B1']['outcome']} | per-episode rule of E3.5 holds in {pe['B1']['count']} of {pe['B1']['of']} episodes"
             f" (standard split: {'yes' if pe['B1']['standard_split'] else 'no'})")
    L.append('  B2 S1 and S3 leave it: ' + '; '.join(f"{k} {v['outcome']} ({v['tests_inside']} inside, {v['tests_inconclusive']} inconclusive, "
                                                     f"{v['tests_outside']} outside; largest |mean| {v['largest_abs_mean']:.2f} pp)" for k, v in b2.items())
             + f" -> {st['B2']['outcome']} | per-episode rule of E3.5 in {pe['B2']['count']} of {pe['B2']['of']}")
    L.append(f"  B3 recalibration removes it: removal " + ', '.join(f"{p} {v * 100:.1f} %" for p, v in st['B3']['removal'].items())
             + f" (largest |two-way mean| over the 28 tests; threshold {st['B3']['threshold'] * 100:.0f} %) -> {st['B3']['outcome']}"
             + f" | per episode: " + '; '.join(f"{p} median {v['episodes']['median'] * 100:.1f} % (min {v['episodes']['min'] * 100:.1f}), "
                                              f"{v['share_at_or_above_threshold'] * 100:.0f} % of the episodes at or above"
                                              for p, v in pe['removal'].items() if v['episodes'])
             + f"; rule of E3.5 in {pe['B3']['count']} of {pe['B3']['of']} (all three: {pe['all']['count']})")
    h = d['harm_report']
    sw = h['software_pct']
    L.append(f"  harm report at {dn[j]} (IND): software base {lv(sw['base'])}, novel {lv(sw['novel'])} (standard split {sw['novel']['standard_split']:.2f}, "
             f"above {sw['novel']['standard_split_percentile']:.0f} % of the episodes; episodes {sw['novel']['episode_means']['min']:.2f}-{sw['novel']['episode_means']['max']:.2f}), "
             f"all {lv(sw['all'])}, HM {lv(sw['HM'])} %")
    s = h['S1_minus_H_all_1h']
    L.append(f"    S1 - H all-class: {f2(s)} pp (90 % {f2(s, 'lo90', 'hi90')}; df {s['df_used']}) -> H1 reading {s['H1']} (case {s['H1_case']}) | episodes "
             f"{s['episode_means']['min']:+.2f} to {s['episode_means']['max']:+.2f}, {s['share_of_episode_means_inside_margin'] * 100:.0f} % inside +-1 pp (1 h) | "
             f"standard split {s['standard_split']:+.2f} | HM of S1 - H {f2(h['HM_1h_S1_minus_H'])} pp")
    L.append(f"    H1 sentence: {s['H1_sentence'] if s['H1_sentence'] else '(none: the numbers only)'}"
             + (' [case c fell to e: the standard split is at or below -1 pp]' if s.get('H1_c_guard') else ''))
    L.append('    HM (mean of the per-device HM; HM of the means): ' + '; '.join(f"{p} {v['per_device']['mean']:.2f} ({v['of_means']:.2f})" for p, v in h['HM_1h'].items())
             + f" | S1 - H {f2(h['HM_1h_S1_minus_H'])}")
    for name, c in h['components_1h'].items():
        L.append(f"    {name} components at {dn[j]} (pp): base {f2(c['base'])}, novel {f2(c['novel'])}, all {f2(c['all'])}, newest {f2(c['newest'])}, "
                 f"HM {f2(c['HM'])} | standard split: base {c['base']['standard_split']:+.2f}, novel {c['novel']['standard_split']:+.2f}, "
                 f"all {c['all']['standard_split']:+.2f}, HM {c['HM']['standard_split']:+.2f}")
    L.append('    levels (%): ' + '; '.join(f"{p} base {lv(v['base'])}, novel {lv(v['novel'])}, HM {lv(v['HM'])}" for p, v in h['levels_components_1h'].items()))
    ro = h.get('routing_1h')
    if ro:
        for p in rt.ROUTE_POLICIES:
            x = ro[p]
            L.append(f"    routing {p} at {dn[j]} (%): novel queries into base {lv(x['novel_to_base'])} (episodes {x['novel_to_base']['episode_means']['min']:.1f}-"
                     f"{x['novel_to_base']['episode_means']['max']:.1f}, standard split {x['novel_to_base']['standard_split']:.1f}); newest wrong into base / older / newest "
                     + ' / '.join(f"{x['newest_wrong'][g]['mean']:.2f}" for g in rt.GROUPS)
                     + f" (into base {lv(x['newest_wrong']['base'])}, standard split {x['newest_wrong']['base']['standard_split']:.2f}); older novel into base / older / newest "
                     + ' / '.join(f"{x['older_into'][g]['mean']:.2f}" for g in rt.GROUPS))
        L.append('    routing differences (pp): ' + '; '.join(f"{k}: novel into base {f2(v['novel_to_base'])}, newest wrong into base {f2(v['newest_wrong_base'])}"
                                                           for k, v in ro['differences'].items()))
    cec = h.get('cec_same_episodes')
    for name, rows in h['newest_relative'].items():
        x = rows[j]
        r = x['relative']
        t = (f"    {name}, newest session: {f2(x['difference_pp'])} pp on a control of {x['control']['mean']:.2f} %"
             + (f" = {f2(r, d=1)} % of the control (+-1 pp = {r['margin_pct']:.1f} %)" if r else ' (control 0)'))
        if x['episode_relative_pct']:
            t += f"; episodes {x['episode_relative_pct']['min']:+.1f} to {x['episode_relative_pct']['max']:+.1f} % (median {x['episode_relative_pct']['median']:+.1f})"
        if cec:
            c = cec['newest_relative_1h'][name]
            t += f" | CEC, same episodes: {f2(c['difference_pp'])} pp on {c['control']['mean']:.2f} %" + (f" = {c['relative']['mean']:+.1f} %" if c['relative'] else '')
        L.append(t)
    if cec:
        q = cec['software_cfscil_minus_cec_per_episode_pp']['novel']
        L.append('    CEC components (pp): ' + '; '.join(f"{k}: base {f2(v['base'])}, novel {f2(v['novel'])}, all {f2(v['all'])}, HM {f2(v['HM'])}"
                                                   for k, v in cec['components_1h'].items()))
        L.append(f"    CEC on the same {cec['episodes']} episodes: software novel {lv(cec['software_pct']['novel'])} %, C-FSCIL minus CEC per episode "
                 f"{q['min']:+.2f} to {q['max']:+.2f} pp; bias {f2(cec['bias_H_minus_S1_base_1h'])} pp; S1 - H all-class {f2(cec['S1_minus_H_all_1h'])} pp; HM "
                 + ', '.join(f"{p} {v['per_device']['mean']:.2f}" for p, v in cec['HM_1h'].items()))
    return '\n'.join(L)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--regressions_only', action='store_true', help='R1, R2 and D only (allowed while the plan is a DRAFT); writes nothing')
    ap.add_argument('--block', default=None, help='i/n: the i-th of n contiguous blocks of the episode list 0..50')
    ap.add_argument('--merge', type=int, default=None, help='n: put the n blocks together and write the outputs')
    ap.add_argument('--results_dir', default='results')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files and manifests')
    ap.add_argument('--reference', default=None, help='code test only: folder with synthetic reference files for R1 and R2')
    ap.add_argument('--test_episodes', type=int, default=4, help='random episodes of a code test (only with --synthetic)')
    args = ap.parse_args(argv)
    if args.block and args.merge:
        raise SystemExit('give --block or --merge, not both')
    if args.regressions_only and (args.block or args.merge):
        raise SystemExit('--regressions_only runs no episode: stop')
    test = args.synthetic is not None
    if test != (args.reference is not None):
        raise SystemExit('a code test needs --synthetic and --reference; a real run takes neither: stop')
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e351_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e351_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"]}')
    dep = cfg['depends_on']
    cfgs = {}
    for name, c in dep['configs'].items():
        cfgs[name] = e3sim.load_json(os.path.join(EXP, *c['path'].split('/')))
        if e3sim.canonical_sha256(cfgs[name]) != c['canonical_sha256']:
            raise SystemExit(f"{c['path']} is not the frozen file named in e351_config.json: stop")
    cfg3, cfg36, cfg9 = cfgs['e3'], cfgs['e36'], cfgs['e9']
    code_lf = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e351_config.json (LF-normalized SHA-256): {pin}: stop')
    this_lf = code_lf['e35_backbone/e351_simulation.py']
    C, C36 = cfg['common'], cfg36['common']
    if int(C['episode_base_seed']) != int(cfg9['common']['episode_base_seed']):
        raise SystemExit('the episode base seed is not that of E9: stop')
    if not test and not args.regressions_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is a DRAFT: no run on the real features (only --regressions_only): stop')
    if test and args.test_episodes < 2:
        raise SystemExit('a code test needs at least 2 random episodes: stop')
    # ---------------------------------------------------------------- outputs already written? (before any heavy step)
    n_ep = args.test_episodes if test else int(C['n_episodes'])
    eps_all = list(range(n_ep + 1))
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    block_file = lambda i, n: os.path.join(out_dir, f'e351_{DATASET}_block{i}of{n}{sfx}.npz')      # noqa: E731
    outs = [os.path.join(out_dir, f) for f in (f'e351_{DATASET}_runs{sfx}.npz', f'E351_summary_{DATASET}{sfx}.json', f'E351_summary_{DATASET}{sfx}.txt')]
    if not args.regressions_only:
        if any(os.path.exists(f) for f in outs):
            raise SystemExit('this run has already written its results: it is not run again: stop')
        if args.block:
            i, n = (int(x) for x in args.block.split('/'))
            if not 1 <= i <= n <= len(eps_all):
                raise SystemExit('--block i/n needs 1 <= i <= n <= number of episodes: stop')
            if os.path.exists(block_file(i, n)):
                raise SystemExit(f'block {i} of {n} has already written its results: it is not run again: stop')
    P = input_paths(cfg, args)
    FS = cfg['features_sha256']

    # ---------------------------------------------------------------- features
    feat = load_arrays(P['feat'])
    hashes = dict(feat=arrays_sha256(feat))
    if test == (hashes['feat'] == FS['cifar100_cfscil']):
        raise SystemExit('the real C-FSCIL features need no --synthetic and a code test must not use them: stop')
    shp = cfg['standard_features_shapes']
    bad = [k for k, v in shp.items() if k not in feat or list(feat[k].shape) != list(v)]
    if bad:
        raise SystemExit(f'the standard features do not have the shapes of the plan: {bad}: stop')
    cec, cec_novel = load_arrays(P['cec']), load_arrays(P['cec_novel'])
    hashes.update(cec=arrays_sha256(cec), cec_novel=arrays_sha256(cec_novel))
    if not test and (hashes['cec'] != FS['cifar100_cec'] or hashes['cec_novel'] != FS['cifar100_cec_novel_train']):
        raise SystemExit('the CEC feature files are not those of E9: stop')
    if test and (hashes['cec'] == FS['cifar100_cec'] or hashes['cec_novel'] == FS['cifar100_cec_novel_train']):
        raise SystemExit('a code test must not use the real CEC feature files: stop')
    man1 = e3sim.load_json(P['man1'])
    say(f"C-FSCIL features {hashes['feat'][:16]}... | CEC features {hashes['cec'][:16]}..., {hashes['cec_novel'][:16]}...")
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    settings = [tuple(s) for s in C36['settings']]
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    model_of = lambda mod: e3s.make_model(mod, C36['device_params'][mod])     # noqa: E731
    base_seed = int(C['episode_base_seed'])
    record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, features_sha256=hashes['feat'], dataset=DATASET,
                  backbone='cfscil', code_test=test, seeds=seeds)

    # ---------------------------------------------------------------- the novel-class training features (not for --regressions_only)
    novel = None
    if not args.regressions_only:
        if not (os.path.exists(P['novel']) and os.path.exists(P['man2'])):
            raise SystemExit('the novel-class training features of E3.5 step 2 or their manifest are missing: stop')
        novel = load_arrays(P['novel'])
        hashes['novel'] = arrays_sha256(novel)
        if test and pinned_novel(cfg, hashes['novel']):
            raise SystemExit('a code test must not use the real novel-class training features: stop')
        man2 = e3sim.load_json(P['man2'])
        need, info = input_checks(man2, man1, novel, feat, cec_novel, cfg, hashes['novel'], hashes['feat'], test,
                                  file_sha=dict(feat=file_sha256(P['feat']), cec_novel=file_sha256(P['cec_novel'])))
        record['input_checks'] = dict(need, **{'reported': info})
        say('input checks: ' + ', '.join(f"{k} {'ok' if v else 'FAILED'}" for k, v in need.items()))
        if not all(need.values()):
            raise SystemExit('input check failed: ' + '; '.join(k for k, v in need.items() if not v) + ': stop. No new number was written.')
        record['novel_features_sha256'] = hashes['novel']
        say(f"novel-class training features {hashes['novel'][:16]}... ({novel['novel_train_feats'].shape}); standard 5-shot images: largest "
            f"difference {info.get('standard_support_max_abs_diff', float('nan')):.2e}, class-mean cosine {info.get('standard_class_mean_cosine_min', float('nan')):.7f}")

    # ---------------------------------------------------------------- regressions R1, RT1, R2, RT2, D (before any new number)
    t0 = time.time()
    reg = run_regressions(cfg, P, test, feat, cec, cec_novel, novel if novel is not None else cec_novel, settings, model_of, wt, dts, hashes, j_dec)
    say(regressions_text(reg) + f' ({time.time() - t0:.0f} s)')
    record['regression'] = reg
    if not all(v['ok'] for v in reg.values()):
        raise SystemExit('regression check failed: ' + ', '.join(k for k, v in reg.items() if not v['ok']) + ': stop. No new number was written.')
    if args.regressions_only:
        say(f'\nregressions only: all checks IDENTICAL; nothing was written ({time.time() - t_all:.0f} s).')
        return dict(valid=True, regression=reg)

    # ---------------------------------------------------------------- episodes x devices
    os.makedirs(out_dir, exist_ok=True)
    ident = dict(config_sha256=cfg_hash, features_sha256=hashes['feat'], novel_features_sha256=hashes['novel'], seeds=seeds,
                 settings=[list(s) for s in settings], n_episodes=n_ep, driver_sha256_lf=this_lf)
    if args.block:
        eps = [int(e) for e in np.array_split(np.array(eps_all), n)[i - 1]]
        say(f'block {i} of {n}: episodes {eps[0]}-{eps[-1]}; device seeds {seeds[0]}-{seeds[-1]}')
        t0 = time.time()
        R, draws, times = run_episodes(feat, novel, eps, settings, seeds, model_of, wt, dts, base_seed, say, j_route=j_dec)
        meta = dict(ident, episodes=eps, block=[i, n], draws=draws, wall_time_s=time.time() - t0, setting_time_s=times, regression=reg)
        np.savez_compressed(block_file(i, n), meta_json=json.dumps(e3sim.jsonable(meta)), **R)
        say(f'block {i} of {n} written ({time.time() - t_all:.0f} s)')
        return dict(valid=True, block=[i, n])
    if args.merge:
        n = args.merge
        missing = [i for i in range(1, n + 1) if not os.path.exists(block_file(i, n))]
        if missing:
            raise SystemExit(f'blocks {missing} of {n} are missing: stop')
        parts = [np.load(block_file(i, n), allow_pickle=False) for i in range(1, n + 1)]
        metas = [meta_of(p) for p in parts]
        for i, mz in enumerate(metas, 1):
            if any(mz.get(k) != v for k, v in ident.items()) or mz.get('block') != [i, n]:
                raise SystemExit(f'block {i} was not written under this plan, features, device seeds, settings and driver: stop')
        if [e for mz in metas for e in mz['episodes']] != eps_all:
            raise SystemExit('the blocks do not cover the episodes of the plan in order: stop')
        keys = sorted(k for k in parts[0].files if k != 'meta_json')
        R = {k: np.concatenate([p[k] for p in parts]) for k in keys}
        draws = [d for mz in metas for d in mz['draws']]
        times = {k: float(sum(mz['setting_time_s'][k] for mz in metas)) for k in metas[0]['setting_time_s']}
        record['run_in_blocks'] = dict(n=n, episodes=[mz['episodes'] for mz in metas], wall_time_s=[mz['wall_time_s'] for mz in metas],
                                       block_files_sha256=[file_sha256(block_file(i, n)) for i in range(1, n + 1)])
        say(f'merged {n} blocks: episodes 0-{eps_all[-1]}')
    else:
        R, draws, times = run_episodes(feat, novel, eps_all, settings, seeds, model_of, wt, dts, base_seed, say, j_route=j_dec)
    record['setting_time_s'] = times
    for e, rec in enumerate(draws):
        assert rec['standard'] == (e == 0)

    # ---------------------------------------------------------------- statements, reported numbers
    z9 = np.load(P['e9_runs'], allow_pickle=False)
    settings_out = {}
    text = [f'E3.5.1 {DATASET}, C-FSCIL backbone{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'{n_ep} random episodes (those of E9; the standard split is a reference and not part of any mean, interval or count) x device seeds '
            f'{seeds[0]}-{seeds[-1]}; intervals cover episodes and devices.', regressions_text(reg), '']
    so, tx = evaluate_settings(R, lambda rep, mod: {k: z9[f'{rep}_{mod}_{k}'] for k in RUN_KEYS}, settings, cfg, cfg3, dn, j_dec, test)
    settings_out.update(so)
    text += tx
    # the standard split with the support features of the step-2 file (size of the re-extraction difference; descriptive)
    rep, mod, _ = settings[0]
    rb = e36s.simulate_last36(e9s.build_task(e9s.standard_split_from_novel(feat, novel), rep), model_of(mod), seeds, wt, dts, POL)
    ra = {k: R[f'{rep}_{mod}_{k}'][0] for k in ('acc_all', 'acc_base', 'acc_novel')}
    record['reextraction_check'] = dict(setting=f'{rep} + {mod}', largest_abs_difference_pp={
        k: float(np.nanmax(np.abs(pct(ra[k] - rb[k]).mean(0)))) for k in ('acc_all', 'acc_base', 'acc_novel')},
        note='mean over the devices of (published support features - re-extracted ones), largest over policies, read models and offsets')
    np.savez_compressed(outs[0], meta_json=json.dumps(e3sim.jsonable(dict(
        dataset=DATASET, backbone='cfscil', policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=dn, seeds=seeds,
        n_episodes=n_ep, episode_base_seed=base_seed, config_sha256=cfg_hash, features_sha256=hashes['feat'], novel_features_sha256=hashes['novel'],
        draws=draws, keys='<repr>_<model>_<array>, first two axes: episode (0 = standard split, then the random episodes of E9), device seed'))), **R)
    record.update(valid=True, n_episodes=n_ep, settings=settings_out, wall_time_s=time.time() - t_all)
    with open(outs[1], 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text) + f"\n\nRe-extraction check ({record['reextraction_check']['setting']}): largest mean difference "
    txt += ', '.join(f'{k} {v:.3f} pp' for k, v in record['reextraction_check']['largest_abs_difference_pp'].items())
    if 'run_in_blocks' in record:
        txt += f"\nRun in {record['run_in_blocks']['n']} blocks of episodes (wall time per block " + ', '.join(f'{x:.0f}' for x in record['run_in_blocks']['wall_time_s']) + ' s).'
    with open(outs[2], 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.5.1 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, settings=settings_out)


def pinned_novel(cfg, h):
    """True if the plan pins the novel-class training features and h is that hash (a code test must not use them)."""
    return cfg['novel_features'].get('sha256_of_arrays') is not None and cfg['novel_features']['sha256_of_arrays'] == h


if __name__ == '__main__':
    main()
