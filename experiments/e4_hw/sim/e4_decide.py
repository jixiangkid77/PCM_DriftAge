"""E4 Part A decisions (rules of e4_config.json, part_a): reads results/e4a_<dataset>_<repr>_<model>.npz of both
datasets and writes results/E4_partA_decision.txt and .json.

Every comparison uses the E2 rule code (e2_comp/e2_rules.py, unchanged): paired over the 10 device seeds, 90 % CI =
mean +- t(0.95, 9) x SE inside (-margin, +margin), 4 metrics (acc_base, acc_novel, capture, to_younger) x 7 offsets
after the 9th write = 28 tests. A NOT EQUIVALENT Q1 outcome is read with e2_rules.classify_failures (RESIDUAL RECENCY /
OVER-CORRECTION / YOUTH BENEFIT; a failing test with mean <= 0 counts as lower, as in E2). E4's margins (A1 0.2 pp,
A2 0.5 pp) are passed in a copy of the E2 configuration in which only the margin differs.

A1  gain width, fixed sequence F = 14, 12, 10, 8 (from the finest): F passes if HWe_F - S2 lies inside +-0.2 pp in all
    28 tests of all 8 settings; the sequence stops at the first failure; F* = the smallest F that passes together with
    every larger F. If F = 14 fails: F* = 14, NOT FOUND, and the failure is reported.
A2  HWl_F*_p - S2r1.2_p inside +-0.5 pp in all 28 tests, 4 phases, 8 settings -> EQUIVALENT, else NOT EQUIVALENT.
A2b E2 labels with the hardware arithmetic, +-1 pp as in E2; both sides of every hardware comparison use the same
    arithmetic:
      Q1         float S2 - Hs                 hardware HWe_F* - HWHs_F*
      Q3 r=1.2   float S2r1.2_p - Hs (4 p)     hardware HWl_F*_p - HWHs_F*
      secondary  float S2r1.2_p - S2 (4 p)     hardware HWl_F*_p - HWe_F*
    A test flips if its outcome (pass / fail with mean > 0 / fail with mean <= 0) differs between float and hardware.
    A changed label is a BOUNDARY FLIP if every flipping test has a float 90 % CI end within 0.2 pp of the 1 pp margin
    (0.8 <= |end| <= 1.2) and both of its CI ends move by at most 0.2 pp; otherwise the label is CHANGED.
    Verdict: UNCHANGED (all 24 labels equal) / UNCHANGED EXCEPT BOUNDARY FLIPS / CHANGED.
    Also reported per label: the float and hardware worst tests (largest |CI end|) and the shift.
A3  (secondary, report only) HW1_F*_p - S2r1.2_p inside +-0.5 pp? inside +-1 pp? Q3 label vs HWHs_F*.
Report only: HWl_Finf_p - S2r1.2_p (clock of the hardware without gain rounding); [W] and [Z] of the abstract with the
hardware arithmetic (primary settings; [W] uses the policies recorded in the E2 file: the clock S2r1.2_p where E2's
r* = 1.2 (miniImageNet), S2 where r* = NONE (CIFAR-100); the hardware versions HWl_F*_p or HWe_F* against HWHs_F*).
Validity also requires that the E2 verdicts recomputed here from the float arrays (Q1 with its reading, Q3 and the
secondary comparison at r = 1.2, [W]) equal those stored in each E2 result file.
"""
import copy
import json
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import e4_parta_sim as ea    # noqa: E402  (puts e2_comp on the path)
import e4_pins as ep         # noqa: E402
import e2_rules as er        # noqa: E402  E2 decision rules, unchanged
es = ea.es

TESTS = ('acc_base', 'acc_novel', 'capture', 'to_younger')
NEAR_PP, SHIFT_PP = 0.2, 0.2


def with_margin(e2cfg, margin):
    c = copy.deepcopy(e2cfg)
    c['rules']['equivalence_margin_pp'] = margin
    return c


def as_e2(r):
    """Part A arrays (seed, policy, session, offset) with a read-model axis of length 1 (index 0 = IND) for e2_rules."""
    return {m: r[m][:, None] for m in TESTS}


def block(r5, pol, cfg, a, b, K, dts, phase=None):
    tests = er.equivalence_block(r5, pol, cfg, a, b, list(TESTS), 'IND', K, dts)
    for t in tests:
        t['phase'] = phase
    return tests


def phased(r5, pol, cfg, fa, fb, phases, K, dts):
    """tests of fa(p) - fb(p) over all phases (fa, fb: phase -> policy name)."""
    out = []
    for p in phases:
        out += block(r5, pol, cfg, fa(p), fb(p), K, dts, p)
    return out


def passes(tests):
    return all(t['equivalent'] for t in tests)


def q1_label(tests):
    failing = [t for t in tests if not t['equivalent']]
    return 'EQUIVALENT' if not failing else 'NOT EQUIVALENT (' + er.classify_failures(failing, 1.0) + ')'


def outcome(t):
    return 'pass' if t['equivalent'] else ('fail+' if t['mean'] > 0 else 'fail-')


def worst(tests):
    t = max(tests, key=lambda x: max(abs(x['lo90']), abs(x['hi90'])))
    return max(abs(t['lo90']), abs(t['hi90'])), t


def brief(t):
    return dict(phase=t['phase'], metric=t['metric'], offset=t['offset'], mean=t['mean'], lo90=t['lo90'], hi90=t['hi90'])


def flipping(tf, th, margin=1.0):
    out = []
    for a, b in zip(tf, th):
        assert (a['phase'], a['metric'], a['offset']) == (b['phase'], b['metric'], b['offset'])
        if outcome(a) != outcome(b):
            near = any(abs(abs(e) - margin) <= NEAR_PP + 1e-12 for e in (a['lo90'], a['hi90']))
            sh = max(abs(b['lo90'] - a['lo90']), abs(b['hi90'] - a['hi90']))
            out.append(dict(float_test=brief(a), hw_test=brief(b), float_outcome=outcome(a), hw_outcome=outcome(b),
                            end_shift=sh, float_end_near_margin=near, boundary=bool(near and sh <= SHIFT_PP + 1e-12)))
    return out


def compare_labels(lf, lh, tf, th):
    fl = flipping(tf, th)
    wf, tw = worst(tf)
    wh, hw = worst(th)
    status = 'same' if lf == lh else ('BOUNDARY FLIP' if fl and all(x['boundary'] for x in fl) else 'CHANGED')
    return dict(label_float=lf, label_hw=lh, status=status, n_tests=len(tf), n_flipping=len(fl), flipping=fl,
                worst_float=wf, worst_float_test=brief(tw), worst_hw=wh, worst_hw_test=brief(hw), worst_shift=wh - wf,
                margin_distance_float=1.0 - wf, margin_distance_hw=1.0 - wh)


def float_labels(r5, pol, K, dts, phases, ratio, policies_for_W, e2cfg):
    """the E2 verdicts recomputed from the float arrays of Part A (equal to E2 by the regression): Q1 with its reading,
    Q3 and the secondary comparison at the ratio, and [W] for the E2 policies (largest |CI end| of acc_base vs Hs)."""
    clk = lambda p: f'S2r{ratio:g}_p{p:g}'                   # noqa: E731
    q1 = block(r5, pol, e2cfg, 'S2', 'Hs', K, dts)
    q3 = phased(r5, pol, e2cfg, clk, lambda p: 'Hs', phases, K, dts)
    sc = phased(r5, pol, e2cfg, clk, lambda p: 'S2', phases, K, dts)
    w = 0.0
    for pn in (policies_for_W or []):
        for t in block(r5, pol, e2cfg, pn, 'Hs', K, dts):
            if t['metric'] == 'acc_base':
                w = max(w, abs(t['lo90']), abs(t['hi90']))
    return dict(Q1=q1_label(q1), Q3_r='PASS' if passes(q3) else 'FAIL', secondary='PASS' if passes(sc) else 'FAIL',
                W_pp=w if policies_for_W else None, policies_for_W=policies_for_W)


def select_F(passes_F, candidates):
    """A1 fixed sequence from the finest width: passes_F(F) -> bool is evaluated for F = max, ..., min until the first
    failure. Returns (F*, found, the widths tested in order)."""
    seq = sorted(candidates, reverse=True)
    Fs, found, tested = seq[0], False, []
    for F in seq:
        tested.append(F)
        if not passes_F(F):
            break
        Fs, found = F, True
    return Fs, found, tested


def fmt_t(t):
    ph = '' if t['phase'] is None else f"p={t['phase']:g} "
    return f"{ph}{t['metric']} @{t['offset']} {t['mean']:+.3f} [{t['lo90']:+.3f}, {t['hi90']:+.3f}]"


def main():
    D = decide(os.path.join(ROOT, 'results'))
    sys.exit(0 if D['valid'] else 1)


def decide(results_dir, check_pins=True):
    """all decisions from the Part A result files in results_dir; writes E4_partA_decision.txt/.json there and returns
    the decision dictionary (check_pins=False only in the code self-test, on fake result files)."""
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h = ep.canonical_sha256(cfg)
    A = cfg['part_a']
    dep = cfg['depends_on']
    e2cfg = json.load(open(os.path.join(ea.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    assert e2cfg['rules']['t_quantiles_df9']['0.95'] == A['t_0.95_df9'], 't quantile differs from E2'
    assert list(e2cfg['rules']['Q1']['metrics']) == list(TESTS) and e2cfg['rules']['equivalence_margin_pp'] == 1.0
    dts = e2cfg['primary']['eval_offset_names']
    c1, cA1, cA2 = e2cfg, with_margin(e2cfg, A['margin_A1_pp']), with_margin(e2cfg, A['margin_A2_pp'])
    runs, problems, notes = {}, [], []
    for ds in A['datasets']:
        for rep, mname in A['settings']:
            tag = f'{ds}_{rep}_{mname}'
            f = os.path.join(results_dir, f'e4a_{tag}.npz')
            if not os.path.exists(f):
                problems.append(f'missing {os.path.basename(f)}')
                continue
            z = np.load(f)
            meta = json.loads(str(z['meta_json']))
            if meta['config_sha256'] != h:
                problems.append(f'{tag}: produced with another configuration')
            if meta['e2_regression'].get('status') != 'PASSED':
                problems.append(f"{tag}: E2 regression {meta['e2_regression'].get('status')}")
            if not meta['inputs_ok']:
                problems.append(f'{tag}: input checks failed')
            if meta['features_sha256'] != dep['features_sha256_of_arrays'][ds]:
                problems.append(f'{tag}: features differ from the E1.1 features pinned in the plan')
            if meta.get('code_pin_mismatch'):
                problems.append(f"{tag}: code or configuration differs from the frozen plan ({', '.join(meta['code_pin_mismatch'])})")
            if meta['seeds'] != A['seeds']:
                problems.append(f'{tag}: seeds differ from the frozen plan')
            if not meta.get('e2_arrays_as_linux_reference'):
                notes.append(f'{tag}: the E2 arrays used differ from the Linux re-run recorded in the plan (not invalid by '
                             f'itself; the E2 regression compares with the file used)')
            runs[tag] = (meta, as_e2({m: z[m] for m in TESTS}))
    if runs:
        Kc = len(next(iter(runs.values()))[0]['write_days']) - 1
        for tag, (meta, r5) in runs.items():
            e2lab = meta.get('e2_labels')
            if not e2lab:
                problems.append(f'{tag}: the E2 verdicts of the E2 file are not recorded')
                continue
            mine = float_labels(r5, meta['policies'], Kc, dts, A['phases'], A['ratio'], e2lab['policies_for_W'], c1)
            diff = [k for k in ('Q1', 'Q3_r', 'secondary', 'W_pp') if mine[k] != e2lab[k]]
            if diff:
                problems.append(f'{tag}: recomputed E2 verdicts differ from the E2 file ({", ".join(diff)}: '
                                f'{[mine[k] for k in diff]} vs {[e2lab[k] for k in diff]})')
    if check_pins and ep.mismatches(cfg):
        problems.append('decision code or configuration differs from the frozen plan: ' + ', '.join(ep.mismatches(cfg)))
    valid = not problems
    lines = ['E4 PART A DECISION (hardware arithmetic of the session-wise recalibration unit, real features)',
             f'e4_config.json SHA-256 (canonical): {h}',
             'validity: ' + ('valid: 8 result files, E2 regression PASSED in all, input checks passed, features as pinned, '
                             'recomputed E2 verdicts and [W] equal to the E2 files'
                             if valid else 'INVALID: ' + '; '.join(problems))]
    lines += ['note: ' + x for x in notes]
    D = dict(config_sha256=h, valid=valid, problems=problems, notes=notes)
    out_json = os.path.join(results_dir, 'E4_partA_decision.json')
    out_txt = os.path.join(results_dir, 'E4_partA_decision.txt')
    if not valid:
        print('\n'.join(lines))
        json.dump(D, open(out_json, 'w', encoding='utf-8'), indent=1)
        open(out_txt, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
        return D
    K = len(next(iter(runs.values()))[0]['write_days']) - 1
    r_tag = f"{A['ratio']:g}"
    phases = A['phases']
    clk = lambda p: f'S2r{r_tag}_p{p:g}'                     # noqa: E731
    # ---------------- A1: fixed sequence from the finest gain width
    seq = sorted(A['F_G_candidates'], reverse=True)
    a1 = {}

    def a1_passes(F):
        per = {}
        for tag, (meta, r5) in runs.items():
            tests = block(r5, meta['policies'], cA1, f'HWe_F{F}', 'S2', K, dts)
            per[tag] = dict(pass_=passes(tests), worst=worst(tests)[0], failing=[brief(t) for t in tests if not t['equivalent']])
        a1[F] = dict(pass_=all(v['pass_'] for v in per.values()), settings=per)
        return a1[F]['pass_']

    Fs, found, tested = select_F(a1_passes, A['F_G_candidates'])
    D['A1'] = dict(F_star=Fs, found=found, sequence=seq, tested=tested,
                   per_F={str(F): dict(pass_=v['pass_'], worst={k: s['worst'] for k, s in v['settings'].items()},
                                       failing={k: s['failing'] for k, s in v['settings'].items() if s['failing']})
                          for F, v in a1.items()})
    lines.append(f"\nA1 gain width (fixed sequence F = {', '.join(map(str, seq))}, stop at the first failure): F* = {Fs} "
                 f"fraction bits (gain {A['I_G'] + Fs} bits)" +
                 ('' if found else f' -- NOT FOUND: F = {seq[0]} fails; F* = {seq[0]} is used and the failure is reported'))
    for F, v in a1.items():
        lines.append(f"  F = {F:2d}: {'PASS' if v['pass_'] else 'FAIL'} (+-{A['margin_A1_pp']} pp) | largest |CI end| per setting: " +
                     ', '.join(f"{k}: {s['worst']:.3f}" for k, s in v['settings'].items()))
        for k, s in v['settings'].items():
            if s['failing']:
                lines.append(f'    FAIL {k}: ' + '; '.join(fmt_t(t) for t in s['failing']))
    # ---------------- A2
    a2, a2_all = {}, True
    for tag, (meta, r5) in runs.items():
        for p in phases:
            tests = block(r5, meta['policies'], cA2, f'HWl_F{Fs}_p{p:g}', clk(p), K, dts, p)
            a2[f'{tag} p={p:g}'] = dict(pass_=passes(tests), worst=worst(tests)[0],
                                        failing=[brief(t) for t in tests if not t['equivalent']])
            a2_all &= passes(tests)
    D['A2'] = dict(verdict=('EQUIVALENT' if a2_all else 'NOT EQUIVALENT'), margin_pp=A['margin_A2_pp'], cases=a2)
    lines.append(f"\nA2 hardware log clock (F* = {Fs}, r = {r_tag}, reference = the read at 60 s, integer ages): "
                 f"{D['A2']['verdict']} within +-{A['margin_A2_pp']} pp in {sum(v['pass_'] for v in a2.values())}/{len(a2)} "
                 f"(setting x phase); largest |CI end| {max(v['worst'] for v in a2.values()):.3f} pp")
    for k, v in a2.items():
        if not v['pass_']:
            lines.append(f'  FAIL {k}: ' + '; '.join(fmt_t(t) for t in v['failing']))
    # ---------------- A2b
    a2b, statuses = {}, []
    for tag, (meta, r5) in runs.items():
        pol = meta['policies']
        q1f = block(r5, pol, c1, 'S2', 'Hs', K, dts)
        q1h = block(r5, pol, c1, f'HWe_F{Fs}', f'HWHs_F{Fs}', K, dts)
        q3f = phased(r5, pol, c1, clk, lambda p: 'Hs', phases, K, dts)
        q3h = phased(r5, pol, c1, lambda p: f'HWl_F{Fs}_p{p:g}', lambda p: f'HWHs_F{Fs}', phases, K, dts)
        scf = phased(r5, pol, c1, clk, lambda p: 'S2', phases, K, dts)
        sch = phased(r5, pol, c1, lambda p: f'HWl_F{Fs}_p{p:g}', lambda p: f'HWe_F{Fs}', phases, K, dts)
        row = dict(Q1=compare_labels(q1_label(q1f), q1_label(q1h), q1f, q1h),
                   Q3_r=compare_labels('PASS' if passes(q3f) else 'FAIL', 'PASS' if passes(q3h) else 'FAIL', q3f, q3h),
                   secondary=compare_labels('PASS' if passes(scf) else 'FAIL', 'PASS' if passes(sch) else 'FAIL', scf, sch))
        q1a = block(r5, pol, c1, f'HWe_F{Fs}', 'Hs', K, dts)                           # report only: control with float gains
        q3a = phased(r5, pol, c1, lambda p: f'HWl_F{Fs}_p{p:g}', lambda p: 'Hs', phases, K, dts)
        row['report_only_vs_float_Hs'] = dict(Q1=q1_label(q1a), Q1_worst=worst(q1a)[0],
                                              Q3_r='PASS' if passes(q3a) else 'FAIL', Q3_r_worst=worst(q3a)[0])
        a2b[tag] = row
        statuses += [row[k]['status'] for k in ('Q1', 'Q3_r', 'secondary')]
    verdict = ('UNCHANGED' if all(s == 'same' for s in statuses) else
               'UNCHANGED EXCEPT BOUNDARY FLIPS' if all(s in ('same', 'BOUNDARY FLIP') for s in statuses) else 'CHANGED')
    D['A2b'] = dict(verdict=verdict, near_margin_pp=NEAR_PP, max_shift_pp=SHIFT_PP, settings=a2b)
    lines.append(f"\nA2b E2 labels with the hardware arithmetic (+-1 pp; Q1: HWe_F* - HWHs_F*; Q3 at r = {r_tag}: "
                 f"HWl_F*_p - HWHs_F*, 4 phases; secondary: HWl_F*_p - HWe_F*): {verdict}")
    lines.append('  per label: float -> hardware | margin distance 1 - largest |CI end| (float -> hardware) | status')
    for tag, row in a2b.items():
        for k in ('Q1', 'Q3_r', 'secondary'):
            v = row[k]
            lines.append(f"  {tag} {k}: {v['label_float']} -> {v['label_hw']} | {v['margin_distance_float']:+.3f} -> "
                         f"{v['margin_distance_hw']:+.3f} | {v['status']}" +
                         (f" ({v['n_flipping']} flipping tests)" if v['n_flipping'] else ''))
            if v['status'] != 'same':
                lines.append(f"    worst float {fmt_t(v['worst_float_test'])}; worst hardware {fmt_t(v['worst_hw_test'])}")
                for x in v['flipping']:
                    lines.append(f"    flip {fmt_t(x['float_test'])} -> {fmt_t(x['hw_test'])} | end shift {x['end_shift']:.3f} | "
                                 f"{'boundary' if x['boundary'] else 'NOT boundary'}")
    # ---------------- A3 (report only)
    a3 = {}
    for tag, (meta, r5) in runs.items():
        pol = meta['policies']
        t05 = phased(r5, pol, cA2, lambda p: f'HW1_F{Fs}_p{p:g}', clk, phases, K, dts)
        t1 = phased(r5, pol, c1, lambda p: f'HW1_F{Fs}_p{p:g}', clk, phases, K, dts)
        q3 = phased(r5, pol, c1, lambda p: f'HW1_F{Fs}_p{p:g}', lambda p: f'HWHs_F{Fs}', phases, K, dts)
        a3[tag] = dict(within_A2_margin=passes(t05), within_1pp=passes(t1), worst=worst(t1)[0], Q3_r_vs_HWHs=passes(q3))
    D['A3'] = a3
    lines.append(f'\nA3 (secondary, report only) one-read read-out sum(G+ + G-) with the hardware clock vs the float clock:')
    for tag, v in a3.items():
        lines.append(f"  {tag}: within +-{A['margin_A2_pp']} pp {'yes' if v['within_A2_margin'] else 'no'}, within +-1 pp "
                     f"{'yes' if v['within_1pp'] else 'no'} (largest |CI end| {v['worst']:.3f}) | Q3 r={r_tag} vs HWHs_F* "
                     f"{'PASS' if v['Q3_r_vs_HWHs'] else 'FAIL'}")
    # ---------------- report only: clock without rounding; [W], [Z]
    rinf = {}
    for tag, (meta, r5) in runs.items():
        t = phased(r5, meta['policies'], cA2, lambda p: f'HWl_Finf_p{p:g}', clk, phases, K, dts)
        rinf[tag] = dict(within_A2_margin=passes(t), worst=worst(t)[0])
    D['report_only_HWl_Finf'] = rinf
    lines.append('\nReport only: hardware clock without gain rounding (HWl_Finf_p - S2r1.2_p), largest |CI end|: ' +
                 ', '.join(f"{k}: {v['worst']:.3f}" for k, v in rinf.items()))
    WZ = {}
    for ds in A['datasets']:
        tag = f"{ds}_{A['settings'][0][0]}_{A['settings'][0][1]}"
        meta, r5 = runs[tag]
        pol = meta['policies']
        pw = meta['e2_labels']['policies_for_W']
        hw_of = {'S2': (f'HWe_F{Fs}', f'HWHs_F{Fs}')}
        hw_of.update({clk(p): (f'HWl_F{Fs}_p{p:g}', f'HWHs_F{Fs}') for p in phases})
        wf = wh = 0.0
        for pn in pw:
            a_, b_ = hw_of[pn]
            for t in block(r5, pol, c1, pn, 'Hs', K, dts):
                if t['metric'] == 'acc_base':
                    wf = max(wf, abs(t['lo90']), abs(t['hi90']))
            for t in block(r5, pol, c1, a_, b_, K, dts):
                if t['metric'] == 'acc_base':
                    wh = max(wh, abs(t['lo90']), abs(t['hi90']))
        nr = np.array(meta['n_hw_reads'])                    # phase x session, reads until 7 days after the 9th write
        WZ[ds] = dict(setting=tag, W_uses=('clock r=1.2' if pw != ['S2'] else 'per-evaluation recalibration'),
                      W_policies_E2=pw, W_float=wf, W_E2=meta['e2_labels']['W_pp'], W_hw=wh,
                      Z_hw_max_over_phases_and_sessions=int(nr.max()), Z_hw_phase0_base_session=int(nr[phases.index(0), 0]))
    D['report_only_W_Z'] = WZ
    lines.append('Report only: [W] (largest |CI end| of base-class accuracy vs the simultaneous control) and hardware '
                 'reads per session until 7 days after the 9th write:')
    for ds, v in WZ.items():
        lines.append(f"  {v['setting']}: [W] with {v['W_uses']}: float {v['W_float']:.3f} pp (E2 file {v['W_E2']:.3f}), hardware {v['W_hw']:.3f} pp | "
                     f"hardware reads: at most {v['Z_hw_max_over_phases_and_sessions']} per session (phase 0, base session: "
                     f"{v['Z_hw_phase0_base_session']})")
    txt = '\n'.join(lines) + '\n'
    print(txt)
    open(out_txt, 'w', encoding='utf-8').write(txt)
    json.dump(D, open(out_json, 'w', encoding='utf-8'), indent=1)
    return D


if __name__ == '__main__':
    main()
