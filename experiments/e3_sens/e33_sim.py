"""E3.3 simulation engine (NumPy only): the class-vector builder for any split, the per-session length normalization
CNs, and the input checks of the CUB-200 features. Everything else is the E1-E3.2 code, unchanged.

build_task_general(feat, representation, n_base, way)
    e1_2_g0_simulation.build_task with the number of base classes and of classes per session as parameters
    (e12.build_task hard-codes 60 and 5, the split of CIFAR-100 and miniImageNet; CUB-200 has 100 base classes and
    10 classes per session). Same expressions (e12.l2n, class means, class order); for n_base 60 and way 5 the arrays
    are bit-identical to e12.build_task (checked by e33_selftest.py on synthetic features and by e33_simulation.py on
    the real CIFAR-100 and miniImageNet features).

simulate_last33(task, model, seeds, write_times, dts, policies)
    e32_sim.simulate_last32 with one addition and nothing else changed:
      CNs / HCNs  per-session length normalization re-applied at every evaluation: every column of write session s gets
                  1 / (mean L2 norm of the columns of session s read at the evaluation time). The read is the one CNd
                  uses (IND: the separate calibration read at the evaluation time; SAME: the inference read). No
                  reference value; one gain per session, like S2.
    (the WA and cosine gains are the e32_sim functions). No random draw is added, removed or reordered, so the 15
    policies of E3.2 are bit-identical to simulate_last32
    (checked on synthetic data before every run and, on the real features, by the E3.2 regression check with seeds 0-9).
    Idealized (one drift exponent, no read or programming noise, unit-norm class vectors, no clipping) CNs gives the
    predictions of S2 and HCNs those of Hs: every session is scaled by a factor that differs from S2's by one constant.

check_task_structure(task, n_base, way, n_sessions, n_classes)   split checks of a built task
check_inputs_cub200(fpath, fhash, cub_cfg)                        input checks of the CUB-200 features (E3.3 validity)
"""
import json
import os
import sys
import numpy as np

import e3_sim as e3s
import e32_sim as e32s
import e2_sim as es
import fscil_sim as fs

sys.path.insert(0, e3s.E1_DIR)
import e1_2_g0_simulation as e12          # noqa: E402  l2n and build_task (E1 code, unchanged)

DAY = e3s.DAY
CAL_DELAY = e3s.CAL_DELAY
READ_MODELS = e3s.READ_MODELS                     # ('IND', 'SAME')
METRICS = e3s.METRICS
E32_POLICIES = ('S0', 'S1', 'S2n', 'S2', 'S2c', 'S3', 'H', 'H2n', 'Hs', 'Hc', 'F', 'WAd', 'HWAd', 'CNd', 'HCNd')
POLICY_SPECS33 = {p: e32s.POLICY_SPECS32[p] for p in E32_POLICIES}
POLICY_SPECS33.update({'CNs': ('S', 'cos_s', 'eval'), 'HCNs': ('H', 'cos_s', 'eval')})
E33_POLICIES = E32_POLICIES + ('CNs', 'HCNs')
NEW_KINDS = ('wa', 'cos', 'cos_s')


# ---------------------------------------------------------------- class vectors for any split
def build_task_general(feat, representation, n_base, way):
    """e12.build_task with n_base base classes and `way` classes per session (same expressions)."""
    l2n = e12.l2n
    Fb, yb = feat['train_base_feats'].astype(np.float64), feat['train_base_labels']
    Fs, ys = feat['session_feats'].astype(np.float64), feat['session_labels']
    Ft, yt = feat['test_feats'].astype(np.float64), feat['test_labels']
    n_sess = Fs.shape[0]
    if representation == 'CL2N':
        mu = Fb.mean(0)
        def tf(F): return l2n(F - mu)
        def cls_vec(F): return l2n(tf(F).mean(0))
    elif representation == 'L2':
        def tf(F): return l2n(F)
        def cls_vec(F): return l2n(F.mean(0))
    else:
        raise ValueError(representation)
    P = [cls_vec(Fb[yb == c]) for c in range(n_base)]
    for k in range(n_sess):
        classes = list(range(n_base + way * k, n_base + way * (k + 1)))
        assert sorted(set(ys[k].tolist())) == classes, f'session {k + 1} classes {sorted(set(ys[k].tolist()))}'
        P += [cls_vec(Fs[k][ys[k] == c]) for c in classes]
    sess = np.array([0] * n_base + [k for k in range(1, n_sess + 1) for _ in range(way)])
    assert set(yt.tolist()) <= set(range(len(P)))
    return dict(P=np.array(P), sess=sess, Q=tf(Ft), L=yt.astype(np.int64))


def check_task_structure(task, n_base, way, n_sessions, n_classes):
    """Split checks of a built task: class counts per session, unit norms, every class present in the test labels."""
    P, sess, L = task['P'], task['sess'], task['L']
    counts = np.bincount(sess, minlength=n_sessions + 1).tolist()
    out = dict(n_classes=int(P.shape[0]), class_counts_per_session=counts,
               counts_ok=bool(P.shape[0] == n_classes and counts == [n_base] + [way] * n_sessions),
               ordered_by_session=bool(np.all(np.diff(sess) >= 0)),
               max_unit_norm_dev=float(np.abs(np.linalg.norm(P, axis=1) - 1.0).max()),
               test_classes_present=int(len(np.unique(L))), n_test=int(len(L)))
    out['ok'] = bool(out['counts_ok'] and out['ordered_by_session'] and out['max_unit_norm_dev'] <= 1e-9
                     and out['test_classes_present'] == n_classes and int(L.min()) == 0 and int(L.max()) == n_classes - 1)
    return out


# ---------------------------------------------------------------- CUB-200 input checks
def check_inputs_cub200(fpath, fhash, cub_cfg):
    """The manifest of e1_1_extract_features_cub200.py must exist, match the features, report every required check as
    true, list the pinned split files, and agree with the class-mean cosine accuracies recomputed here from the feature
    file with the extraction code (e1_1_extract_features_cub200.software_checks) within recompute_tolerance_pp (float32
    matrix products can differ in the last bits between BLAS libraries, which can move a test image across a near tie).
    The CEC Table 2 check is applied to the recomputed values. Returns (ok, info, details)."""
    import e1_1_extract_features_cub200 as xc                          # numpy-only at import (torch is imported in main)
    mpath = os.path.join(os.path.dirname(fpath), 'e1_1_manifest_cub200.json')
    if not os.path.exists(mpath):
        return False, 'CUB-200 manifest e1_1_manifest_cub200.json not found next to the features', {}
    try:
        with open(mpath, encoding='utf-8') as f:
            man = json.load(f)
    except (OSError, ValueError) as ex:
        return False, f'CUB-200 manifest cannot be read ({type(ex).__name__}: {ex})', {}
    if not isinstance(man, dict) or not isinstance(man.get('sanity_checks', {}), dict):
        return False, 'CUB-200 manifest has an unexpected structure', {}
    sc = man.get('sanity_checks', {})
    problems = []
    if man.get('features_sha256_of_arrays') != fhash:
        problems.append('features do not match the manifest hash')
    for key in cub_cfg['manifest_checks_true']:
        if sc.get(key) is not True:
            problems.append(f'{key} is not true')
    if man.get('index_list_sha256') != cub_cfg['index_list_sha256']:
        problems.append('split lists differ from the standard lists pinned in e33_config.json')
    z = np.load(fpath)
    shapes = {k: list(z[k].shape) for k in ('train_base_feats', 'train_base_labels', 'session_feats', 'session_labels', 'test_feats',
                                            'test_labels', 'ckpt_fc') if k in z.files}
    exp = cub_cfg['array_shapes']
    for k, v in exp.items():
        got = shapes.get(k)
        if got is None or any(e is not None and g != e for g, e in zip(got, v)) or len(got) != len(v):
            problems.append(f'array {k} has shape {got}, expected {v}')
    if 'test_labels' in z.files and not bool((np.diff(z['test_labels']) >= 0).all()):
        problems.append('test images are not in class-major order')
    recomputed = None
    if not any(p.startswith('array ') or p.startswith('test images') for p in problems):
        try:
            recomputed = xc.software_checks(z['train_base_feats'], z['train_base_labels'], z['session_feats'], z['session_labels'],
                                            z['test_feats'], z['test_labels'], z['ckpt_fc'])
        except Exception as ex:                                            # malformed arrays: report, do not crash
            problems.append(f'software checks could not be computed from the features ({type(ex).__name__}: {ex})')
    if recomputed is not None:
        rtol = cub_cfg['recompute_tolerance_pp']
        for key in ('software_acc_class_mean_cosine_per_session', 'software_acc_cec_style_batch100_per_session'):
            a, b = recomputed.get(key), sc.get(key)
            try:
                same = isinstance(b, list) and len(a) == len(b) and all(abs(round(x - float(y), 2)) <= rtol for x, y in zip(a, b))
            except (TypeError, ValueError):
                same = False
            if not same:
                problems.append(f'{key} recomputed from the features differs from the manifest by more than {rtol} pp (or is missing)')
        table = cub_cfg['cec_table2_decoupled_cosine']
        acc = recomputed['software_acc_cec_style_batch100_per_session']
        diff = [round(a - b, 2) for a, b in zip(acc, table)]
        recomputed['minus_table2_of_e33_config_pp'] = diff
        tol = cub_cfg['table2_tolerance_pp']
        if len(acc) != len(table) or not all(abs(d) <= tol for d in diff[1:]):
            problems.append(f'class-mean cosine accuracy differs from CEC Table 2 by more than {tol} pp in sessions 2-11 ({diff})')
    info = (f"CUB-200 manifest: checkpoint {man.get('ckpt')} (SHA-256 {str(man.get('ckpt_sha256', ''))[:16]}...), counts "
            f"{sc.get('counts')}, fc shape {sc.get('ckpt_fc_shape')}, CEC-style accuracy per session "
            f"{sc.get('software_acc_cec_style_batch100_per_session')}, minus CEC Table 2 {sc.get('cec_style_minus_table2_pp')}")
    details = dict(manifest_checks={k: sc.get(k) for k in cub_cfg['manifest_checks_true']}, array_shapes=shapes,
                   recomputed=recomputed, ckpt=man.get('ckpt'), ckpt_sha256=man.get('ckpt_sha256'),
                   source_archive=man.get('source_archive'), versions=man.get('versions'), run=man.get('run'),
                   cos_ckpt_fc_vs_class_means_min_mean=sc.get('cos_ckpt_fc_vs_class_means_min_mean'))
    return (not problems), info + (' | PROBLEMS: ' + '; '.join(problems) if problems else ' | all input checks passed'), details


# ---------------------------------------------------------------- per-session length normalization
def cos_session_gain(l2, groups, n_groups):
    """CNs: 1 / (mean L2 norm of the columns of each session), applied to the columns of that session."""
    mean_l2 = np.bincount(groups, weights=l2, minlength=n_groups) / np.bincount(groups, minlength=n_groups)
    return 1.0 / mean_l2[groups]


# ---------------------------------------------------------------- simulation after the last write
def simulate_last33(task, model, seeds, write_times, dts, policies, log=None):
    """e32_sim.simulate_last32 with the policies CNs / HCNs (kind 'cos_s'). Same returned arrays."""
    K = len(write_times) - 1
    specs = [POLICY_SPECS33[p] for p in policies]
    assert not any(t in ('ol1', 'ol2', 'ol2t') for _, _, t in specs), 'open loop: use e3_sim.simulate_last'
    assert not any(s == 'F' and kd in NEW_KINDS for s, kd, _ in specs)
    need_H = any(s == 'H' for s, _, _ in specs)
    need_F = any(s == 'F' for s, _, _ in specs)
    need_cal = any(t == 's3' for _, _, t in specs)
    need_l2 = any(kd in NEW_KINDS for _, kd, _ in specs)
    nS, nR, nP, nJ = len(seeds), len(READ_MODELS), len(policies), len(dts)
    res = {m: np.full((nS, nR, nP, nJ), np.nan) for m in METRICS}
    res['acc_sess'] = np.full((nS, nR, nP, nJ, K + 1), np.nan)
    res['gain_group'] = np.full((nS, nJ, K + 1), np.nan)
    res['s0_s1_pred_mismatch'] = np.zeros((nS, nR), dtype=np.int64)
    res['n_clipped'] = np.zeros(nS, dtype=np.int64)
    res['acc_nodrift'] = np.full((nS, 3), np.nan)
    res['min_target'] = np.full(nS, np.nan)
    res['max_target_mu_dev'] = np.full(nS, np.nan)
    res['wa_gamma'] = np.full((nS, nR, 2, nJ), np.nan)
    for si, seed in enumerate(seeds):
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        assert int(sess.max()) == K, 'one write time per session is needed'
        C, d = P.shape
        arr, res['n_clipped'][si] = e3s.program(model, task, seed, None)
        res['min_target'][si] = float(arr.g_target.min())
        t_write = np.asarray(write_times, dtype=float)[sess]
        ref_same = np.abs(arr.programmed_weights(np.arange(C))).mean(1)
        W_ref = arr.weights_at(np.arange(C), np.full(C, CAL_DELAY),
                               fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d)))
        REF = {'IND': np.abs(W_ref).mean(1), 'SAME': ref_same}
        blocks = es.block_ids(sess)
        qsess = sess[L]
        k = K                                                               # the only evaluated session
        cols = np.where(sess <= k)[0]
        Ck = len(cols)
        qm = qsess <= k
        Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
        base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
        n_q_sess = np.bincount(qs, minlength=k + 1).astype(float)
        sc = sess[cols]
        new_cols = sc == k
        GR = es.groupings(sc, k, blocks[cols])
        Yfp = Qk @ P[cols].T
        pred = Yfp.argmax(1)
        res['acc_nodrift'][si] = [(pred == Lk)[base_q].mean(), (pred == Lk)[novel_q].mean(), (pred == Lk).mean()]
        if need_cal:
            t_cal = write_times[k] + CAL_DELAY
            W_cal = arr.weights_at(cols, t_cal - t_write[cols], fs.rng_for(seed, es.STREAM_CAL, k).standard_normal((2, Ck, d)))
            abs_cal = np.abs(W_cal).mean(1)
        nb = sc > 0
        for j, dt in enumerate(dts):
            t_eval = write_times[k] + dt
            z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
            W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
            Y_S = Qk @ W_S.T
            abs_S = np.abs(W_S).mean(1)
            zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
            Wc_S = arr.weights_at(cols, t_eval - t_write[cols], zc)
            absc_S = np.abs(Wc_S).mean(1)
            l2_S = np.linalg.norm(W_S, axis=1) if need_l2 else None
            l2c_S = np.linalg.norm(Wc_S, axis=1) if need_l2 else None
            Y_H = abs_H = absc_H = Y_F = abs_F = absc_F = None
            l2_H = l2c_H = None
            if need_H:
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                abs_H = np.abs(W_H).mean(1)
                absc_H = absc_S.copy()
                if need_l2:
                    l2_H = np.linalg.norm(W_H, axis=1)
                    l2c_H = l2c_S.copy()
                if nb.any():
                    Wc_Hn = arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]), zc[:, nb])
                    absc_H[nb] = np.abs(Wc_Hn).mean(1)
                    if need_l2:
                        l2c_H[nb] = np.linalg.norm(Wc_Hn, axis=1)
            if need_F:
                W_F = arr.weights_at(cols, np.full(Ck, float(dt)), z)
                Y_F = Qk @ W_F.T
                abs_F = np.abs(W_F).mean(1)
                absc_F = np.abs(arr.weights_at(cols, np.full(Ck, float(dt)), zc)).mean(1)
            for ri_m, rm in enumerate(READ_MODELS):
                ref = REF[rm][cols]
                ro_eval = ({'S': abs_S, 'H': abs_H, 'F': abs_F} if rm == 'SAME' else {'S': absc_S, 'H': absc_H, 'F': absc_F})
                l2_eval = ({'S': l2_S, 'H': l2_H} if rm == 'SAME' else {'S': l2c_S, 'H': l2c_H})
                preds = {}
                for pi, (pname, (scen, kind, tim)) in enumerate(zip(policies, specs)):
                    Y = Y_S if scen == 'S' else (Y_H if scen == 'H' else Y_F)
                    if kind is None:
                        g = None
                    elif kind == 'wa':
                        g, gamma = e32s.wa_gain(l2_eval[scen], new_cols)
                        res['wa_gamma'][si, ri_m, 0 if scen == 'S' else 1, j] = gamma
                    elif kind == 'cos':
                        g = e32s.cos_gain(l2_eval[scen])
                    elif kind == 'cos_s':                                   # new in E3.3
                        g = cos_session_gain(l2_eval[scen], *GR['session'])
                    elif tim == 'eval':
                        g = es.gain_of(kind, ref, ro_eval[scen], GR)
                    elif tim == 's3':
                        g = es.gain_of('session', ref, abs_cal, GR)
                    else:
                        raise ValueError(tim)
                    Yg = Y if g is None else Y * g
                    pr = Yg.argmax(1)
                    preds[pname] = pr
                    ok = pr == Lk
                    sp = sc[pr]
                    res['acc_base'][si, ri_m, pi, j] = ok[base_q].mean()
                    res['acc_all'][si, ri_m, pi, j] = ok.mean()
                    res['acc_sess'][si, ri_m, pi, j, :k + 1] = np.bincount(qs, weights=ok, minlength=k + 1) / n_q_sess
                    res['acc_novel'][si, ri_m, pi, j] = ok[novel_q].mean()
                    into_new = new_cols[pr]
                    res['capture'][si, ri_m, pi, j] = into_new[base_q].mean()
                    res['old_to_new'][si, ri_m, pi, j] = into_new[old_q].mean()
                    res['to_younger'][si, ri_m, pi, j] = (sp > qs)[old_q].mean()
                if 'S0' in preds and 'S1' in preds:
                    res['s0_s1_pred_mismatch'][si, ri_m] += int((preds['S0'] != preds['S1']).sum())
            g_group = fs._group_factor(ref_same[cols], abs_S, sc, k + 1)
            res['gain_group'][si, j, :k + 1] = 1.0 / g_group
        if log is not None:
            log(f'  seed {seed}: done')
    return res
