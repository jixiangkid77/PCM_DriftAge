"""E3.4 rules (pure functions of the simulation arrays; parameters from e34_config.json). Every test is an E3.3 rule,
reused unchanged from e33_rules (which itself reuses e2_rules, e3_rules and e32_rules):
  part R  R1 G0-type effect (bias present), R2 removal by session-wise recalibration (S2), R3 reversal by write-time
          calibration (S3), R4 S1 - H at 1 h (all-class accuracy and HM), R5 dynamic weight aligning (WAd - HWAd)
  part C  CNd against S2: CA1, CA2, CB1, CB2 and the comparisons with S2 used by decision D of E3.3
  part N  CNs (per-session length normalization without a stored reference): N1, N2, N3
  part M  the CNd advantage without age differences: M1, M2
New here: the D pattern of one benchmark (E3.3's decision rule applied to the primary setting of this benchmark alone;
reported, it never changes E3.3's decision D of contribution 3) and the statements of claims_allowed (e34_config.json).
"""
import e32_rules as r32
import e33_rules as r33

R_STATEMENTS = (('R1', 'PRESENT'), ('R2', 'HOLDS'), ('R3', 'REVERSES'), ('R4_acc_all', 'LOWERS'), ('R4_HM', 'RAISES'),
                ('R5', 'RESIDUAL RECENCY'))


def point(res, pols, cfg, dn, j_dec):
    """All rule outcomes of one run (plain class vectors)."""
    return dict(R=r33.r_point(res, pols, cfg, dn, j_dec), C=r33.c_point(res, pols, cfg, dn, j_dec),
                N=r33.n_point(res, pols, cfg, dn, j_dec), M=r33.m_point(res, pols, cfg, dn, j_dec), software=r32.software(res))


def d_pattern(c_ind, bias_present):
    """E3.3's decision rule applied to one benchmark's primary setting alone (IND): RECOMMENDED if CA1, CA2, age and
    newest hold; AS AN ALTERNATIVE if CA1 and age hold but CA2 or newest fails; S2 KEPT otherwise (including no bias)."""
    crit = dict(CA1=c_ind['CA1']['outcome'] == 'SUPERIOR', CA2=c_ind['CA2']['outcome'] == 'NON-INFERIOR',
                age=bool(c_ind['age_not_worse_than_S2']), newest=bool(c_ind['newest_not_worse_than_S2']))
    if not bias_present:
        pattern = 'S2 KEPT'
    elif all(crit.values()):
        pattern = 'CNd RECOMMENDED'
    elif crit['CA1'] and crit['age']:
        pattern = 'CNd AS AN ALTERNATIVE'
    else:
        pattern = 'S2 KEPT'
    return dict(pattern=pattern, criteria=crit, failed=[k for k, v in crit.items() if not v], bias_present=bool(bias_present))


def row(base, pt):
    """Summary row (IND) of one setting."""
    r, c = pt['R'], pt['C']
    ci = c['IND']
    d = d_pattern(ci, c['bias_present'])
    return dict(base, R1=r['R1']['outcome'], R2=r['R2']['outcome'], removal=r['R2']['removal'], S2_Hs=r['R2']['S2_Hs_label'],
                R3=r['R3']['outcome'], R4_acc_all=r['R4']['acc_all']['outcome'], R4_HM=r['R4']['HM']['outcome'], R5=r['R5']['outcome'],
                bias_present=c['bias_present'], CA1=ci['CA1']['outcome'], CA2=ci['CA2']['outcome'], CB1=ci['CB1']['outcome'],
                CB2=ci['CB2']['outcome'], r_new_CNd=ci['CB2']['r_new'], r_new_S2=ci['S2_newest']['r_new'],
                CB1_r_max=ci['CB1']['block']['r_max'], S2_Hs_r_max=ci['S2_Hs']['r_max'], age_ok=ci['age_not_worse_than_S2'],
                newest_ok=ci['newest_not_worse_than_S2'], D_pattern=d['pattern'], D_failed=d['failed'],
                N1=pt['N']['IND']['N1']['outcome'], N2=pt['N']['IND']['N2']['outcome'], N3=pt['N']['IND']['N3']['outcome'],
                M1=pt['M']['M1']['outcome'], M2=pt['M']['M2']['outcome'])


def _all(rows, key, good, roles):
    sel = [r for r in rows if r['role'] in roles]
    return bool(sel) and all(r[key] == good for r in sel)


def claims(rows, dataset, recorded=None):
    """Statements of claims_allowed for one benchmark (rows: its 4 settings): for R1-R5 whether the good outcome holds in
    the primary setting, the native setting and all 4 settings. For CUB-200 also the E3.3 statement "on the three FSCIL
    benchmarks" (e33_rules.claims_R, unchanged): the CUB-200 outcomes combined with the recorded outcomes of CIFAR-100 and
    miniImageNet (e33_config.json parts.R.recorded_outcomes; E3.2 files, seeds 0-9)."""
    assert len(rows) == 4 and sorted(r['role'] for r in rows) == ['native', 'primary', 'secondary', 'secondary']
    out = dict(dataset=dataset, statements={})
    three = r33.claims_R([dict(r, variant='plain') for r in rows], recorded) if (dataset == 'cub200' and recorded is not None) else {}
    for key, good in R_STATEMENTS:
        st = dict(good=good, primary=_all(rows, key, good, ('primary',)), native=_all(rows, key, good, ('native',)),
                  all_settings=_all(rows, key, good, ('primary', 'native', 'secondary')),
                  outcomes={f"{r['representation']} {r['device_model']}": r[key] for r in rows})
        if key in three:
            t = three[key]
            st['three_benchmarks'] = dict(primary=t['three_benchmarks_primary'], native=t['native'], all_settings=t['all_settings'],
                                          exceptions=t.get('exceptions', []))
        out['statements'][key] = st
    prim = [r for r in rows if r['role'] == 'primary'][0]
    out['D_pattern_primary'] = dict(pattern=prim['D_pattern'], failed=prim['D_failed'], bias_present=bool(prim.get('bias_present', True)),
                                    r_new_CNd=prim['r_new_CNd'], r_new_S2=prim['r_new_S2'], CB1_r_max=prim['CB1_r_max'],
                                    S2_Hs_r_max=prim['S2_Hs_r_max'])
    out['D_pattern_all'] = {f"{r['representation']} {r['device_model']}": r['D_pattern'] for r in rows}
    return out
