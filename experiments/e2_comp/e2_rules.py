"""Pre-registered E2 decision rules (pure functions of the simulation arrays; parameters from e2_config.json).

All comparisons are paired over the 10 device seeds (same devices, same random draws) and expressed in percentage
points. Equivalence = two one-sided tests at 5 %: the 90 % confidence interval mean +- t(0.95, 9) * SE lies inside
(-margin, +margin). Non-inferiority = the one-sided 95 % bound (upper end of the 90 % interval) lies below +margin.
A question passes only if every one of its tests passes (intersection-union principle; no multiplicity correction).
Sequential choices (Q2 level, Q3 ratio) use a fixed order starting from the setting most likely to pass (finest
granularity, most frequent recalibration) and stop at the first failure.
"""
import numpy as np

import e2_sim as es

RECENCY = {('acc_base', -1), ('capture', 1), ('to_younger', 1)}
OVERCORR = {('acc_novel', -1), ('capture', -1), ('to_younger', -1)}


def tq(cfg, level, n):
    table = cfg['rules']['t_quantiles_df9']
    assert n == 10, f'the rules are pre-registered for 10 seeds (got {n})'
    return float(table[level])


def paired(d, cfg):
    """mean, SE, 90 % and 95 % confidence intervals of a paired difference (pp)."""
    d = np.asarray(d, dtype=float)
    n = len(d)
    mean, se = float(d.mean()), float(d.std(ddof=1) / np.sqrt(n))
    t90, t95 = tq(cfg, '0.95', n), tq(cfg, '0.975', n)
    return dict(mean=mean, se=se, lo90=mean - t90 * se, hi90=mean + t90 * se,
                lo95=mean - t95 * se, hi95=mean + t95 * se, n=n)


def equivalent(st, margin):
    return bool(st['lo90'] > -margin and st['hi90'] < margin)


def _diff(res, metric, rm, ia, ib, k, j):
    return (res[metric][:, rm, ia, k, j] - res[metric][:, rm, ib, k, j]) * 100


def equivalence_block(res, names, cfg, pol_a, pol_b, metrics, rm_name, k, dt_names):
    """All equivalence tests (metric x offset) of 'pol_a minus pol_b' after write k+1 in read model rm_name."""
    rm = es.READ_MODELS.index(rm_name)
    ia, ib = names.index(pol_a), names.index(pol_b)
    margin = cfg['rules']['equivalence_margin_pp']
    tests = []
    for metric in metrics:
        for j, dn in enumerate(dt_names):
            st = paired(_diff(res, metric, rm, ia, ib, k, j), cfg)
            tests.append(dict(metric=metric, offset=dn, contrast=f'{pol_a} - {pol_b}', equivalent=equivalent(st, margin), **st))
    return tests


def noninferiority_block(res, names, cfg, pol_fine, pol_coarse, metrics, rm_name, k, dt_names):
    """Tests that the coarse policy is not worse than the finer one by the margin: upper 90 % bound of fine - coarse < margin."""
    rm = es.READ_MODELS.index(rm_name)
    ia, ib = names.index(pol_fine), names.index(pol_coarse)
    margin = cfg['rules']['equivalence_margin_pp']
    tests = []
    for metric in metrics:
        for j, dn in enumerate(dt_names):
            st = paired(_diff(res, metric, rm, ia, ib, k, j), cfg)
            tests.append(dict(metric=metric, offset=dn, contrast=f'{pol_fine} - {pol_coarse}', noninferior=bool(st['hi90'] < margin), **st))
    return tests


def worst(tests):
    return max(tests, key=lambda t: max(abs(t['lo90']), abs(t['hi90'])))


def classify_failures(failing, margin):
    """Pre-registered reading of a NOT EQUIVALENT outcome from the direction of its failing tests."""
    sig = set()
    for t in failing:
        direction = 1 if t['mean'] > 0 else -1
        sig.add((t['metric'], direction))
    if sig & RECENCY:
        return 'RESIDUAL RECENCY'
    if sig & OVERCORR:
        return 'OVER-CORRECTION'
    return 'YOUTH BENEFIT'


def q1(res, names, cfg, K, dt_names, rm_name):
    R = cfg['rules']['Q1']
    tests = equivalence_block(res, names, cfg, R['staggered'], R['simultaneous'], R['metrics'], rm_name, K, dt_names)
    failing = [t for t in tests if not t['equivalent']]
    return dict(verdict='EQUIVALENT' if not failing else 'NOT EQUIVALENT', read_model=rm_name,
                contrast=f"{R['staggered']} - {R['simultaneous']}", tests=tests, failing=failing,
                reading=None if not failing else classify_failures(failing, cfg['rules']['equivalence_margin_pp']))


def q2(res, names, cfg, K, dt_names, rm_name):
    """Fixed sequence from the finest level: a level passes if (a) staggered and simultaneous are equivalent at that
    granularity (age effect removed) and (b) it is non-inferior to every finer level in absolute accuracy (finer
    calibration buys no meaningful gain under read noise). g* = coarsest level of the passing run that starts at the
    finest level; NONE if the finest level fails."""
    R = cfg['rules']['Q2']
    ladder = R['ladder']
    levels = []
    for i, (level, pol_s, pol_h) in enumerate(ladder):
        age = equivalence_block(res, names, cfg, pol_s, pol_h, R['metrics'], rm_name, K, dt_names)
        absolute = []
        for _, pol_f, _ in ladder[i + 1:]:
            absolute += noninferiority_block(res, names, cfg, pol_f, pol_s, R['absolute_metrics'], rm_name, K, dt_names)
        levels.append(dict(level=level, contrast=f'{pol_s} - {pol_h}', age_passes=all(t['equivalent'] for t in age),
                           abs_passes=all(t['noninferior'] for t in absolute), age_tests=age, abs_tests=absolute,
                           worst_age=worst(age), worst_abs=(max(absolute, key=lambda t: t['hi90']) if absolute else None)))
    g_star = 'NONE'
    for lv in reversed(levels):
        if lv['age_passes'] and lv['abs_passes']:
            g_star = lv['level']
        else:
            break
    return dict(verdict=g_star, read_model=rm_name, levels=levels)


def q3(res, names, cfg, K, dt_names, rm_name, counts):
    """Log clocks: a ratio passes if, for every clock phase, the staggered array with that clock is equivalent to the
    simultaneous control Hs on the Q1 tests. r* = largest ratio such that it and every smaller ratio pass."""
    R = cfg['rules']['Q3']
    ratios = sorted(cfg['calibration']['log_clock_ratios'])
    phases = cfg['calibration']['log_clock_phases']
    rows, r_star, still_ok = [], 'NONE', True
    for r in ratios:
        tests, tests_s2 = [], []
        for p in phases:
            pn = es.clock_name(r, p)
            tests += equivalence_block(res, names, cfg, pn, R['reference'], R['metrics'], rm_name, K, dt_names)
            tests_s2 += equivalence_block(res, names, cfg, pn, R['secondary_reference'], R['metrics'], rm_name, K, dt_names)
        ok = all(t['equivalent'] for t in tests)
        still_ok = still_ok and ok
        if still_ok:
            r_star = r
        n_cal = [max(counts[es.clock_name(r, p)][s] for p in phases) for s in range(len(counts['S3']))]
        rows.append(dict(ratio=r, passes=ok, calibrations_per_session=n_cal, tests=tests, worst=worst(tests),
                         passes_vs_S2=all(t['equivalent'] for t in tests_s2), worst_vs_S2=worst(tests_s2)))
    star = [row for row in rows if row['ratio'] == r_star]
    return dict(verdict=r_star, read_model=rm_name, rows=rows,
                calibrations_at_r_star=(star[0]['calibrations_per_session'] if star else None))


def s3_reversal(res, names, cfg, K, dt_names, rm_name):
    R = cfg['rules']['S3_reversal']
    rm = es.READ_MODELS.index(rm_name)
    j = dt_names.index(R['offset'])
    st = paired(_diff(res, 'acc_novel', rm, names.index('S3'), names.index('S2'), K, j), cfg)
    ok = st['hi95'] < 0 and st['mean'] <= -cfg['rules']['equivalence_margin_pp']
    return dict(verdict='REPLICATED' if ok else 'NOT REPLICATED', read_model=rm_name, offset=R['offset'], **st)


def reallocation(res, names, cfg, K, j_dec):
    """S1 - H accuracy per true session at the decision point (S1 and H do not depend on the read model)."""
    rm = es.READ_MODELS.index('SAME')
    a = res['acc_sess'][:, rm, names.index('S1'), K, j_dec, :K + 1] * 100
    b = res['acc_sess'][:, rm, names.index('H'), K, j_dec, :K + 1] * 100
    d = a - b
    per_session = [paired(d[:, s], cfg) for s in range(K + 1)]
    newest = per_session[K]
    older = paired(d[:, 1:K].mean(1), cfg)
    x = np.arange(K + 1, dtype=float)
    slopes = [float(np.polyfit(x, d[s], 1)[0]) for s in range(d.shape[0])]
    trend = paired(slopes, cfg)
    return dict(per_session=per_session, newest=newest, older_mean=older, trend_slope=trend,
                newest_verdict='SUPPORTED' if newest['lo95'] > 0 else 'NOT SUPPORTED',
                older_verdict='SUPPORTED' if older['hi95'] < 0 else 'NOT SUPPORTED',
                trend_verdict='SUPPORTED' if trend['lo95'] > 0 else 'NOT SUPPORTED')


def harmonic_mean(res, names, rm_name, pol, K, j):
    rm = es.READ_MODELS.index(rm_name)
    b = res['acc_base'][:, rm, names.index(pol), K, j] * 100
    nv = res['acc_novel'][:, rm, names.index(pol), K, j] * 100
    return 2 * b * nv / (b + nv)


def weighted_mean_nu(model, task):
    """mean drift exponent of the model at the programmed target conductances, weighted by conductance (comparison only)."""
    P, sess = task['P'], task['sess']
    w_ref = np.abs(P[sess == 0]).max()
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max).ravel()
    mu, _ = model.nu_params(g)
    return float((g * mu).sum() / g.sum())


def r2(ratios_per_seed, cfg, model, task, write_times, dts, dt_names):
    """R2 verdict: the single-exponent law B = ((a_0 + t_0) / (a_k + t_0))^mu_eff, mu_eff fitted by least squares
    through the origin of ln B, reproduces the simulated gain ratio (mean over the R2 device seeds) within the
    tolerance at all points. Reported: the parameter-free semi-analytic curve of E1, mu_eff with its interval, and
    the capture predicted by the law from the noise-free class scores."""
    import fscil_sim as fs
    R = cfg['rules']['R2']
    tol = R['tolerance']
    K = len(write_times) - 1
    t0 = model.t_0
    dts = np.asarray(dts, dtype=float)
    X = np.array([np.log((write_times[k] + dts - write_times[0] + t0) / (dts + t0)) for k in range(1, K + 1)])
    B = np.asarray(ratios_per_seed)                                    # (seeds, K, J)
    sim = B.mean(0)
    se = B.std(0, ddof=1) / np.sqrt(B.shape[0])
    Y = np.log(sim)
    mu_eff = float((X * Y).sum() / (X * X).sum())
    resid = np.exp(mu_eff * X) / sim - 1
    semi = np.array([fs.semi_analytic_gain_ratio(model, task['P'], task['sess'], write_times, k, dts) for k in range(1, K + 1)])
    semi_dev = semi / sim - 1
    per_seed = np.array([(X * np.log(B[s])).sum() / (X * X).sum() for s in range(B.shape[0])])
    half = 1.96 * per_seed.std(ddof=1) / np.sqrt(len(per_seed))
    P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
    Yfp = Q[sess[L] == 0] @ P.T
    pred_capture = []
    for dt in dts:
        a = write_times[K] + dt - np.asarray(write_times, dtype=float)[sess]
        gains = ((write_times[K] + dt - write_times[0] + t0) / (a + t0)) ** mu_eff
        pred_capture.append(float((sess[(Yfp * gains).argmax(1)] == K).mean() * 100))
    ok = bool(np.abs(resid).max() <= tol)
    return dict(verdict='PASS' if ok else 'FAIL', tolerance=tol, n_device_seeds=int(B.shape[0]), mu_eff=mu_eff,
                mu_eff_ci95=[float(per_seed.mean() - half), float(per_seed.mean() + half)],
                mu_weighted_target=weighted_mean_nu(model, task), max_abs_resid=float(np.abs(resid).max()),
                resid=resid.tolist(), b_sim=sim.tolist(), b_sim_se=se.tolist(), max_rel_se=float((se / sim).max()),
                semi_minus_sim_rel=semi_dev.tolist(), max_abs_semi_dev=float(np.abs(semi_dev).max()),
                mean_semi_dev=float(semi_dev.mean()), capture_predicted_last_session=pred_capture, dt_names=list(dt_names))


def bootstrap_context(res, names, cfg, contrasts, K, dt_names, n_boot=2000, seed=2026):
    """95 % intervals of seed-averaged contrasts when the test data are resampled (images, or whole classes).
    Context only; not part of any rule (the rules' SE covers device randomness only)."""
    qs, ql = res['q_sessions'].astype(int), res['q_labels'].astype(int)
    n_seeds = res['acc_base'].shape[0]
    r = np.random.default_rng(seed)
    sel = {'acc_base': (qs == 0, 'ok'), 'acc_novel': (qs >= 1, 'ok'), 'capture': (qs == 0, 'newest'),
           'to_younger': (qs < K, 'younger')}
    out = []
    for (pol_a, pol_b, rm_name, metric, offsets) in contrasts:
        rm = es.READ_MODELS.index(rm_name)
        mask, key = sel[metric]
        idx = np.where(mask)[0]
        classes = np.unique(ql[idx])
        cls_members = [idx[ql[idx] == c] for c in classes]
        for dn in offsets:
            j = dt_names.index(dn)
            diff = (res[f'q_{key}'][rm, names.index(pol_a), j].astype(float) -
                    res[f'q_{key}'][rm, names.index(pol_b), j].astype(float)) / n_seeds * 100
            dq = diff[idx]
            img = [dq[r.integers(0, len(dq), len(dq))].mean() for _ in range(n_boot)]
            per_cls = np.array([diff[m].mean() for m in cls_members])
            cls = [per_cls[r.integers(0, len(per_cls), len(per_cls))].mean() for _ in range(n_boot)]
            out.append(dict(contrast=f'{pol_a} - {pol_b}', read_model=rm_name, metric=metric, offset=dn, mean=float(dq.mean()),
                            images_95=[float(np.percentile(img, 2.5)), float(np.percentile(img, 97.5))],
                            classes_95=[float(np.percentile(cls, 2.5)), float(np.percentile(cls, 97.5))]))
    return out
