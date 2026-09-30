"""Pre-registered E3.3 decision rules (pure functions of the simulation arrays; parameters from e33_config.json).

Arrays come from e33_sim.simulate_last33: res[metric] has shape (seeds, read models, policies, offsets); acc_sess has
one more axis over the write sessions (the last entry is the newest session). Statistics are those of E2-E3.2
(e2_rules.paired, e2_rules.equivalent, e3_rules.q1_block): paired over the 10 device seeds, percentage points (pp);
superiority: lower end of the 95 % CI > 0; non-inferiority: lower end of the 90 % CI > -1 pp; equivalence: the 90 % CI
inside (-1, +1) pp. Read model IND unless stated.
  part C  CA1 all-class accuracy CNd - S2 at 1 h (superiority); CA2 base-class accuracy CNd - S2 (non-inferiority at
          every offset); CB1 age effect CNd - HCNd (28 Q1-form tests); CB2 newest-session accuracy CNd - HCNd (7 offsets,
          +-1 pp), with the newest-session residual of S2 (S2 - Hs) as comparator
  part N  N1 CNs - HCNs (28 tests; needs the bias in the run); N2 CNs - S2 (28 tests); N3 CNd - CNs all-class accuracy at 1 h
  part M  M1 HCNd - Hs all-class accuracy at 1 h (superiority); M2 static share above one half, (CNd - S2) - 2 (HCNd - Hs)
          at 1 h (95 % CI), evaluated only if CNd - S2 is superior at 1 h
  part T  the part-C rules on TEEN-calibrated class vectors
  part R  CUB-200: R1 G0-type effect, R2 removal by S2, R3 reversal by S3, R4 T4 on plain vectors, R5 W1, R6 TEEN
          (E3.2 rules T0-T4)
  D       the recommendation for contribution 3 (primary settings of the three benchmarks)
"""
import numpy as np

import e2_rules as er
import e3_rules as r3
import e32_rules as r32

RM = {'IND': 0, 'SAME': 1}
THREE = ['cifar100', 'cub200', 'mini_imagenet']          # sorted dataset names


def margin(cfg):
    return cfg['rules']['equivalence_margin_pp']


def metric_pp(res, names, pol, metric, rm='IND'):
    """Per seed and offset (pp); 'HM' = 2 b n / (b + n) of base and novel accuracy (as e32_rules.hm_pp)."""
    ri = RM[rm]
    if metric == 'HM':
        b = res['acc_base'][:, ri, names.index(pol), :] * 100
        n = res['acc_novel'][:, ri, names.index(pol), :] * 100
        return 2 * b * n / (b + n)
    return res[metric][:, ri, names.index(pol), :] * 100


def newest_pp(res, names, pol, rm='IND'):
    """Accuracy on the test images of the newest session (pp), per seed and offset."""
    return res['acc_sess'][:, RM[rm], names.index(pol), :, -1] * 100


# ---------------------------------------------------------------- generic tests
def superiority(D, cfg, dn, j_dec):
    """Paired difference D (seeds x offsets): SUPERIOR if the 95 % CI at the decision offset lies above 0, INFERIOR if
    below 0, otherwise NO CLEAR DIFFERENCE; superior_at_every_offset if the lower end is > 0 at all offsets."""
    rows = [dict(offset=dn[j], **er.paired(D[:, j], cfg)) for j in range(len(dn))]
    at = rows[j_dec]
    outcome = 'SUPERIOR' if at['lo95'] > 0 else ('INFERIOR' if at['hi95'] < 0 else 'NO CLEAR DIFFERENCE')
    return dict(outcome=outcome, superior_at_every_offset=bool(all(r['lo95'] > 0 for r in rows)), at_decision=at, offsets=rows)


def noninferiority(D, cfg, dn, j_dec):
    """NON-INFERIOR if the lower end of the 90 % CI is > -margin at every offset, otherwise NON-INFERIORITY NOT SHOWN."""
    m = margin(cfg)
    rows = []
    for j in range(len(dn)):
        st = er.paired(D[:, j], cfg)
        rows.append(dict(offset=dn[j], noninferior=bool(st['lo90'] > -m), **st))
    failing = [r['offset'] for r in rows if not r['noninferior']]
    return dict(outcome='NON-INFERIOR' if not failing else 'NON-INFERIORITY NOT SHOWN', noninferior_at_decision=rows[j_dec]['noninferior'],
                failing_offsets=failing, worst=min(rows, key=lambda r: r['lo90']), at_decision=rows[j_dec], offsets=rows)


def newest_block(D, cfg, dn):
    """Newest-session difference to the simultaneous-write control at every offset (90 % CI inside +-margin).
    r_new = largest |mean| over the offsets. The direction of a residual is taken from the failing offsets whose 90 % CI
    excludes 0: the sign of the one with the largest |mean| (HIGHER if > 0, LOWER if < 0); if no failing offset excludes 0
    the residual is DIRECTION UNCLEAR (imprecise, not equivalent). Failing offsets whose CI lies entirely on the other
    side of 0 are reported as opposite_offsets."""
    m = margin(cfg)
    rows = []
    for j in range(len(dn)):
        st = er.paired(D[:, j], cfg)
        rows.append(dict(offset=dn[j], equivalent=er.equivalent(st, m), **st))
    failing = [r for r in rows if not r['equivalent']]
    top = max(rows, key=lambda r: abs(r['mean']))
    opposite = []
    if not failing:
        outcome = 'NO NEWEST-SESSION RESIDUAL'
    else:
        sig = [r for r in failing if r['lo90'] > 0 or r['hi90'] < 0]
        if not sig:
            outcome = 'NEWEST-SESSION RESIDUAL (DIRECTION UNCLEAR)'
        else:
            higher = max(sig, key=lambda r: abs(r['mean']))['mean'] > 0
            outcome = 'NEWEST-SESSION RESIDUAL (' + ('HIGHER' if higher else 'LOWER') + ')'
            opposite = [r['offset'] for r in sig if (r['hi90'] < 0 if higher else r['lo90'] > 0)]
    return dict(outcome=outcome, r_new=float(abs(top['mean'])), r_new_offset=top['offset'], n_failing=len(failing),
                failing_offsets=[r['offset'] for r in failing], opposite_offsets=opposite, offsets=rows)


def q1_label(blk):
    return 'EQUIVALENT' if blk['verdict'] == 'EQUIVALENT' else f"NOT EQUIVALENT ({blk['reading']})"


# ---------------------------------------------------------------- part C (and T)
NOT_EVALUATED = 'NOT EVALUATED (no drift-age bias in this run: G0-type effect below the threshold)'
AGE_PASS = ('AGE EFFECT REMOVED', 'OTHER RESIDUAL (YOUTH BENEFIT)')     # E2 reading of YOUTH BENEFIT: bias removed, staggered better


def c_point(res, names, cfg, dn, j_dec):
    """CA1, CA2, CB1, CB2 (IND decides; SAME reported), the comparisons with S2 used by decision D, and the reported HM
    and novel-accuracy differences. CB1 and CB2 are evaluated only if the G0-type effect is present in the run (the
    precondition of the E2 equivalence questions); otherwise they are NOT EVALUATED (numbers still reported)."""
    g0 = r3.g0_effect(res, names, cfg, j_dec)
    present = bool(g0['effect_present'])
    out = dict(g0=g0, bias_present=present)
    for rm in ('IND', 'SAME'):
        d_all = metric_pp(res, names, 'CNd', 'acc_all', rm) - metric_pp(res, names, 'S2', 'acc_all', rm)
        d_base = metric_pp(res, names, 'CNd', 'acc_base', rm) - metric_pp(res, names, 'S2', 'acc_base', rm)
        blk = r3.q1_block(res, names, cfg, 'CNd', 'HCNd', dn, rm)
        s2blk = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn, rm)
        cb2 = newest_block(newest_pp(res, names, 'CNd', rm) - newest_pp(res, names, 'HCNd', rm), cfg, dn)
        s2n = newest_block(newest_pp(res, names, 'S2', rm) - newest_pp(res, names, 'Hs', rm), cfg, dn)
        cb1_out = r32.classify(blk) if present else NOT_EVALUATED
        cb2_out = cb2['outcome'] if present else NOT_EVALUATED
        age_ok = bool(present and (cb1_out in AGE_PASS or blk['r_max'] <= s2blk['r_max']))
        newest_ok = bool(present and (cb2_out == 'NO NEWEST-SESSION RESIDUAL' or cb2['r_new'] <= s2n['r_new']))
        rep = {m: superiority(metric_pp(res, names, 'CNd', m, rm) - metric_pp(res, names, 'S2', m, rm), cfg, dn, j_dec)
               for m in ('HM', 'acc_novel')}
        out[rm] = dict(CA1=superiority(d_all, cfg, dn, j_dec), CA2=noninferiority(d_base, cfg, dn, j_dec),
                       CB1=dict(outcome=cb1_out, signatures=r32.signatures(blk), block=blk),
                       CB2=dict(cb2, outcome=cb2_out), S2_Hs=dict(outcome=q1_label(s2blk), r_max=s2blk['r_max'],
                                                                 r_max_test=s2blk['r_max_test'], n_failing=s2blk['n_failing']),
                       S2_newest=s2n, age_not_worse_than_S2=age_ok, newest_not_worse_than_S2=newest_ok, reported=rep)
    return out


# ---------------------------------------------------------------- part N
def n_point(res, names, cfg, dn, j_dec):
    """N1 needs the G0-type effect in the run (as CB1); N2 (two staggered policies) and N3 do not."""
    present = bool(r3.g0_effect(res, names, cfg, j_dec)['effect_present'])
    out = dict(bias_present=present)
    for rm in ('IND', 'SAME'):
        n1 = r3.q1_block(res, names, cfg, 'CNs', 'HCNs', dn, rm)
        n2 = r3.q1_block(res, names, cfg, 'CNs', 'S2', dn, rm)
        out[rm] = dict(N1=dict(outcome=r32.classify(n1) if present else NOT_EVALUATED, signatures=r32.signatures(n1), block=n1),
                       N2=dict(outcome=q1_label(n2), block=n2),
                       N3=superiority(metric_pp(res, names, 'CNd', 'acc_all', rm) - metric_pp(res, names, 'CNs', 'acc_all', rm), cfg, dn, j_dec),
                       CNs_newest=newest_block(newest_pp(res, names, 'CNs', rm) - newest_pp(res, names, 'HCNs', rm), cfg, dn))
    return out


# ---------------------------------------------------------------- part M
def m_point(res, names, cfg, dn, j_dec):
    """M1: HCNd - Hs all-class accuracy (superiority). M2: static share above one half, tested as the paired contrast
    (CNd - S2) - 2 (HCNd - Hs) at 1 h: upper end of the 95 % CI < 0 -> MOSTLY STATIC (the part present without age
    differences is larger than the age-dependent part; shares above 100 % included); lower end > 0 -> MOSTLY
    AGE-DEPENDENT; otherwise NOT DETERMINED. M2 is evaluated only if CNd - S2 is superior at 1 h (CA1), because the
    share of an advantage that does not exist has no meaning. Reported: the share (HCNd - Hs) / (CNd - S2) of the means."""
    h = metric_pp(res, names, 'HCNd', 'acc_all') - metric_pp(res, names, 'Hs', 'acc_all')
    s = metric_pp(res, names, 'CNd', 'acc_all') - metric_pp(res, names, 'S2', 'acc_all')
    m1 = superiority(h, cfg, dn, j_dec)
    rows = [dict(offset=dn[j], **er.paired((s - 2 * h)[:, j], cfg)) for j in range(len(dn))]
    at = rows[j_dec]
    ca1 = er.paired(s[:, j_dec], cfg)
    if not ca1['lo95'] > 0:
        m2 = 'NOT EVALUATED (no advantage of CNd over S2 at 1 h: CA1 not SUPERIOR)'
    else:
        m2 = 'MOSTLY STATIC' if at['hi95'] < 0 else ('MOSTLY AGE-DEPENDENT' if at['lo95'] > 0 else 'NOT DETERMINED')
    sm, hm = float(s[:, j_dec].mean()), float(h[:, j_dec].mean())
    return dict(M1=dict(m1, superiority=m1['outcome'],
                        outcome='PRESENT WITHOUT AGE DIFFERENCES' if m1['outcome'] == 'SUPERIOR' else 'NOT SHOWN WITHOUT AGE DIFFERENCES'),
                M2=dict(outcome=m2, at_decision=at, offsets=rows, static_share_1h=(hm / sm if sm != 0 else float('nan'))),
                CNd_minus_S2_1h=er.paired(s[:, j_dec], cfg), HCNd_minus_Hs_1h=er.paired(h[:, j_dec], cfg),
                age_dependent_part_1h=er.paired((s - h)[:, j_dec], cfg))


# ---------------------------------------------------------------- part R (CUB-200)
def r_point(res, names, cfg, dn, j_dec):
    """R1-R5 on plain class vectors (rules of E3 part S / E3.2 applied to CUB-200)."""
    j7 = len(dn) - 1
    Rc = cfg['parts']['R']
    g0 = r3.g0_effect(res, names, cfg, j_dec)
    s2 = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn)
    s1 = r3.q1_block(res, names, cfg, 'S1', 'H', dn)
    removal = 1.0 - s2['r_max'] / s1['r_max'] if s1['r_max'] > 0 else float('nan')
    if not g0['effect_present']:
        r2 = 'NOT EVALUATED (R1: bias below the threshold)'
    else:
        r2 = 'HOLDS' if removal >= Rc['removal_threshold'] else 'DOES NOT HOLD'
    st3 = er.paired(metric_pp(res, names, 'S3', 'acc_novel')[:, j7] - metric_pp(res, names, 'S2', 'acc_novel')[:, j7], cfg)
    r3_out = 'REVERSES' if (st3['mean'] <= -margin(cfg) and st3['hi95'] < 0) else 'DOES NOT REVERSE'
    t4 = {}
    for metric in ('acc_all', 'HM'):
        D = metric_pp(res, names, 'S1', metric) - metric_pp(res, names, 'H', metric)
        rows = []
        for j in range(len(dn)):
            st = er.paired(D[:, j], cfg)
            rows.append(dict(offset=dn[j], category=r32.direction(st), **st))
        t4[metric] = dict(outcome=rows[j_dec]['category'], at_decision=rows[j_dec], offsets=rows)
    w = r32.w_point(res, names, cfg, dn)
    newest = er.paired((newest_pp(res, names, 'S2') - newest_pp(res, names, 'Hs'))[:, j_dec], cfg)
    return dict(R1=dict(outcome='PRESENT' if g0['effect_present'] else 'BELOW THE THRESHOLD', g0=g0),
                R2=dict(outcome=r2, removal=float(removal), S2_Hs=s2, S1_H=s1, S2_Hs_label=q1_label(s2), newest_S2_minus_Hs_1h=newest),
                R3=dict(outcome=r3_out, **st3), R4=t4,
                R5=dict(outcome=w['W1']['outcome'], signatures=w['W1']['signatures'], block=w['W1']['block'], removal=w['W1']['removal']),
                software=r32.software(res), W=w)


def teen_cfg(cfg):
    """Configuration view for e32_rules.t_point (it reads parts.T.removal_threshold)."""
    return dict(cfg, parts=dict(cfg['parts'], T=dict(removal_threshold=cfg['parts']['R']['removal_threshold'])))


def r6_point(res_var, res_plain, names, cfg, dn, j_dec):
    """R6: E3.2 rules T0-T4 of a TEEN variant against plain on CUB-200 (e32_rules.t_point, unchanged)."""
    return r32.t_point(res_var, res_plain, names, teen_cfg(cfg), dn, j_dec)


# ---------------------------------------------------------------- summary rows, decision D and claims
def c_row(base, c, n=None, m=None):
    """One summary row (IND) of parts C/T (and N, M for plain vectors)."""
    ci = c['IND']
    row = dict(base, bias_present=c['bias_present'], CA1=ci['CA1']['outcome'], CA1_every=ci['CA1']['superior_at_every_offset'],
               CA2=ci['CA2']['outcome'], CA2_1h=ci['CA2']['noninferior_at_decision'], CB1=ci['CB1']['outcome'],
               CB1_r_max=ci['CB1']['block']['r_max'], S2_Hs_r_max=ci['S2_Hs']['r_max'], CB2=ci['CB2']['outcome'],
               r_new_CNd=ci['CB2']['r_new'], r_new_S2=ci['S2_newest']['r_new'], age_ok=ci['age_not_worse_than_S2'],
               newest_ok=ci['newest_not_worse_than_S2'])
    if n is not None:
        row.update(N1=n['IND']['N1']['outcome'], N2=n['IND']['N2']['outcome'], N3=n['IND']['N3']['outcome'])
    row['CB1_pass'] = row['CB1'] in AGE_PASS
    if m is not None:
        row.update(M1=m['M1']['outcome'], M2=m['M2']['outcome'],
                   M1_with_CA1=bool(row['CA1'] == 'SUPERIOR' and m['M1']['outcome'] == 'PRESENT WITHOUT AGE DIFFERENCES'),
                   M_both=bool(row['CA1'] == 'SUPERIOR' and m['M1']['outcome'] == 'PRESENT WITHOUT AGE DIFFERENCES' and m['M2']['outcome'] == 'MOSTLY STATIC'))
    return row


def decision_D(rows):
    """rows: summary rows of the three benchmarks. Uses the plain-vector primary setting (CL2N + PCMLike) of each:
      CA1   CNd - S2 all-class accuracy SUPERIOR at 1 h
      CA2   base accuracy NON-INFERIOR at every offset
      age   CB1 AGE EFFECT REMOVED or OTHER RESIDUAL (YOUTH BENEFIT), or r_max(CNd - HCNd) <= r_max(S2 - Hs); fails if CB1 is
            NOT EVALUATED (no drift-age bias in the run)
      newest CB2 NO NEWEST-SESSION RESIDUAL, or r_new(CNd) <= r_new(S2); fails if NOT EVALUATED
      CNd RECOMMENDED        all four on all three benchmarks
      CNd AS AN ALTERNATIVE  CA1 and age on all three, but CA2 or newest fails on at least one (listed)
      S2 KEPT                otherwise
    Returns outcome None (pending) unless exactly one plain primary row per benchmark is present."""
    prim = [r for r in rows if r['variant'] == 'plain' and r['role'] == 'primary']
    if sorted(r['dataset'] for r in prim) != THREE:
        return dict(outcome=None, note='pending: the primary setting of every benchmark is needed')
    crit = {r['dataset']: dict(CA1=r['CA1'] == 'SUPERIOR', CA2=r['CA2'] == 'NON-INFERIOR', age=bool(r['age_ok']),
                               newest=bool(r['newest_ok'])) for r in prim}
    if all(all(c.values()) for c in crit.values()):
        outcome = 'CNd RECOMMENDED'
    elif all(c['CA1'] and c['age'] for c in crit.values()):
        outcome = 'CNd AS AN ALTERNATIVE'
    else:
        outcome = 'S2 KEPT'
    failed = [f'{ds}: {k}' for ds in THREE for k, v in crit[ds].items() if not v]
    return dict(outcome=outcome, criteria=crit, failed=failed,
                bias_present={r['dataset']: bool(r['bias_present']) for r in prim},
                r_max={r['dataset']: dict(CNd=r['CB1_r_max'], S2=r['S2_Hs_r_max']) for r in prim},
                r_new={r['dataset']: dict(CNd=r['r_new_CNd'], S2=r['r_new_S2']) for r in prim})


def _stmt(rows, key, good, roles=('primary',), variant='plain', n_expected=3):
    """True if `key` equals `good` in every row of the given roles and variant on the three benchmarks
    (n_expected rows); None if a benchmark is missing."""
    sel = [r for r in rows if r['role'] in roles and r['variant'] == variant]
    if sorted({r['dataset'] for r in sel}) != THREE:
        return None
    return bool(len(sel) == n_expected and all(r[key] == good for r in sel))


def _exceptions(rows, key, good, variant='plain'):
    return [f"{r['dataset']} {r['representation']} {r['device_model']} {r['variant']}: {r[key]}"
            for r in rows if r['variant'] == variant and r[key] != good]


def claims_C(rows):
    """Statements of claims_allowed for parts C, N, M and T over the three benchmarks (None = a benchmark is missing)."""
    out = dict(datasets=sorted({r['dataset'] for r in rows}))
    for key, good in (('CA1', 'SUPERIOR'), ('CA2', 'NON-INFERIOR'), ('CB1', 'AGE EFFECT REMOVED'), ('CA1_every', True),
                      ('CA2_1h', True), ('CB1_pass', True), ('age_ok', True), ('newest_ok', True), ('N1', 'AGE EFFECT REMOVED'),
                      ('N2', 'EQUIVALENT'), ('N3', 'SUPERIOR'), ('M1', 'PRESENT WITHOUT AGE DIFFERENCES'), ('M2', 'MOSTLY STATIC'),
                      ('M1_with_CA1', True), ('M_both', True)):
        out[key] = dict(three_benchmarks_primary=_stmt(rows, key, good),
                        all_settings=_stmt(rows, key, good, roles=('primary', 'native', 'secondary'), n_expected=12),
                        exceptions=_exceptions(rows, key, good))
    out['CB2_primary'] = [f"{r['dataset']}: {r['CB2']} (r_new CNd {r['r_new_CNd']:.2f}, S2 {r['r_new_S2']:.2f})"
                          for r in rows if r['variant'] == 'plain' and r['role'] == 'primary']
    out['CB2_residual_all_three_primary'] = _stmt(rows, 'CB2', 'NO NEWEST-SESSION RESIDUAL')
    for key, good in (('CB1', 'AGE EFFECT REMOVED'), ('CA1', 'SUPERIOR')):
        out[f'teen_code_{key}'] = dict(primary_and_native=_stmt(rows, key, good, roles=('primary', 'native'), variant='teen_code', n_expected=6),
                                       all_settings=_stmt(rows, key, good, roles=('primary', 'native', 'secondary'), variant='teen_code',
                                                          n_expected=12),
                                       exceptions=_exceptions(rows, key, good, 'teen_code'))
        out[f'teen_paper_{key}'] = dict(exceptions=_exceptions(rows, key, good, 'teen_paper'))
    out['D'] = decision_D(rows)
    return out


R_STATEMENTS = (('R1', 'PRESENT', 'plain'), ('R2', 'HOLDS', 'plain'), ('R3', 'REVERSES', 'plain'), ('R4_acc_all', 'LOWERS', 'plain'),
                ('R4_HM', 'RAISES', 'plain'), ('R5', 'RESIDUAL RECENCY', 'plain'), ('T1', 'PERSISTS', 'teen_code'),
                ('T2', 'HOLDS', 'teen_code'), ('T3', 'REVERSES', 'teen_code'))


def r_row(base, r, t=None):
    """CUB-200 summary row of part R: plain outcomes and, per TEEN variant, T0-T4 (dict variant -> t_point)."""
    row = dict(base, R1=r['R1']['outcome'], R2=r['R2']['outcome'], R3=r['R3']['outcome'], R4_acc_all=r['R4']['acc_all']['outcome'],
               R4_HM=r['R4']['HM']['outcome'], R5=r['R5']['outcome'])
    for var, tp in (t or {}).items():
        row[f'{var}_T0'] = tp['T0']['outcome']
        for k in ('T1', 'T2', 'T3'):
            row[f'{var}_{k}'] = tp[k]['outcome']
        row[f'{var}_T4_acc_all'] = tp['T4']['acc_all']['outcome']
        row[f'{var}_T4_HM'] = tp['T4']['HM']['outcome']
    return row


def claims_R(cub_rows, recorded):
    """Statements 'on all three benchmarks' for part R: the CUB-200 outcome of every setting (cub_rows) combined with the
    recorded pre-registered outcomes of CIFAR-100 and miniImageNet (recorded[stmt][dataset][setting], from
    e33_config.json parts.R.recorded_outcomes). Setting = '<representation> <device model>'."""
    roles = {r['representation'] + ' ' + r['device_model']: r['role'] for r in cub_rows}
    out = {}
    for key, good, variant in R_STATEMENTS:
        col = key if variant == 'plain' else f'{variant}_{key}'
        cub = {r['representation'] + ' ' + r['device_model']: r.get(col) for r in cub_rows}
        rec = recorded[key]
        allv = {'cub200': cub, 'cifar100': rec['cifar100'], 'mini_imagenet': rec['mini_imagenet']}
        if len(cub) != 4 or any(v is None for v in cub.values()):
            out[key] = dict(good=good, variant=variant, three_benchmarks_primary=None, native=None, all_settings=None, cub200=cub)
            continue

        def ok(role):
            return all(allv[ds][s] == good for ds in THREE for s in allv[ds] if roles.get(s) == role)
        out[key] = dict(good=good, variant=variant, three_benchmarks_primary=ok('primary'), native=ok('native'),
                        all_settings=all(allv[ds][s] == good for ds in THREE for s in allv[ds]),
                        cub200=cub, exceptions=[f'{ds} {s}: {allv[ds][s]}' for ds in THREE for s in allv[ds] if allv[ds][s] != good])
    return out
