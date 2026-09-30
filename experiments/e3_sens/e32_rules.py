"""Pre-registered E3.2 decision rules (pure functions of the simulation arrays; parameters from e32_config.json).

Arrays come from e32_sim.simulate_last32 (parts T, W) or e3_sim.simulate_last (part O): res[metric] has shape
(seeds, read models, policies, offsets). Statistics are those of E2/E3 (e2_rules.paired, e3_rules.q1_block,
e3_rules.g0_effect): paired over the 10 device seeds, percentage points, 90 % CI for equivalence (+-1 pp), 95 % CI for
the directional rules T3 and T4. Part O is evaluated with e3_rules.open_loop_point and e3_config.json (unchanged).
"""
import numpy as np

import e3_rules as r3
import e2_rules as er

IND, SAME = 0, 1


def hm_pp(res, names, pol, rm, j):
    """Harmonic mean of base and novel accuracy (pp), per seed."""
    b = res['acc_base'][:, rm, names.index(pol), j] * 100
    n = res['acc_novel'][:, rm, names.index(pol), j] * 100
    return 2 * b * n / (b + n)


def metric_pp(res, names, pol, metric, rm, j):
    if metric == 'HM':
        return hm_pp(res, names, pol, rm, j)
    return res[metric][:, rm, names.index(pol), j] * 100


def direction(st):
    """T4 category from the 95 % CI."""
    if st['hi95'] < 0:
        return 'LOWERS'
    if st['lo95'] > 0:
        return 'RAISES'
    return 'NO CLEAR CHANGE'


def software(res):
    """acc_base, acc_novel, acc_all (pp) of the noise-free class scores after the last write, and HM (identical seeds)."""
    a = res['acc_nodrift']
    assert np.all(a == a[0]), 'no-PCM accuracies must not depend on the device seed'
    b, n, al = (float(x) * 100 for x in a[0])
    return dict(acc_base=b, acc_novel=n, acc_all=al, HM=2 * b * n / (b + n))


# ---------------------------------------------------------------- part T
def teen_t0(res_plain, res_var, margin):
    """T0: software HM change of a TEEN variant (no PCM, fixed test set); a change counts only if |change| >= margin."""
    sp, sv = software(res_plain), software(res_var)
    delta = {k: sv[k] - sp[k] for k in sp}
    if delta['HM'] >= margin:
        outcome = 'TEEN RAISES HM'
    elif delta['HM'] <= -margin:
        outcome = 'TEEN LOWERS HM'
    else:
        outcome = 'NO MEANINGFUL HM CHANGE'
    return dict(plain=sp, variant=sv, delta=delta, outcome=outcome)


def t_point(res, res_plain, names, cfg, dn, j_dec):
    """T0-T4 of one TEEN variant (res) against plain (res_plain) in one setting; the same policies in both runs."""
    j7 = len(dn) - 1
    Tc = cfg['parts']['T']
    margin = cfg['rules']['equivalence_margin_pp']
    out = dict(T0=teen_t0(res_plain, res, margin))
    # T1
    g0 = r3.g0_effect(res, names, cfg, j_dec)
    g0p = r3.g0_effect(res_plain, names, cfg, j_dec)
    dv = metric_pp(res, names, 'H', 'acc_base', SAME, j_dec) - metric_pp(res, names, 'S1', 'acc_base', SAME, j_dec)
    dp = metric_pp(res_plain, names, 'H', 'acc_base', SAME, j_dec) - metric_pp(res_plain, names, 'S1', 'acc_base', SAME, j_dec)
    out['T1'] = dict(outcome='PERSISTS' if g0['effect_present'] else 'REDUCED BELOW THE THRESHOLD', g0=g0, g0_plain=g0p,
                     change_vs_plain=er.paired(dv - dp, cfg),
                     ratio_to_plain=(g0['mean'] / g0p['mean'] if g0p['mean'] != 0 else float('nan')))
    # T2
    s2 = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn)
    s1 = r3.q1_block(res, names, cfg, 'S1', 'H', dn)
    removal = 1.0 - s2['r_max'] / s1['r_max'] if s1['r_max'] > 0 else float('nan')
    K = res['acc_sess'].shape[-1] - 1
    newest = er.paired((res['acc_sess'][:, IND, names.index('S2'), j_dec, K] - res['acc_sess'][:, IND, names.index('Hs'), j_dec, K]) * 100, cfg)
    if not g0['effect_present']:
        t2 = 'NOT EVALUATED (T1: bias below the threshold)'
    else:
        t2 = 'HOLDS' if removal >= Tc['removal_threshold'] else 'DOES NOT HOLD'
    out['T2'] = dict(outcome=t2, removal=float(removal), S2_Hs=s2, S1_H=s1, newest_S2_minus_Hs_1h=newest)
    # T3
    st = er.paired(metric_pp(res, names, 'S3', 'acc_novel', IND, j7) - metric_pp(res, names, 'S2', 'acc_novel', IND, j7), cfg)
    out['T3'] = dict(outcome='REVERSES' if (st['mean'] <= -margin and st['hi95'] < 0) else 'DOES NOT REVERSE', **st)
    # T4
    t4 = {}
    for metric in ('acc_all', 'HM'):
        rows = []
        for j in range(len(dn)):
            d = metric_pp(res, names, 'S1', metric, IND, j) - metric_pp(res, names, 'H', metric, IND, j)
            s = er.paired(d, cfg)
            rows.append(dict(offset=dn[j], category=direction(s), **s))
        d2 = [er.paired(metric_pp(res, names, 'S2', metric, IND, j) - metric_pp(res, names, 'Hs', metric, IND, j), cfg) for j in range(len(dn))]
        t4[metric] = dict(outcome=rows[j_dec]['category'], at_decision=rows[j_dec], offsets=rows,
                          S2_minus_Hs=[dict(offset=dn[j], **d2[j]) for j in range(len(dn))])
    out['T4'] = t4
    # reported: TEEN - plain under PCM at 1 h (paired by seed) next to the software change
    rep = {}
    for pol in ('S2', 'S1', 'H'):
        rep[pol] = {m: er.paired(metric_pp(res, names, pol, m, IND, j_dec) - metric_pp(res_plain, names, pol, m, IND, j_dec), cfg)
                    for m in ('acc_all', 'HM', 'acc_base', 'acc_novel')}
    out['teen_minus_plain_1h'] = rep
    return out


def plain_point(res, names, cfg, dn, j_dec):
    """The same quantities for the plain vectors (reported; they reproduce E2)."""
    j7 = len(dn) - 1
    g0 = r3.g0_effect(res, names, cfg, j_dec)
    s2 = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn)
    s1 = r3.q1_block(res, names, cfg, 'S1', 'H', dn)
    st = er.paired(metric_pp(res, names, 'S3', 'acc_novel', IND, j7) - metric_pp(res, names, 'S2', 'acc_novel', IND, j7), cfg)
    t4 = {m: er.paired(metric_pp(res, names, 'S1', m, IND, j_dec) - metric_pp(res, names, 'H', m, IND, j_dec), cfg) for m in ('acc_all', 'HM')}
    return dict(software=software(res), g0=g0, removal=float(1.0 - s2['r_max'] / s1['r_max']) if s1['r_max'] > 0 else float('nan'),
                S2_Hs=s2, S1_H=s1, S3_minus_S2_novel_7d=st, S1_minus_H_1h=t4)


# ---------------------------------------------------------------- part W
def classify(block):
    if block['verdict'] == 'EQUIVALENT':
        return 'AGE EFFECT REMOVED'
    if block['reading'] == 'RESIDUAL RECENCY':
        return 'RESIDUAL RECENCY'
    return f"OTHER RESIDUAL ({block['reading']})"


def signatures(block):
    """Directions of the failing tests (metric +/-) and whether recency and over-correction directions both occur."""
    sig = {(t['metric'], 1 if t['mean'] > 0 else -1) for t in block['failing']}
    return dict(failing=sorted(f"{m} {'+' if d > 0 else '-'}" for m, d in sig), mixed=bool((sig & er.RECENCY) and (sig & er.OVERCORR)))


def w_point(res, names, cfg, dn):
    """W1 (WAd - HWAd) and C1 (CNd - HCNd) with the reported contrasts."""
    s1 = r3.q1_block(res, names, cfg, 'S1', 'H', dn)
    out = {}
    for key, a, b, ref in (('W1', 'WAd', 'HWAd', 'S2n'), ('C1', 'CNd', 'HCNd', 'S2c')):
        blk = r3.q1_block(res, names, cfg, a, b, dn)
        blk_same = r3.q1_block(res, names, cfg, a, b, dn, 'SAME')
        vs = r3.q1_block(res, names, cfg, a, ref, dn)
        out[key] = dict(outcome=classify(blk), signatures=signatures(blk), block=blk, block_SAME=blk_same, outcome_SAME=classify(blk_same),
                        removal=float(1.0 - blk['r_max'] / s1['r_max']) if s1['r_max'] > 0 else float('nan'),
                        vs_structural=vs, structural=ref)
    out['S1_H_r_max'] = s1['r_max']
    g = res['wa_gamma']
    out['wa_gamma_mean'] = {rmn: {sc: [float(np.nanmean(g[:, ri, si, j])) for j in range(g.shape[-1])] for si, sc in enumerate(('S', 'H'))}
                            for ri, rmn in enumerate(('IND', 'SAME'))}
    return out


# ---------------------------------------------------------------- claims (both datasets)
def claims_T(rows):
    """rows: list of dict(dataset, representation, device_model, role, variant, T1, T2, T3) over both datasets (evaluations
    of TEEN variants). Returns the statements of claims_allowed.T; None = the other dataset is missing.
      teen_calibrated_both_benchmarks  teen_code passes in the primary (CL2N) AND the native (L2) setting of both datasets
                                       (the unqualified sentence)
      centred_CL2N_both_benchmarks     teen_code passes in the primary setting of both datasets (sentence must name CL2N)
      native_L2_both_benchmarks        teen_code passes in the native setting of both datasets (sentence must name TEEN's geometry)
      all_settings_both_variants       all 16 evaluations pass
    The outcomes of the primary and native settings are always listed (they are reported next to any statement)."""
    datasets = sorted({r['dataset'] for r in rows})
    both = datasets == ['cifar100', 'mini_imagenet']
    want = dict(T1='PERSISTS', T2='HOLDS', T3='REVERSES')
    out = dict(datasets=datasets, n_evaluations=len(rows))
    for rule, good in want.items():
        prim = [r for r in rows if r['variant'] == 'teen_code' and r['role'] == 'primary']
        nat = [r for r in rows if r['variant'] == 'teen_code' and r['role'] == 'native']

        def ok(sel, n):
            return len(sel) == n and all(r[rule] == good for r in sel)
        out[rule] = dict(teen_calibrated_both_benchmarks=(ok(prim, 2) and ok(nat, 2)) if both else None,
                         centred_CL2N_both_benchmarks=ok(prim, 2) if both else None,
                         native_L2_both_benchmarks=ok(nat, 2) if both else None,
                         all_settings_both_variants=ok(rows, 16) if both else None,
                         primary_outcomes=[f"{r['dataset']}: {r[rule]}" for r in prim],
                         native_outcomes=[f"{r['dataset']}: {r[rule]}" for r in nat],
                         exceptions=[f"{r['dataset']} {r['representation']} {r['device_model']} {r['variant']}: {r[rule]}"
                                     for r in rows if r[rule] != good])
    return out


def claims_W(rows):
    """rows: list of dict(dataset, representation, device_model, role, W1, C1) (plain vectors)."""
    datasets = sorted({r['dataset'] for r in rows})
    both = datasets == ['cifar100', 'mini_imagenet']
    prim = [r for r in rows if r['role'] == 'primary']
    return dict(datasets=datasets,
                W1_both_benchmarks_primary=(len(prim) == 2 and all(r['W1'] == 'RESIDUAL RECENCY' for r in prim)) if both else None,
                W1_all_settings=(len(rows) == 8 and all(r['W1'] == 'RESIDUAL RECENCY' for r in rows)) if both else None,
                W1_exceptions=[f"{r['dataset']} {r['representation']} {r['device_model']}: {r['W1']}" for r in rows if r['W1'] != 'RESIDUAL RECENCY'],
                W1_mixed=[f"{r['dataset']} {r['representation']} {r['device_model']}" for r in rows if r.get('W1_mixed')],
                C1=[f"{r['dataset']} {r['representation']} {r['device_model']}: {r['C1']}" for r in rows])


def claims_O(points_mini, e3_O_cifar):
    """Statements of E3 parts.O.statements_allowed on miniImageNet and on both benchmarks (E3 CIFAR-100 verdict summary)."""
    sens_m = sorted(p['drift_scale'] for p in points_mini if p['rule'] == 'O2' and p['outcome'] == 'MISMATCH-SENSITIVE')
    o1_m = [p['outcome'] for p in points_mini if p['rule'] == 'O1'][0]
    o3_m = all(p['O3_outcome'] == 'HOLDS' for p in points_mini)
    out = dict(mini=dict(mismatch_sensitive_at=sens_m, nominal_matches_closed_loop=(o1_m == 'EQUIVALENT'), closed_loop_not_worse=o3_m))
    if e3_O_cifar is None:
        out['both'] = None
        out['note'] = 'E3 CIFAR-100 decision file missing or without valid verdicts: miniImageNet only'
        return out
    scale = {'d0.5': 0.5, 'd0.8': 0.8, 'ref': 1.0, 'd1.25': 1.25, 'd2': 2.0}
    sens_c = sorted(scale[k] for k, v in e3_O_cifar.items() if v['rule'] == 'O2' and v['outcome'] == 'MISMATCH-SENSITIVE')
    o1_c = [v['outcome'] for v in e3_O_cifar.values() if v['rule'] == 'O1'][0]
    o3_c = all(v['O3'] == 'HOLDS' for v in e3_O_cifar.values())
    out['both'] = dict(mismatch_sensitive_at=sorted(set(sens_m) & set(sens_c)),
                       nominal_matches_closed_loop=(o1_m == 'EQUIVALENT' and o1_c == 'EQUIVALENT'),
                       closed_loop_not_worse=bool(o3_m and o3_c))
    out['cifar100'] = dict(mismatch_sensitive_at=sens_c, O1=o1_c, O3_all=o3_c)
    return out
