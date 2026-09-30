"""Pre-registered E3 decision rules (pure functions of the simulation arrays; parameters from e3_config.json).

Arrays come from e3_sim.simulate_last: res[metric] has shape (seeds, read models, policies, offsets).
Statistics are those of E2 (e2_rules.paired, e2_rules.equivalent, e2_rules.classify_failures): paired over the 10
device seeds, percentage points, 90 % CI = mean +- t(0.95, 9) SE, equivalence margin +-1.0 pp.
"""
import numpy as np

import e3_sim as e3s
import e2_rules as er

Q1_METRICS = ('acc_base', 'acc_novel', 'capture', 'to_younger')
ABS_METRICS = ('acc_base', 'acc_novel', 'acc_all')


def margin(cfg):
    return cfg['rules']['equivalence_margin_pp']


def _rm(rm_name):
    return e3s.READ_MODELS.index(rm_name)


def diff(res_a, names_a, pol_a, res_b, names_b, pol_b, metric, rm_a, rm_b=None):
    """Paired difference (pp) pol_a (in res_a) minus pol_b (in res_b), per seed and offset."""
    rm_b = rm_a if rm_b is None else rm_b
    a = res_a[metric][:, _rm(rm_a), names_a.index(pol_a), :]
    b = res_b[metric][:, _rm(rm_b), names_b.index(pol_b), :]
    return (a - b) * 100


def q1_block(res, names, cfg, pol_a, pol_b, dt_names, rm_a='IND', rm_b=None, res_b=None, names_b=None):
    """The 28 tests of the E2 Q1 form for the contrast pol_a - pol_b; r_max = largest |mean|."""
    res_b = res if res_b is None else res_b
    names_b = names if names_b is None else names_b
    m = margin(cfg)
    tests = []
    for metric in Q1_METRICS:
        D = diff(res, names, pol_a, res_b, names_b, pol_b, metric, rm_a, rm_b)
        for j, dn in enumerate(dt_names):
            st = er.paired(D[:, j], cfg)
            tests.append(dict(metric=metric, offset=dn, equivalent=er.equivalent(st, m), **st))
    failing = [t for t in tests if not t['equivalent']]
    top = max(tests, key=lambda t: abs(t['mean']))
    return dict(contrast=f'{pol_a} - {pol_b}', read_model=rm_a if rm_b in (None, rm_a) else f'{rm_a}/{rm_b}',
                verdict='EQUIVALENT' if not failing else 'NOT EQUIVALENT',
                reading=None if not failing else er.classify_failures(failing, m),
                r_max=float(abs(top['mean'])), r_max_test=f"{top['metric']} {top['offset']}",
                r_max_ci_excludes_0=bool(top['lo90'] > 0 or top['hi90'] < 0), n_failing=len(failing),
                tests=tests, failing=failing)


def noninferior_block(res, names, cfg, pol_better, pol, dt_names, rm='IND', res_b=None, names_b=None):
    """(pol_better - pol) upper 90 % bound < +margin on acc_base, acc_novel, acc_all at every offset (21 tests).
    pol_better is read from res, pol from res_b (default: the same run)."""
    res_b = res if res_b is None else res_b
    names_b = names if names_b is None else names_b
    m = margin(cfg)
    tests = []
    for metric in ABS_METRICS:
        D = diff(res, names, pol_better, res_b, names_b, pol, metric, rm)
        for j, dn in enumerate(dt_names):
            st = er.paired(D[:, j], cfg)
            tests.append(dict(metric=metric, offset=dn, noninferior=bool(st['hi90'] < m), **st))
    worst = max(tests, key=lambda t: t['hi90'])
    return dict(contrast=f'{pol_better} - {pol}', read_model=rm, passes=all(t['noninferior'] for t in tests),
                worst=worst, tests=tests)


def g0_effect(res, names, cfg, j_dec):
    """G0-type effect: H - S1 base accuracy at the decision offset (read-model independent; SAME used as in E2)."""
    d = diff(res, names, 'H', res, names, 'S1', 'acc_base', 'SAME')[:, j_dec]
    st = er.paired(d, cfg)
    R = cfg['rules']['effect_present']
    st['effect_present'] = bool(st['mean'] >= R['min_effect_pp'] and st['mean'] > R['se_multiplier'] * st['se'])
    st['per_seed_pp'] = [round(float(x), 3) for x in d]
    return st


# ---------------------------------------------------------------- part M
def mechanism_setting(stats, cfg, role):
    """stats: variant id -> dict(q1=q1_block of S2 - Hs (IND), q1_same=..., r2=dict(max_abs_resid, ...), g0=...)."""
    T = cfg['parts']['M']['thresholds']
    r = {v: stats[v]['q1']['r_max'] for v in stats}
    q1d = stats['1']['q1']
    pre = bool(stats['1']['g0']['effect_present'] and q1d['r_max'] >= T['precondition_min_pp'] and q1d['r_max_ci_excludes_0'])
    identity_ok = bool(r['6'] <= T['identity_tolerance_pp'])
    out = dict(role=role, precondition=pre, identity_variant6_ok=identity_ok, r_max={v: r[v] for v in sorted(r)},
               r2_error={v: stats[v]['r2']['max_abs_resid'] for v in sorted(stats)})
    p1 = bool(stats['4']['q1']['verdict'] == 'EQUIVALENT' and r['4'] < r['1'] * T['p1_ratio'])
    p2 = bool(r['2'] < r['1'] * T['p2_ratio'])
    p3 = bool(r['3'] > r['1'] * T['p3_ratio'])
    p4 = bool(r['5'] > r['1'] * T['p4_ratio'])
    e1, e4 = out['r2_error']['1'], out['r2_error']['4']
    p5 = None if e1 < T['p5_min_default_error'] else bool(e4 < e1 * T['p5_ratio'])

    def word(x):
        return 'NOT EVALUATED' if x is None else ('HOLDS' if x else 'DOES NOT HOLD')
    if not pre:
        verdict = 'NOT EVALUATED'
        preds = {k: 'NOT EVALUATED' for k in ('P1', 'P2', 'P3', 'P4', 'P5')}
    else:
        verdict = 'CONFIRMED' if (p1 and p2) else ('PARTIALLY CONFIRMED' if p1 else 'NOT CONFIRMED')
        preds = dict(P1=word(p1), P2=word(p2), P3=word(p3), P4=word(p4), P5=word(p5))
    out.update(verdict=verdict, predictions=preds,
               ratios={v: (r[v] / r['1'] if r['1'] > 0 else float('nan')) for v in ('2', '3', '4', '5', '6')},
               r2_ratio_4=(e4 / e1 if e1 > 0 else float('nan')))
    return out


# ---------------------------------------------------------------- part S
def sensitivity_point(res, names, cfg, dt_names, j_dec):
    g0 = g0_effect(res, names, cfg, j_dec)
    s2 = q1_block(res, names, cfg, 'S2', 'Hs', dt_names)
    s1 = q1_block(res, names, cfg, 'S1', 'H', dt_names)
    removal = 1.0 - s2['r_max'] / s1['r_max'] if s1['r_max'] > 0 else float('nan')
    thr = cfg['parts']['S']['removal_threshold']
    out = dict(g0=g0, SE1=g0['effect_present'], S2_Hs=s2, S1_H=s1, removal=float(removal), SE2=bool(removal >= thr))
    for pol in ('OL1', 'OL2'):
        if pol in names:
            out[f'{pol}_Hs'] = q1_block(res, names, cfg, pol, 'Hs', dt_names)
    return out


# ---------------------------------------------------------------- part O
UNDER = {('acc_base', -1), ('capture', 1), ('to_younger', 1)}                        # old sessions under-compensated
OVER = {('acc_base', 1), ('capture', -1), ('to_younger', -1), ('acc_novel', -1)}      # old sessions over-compensated


def signature(failing):
    return {(t['metric'], 1 if t['mean'] > 0 else -1) for t in failing}


def open_loop_point(res, names, cfg, dt_names, drift_scale):
    """O1 (no mismatch): OL2 - S2 (S2 read model IND). O2 (mismatch): OL2 - OL2t, failing tests with the predicted
    signature and not the opposite one. O3: OL2t - S2 non-inferior."""
    ol2 = q1_block(res, names, cfg, 'OL2', 'S2', dt_names)
    ol1 = q1_block(res, names, cfg, 'OL1', 'S2', dt_names)
    mm = q1_block(res, names, cfg, 'OL2', 'OL2t', dt_names)
    o3 = noninferior_block(res, names, cfg, 'OL2t', 'S2', dt_names)
    out = dict(drift_scale=drift_scale, OL2_S2=ol2, OL1_S2=ol1, OL2_OL2t=mm, O3=o3)
    acc_all = float(diff(res, names, 'OL2', res, names, 'S2', 'acc_all', 'IND').mean())
    out['OL2_minus_S2_acc_all_mean_pp'] = acc_all
    if drift_scale == 1.0:
        out['rule'] = 'O1'
        out['outcome'] = 'EQUIVALENT' if ol2['verdict'] == 'EQUIVALENT' else (
            'NOT EQUIVALENT (' + ('OL2 worse' if acc_all < 0 else 'OL2 better') + ')')
    else:
        pred, opp = (UNDER, OVER) if drift_scale > 1 else (OVER, UNDER)
        out['rule'] = 'O2'
        out['predicted_signature'] = 'under-compensation' if drift_scale > 1 else 'over-compensation'
        sig = signature(mm['failing'])
        if mm['verdict'] == 'EQUIVALENT':
            out['outcome'] = 'NOT SENSITIVE'
        elif (sig & pred) and not (sig & opp):
            out['outcome'] = 'MISMATCH-SENSITIVE'
        else:
            out['outcome'] = 'UNEXPECTED DIRECTION'
    out['O3_outcome'] = 'HOLDS' if o3['passes'] else 'DOES NOT HOLD'
    j7 = len(dt_names) - 1
    j_dec = dt_names.index('1 h')
    out['static'] = dict(S0_minus_H_base_1h=er.paired(diff(res, names, 'S0', res, names, 'H', 'acc_base', 'IND')[:, j_dec], cfg),
                         S3_minus_S2_novel_7days=er.paired(diff(res, names, 'S3', res, names, 'S2', 'acc_novel', 'IND')[:, j7], cfg))
    return out


# ---------------------------------------------------------------- part F
def floor_setting(res_def, res_floor, names, cfg, dt_names, j_dec):
    s2_def = q1_block(res_def, names, cfg, 'S2', 'Hs', dt_names)
    s2_floor = q1_block(res_floor, names, cfg, 'S2', 'Hs', dt_names)
    pre = bool(s2_def['r_max'] >= cfg['parts']['M']['thresholds']['precondition_min_pp'] and s2_def['r_max_ci_excludes_0'])
    f1 = bool(s2_floor['r_max'] < s2_def['r_max'] * cfg['parts']['F']['f1_ratio'])
    f2b = noninferior_block(res_def, names, cfg, 'S2', 'S2', dt_names, res_b=res_floor, names_b=names)
    f2 = bool(f2b['passes'])
    if not pre:
        verdict = 'NOT EVALUATED'
    else:
        verdict = 'SUPPORTED' if (f1 and f2) else ('RESIDUAL REDUCED, ACCURACY COST' if f1 else 'NOT SUPPORTED')
    return dict(verdict=verdict, precondition=pre, F1=f1, F2=f2, S2_Hs_default=s2_def, S2_Hs_floor=s2_floor, F2_tests=f2b,
                g0_default=g0_effect(res_def, names, cfg, j_dec), g0_floor=g0_effect(res_floor, names, cfg, j_dec))
