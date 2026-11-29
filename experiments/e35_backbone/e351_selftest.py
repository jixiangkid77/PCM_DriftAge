"""E3.5.1 self-test on synthetic data (no real feature value, no result of the paper), and the synthetic input files
of the code test of e351_simulation.py.

  python e351_selftest.py
      unit checks, in memory, on small synthetic features:
        1. the episode path for episode 0 gives the class vectors of the E3.5 path (e33_sim.build_task_general on the
           whole feature file), both representations
        2. a random episode of this path is the E9 episode: the E9 builder, the same draws for the same labels
        3. the draws of episodes 1-50 from the plan's base seed and the labels of the E9.1 file are those recorded in
           the E9 runs file (labels and recorded draws only; no feature value is read)
        4. input_checks() accepts consistent step-2 files and refuses every inconsistency it is meant to catch
           (checkpoint, iteration, a failed manifest check, tolerances, array hash, labels, index, shapes, features
           too far from the standard support images)
        5. the harm-report helpers equal those of E3.6R (e36r_reports.hm, rel_diff) and the label rules of B1-B3 and
           H1 give the outcomes of the plan
        6. evaluate351() on synthetic [episode, device] arrays: B3 removal is the ratio of the largest |two-way mean|,
           the per-episode counts are those of e35_simulation.statements, and the standard-split values in the harm
           report are the device means of episode 0 (the E3.6R item E35 numbers)
        7. the driver refuses a run on the real features while the plan is a DRAFT
        8. routing (e351_routing.py): the recomputed predictions of S1, H, S2 and the software classifier equal the
           engine's own predictions, captured from a copy of simulate_last36 with one added line (4 settings, the
           standard split and a random episode), my own routing of those captured predictions equals rt.routing,
           the driver's engine check passes and detects a changed engine value, and the routing shares add up
        9. an independent recomputation, from constructed [episode, device] arrays in which the standard split differs
           from every episode, of the harm report (components, levels, H1 case, shares, HM, relative differences, CEC
           side), the routing summary and B1-B3 with their per-episode counts
  python e351_selftest.py --make_synthetic <folder> [--episodes 4]
      writes full-size synthetic inputs (the shapes of the plan) into <folder>/inputs and synthetic reference runs
      into <folder>/reference: the E3.5 path and the E9 path on synthetic features with code-test device seeds
      900-909 (the published scripts would use the seeds of their plans, which a code test must not use)
  python e351_selftest.py --compare_block <runs file> --synthetic <folder>/inputs --episode e
      one episode alone through run_episodes() must equal its row of a merged runs file bit for bit
"""
import argparse
import copy
import inspect
import json
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
import e351_simulation as m          # noqa: E402  first: it sets up the import paths
import e9_sim as e9s                 # noqa: E402
import e3_sim as e3s                 # noqa: E402
import e33_sim as e33s               # noqa: E402
import e36_sim as e36s               # noqa: E402
import e3_simulation as e3sim        # noqa: E402
import e35_simulation as e35sim      # noqa: E402
import e36r_reports as e36r          # noqa: E402  hm(), rel_diff() of E3.6R (unchanged)
import e351_routing as rt            # noqa: E402

POL = m.POL
CODE_TEST_SEEDS = list(range(900, 910))


# ---------------------------------------------------------------- synthetic features
def _features(r, M, idx_lab, scale):
    """class-structured non-negative features: |M[c] + noise|."""
    return np.abs(M[idx_lab] + r.normal(0, scale, (len(idx_lab), M.shape[1]))).astype(np.float32)


def synthetic_set(d, layout, seed, scale=1.0, mean_scale=0.35, reextraction=1e-5):
    """Standard feature file (E1.1 / E3.5 layout) and novel-class training file (E9.1 / E3.5 step 2 layout) of one
    synthetic backbone. layout: the index and label arrays of the real split (no feature value)."""
    r = np.random.default_rng(seed)
    M = r.normal(0, mean_scale, (100, d)) + 0.3
    nl, ni = layout['novel_train_labels'], layout['novel_train_index']
    nf = _features(r, M, nl, scale)
    where = {int(v): i for i, v in enumerate(ni)}
    pos = np.array([where[int(v)] for v in layout['session_index'].reshape(-1)])
    sf = nf[pos].reshape(layout['session_index'].shape + (d,))
    sf = (sf + r.uniform(-reextraction, reextraction, sf.shape)).astype(np.float32)   # another GPU rounds differently
    feat = dict(train_base_feats=_features(r, M, layout['train_base_labels'], scale), train_base_labels=layout['train_base_labels'],
                train_base_index=layout['train_base_index'], session_feats=sf, session_labels=layout['session_labels'],
                session_index=layout['session_index'], test_feats=_features(r, M, layout['test_labels'], scale),
                test_labels=layout['test_labels'], ckpt_fc=np.zeros((0, d), dtype=np.float32))
    return feat, dict(novel_train_feats=nf, novel_train_labels=nl, novel_train_index=ni)


def small_layout(seed=4, n_train=6, n_test=4, n_novel=12):
    """index and label arrays of a small split with the structure of the real one."""
    r = np.random.default_rng(seed)
    nl = np.repeat(np.arange(60, 100), n_novel).astype(np.int64)
    ni = (1000 + r.permutation(len(nl))).astype(np.int64)
    s_lab = np.array([np.repeat(np.arange(60 + 5 * k, 65 + 5 * k), 5) for k in range(8)], dtype=np.int64)
    s_idx = np.array([[ni[np.where(nl == c)[0][j % 5]] for j, c in enumerate(row)] for row in s_lab], dtype=np.int64)
    return dict(novel_train_labels=nl, novel_train_index=ni, session_labels=s_lab, session_index=s_idx,
                train_base_labels=np.repeat(np.arange(60), n_train).astype(np.int64), train_base_index=np.arange(60 * n_train, dtype=np.int64),
                test_labels=np.repeat(np.arange(100), n_test).astype(np.int64))


def real_layout():
    """index and label arrays of the real split (E3.5 step 1 file and the E9.1 file); feature arrays are not read."""
    cfg = e3sim.load_json(os.path.join(HERE, 'e351_config.json'))
    P = {k: os.path.join(m.EXP, *v['path'].split('/')) for k, v in cfg['depends_on']['inputs'].items()}
    out = {}
    with np.load(P['feat']) as z:
        for k in ('train_base_labels', 'train_base_index', 'session_labels', 'session_index', 'test_labels'):
            out[k] = z[k]
    with np.load(P['cec_novel']) as z:
        for k in ('novel_train_labels', 'novel_train_index'):
            out[k] = z[k]
    return out


def manifests(feat, novel, cec_novel, ckpt='synthetic-checkpoint', it=69501, feature_tol=1e-4, mean_cos_min=0.999999, file_sha=None):
    """step-1 and step-2 manifests of synthetic files, with the checks of e35_2_extract_novel_train.py."""
    man1 = dict(dataset='cifar100', backbone='synthetic stand-in (code test)', ckpt_sha256=ckpt, ckpt_train_iter=it,
                features_sha256_of_arrays=m.arrays_sha256(feat), data_md5_matches_official=True)
    F, L, I = novel['novel_train_feats'], novel['novel_train_labels'], novel['novel_train_index']
    where = {int(v): i for i, v in enumerate(I)}
    s_idx, s_lab, s_feat = feat['session_index'], feat['session_labels'], feat['session_feats']
    pos = np.array([where[int(v)] for v in s_idx.reshape(-1)])
    mine = F[pos].reshape(s_feat.shape)
    cos = []
    for k in range(s_lab.shape[0]):
        for c in np.unique(s_lab[k]):
            a, b = mine[k][s_lab[k] == c].astype(np.float64).mean(0), s_feat[k][s_lab[k] == c].astype(np.float64).mean(0)
            cos.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
    cnt = np.bincount(L, minlength=100)[60:]
    checks = dict(n_images=int(len(L)), feature_shape=list(F.shape), images_per_class_min_max=[int(cnt.min()), int(cnt.max())],
                  all_classes_have_500=bool((cnt == 500).all()), all_finite=bool(np.isfinite(F).all()),
                  index_equals_e91=bool(np.array_equal(I, cec_novel['novel_train_index'])),
                  labels_equal_e91=bool(np.array_equal(L, cec_novel['novel_train_labels'])),
                  published_shots_inside_extracted_set=True, published_shot_labels_equal=bool((L[pos].reshape(s_lab.shape) == s_lab).all()),
                  published_shot_features_bitwise_equal=bool(np.array_equal(mine, s_feat)),
                  published_shot_features_max_abs_diff=float(np.abs(mine.astype(np.float64) - s_feat).max()),
                  published_class_mean_cosine_min=min(cos))
    man2 = dict(dataset='cifar100', backbone='synthetic stand-in (code test)', ckpt_sha256=ckpt, ckpt_train_iter=it, data_md5_matches_official=True,
                versions=dict(note='synthetic'), tolerances=dict(FEATURE_TOL=feature_tol, MEAN_COS_MIN=mean_cos_min), checks=checks,
                features_sha256_of_arrays=m.arrays_sha256(novel))
    if file_sha:
        man2.update(published_features_sha256=file_sha['feat'], e91_file_sha256=file_sha['cec_novel'])
    return man1, man2


# ---------------------------------------------------------------- independent re-implementations (checks 8 and 9)
def my_routing(pr, task):
    """routing of predictions written without e351_routing (query and prediction groups from the session labels)."""
    sess, L = task['sess'], task['L']
    K = int(sess.max())
    qs, ps = sess[L], sess[pr]
    qg = np.minimum(qs, 1) + (qs == K)                   # 0 base, 1 older novel, 2 newest
    pg = np.minimum(ps, 1) + (ps == K)
    into = np.array([[np.mean(pg[qg == a] == b) for b in range(3)] for a in range(3)])
    nw = qs == K
    wrong = pr[nw] != L[nw]
    return dict(novel_to_base=np.mean(ps[qs >= 1] == 0), older_into=into[1], base_into=into[0],
                newest_wrong=np.array([np.mean(wrong & (pg[nw] == g)) for g in range(3)]))


def constructed_arrays(seed, E=6, S=10, route=True, delta=None, noise=0.002):
    """[episode, device] arrays of the shapes of the driver, built so that every reported number depends on which rows
    are the random episodes: episode 0 differs from all; S1 - H all-class episode means spread across the margin;
    on episode 0 only, S2 and S2r1.2_p0 equal Hs (removal 1)."""
    r = np.random.default_rng(seed)
    nR, nP, nJ, K1 = 2, len(POL), 7, 9
    R = {k: r.uniform(0.05, 0.9, (E, S, nR, nP, nJ)) for k in e3s.METRICS}
    R['acc_sess'] = r.uniform(0.05, 0.9, (E, S, nR, nP, nJ, K1))
    iS1, iH, iHs = POL.index('S1'), POL.index('H'), POL.index('Hs')
    delta = np.array([-3.0, -0.5, -1.5, 0.2, -2.0, 0.7, -0.3, 1.4][:E] if delta is None else delta) / 100
    R['acc_all'][:, :, :, iS1] = R['acc_all'][:, :, :, iH] + delta[:, None, None, None] + r.normal(0, noise, (E, S, nR, nJ))
    for ip in (iS1, iH):
        R['acc_base'][:, :, 1, ip] = R['acc_base'][:, :, 0, ip]                 # one gain for the array: SAME = IND
    for p in ('S2', 'S2r1.2_p0'):
        for k in ('acc_base', 'acc_novel', 'capture', 'to_younger', 'acc_all'):
            R[k][0, :, :, POL.index(p)] = R[k][0, :, :, iHs]
        R['acc_sess'][0, :, :, POL.index(p)] = R['acc_sess'][0, :, :, iHs]
    R['acc_nodrift'] = np.repeat(r.uniform(0.05, 0.8, (E, 1, 3)), S, axis=1)
    R['n_clipped'] = np.zeros((E, S))
    if route:
        R['route_novel_to_base'] = r.uniform(0, 1, (E, S, 4))
        for k in ('newest_wrong', 'older_into', 'base_into'):
            R[f'route_{k}'] = r.uniform(0, 1, (E, S, 4, 3))
    return R


def my_h1(y, H, sentence_setting=True):
    """case and sentence of the H1 reading written from the plan text alone (y: S1 - H all-class, pp, [episode, device])."""
    t = e9s.two_way(y[1:], y[0])
    em, ss = y[1:].mean(1), y[0].mean()
    direction = None
    if t['lo90'] > -1 and t['hi90'] < 1:
        case, direction = ('b', 'above') if ss > em.max() else (('b', 'below') if ss < em.min() else ('a', None))
    elif t['hi90'] <= -1:
        case = 'c' if -1 < ss < 0 else 'e'
    elif t['lo90'] >= 1:
        case = 'd'
    else:
        case = 'e'
    tmpl = H['H1_reading']['sentences'][case]
    if tmpl is None or not sentence_setting:
        return case, direction, None
    return case, direction, tmpl.format(mean=y[1:].mean(), lo90=t['lo90'], hi90=t['hi90'], min=em.min(), max=em.max(), ss=ss,
                                        pct=100.0 * np.mean(em < ss), higher_lower={'above': 'higher', 'below': 'lower'}.get(direction, ''))


H1_VARIANTS = [('a', None, [-0.3, -0.5, -0.2, -0.4, -0.1, -0.3]), ('b', 'above', [0.2, -0.5, -0.2, -0.4, -0.1, -0.3]),
               ('b', 'below', [-0.8, -0.5, -0.2, -0.4, -0.1, -0.3]), ('c', None, [-0.5, -2.0, -2.5, -1.8, -2.2, -2.1]),
               ('e', None, [-1.5, -2.0, -2.5, -1.8, -2.2, -2.1]), ('d', None, [0.5, 1.5, 2.0, 1.8, 2.2, 1.6])]


def independent_check(cfg, cfg3, dn, j):
    R, R9 = constructed_arrays(91), constructed_arrays(92, route=False)
    d = m.evaluate351(R, cfg, cfg3, dn, j, False, R9, setting=('CL2N', 'PCMLike'))
    h, st = d['harm_report'], d['statements_E35']
    IND = e3s.READ_MODELS.index('IND')
    bad = []

    def close(name, a, b, tol=1e-9):
        if a is None or b is None or not np.isfinite(a) or not np.isfinite(b) or abs(a - b) > tol:
            bad.append(f'{name}: {a} vs {b}')

    tw = lambda y: e9s.two_way(y[1:], y[0])                                       # noqa: E731
    A = lambda Z, k, p, jj=j: 100 * Z[k][:, :, IND, POL.index(p), jj]              # noqa: E731
    N = lambda Z, p, jj=j: 100 * Z['acc_sess'][:, :, IND, POL.index(p), jj, -1]    # noqa: E731
    hm = lambda b, n: 2 * b * n / (b + n)                                         # noqa: E731
    HMp = lambda Z, p: hm(A(Z, 'acc_base', p), A(Z, 'acc_novel', p))               # noqa: E731
    H = cfg['harm_report']
    for a, b in H['component_pairs']:
        c = h['components_1h'][f'{a} - {b}']
        for name, y in (('base', A(R, 'acc_base', a) - A(R, 'acc_base', b)), ('novel', A(R, 'acc_novel', a) - A(R, 'acc_novel', b)),
                        ('all', A(R, 'acc_all', a) - A(R, 'acc_all', b)), ('newest', N(R, a) - N(R, b)), ('HM', HMp(R, a) - HMp(R, b))):
            t = tw(y)
            for k in ('mean', 'lo95', 'hi95', 'standard_split'):
                close(f'component {a}-{b} {name} {k}', c[name][k], t[k])
        c9 = h['cec_same_episodes']['components_1h'][f'{a} - {b}']
        for name, y in (('base', A(R9, 'acc_base', a) - A(R9, 'acc_base', b)), ('novel', A(R9, 'acc_novel', a) - A(R9, 'acc_novel', b)),
                        ('all', A(R9, 'acc_all', a) - A(R9, 'acc_all', b)), ('HM', HMp(R9, a) - HMp(R9, b))):
            close(f'CEC component {a}-{b} {name}', c9[name]['mean'], y[1:].mean())
    for p in H['component_levels']:
        L = h['levels_components_1h'][p]
        for name, y in (('base', A(R, 'acc_base', p)), ('novel', A(R, 'acc_novel', p)), ('newest', N(R, p)), ('HM', HMp(R, p))):
            close(f'level {p} {name}', L[name]['mean'], y[1:].mean())
            close(f'level {p} {name} standard split', L[name]['standard_split'], y[0].mean())
    y = A(R, 'acc_all', 'S1') - A(R, 'acc_all', 'H')
    t, em = tw(y), y[1:].mean(1)
    s = h['S1_minus_H_all_1h']
    close('S1 - H all mean', s['mean'], y[1:].mean())
    if t['lo90'] > -1 and t['hi90'] < 1:
        case = 'b' if (y[0].mean() > em.max() or y[0].mean() < em.min()) else 'a'
    else:
        case = 'c' if t['hi90'] <= -1 else ('d' if t['lo90'] >= 1 else 'e')
    if s['H1_case'] != case:
        bad.append(f'H1 case {s["H1_case"]} vs {case}')
    if s['H1_sentence'] != my_h1(y, H)[2]:
        bad.append('H1 sentence of the constructed run')
    # the H1 sentence of every case, filled from the plan text, on constructed runs built for each case
    for want, want_dir, delta in H1_VARIANTS:
        Rv = constructed_arrays(93, delta=delta, noise=0.0005)
        yv = A(Rv, 'acc_all', 'S1') - A(Rv, 'acc_all', 'H')
        case_v, dir_v, sent_v = my_h1(yv, H)
        if (case_v, dir_v) != (want, want_dir):
            bad.append(f'constructed variant {want}/{want_dir} came out {case_v}/{dir_v}')
        for on in (True, False):
            sv = m.evaluate351(Rv, cfg, cfg3, dn, j, False, None, setting=('CL2N', 'PCMLike') if on else ('L2', 'Hermes'))['harm_report']['S1_minus_H_all_1h']
            if (sv['H1_case'], sv['H1_direction'], sv['H1_sentence']) != (case_v, dir_v, sent_v if on else None):
                bad.append(f'H1 variant {want}/{want_dir} (sentence setting {on}): {sv["H1_case"]}/{sv["H1_direction"]}/{str(sv["H1_sentence"])[:40]}')
        if want == 'e' and not sv['H1_c_guard']:
            bad.append('case c with the standard split at or below -1 pp is not marked as fallen to e')
    close('share inside the margin', s['share_of_episode_means_inside_margin'], np.mean(np.abs(em) < 1))
    close('share at or below -1', s['share_of_episode_means_at_or_below_minus_margin'], np.mean(em <= -1))
    for jj in range(len(dn)):
        close(f'S1 - H all at offset {jj}', h['S1_minus_H_all_by_offset'][jj]['mean'], (A(R, 'acc_all', 'S1', jj) - A(R, 'acc_all', 'H', jj))[1:].mean())
    close('bias', h['bias_H_minus_S1_base_1h']['mean'], (A(R, 'acc_base', 'H') - A(R, 'acc_base', 'S1'))[1:].mean())
    close('HM S1 - H', h['HM_1h_S1_minus_H']['mean'], (HMp(R, 'S1') - HMp(R, 'H'))[1:].mean())
    for p, v in h['HM_1h'].items():
        close(f'HM {p}', v['per_device']['mean'], HMp(R, p)[1:].mean())
        close(f'HM of the means {p}', v['of_means'], float(hm(A(R, 'acc_base', p)[1:].mean(), A(R, 'acc_novel', p)[1:].mean())))
    sw = 100 * R['acc_nodrift']
    for i, k in enumerate(('base', 'novel', 'all')):
        close(f'software {k}', h['software_pct'][k]['mean'], sw[1:, :, i].mean())
    for name, rows in h['newest_relative'].items():
        a, b = name.split(' - ')
        dd, C = N(R, a) - N(R, b), N(R, b)
        close(f'relative {name}', rows[j]['relative']['mean'], 100 * dd[1:].mean() / C[1:].mean())
        dd9, C9 = N(R9, a) - N(R9, b), N(R9, b)
        close(f'CEC relative {name}', h['cec_same_episodes']['newest_relative_1h'][name]['relative']['mean'], 100 * dd9[1:].mean() / C9[1:].mean())
    close('CEC S1 - H all', h['cec_same_episodes']['S1_minus_H_all_1h']['mean'], (A(R9, 'acc_all', 'S1') - A(R9, 'acc_all', 'H'))[1:].mean())
    ro = h['routing_1h']
    for pi, p in enumerate(rt.ROUTE_POLICIES):
        close(f'route {p} novel to base', ro[p]['novel_to_base']['mean'], 100 * R['route_novel_to_base'][1:, :, pi].mean())
        close(f'route {p} novel to base, standard split', ro[p]['novel_to_base']['standard_split'], 100 * R['route_novel_to_base'][0, :, pi].mean())
        for gi, g in enumerate(rt.GROUPS):
            for key, k2 in (('newest_wrong', 'route_newest_wrong'), ('older_into', 'route_older_into'), ('base_into', 'route_base_into')):
                close(f'route {p} {key} {g}', ro[p][key][g]['mean'], 100 * R[k2][1:, :, pi, gi].mean())
    P4 = list(rt.ROUTE_POLICIES)
    for a, b in H['routing_differences']:
        ia, ib = P4.index(a), P4.index(b)
        v = ro['differences'][f'{a} - {b}']
        close(f'route diff {a}-{b} novel', v['novel_to_base']['mean'], 100 * (R['route_novel_to_base'][1:, :, ia] - R['route_novel_to_base'][1:, :, ib]).mean())
        close(f'route diff {a}-{b} newest wrong base', v['newest_wrong_base']['mean'],
              100 * (R['route_newest_wrong'][1:, :, ia, 0] - R['route_newest_wrong'][1:, :, ib, 0]).mean())
        close(f'route diff {a}-{b} older base', v['older_into_base']['mean'], 100 * (R['route_older_into'][1:, :, ia, 0] - R['route_older_into'][1:, :, ib, 0]).mean())
    # B1-B3 and the per-episode rules
    tb = tw(A(R, 'acc_base', 'H') - A(R, 'acc_base', 'S1'))
    v1 = 'PRESENT ON AVERAGE' if tb['lo95'] > 2 else ('BELOW THE THRESHOLD ON AVERAGE' if tb['hi95'] < 2 else 'NOT DECIDED')
    b1 = {'PRESENT ON AVERAGE': 'REPLICATED ON AVERAGE', 'BELOW THE THRESHOLD ON AVERAGE': 'NOT REPLICATED ON AVERAGE', 'NOT DECIDED': 'NOT DECIDED'}[v1]
    if (d['V1_bias_1h']['outcome'], st['B1']['outcome']) != (v1, b1):
        bad.append(f'V1/B1 {d["V1_bias_1h"]["outcome"]}/{st["B1"]["outcome"]} vs {v1}/{b1}')
    rmax = {}
    for a, b in (('S1', 'H'), ('S2', 'Hs'), ('S2r1.2_p0', 'Hs')):
        rmax[a] = max(abs((A(R, mt, a, jj) - A(R, mt, b, jj))[1:].mean()) for mt in ('acc_base', 'acc_novel', 'capture', 'to_younger') for jj in range(len(dn)))
    for p in ('S2', 'S2r1.2_p0'):
        close(f'B3 removal {p}', st['B3']['removal'][p], 1 - rmax[p] / rmax['S1'])
    per = [e35sim.statements({k: R[k][e] for k in m.KEYS}, cfg3, dn, j) for e in range(R['acc_all'].shape[0])]
    pe = st['per_episode_rules_of_E35']
    for name, f in (('B1', lambda q: q['B1']['replicated']), ('B2', lambda q: q['B2']['replicated']), ('B3', lambda q: q['B3']['replicated'] is True),
                    ('all', lambda q: q['all_replicated'])):
        if pe[name]['count'] != sum(bool(f(q)) for q in per[1:]) or pe[name]['standard_split'] != bool(f(per[0])):
            bad.append(f'per-episode count {name}')
    thr = cfg3['parts']['S']['removal_threshold']
    for p in cfg['statements']['B3']['policies']:
        close(f'per-episode removal share {p}', pe['removal'][p]['share_at_or_above_threshold'], np.mean([q['B3']['removal'][p] >= thr for q in per[1:]]))
    if not any(q['B3']['removal']['S2'] >= thr for q in per[:1]) or all(q['B3']['removal']['S2'] >= thr for q in per[1:]):
        bad.append('constructed arrays do not separate the standard split (B3 removal)')
    return bad


# ---------------------------------------------------------------- unit checks
def checks():
    out = []
    cfg = e3sim.load_json(os.path.join(HERE, 'e351_config.json'))
    base_seed = int(cfg['common']['episode_base_seed'])
    lay = small_layout()
    feat, novel = synthetic_set(16, lay, seed=11)
    cec, cec_novel = synthetic_set(8, lay, seed=12)

    # 1. episode 0 = the E3.5 path
    f0, rec0 = e9s.episode_features(feat, novel, 0, base_seed)
    bad = [f'{rep}/{k}' for rep in ('CL2N', 'L2') for k in ('P', 'sess', 'Q', 'L')
           if not np.array_equal(e9s.build_task(f0, rep)[k], e33s.build_task_general(feat, rep, 60, 5)[k])]
    out.append(('episode 0 through the episode path = the E3.5 path (build_task_general on the whole file)', not bad and rec0['standard'], ', '.join(bad)))

    # 2. a random episode is the E9 episode
    f1, rec1 = e9s.episode_features(feat, novel, 1, base_seed)
    order, rows = e9s.draw_episode(1, base_seed, novel['novel_train_labels'])
    ok = (rec1['order'] == [int(c) for c in order] and rec1['support_index'] == novel['novel_train_index'][rows].tolist()
          and np.array_equal(f1['test_feats'], feat['test_feats']) and np.array_equal(f1['train_base_feats'], feat['train_base_feats'])
          and not np.array_equal(f1['session_feats'], f0['session_feats']))
    f1c, rec1c = e9s.episode_features(cec, cec_novel, 1, base_seed)
    ok = ok and rec1c['order'] == rec1['order'] and rec1c['support_index'] == rec1['support_index']
    out.append(('a random episode is the E9 episode; the same draws on both backbones for the same labels', bool(ok), ''))

    # 3. the draws of the plan are those recorded by E9 (labels and recorded draws only)
    try:
        lab = real_layout()
        P9 = os.path.join(m.EXP, *cfg['depends_on']['inputs']['e9_runs']['path'].split('/'))
        with np.load(P9) as z9:
            meta9 = m.meta_of(z9)
        d = m.check_draws(dict(novel_train_labels=lab['novel_train_labels'], novel_train_index=lab['novel_train_index']), meta9, base_seed,
                          list(range(1, int(cfg['common']['n_episodes']) + 1)))
        out.append(('draws of episodes 1-50 = the draws recorded in the E9 runs file', bool(d['ok'] and d['episodes'] == [1, 50]), str(d['mismatching']) if d['mismatching'] else ''))
    except FileNotFoundError as e:
        out.append(('draws of episodes 1-50 = the draws recorded in the E9 runs file', False, f'file missing: {os.path.basename(str(e))}'))

    # 4. input_checks
    c2 = copy.deepcopy(cfg)
    c2['novel_features'].update(shape=list(novel['novel_train_feats'].shape), per_class=12)
    FSH = dict(feat='a' * 64, cec_novel='b' * 64)            # file hashes of the small split (stand-ins)
    man1, man2 = manifests(feat, novel, cec_novel, file_sha=FSH)
    man2['checks']['all_classes_have_500'] = True          # the small split has 12 images per class; the manifest flag is what is read
    nh, fh = m.arrays_sha256(novel), m.arrays_sha256(feat)
    need, info = m.input_checks(man2, man1, novel, feat, cec_novel, c2, nh, fh, test=True, file_sha=FSH)
    good = all(need.values())
    cases = []

    def refuse(name, key, man2x=None, man1x=None, novelx=None, cfgx=None, test=True, fsx=None):
        """the inconsistency must be refused, and by the check meant for it (its name contains `key`)."""
        n2 = novelx if novelx is not None else novel
        if novelx is not None and man2x is None:            # a manifest written for the changed arrays
            man2x = copy.deepcopy(man2)
            man2x['features_sha256_of_arrays'] = m.arrays_sha256(n2)
        nd, _ = m.input_checks(man2x or man2, man1x or man1, n2, feat, cec_novel, cfgx or c2, m.arrays_sha256(n2), fh, test=test, file_sha=fsx or FSH)
        failed = [k for k, v in nd.items() if not v]
        cases.append((name, any(key in k for k in failed)))

    x = copy.deepcopy(man2); x['ckpt_sha256'] = 'other'; refuse('checkpoint differs', 'checkpoint SHA-256', man2x=x)
    x = copy.deepcopy(man1); x['ckpt_train_iter'] = 69500; refuse('step-1 iteration', 'checkpoint iteration', man1x=x)
    x = copy.deepcopy(man2); x['checks']['labels_equal_e91'] = False; refuse('a manifest check false', 'manifest: labels equal E9.1', man2x=x)
    x = copy.deepcopy(man2); x['checks'].pop('all_finite'); refuse('a manifest check missing', 'manifest: finite', man2x=x)
    x = copy.deepcopy(man2); x['tolerances']['FEATURE_TOL'] = 1e-3; refuse('tolerances changed', 'tolerances', man2x=x)
    x = copy.deepcopy(man2); x['features_sha256_of_arrays'] = '0' * 64; refuse('array hash of the manifest', 'array hash equals the file', man2x=x)
    y = dict(novel); y['novel_train_labels'] = np.roll(novel['novel_train_labels'], 1); refuse('labels differ from E9.1', 'index and labels', novelx=y)
    y = dict(novel); y['novel_train_index'] = novel['novel_train_index'][::-1].copy(); refuse('index differs from E9.1', 'index and labels', novelx=y)
    y = dict(novel); y['novel_train_feats'] = novel['novel_train_feats'][:, :8].copy(); refuse('shape', 'shapes', novelx=y)
    y = dict(novel); y['novel_train_feats'] = novel['novel_train_feats'] + np.float32(1e-3); refuse('features too far from the standard support images', 'within FEATURE_TOL of the step-1 file', novelx=y)
    x = copy.deepcopy(c2); x['novel_features']['sha256_of_arrays'] = '1' * 64; refuse('hash pinned by the plan (real run)', 'pinned', cfgx=x, test=False)
    x = copy.deepcopy(man2); x['data_md5_matches_official'] = False; refuse('data md5', 'official data md5', man2x=x)
    x = copy.deepcopy(man2); x['checks']['published_class_mean_cosine_min'] = 0.99; refuse('manifest cosine', 'manifest: published class means', man2x=x)
    x = copy.deepcopy(man2); x['tolerances']['MEAN_COS_MIN'] = 1.0; x['checks']['published_class_mean_cosine_min'] = 1.0
    cx = copy.deepcopy(c2); cx['novel_features']['mean_cos_min'] = 1.0
    refuse('class-mean cosine of the arrays', 'arrays: standard class means', man2x=x, cfgx=cx)
    sup = set(int(v) for v in feat['session_index'].reshape(-1))
    row = next(i for i, v in enumerate(novel['novel_train_index']) if int(v) not in sup)
    y = dict(novel); y['novel_train_feats'] = novel['novel_train_feats'].copy(); y['novel_train_feats'][row, 0] = np.nan
    refuse('a feature not finite', 'arrays: finite', novelx=y)
    cx = copy.deepcopy(c2); cx['novel_features']['per_class'] = 13; refuse('images per class', 'arrays: 500 images', cfgx=cx)
    y = dict(novel); y['novel_train_index'] = novel['novel_train_index'].copy()
    y['novel_train_index'][int(np.where(novel['novel_train_index'] == feat['session_index'][0, 0])[0][0])] = 10 ** 9
    refuse('a standard support image missing', 'standard support images are inside', novelx=y)
    x = copy.deepcopy(man1); x['features_sha256_of_arrays'] = '0' * 64; refuse('step-1 array hash', 'step-1 manifest: array hash', man1x=x)
    refuse('published features file hash', 'published features file SHA-256', fsx=dict(FSH, feat='c' * 64))
    refuse('E9.1 file hash', 'E9.1 file SHA-256', fsx=dict(FSH, cec_novel='c' * 64))
    bad = [n for n, refused in cases if not refused]
    out.append(('input_checks accepts consistent files and refuses each inconsistency', bool(good and not bad),
                ('not accepted: ' + ', '.join(k for k, v in need.items() if not v)) if not good else ', '.join(bad)))

    # 5. helpers and label rules
    r = np.random.default_rng(7)
    b, n = r.uniform(10, 90, 50), r.uniform(1, 40, 50)
    st = dict(mean=-0.7, lo95=-1.4, hi95=0.1, lo90=-1.2, hi90=-0.1)
    rd, rd36 = m.rel_diff(st, 8.0), e36r.rel_diff(st, 8.0)
    ok = np.allclose(m.hm(b, n), e36r.hm(b, n), rtol=0, atol=1e-12) and all(abs(rd[k] - rd36[k]) < 1e-12 for k in rd36)
    lab_ok = (m.B1_FROM_V1['PRESENT ON AVERAGE'] == 'REPLICATED ON AVERAGE' and m.B1_FROM_V1['NOT DECIDED'] == 'NOT DECIDED'
              and m.b2_outcome(['NOT EQUIVALENT ON AVERAGE'] * 2) == 'REPLICATED ON AVERAGE'
              and m.b2_outcome(['NOT EQUIVALENT ON AVERAGE', 'EQUIVALENT ON AVERAGE']) == 'NOT REPLICATED ON AVERAGE'
              and m.b2_outcome(['NOT EQUIVALENT ON AVERAGE', 'EQUIVALENCE NOT SHOWN']) == 'NOT DECIDED'
              and m.b3_outcome('NOT DECIDED', {'S2': 0.99}, 0.9) == 'NOT EVALUATED'
              and m.b3_outcome('REPLICATED ON AVERAGE', {'S2': 0.95, 'S2r1.2_p0': 0.91}, 0.9) == 'REPLICATED ON AVERAGE'
              and m.b3_outcome('REPLICATED ON AVERAGE', {'S2': 0.95, 'S2r1.2_p0': 0.89}, 0.9) == 'NOT REPLICATED ON AVERAGE'
              and m.b3_outcome('REPLICATED ON AVERAGE', {'S2': float('nan'), 'S2r1.2_p0': 0.95}, 0.9) == 'NOT REPLICATED ON AVERAGE'
              and m.B1_FROM_V1['BELOW THE THRESHOLD ON AVERAGE'] == 'NOT REPLICATED ON AVERAGE' and len(m.B1_FROM_V1) == 3)
    em = dict(min=-0.6, max=-0.2)
    table = [((-0.9, 0.2, -0.4), 'a', None), ((-0.9, 0.2, -0.2), 'a', None), ((-0.9, 0.2, -0.6), 'a', None),
             ((-0.9, 0.2, -0.1), 'b', 'above'), ((-0.9, 0.2, -0.7), 'b', 'below'), ((-0.99, 0.99, -0.4), 'a', None),
             ((-2.0, -1.0, -0.4), 'c', None), ((-2.0, -1.2, -0.4), 'c', None), ((1.0, 2.0, -0.4), 'd', None), ((1.3, 2.0, -0.4), 'd', None),
             ((-1.5, -0.2, -0.4), 'e', None), ((0.2, 1.5, -0.4), 'e', None), ((-1.0, 0.0, -0.4), 'e', None), ((0.0, 1.0, -0.4), 'e', None),
             ((-1.5, 1.5, -0.4), 'e', None), ((-1.0, -0.99, -0.4), 'e', None), ((-2.0, -1.2, -0.99), 'c', None),
             ((-2.0, -1.2, -1.0), 'e', None), ((-2.0, -1.2, -1.5), 'e', None), ((-2.0, -1.2, -0.999), 'c', None),
             ((-2.0, -1.2, 0.0), 'e', None), ((-2.0, -1.2, 0.05), 'e', None)]
    wrong = []
    for (lo, hi, ss), case, direction in table:
        o = m.h1_outcome(dict(lo90=lo, hi90=hi, standard_split=ss, episode_means=em), 1.0)
        if (o['case'], o['direction'], o['label']) != (case, direction, cfg['harm_report']['H1_reading']['labels'][case]):
            wrong.append(f'{lo},{hi},{ss}: {o}')
    H = cfg['harm_report']
    stx = dict(mean=-1.6, lo90=-1.9, hi90=-1.3, standard_split=-0.47, standard_split_percentile=100.0, episode_means=dict(min=-2.4, max=-0.9))
    sent = {c: m.h1_sentence(dict(case=c, direction='above'), H, stx, True) for c in 'acde'}
    sent['b_above'] = m.h1_sentence(dict(case='b', direction='above'), H, stx, True)
    sent['b_below'] = m.h1_sentence(dict(case='b', direction='below'), H, stx, True)
    guard = m.h1_outcome(dict(lo90=-2.0, hi90=-1.2, standard_split=-1.0, episode_means=em), 1.0)
    lab_ok = (lab_ok and not wrong and sent['e'] is None and 'this trained network on this backbone' in sent['a']
              and '(S1 - H -0.47 pp) is higher than every episode mean (-2.40 to -0.90 pp)' in sent['b_above']
              and '(S1 - H -0.47 pp) is lower than every episode mean' in sent['b_below']
              and all('harm' not in sent[k] and 'all-class change' in sent[k] for k in ('a', 'b_above', 'b_below'))
              and sent['c'] == H['H1_reading']['sentences']['c'].format(mean=-1.6, lo90=-1.9, hi90=-1.3, min=-2.4, max=-0.9, ss=-0.47, pct=100.0, higher_lower='')
              and '-0.470 pp on the devices of E3.5.1, less harm than in 100 % of the episodes' in sent['c']
              and 'raises all-class accuracy' in sent['d'] and m.H1_LABELS == H['H1_reading']['labels']
              and all(m.h1_sentence(dict(case=c, direction='above'), H, stx, False) is None for c in 'abcde')   # other settings: no sentence
              and guard['case'] == 'e' and guard['c_guard'] is True
              and [m.is_sentence_setting(r_, m_, cfg) for r_, m_ in (('CL2N', 'PCMLike'), ('L2', 'PCMLike'), ('CL2N', 'Hermes'), ('L2', 'Hermes'))]
              == [True, False, False, False])
    # the setting loop of main(): only CL2N + PCMLike may get an H1 sentence (constructed case-c runs for all 4 settings)
    settings4 = [('CL2N', 'PCMLike', 'primary'), ('L2', 'PCMLike', 'native'), ('CL2N', 'Hermes', 'secondary'), ('L2', 'Hermes', 'secondary')]
    cfg3_ = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e3_config.json'))
    cfg36_ = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e36_config.json'))
    dts_ = [float(v) for v in cfg36_['common']['eval_offsets_s']]
    j_ = dts_.index(float(cfg36_['common']['decision_offset_s']))
    Rall, R9all = {}, {}
    for i, (r_, m_, _) in enumerate(settings4):
        for k, v in constructed_arrays(94 + i, delta=[-0.5, -2.0, -2.5, -1.8, -2.2, -2.1], noise=0.0005).items():
            Rall[f'{r_}_{m_}_{k}'] = v
        R9all[(r_, m_)] = constructed_arrays(98 + i, route=False)
    so, _ = m.evaluate_settings(Rall, lambda r_, m_: R9all[(r_, m_)], settings4, cfg, cfg3_, cfg36_['common']['eval_offset_names'], j_, True)
    loop_ok = [so[f'{r_}_{m_}']['harm_report']['S1_minus_H_all_1h']['H1_sentence'] is not None for r_, m_, _ in settings4] == [True, False, False, False]
    lab_ok = lab_ok and loop_ok and all(so[f'{r_}_{m_}']['harm_report']['S1_minus_H_all_1h']['H1_case'] == 'c' for r_, m_, _ in settings4)
    out.append(('harm helpers = E3.6R (hm, rel_diff); label tables of B1, B2, B3 and the H1 partition (both sides, boundaries); '
                'H1 sentence only for CL2N + PCMLike in the setting loop', bool(ok and lab_ok), '; '.join(wrong[:3]) + ('' if loop_ok else ' setting loop')))

    # 6. evaluate351 on synthetic arrays of real shape (a short simulation of 3 episodes x 3 devices, small features)
    cfg3 = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e36_config.json'))
    C36 = cfg36['common']
    dts = [float(v) for v in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j = dts.index(float(C36['decision_offset_s']))
    wt = [dd * e3s.DAY for dd in cfg36['runs']['T']['write_days']]
    mo = lambda name: e3s.make_model(name, C36['device_params'][name])          # noqa: E731
    seeds = CODE_TEST_SEEDS                                                         # the rules of E2/E3 need 10 devices
    try:
        R, draws, _ = m.run_episodes(feat, novel, [0, 1, 2, 3], [('CL2N', 'PCMLike', 'primary')], seeds, mo, wt, dts, base_seed, j_route=j)
    except SystemExit as e:                          # the driver's engine check stopped the run: report it as a failed check
        out.append(('evaluate351: B3 removal, per-episode counts of E3.5, standard-split values of the harm report', False, str(e)[:120]))
        return out
    R9, _, _ = m.run_episodes(cec, cec_novel, [0, 1, 2, 3], [('CL2N', 'PCMLike', 'primary')], seeds, mo, wt, dts, base_seed)
    Rs, R9s = m.setting_arrays(R, 'CL2N', 'PCMLike'), m.setting_arrays(R9, 'CL2N', 'PCMLike')
    d = m.evaluate351(Rs, cfg, cfg3, dn, j, False, R9s)
    st = d['statements_E35']
    q = st['B3']['r_max']
    ref = ' - '.join(cfg['statements']['B3']['reference'])
    ok = all(abs(st['B3']['removal'][p] - (1 - q[f'{p} - Hs'] / q[ref])) < 1e-12 for p in cfg['statements']['B3']['policies'])
    per = [e35sim.statements({k: Rs[k][e] for k in m.KEYS}, cfg3, dn, j) for e in range(4)]
    ok = ok and st['per_episode_rules_of_E35']['B1']['count'] == sum(p['B1']['replicated'] for p in per[1:])
    ok = ok and st['per_episode_rules_of_E35']['B1']['standard_split'] == per[0]['B1']['replicated']
    A = lambda key, p: Rs[key][0][:, m.IND, POL.index(p), j] * 100                 # noqa: E731
    h = d['harm_report']
    ok = ok and abs(h['S1_minus_H_all_1h']['standard_split'] - (A('acc_all', 'S1') - A('acc_all', 'H')).mean()) < 1e-9
    ok = ok and all(abs(h['HM_1h'][p]['per_device']['standard_split'] - e36r.hm(A('acc_base', p), A('acc_novel', p)).mean()) < 1e-9
                    for p in cfg['harm_report']['policies_hm'])
    ok = ok and abs(h['bias_H_minus_S1_base_1h']['mean'] - d['V1_bias_1h']['mean']) < 1e-12
    ok = ok and set(d['V3']) == {f'{a} - {c}' for a, c in cfg['statements']['V3']['pairs']}
    ok = ok and set(st['B2']['tests']) == {f'{a} - {c}' for a, c in cfg['statements']['B2']['pairs']}
    ok = ok and 'cec_same_episodes' in h and h['cec_same_episodes']['episodes'] == 3
    ro = h['routing_1h']
    ok = ok and all(abs(ro[p]['novel_to_base']['standard_split'] - 100 * Rs['route_novel_to_base'][0][:, pi].mean()) < 1e-9
                    for pi, p in enumerate(rt.ROUTE_POLICIES))
    c = h['components_1h']['S1 - H']
    ok = ok and abs(c['all']['mean'] - h['S1_minus_H_all_1h']['mean']) < 1e-12 and abs(c['HM']['mean'] - h['HM_1h_S1_minus_H']['mean']) < 1e-12
    ok = ok and abs(c['base']['mean'] + d['V1_bias_1h']['mean']) < 1e-12
    txt = m.text_of('[test]', d, dn, j)
    ok = ok and 'B3 recalibration removes it' in txt and 'H1 reading' in txt
    out.append(('evaluate351: B3 removal, per-episode counts of E3.5, standard-split values of the harm report', bool(ok), ''))

    # 8. routing against the engine's own predictions, and the identities of the routing shares
    src = inspect.getsource(e36s.simulate_last36)
    assert src.count('preds[pname] = pr\n') == 1
    src = src.replace('preds[pname] = pr\n', 'preds[pname] = pr\n                    _CAP[(si, rm, pname, j)] = pr.copy()\n')
    ns = dict(e36s.__dict__)
    ns['_CAP'] = {}
    exec(compile(src, 'simulate_last36 with captured predictions', 'exec'), ns)
    bad, ident_ok, n_pred = [], True, 0
    for rep, mod, _ in C36['settings']:
        for ep in (0, 2):
            fe, _ = e9s.episode_features(feat, novel, ep, base_seed)
            task, model = e9s.build_task(fe, rep), mo(mod)
            ns['_CAP'].clear()
            res = ns['simulate_last36'](task, model, seeds[:3], wt, dts, POL)
            ro, b = m.route_checked(task, model, seeds[:3], wt, dts, j, res)
            bad += [f'{rep} {mod} ep {ep}: {x}' for x in b]
            for si, seed in enumerate(seeds[:3]):
                prs_s, _ = rt.predictions(task, model, seed, wt, dts, j)
                eng = {p: ns['_CAP'][(si, 'IND', p, j)] for p in ('S1', 'H', 'S2')}
                eng['SW'] = (task['Q'] @ task['P'].T).argmax(1)
                for pi, p in enumerate(rt.ROUTE_POLICIES):
                    n_pred += 1
                    if not np.array_equal(prs_s[p], eng[p]):
                        bad.append(f'{rep} {mod} ep {ep} seed {seed} {p}: predictions differ from the engine')
                    mine = my_routing(eng[p], task)
                    for key in ('novel_to_base', 'newest_wrong', 'older_into', 'base_into'):
                        if not np.allclose(ro[f'route_{key}'][si, pi], mine[key], rtol=0, atol=1e-12):
                            bad.append(f'{rep} {mod} ep {ep} seed {seed} {p} {key}')
            prs, info = rt.predictions(task, model, seeds[0], wt, dts, j)
            qs, K = info['qs'], info['K']
            n_o, n_k = float(((qs >= 1) & (qs < K)).sum()), float((qs == K).sum())
            for pi, p in enumerate(rt.ROUTE_POLICIES):
                acc_new = (prs[p] == info['Lk'])[qs == K].mean()
                nw, oi, bi = ro['route_newest_wrong'][0, pi], ro['route_older_into'][0, pi], ro['route_base_into'][0, pi]
                ident_ok &= (abs(oi.sum() - 1) < 1e-12 and abs(bi.sum() - 1) < 1e-12 and abs(nw.sum() - (1 - acc_new)) < 1e-12
                             and abs(ro['route_novel_to_base'][0, pi] - (n_o * oi[0] + n_k * nw[0]) / (n_o + n_k)) < 1e-12)
    res_bad = dict(res)
    res_bad['acc_base'] = res['acc_base'].copy()
    res_bad['acc_base'][1, m.IND, POL.index('S2'), j] += 1e-9               # a changed engine value must be detected
    _, b2 = m.route_checked(task, model, seeds[:3], wt, dts, j, res_bad)
    detected = any('S2 acc_base' in x for x in b2)
    orig = rt.routing                                                         # a routing error must trip the identities
    try:
        rt.routing = lambda pr, info: dict(orig(pr, info), base_into=orig(pr, info)['base_into'][::-1])   # destinations reversed
        _, b3 = m.route_checked(task, model, seeds[:3], wt, dts, j, res)
    finally:
        rt.routing = orig
    detected = detected and any('routing identities' in x for x in b3)
    try:                                                                      # and so must a change of about 1e-9
        rt.routing = lambda pr, info: dict(orig(pr, info), base_into=orig(pr, info)['base_into'] + np.array([0.0, 0.0, 1e-9]))
        _, b4 = m.route_checked(task, model, seeds[:3], wt, dts, j, res)
    finally:
        rt.routing = orig
    detected = detected and any('routing identities' in x for x in b4)
    out.append((f'routing: predictions = the engine\'s own ({n_pred} vectors, 4 settings, episodes 0 and 2), my routing = rt.routing, '
                'a change is detected, the shares add up', bool(not bad and detected and ident_ok and n_pred == 96), ', '.join(bad[:3])))

    # 9. independent recomputation of the reported numbers
    diffs = independent_check(cfg, cfg3, dn, j)
    out.append(('independent recomputation of the harm report, the H1 cases and sentences, the routing summary and B1-B3 (standard split unlike every episode)',
                not diffs, '; '.join(diffs[:4])))

    # 7. no real run while the plan is a DRAFT
    if str(cfg['frozen']).startswith('DRAFT'):
        try:
            m.main(['--block', '1/4'])
            refused = False
        except SystemExit as e:
            refused = 'DRAFT' in str(e)
        out.append(('the driver refuses the real features while the plan is a DRAFT', refused, ''))
    return out


# ---------------------------------------------------------------- full-size synthetic inputs and references
def make_synthetic(folder, n_ep):
    t0 = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e351_config.json'))
    lay = real_layout()
    inp, ref = os.path.join(folder, 'inputs'), os.path.join(folder, 'reference')
    os.makedirs(inp, exist_ok=True)
    os.makedirs(ref, exist_ok=True)
    feat, novel = synthetic_set(512, lay, seed=351, scale=1.0, mean_scale=0.35)   # software base about 73 %, novel about 9 %
    cec, cec_novel = synthetic_set(64, lay, seed=352, scale=1.0, mean_scale=0.75)
    cec.pop('ckpt_fc')
    cec['ckpt_fc'] = np.zeros((100, 64), dtype=np.float32)
    shp = cfg['standard_features_shapes']
    assert all(list(feat[k].shape) == list(v) for k, v in shp.items()) and list(novel['novel_train_feats'].shape) == cfg['novel_features']['shape']
    for name, arr in (('features_cifar100_cfscil.npz', feat), ('features_cifar100_cfscil_novel_train.npz', novel),
                      ('features_cifar100_cec.npz', cec), ('features_cifar100_cec_novel_train.npz', cec_novel)):
        np.savez(os.path.join(inp, name), **arr)
    man1, man2 = manifests(feat, novel, cec_novel, file_sha=dict(feat=m.file_sha256(os.path.join(inp, 'features_cifar100_cfscil.npz')),
                                                              cec_novel=m.file_sha256(os.path.join(inp, 'features_cifar100_cec_novel_train.npz'))))
    for name, man in (('e35_1_manifest_cifar100.json', man1), ('e35_2_manifest_cifar100.json', man2)):
        with open(os.path.join(inp, name), 'w', encoding='utf-8') as f:
            json.dump(man, f, indent=1)
    print(f'synthetic inputs written ({time.time() - t0:.0f} s); C-FSCIL stand-in {m.arrays_sha256(feat)[:16]}..., novel {m.arrays_sha256(novel)[:16]}...')
    cfg36 = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e36_config.json'))
    C36 = cfg36['common']
    dts = [float(v) for v in C36['eval_offsets_s']]
    wt = [dd * e3s.DAY for dd in cfg36['runs']['T']['write_days']]
    mo = lambda name: e3s.make_model(name, C36['device_params'][name])          # noqa: E731
    settings = [tuple(s) for s in C36['settings']]
    meta = dict(dataset='cifar100', policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=C36['eval_offset_names'],
                seeds=CODE_TEST_SEEDS)
    # the E3.5 path (e35_simulation.main without its plan seeds): build_task_general on the whole file, simulate_last36
    arrays = {}
    for rep, mod, _ in settings:
        res = e36s.simulate_last36(e33s.build_task_general(feat, rep, 60, 5), mo(mod), CODE_TEST_SEEDS, wt, dts, POL)
        for k in m.E35_KEYS:
            arrays[f'{rep}_{mod}_{k}'] = res[k]
    np.savez_compressed(os.path.join(ref, 'e35_cifar100_runs_reference.npz'),
                        meta_json=json.dumps(dict(meta, backbone='cfscil', features_sha256=m.arrays_sha256(feat), keys='<repr>_<model>_<array>')), **arrays)
    print(f'synthetic E3.5 reference written ({time.time() - t0:.0f} s)')
    # the E9 path (e9_simulation.main without its plan seeds) on the synthetic CEC files
    base_seed = int(cfg['common']['episode_base_seed'])
    R9, draws, _ = m.run_episodes(cec, cec_novel, list(range(n_ep + 1)), settings, CODE_TEST_SEEDS, mo, wt, dts, base_seed)
    np.savez_compressed(os.path.join(ref, 'e9_cifar100_runs_reference.npz'), meta_json=json.dumps(dict(
        meta, n_episodes=n_ep, episode_base_seed=base_seed, features_sha256=m.arrays_sha256(cec), novel_features_sha256=m.arrays_sha256(cec_novel),
        draws=draws, keys='<repr>_<model>_<array>, first two axes: episode, device seed')), **R9)
    print(f'synthetic E9 reference written: {n_ep} random episodes ({time.time() - t0:.0f} s)')


def compare_block(runs_file, folder, episode):
    cfg = e3sim.load_json(os.path.join(HERE, 'e351_config.json'))
    cfg36 = e3sim.load_json(os.path.join(m.EXP, 'e3_sens', 'e36_config.json'))
    C36 = cfg36['common']
    dts = [float(v) for v in C36['eval_offsets_s']]
    wt = [dd * e3s.DAY for dd in cfg36['runs']['T']['write_days']]
    mo = lambda name: e3s.make_model(name, C36['device_params'][name])          # noqa: E731
    feat = m.load_arrays(os.path.join(folder, 'features_cifar100_cfscil.npz'))
    novel = m.load_arrays(os.path.join(folder, 'features_cifar100_cfscil_novel_train.npz'))
    with np.load(runs_file) as z:
        meta = m.meta_of(z)
        R, _, _ = m.run_episodes(feat, novel, [episode], [tuple(s) for s in C36['settings']], meta['seeds'], mo, wt, dts, int(cfg['common']['episode_base_seed']))
        bad = [k for k in R if not np.array_equal(R[k][0], z[k][episode], equal_nan=True)]
    print(f'episode {episode} alone against its row of the merged runs file: {"IDENTICAL" if not bad else "DIFFERENT " + str(bad)} ({len(R)} arrays)')
    return not bad


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--make_synthetic', default=None)
    ap.add_argument('--episodes', type=int, default=4)
    ap.add_argument('--compare_block', default=None)
    ap.add_argument('--synthetic', default=None)
    ap.add_argument('--episode', type=int, default=2)
    a = ap.parse_args()
    if a.make_synthetic:
        make_synthetic(a.make_synthetic, a.episodes)
        raise SystemExit(0)
    if a.compare_block:
        raise SystemExit(0 if compare_block(a.compare_block, a.synthetic, a.episode) else 1)
    t = time.time()
    res = checks()
    for name, ok, detail in res:
        print(('PASS  ' if ok else 'FAIL  ') + name + (f' ({detail})' if detail else ''))
    print(f'{sum(bool(ok) for _, ok, _ in res)} of {len(res)} checks passed ({time.time() - t:.0f} s)')
    raise SystemExit(0 if all(ok for _, ok, _ in res) else 1)
