"""E4 Part A code self-test with FAKE features only (random class vectors and queries; no real data is read).

 1. quantize(): rounding half up, saturation at 2^(I_G+F) - 1; on integer read-outs it equals the divider of the RTL
    (swr_golden.divide_gain) for every candidate F (random and edge pairs; the read-outs of Part A are positive).
 2. Hardware clock: T_m of the p = 0 clock equal rtl/swr_lut.v (swr_golden.lut_thresholds); every hardware age is its
    E2 nominal age rounded (|difference| <= 0.5 s); E2 key mapping; reads per session until 63 days (p = 0: 63).
 3. The floating-point policies of the Part A engine (S2, Hs, S2r1.2_p*) equal the E2 engine (e2_sim.simulate, IND)
    bit for bit on a fake task (this is what the E2 regression checks on the real features).
 4. With a huge gain width (F = 40): HWe equals S2, HWHs equals Hs, HWl equals HWl_Finf (every metric bit for bit).
 5. Without drift and read noise every gain is 1: all policies give identical metrics.
 6. Decision rules (sim/e4_decide.py with e2_comp/e2_rules.py) on synthetic numbers: a 28-test comparison at +-0.2 pp;
    the fixed sequence of A1 (stop at the first failure; F = 14 failing -> NOT FOUND); the Q1 reading of E2
    (OVER-CORRECTION, RESIDUAL RECENCY, YOUTH BENEFIT; a failing test with mean 0 counts as lower); boundary flips.
 7. sim/e4_decide.py end to end on 8 FAKE result files in a temporary folder (fake task, 10 seeds, every candidate F):
    all sections are produced (A1, A2, 24 labels of A2b, A3, report-only lines); a file made with another
    configuration, or E2 verdicts that differ from their recomputation, make the decision INVALID.
Exit status 1 on any failure.
"""
import json
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import e4_parta_sim as ea      # noqa: E402
import swr_golden as sg        # noqa: E402
import e4_decide as dec        # noqa: E402
import e4_pins as ep           # noqa: E402
es, fs = ea.es, ea.fs
sys.path.insert(0, es.E1_DIR)
import pcm_model as pm         # noqa: E402

FAIL = []


def check(name, ok, detail=''):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f' | {detail}' if detail else ''), flush=True)
    if not ok:
        FAIL.append(name)


def fake_task(seed=3, d=16, n_q=12):
    rng = np.random.default_rng(seed)
    C = 60 + 8 * 5
    P = rng.standard_normal((C, d))
    P /= np.linalg.norm(P, axis=1, keepdims=True)
    sess = np.array([0] * 60 + [k for k in range(1, 9) for _ in range(5)])
    L = np.repeat(np.arange(C), n_q)
    Q = P[L] + 0.9 * rng.standard_normal((len(L), d))
    Q /= np.linalg.norm(Q, axis=1, keepdims=True)
    return dict(P=P, sess=sess, Q=Q, L=L.astype(np.int64))


def main():
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    A, R = cfg['part_a'], cfg['rule']
    e2cfg = json.load(open(os.path.join(ea.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    Pm = e2cfg['primary']
    DAY = es.DAY
    write_times = [dd * DAY for dd in Pm['write_days']]
    dts = [float(x) for x in Pm['eval_offsets_s']]
    ratio_index = e2cfg['calibration']['log_clock_ratios'].index(A['ratio'])
    print('E4 Part A self-test (fake features only)')
    print(f'e4_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg)} | code and configuration pins: '
          + ('all as frozen' if not ep.mismatches(cfg) else 'differ: ' + ', '.join(ep.mismatches(cfg))))
    # 1
    q = ea.quantize(np.array([1.0, 1.0 + 2 ** -13, 1.0 + 3 * 2 ** -13, 100.0, 0.0]), 12, 3)
    check('quantize: round half up, saturation', np.allclose(q, [1.0, 1.0 + 2 ** -12, 1.0 + 2 * 2 ** -12, (2 ** 15 - 1) / 2 ** 12, 0.0]),
          str(q.tolist()))
    rng = np.random.default_rng(21)
    W_A = cfg['rtl']['W_A']
    pairs = [(1, 1), (3, 2), (1, 2 ** 13), (1, 2 ** 15), (5, 7), (2 ** 32 - 1, 1), (0, 5), (2 ** 32 - 1, 2 ** 32 - 1)]
    pairs += [(int(a), int(b)) for a, b in zip(rng.integers(0, 2 ** W_A, 20000), rng.integers(1, 2 ** W_A, 20000))]
    pairs += [(int(b * x), int(b)) for b, x in zip(rng.integers(1, 2 ** 24, 20000), rng.uniform(0.3, 3.0, 20000))]
    nbad = 0
    for F in A['F_G_candidates']:
        W_G = A['I_G'] + F
        g = ea.quantize(np.array([a / b for a, b in pairs]), F, A['I_G'])
        hw = np.array([sg.divide_gain(a, b, F, W_G) for a, b in pairs], dtype=float) / (1 << F)
        nbad += int((g != hw).sum())
    check('quantize(ref / now) = divide_gain(ref, now) of the RTL on integer read-outs, all candidate F', nbad == 0,
          f'{len(pairs)} pairs x {len(A["F_G_candidates"])} widths, {nbad} differ')
    # 2
    t_end = write_times[-1] + dts[-1]
    inst0 = ea.hw_instants(t_end, R['clock_ratio_num'], R['clock_ratio_den'], 0, R['clock_entries'])
    T = sg.lut_thresholds(R['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'])
    check('p = 0 hardware ages equal the RTL clock table', [int(a) for a, _ in inst0] == T[:len(inst0)], f'{len(inst0)} reads until 63 days')
    okn, okk = True, True
    for p in A['phases']:
        for a, key in ea.hw_instants(t_end, R['clock_ratio_num'], R['clock_ratio_den'], p, R['clock_entries'])[1:]:
            nominal = 60.0 * A['ratio'] ** (key - 1 + p)
            okn &= abs(a - nominal) <= 0.5 + 1e-9
            k2, age2 = es.clock_index(nominal * (1 + 1e-12), A['ratio'], p)
            okk &= (k2 == key) and abs(age2 - nominal) < 1e-6 * nominal
    check('hardware ages = E2 nominal ages rounded; E2 keys map to the same nominal ages', okn and okk)
    check('reads per session until 63 days, p = 0: base session 63 (1 reference + 62)', len(inst0) == 63)
    # 3 and 4
    task = fake_task()
    model = pm.PCMLikeModel(**Pm['device_params'])
    seeds = [0, 1]
    res, POL, _ = ea.simulate(lambda s: task, model, seeds, write_times, dts, [8, 40], 40, A['phases'], A['ratio'], ratio_index,
                              R['clock_ratio_num'], R['clock_ratio_den'], R['clock_entries'], log=lambda m: None)
    ratios, phases = e2cfg['calibration']['log_clock_ratios'], e2cfg['calibration']['log_clock_phases']
    r2, POL2 = es.simulate(lambda s: task, model, seeds, write_times, dts, ratios, phases, log=lambda m: None)
    names2 = [p[0] for p in POL2]
    same = True
    for name in ['S2', 'Hs'] + [es.clock_name(A['ratio'], p) for p in A['phases']]:
        for m in ea.METRICS:
            x, y = res[m][:, POL.index(name)], r2[m][:, 0, names2.index(name)]
            same &= bool(np.array_equal(x, y, equal_nan=True))
    check('float S2, Hs, S2r1.2_p* equal the E2 engine (IND) bit for bit on the fake task', same)
    def same_pol(a, b):
        return all(np.array_equal(res[m][:, POL.index(a)], res[m][:, POL.index(b)], equal_nan=True) for m in ea.METRICS)
    check('F = 40: HWe equals S2, HWHs equals Hs, HWl equals HWl_Finf (every metric bit for bit)',
          same_pol('HWe_F40', 'S2') and same_pol('HWHs_F40', 'Hs') and
          all(same_pol(f'HWl_F40_p{p:g}', f'HWl_Finf_p{p:g}') for p in A['phases']))
    d8 = max(float(np.nanmax(np.abs(res[m][:, POL.index('HWe_F8')] - res[m][:, POL.index('S2')]))) for m in ea.METRICS)
    check('HWe with F = 8 runs (difference to S2 reported, fake data)', np.isfinite(d8), f'largest cell difference {d8 * 100:.2f} pp')
    # 5
    model0 = pm.PCMLikeModel(**dict(Pm['device_params'], read_noise_scale=0.0, drift_scale=0.0, prog_noise_scale=0.0))
    res0, POL0, _ = ea.simulate(lambda s: task, model0, [0], write_times, dts, [12], 3, A['phases'], A['ratio'], ratio_index,
                                R['clock_ratio_num'], R['clock_ratio_den'], R['clock_entries'], log=lambda m: None)
    ok5 = all(np.array_equal(res0[m][:, i], res0[m][:, 0], equal_nan=True) for m in ea.METRICS for i in range(len(POL0)))
    check('no drift, no noise: every policy gives the same metrics (all gains 1)', ok5, f'{len(POL0)} policies')
    # 6
    e2cfg_r = json.load(open(os.path.join(ea.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    cA1 = dec.with_margin(e2cfg_r, 0.2)
    dtn = e2cfg_r['primary']['eval_offset_names']
    rng = np.random.default_rng(5)
    base = {m: rng.random((10, 3, 9, 7)) for m in dec.TESTS}
    pol = ['S2', 'HWe_F8', 'HWe_F10']
    for m in dec.TESTS:
        base[m][:, 1] = base[m][:, 0]
        base[m][:, 2] = base[m][:, 0]
    base['capture'][:, 1, 8, 0] += 0.003                       # +0.3 pp in one test for F = 8
    r5 = dec.as_e2(base)
    t8 = dec.block(r5, pol, cA1, 'HWe_F8', 'S2', 8, dtn)
    t10 = dec.block(r5, pol, cA1, 'HWe_F10', 'S2', 8, dtn)
    check('rule: +0.3 pp in one test fails +-0.2 pp; identical passes (e2_rules, 28 tests)',
          (not dec.passes(t8)) and dec.passes(t10) and len(t8) == 28)
    Fa = dec.select_F(lambda F: {14: True, 12: True, 10: False, 8: True}[F], [8, 10, 12, 14])
    Fb = dec.select_F(lambda F: {14: False, 12: True, 10: True, 8: True}[F], [8, 10, 12, 14])
    Fc = dec.select_F(lambda F: True, [8, 10, 12, 14])
    check('rule: A1 fixed sequence 14 -> 8, stop at the first failure; 14 failing -> F* = 14, NOT FOUND',
          Fa == (12, True, [14, 12, 10]) and Fb == (14, False, [14]) and Fc == (8, True, [14, 12, 10, 8]), f'{Fa}; {Fb}; {Fc}')

    def T(metric, mean, lo, hi, ok, phase=None, offset='1 min'):
        return dict(metric=metric, offset=offset, phase=phase, mean=mean, lo90=lo, hi90=hi, equivalent=ok)
    ok_t = [T('acc_base', 0.1, -0.2, 0.4, True)]
    labs = [dec.q1_label(ok_t + [T('capture', -0.69, -1.01, -0.36, False)]),
            dec.q1_label(ok_t + [T('acc_base', -1.2, -1.5, -0.9, False)]),
            dec.q1_label(ok_t + [T('acc_novel', 1.3, 1.1, 1.5, False)]),
            dec.q1_label(ok_t + [T('acc_base', 0.0, -1.1, 1.1, False)]),
            dec.q1_label(ok_t + [T('acc_novel', 0.0, -1.1, 1.1, False)]),
            dec.q1_label(ok_t)]
    check('rule: Q1 reading of E2 (capture lower -> OVER-CORRECTION; base lower -> RESIDUAL RECENCY; only novel higher -> '
          'YOUTH BENEFIT; failing test with mean 0 counts as lower)',
          labs == ['NOT EQUIVALENT (OVER-CORRECTION)', 'NOT EQUIVALENT (RESIDUAL RECENCY)', 'NOT EQUIVALENT (YOUTH BENEFIT)',
                   'NOT EQUIVALENT (RESIDUAL RECENCY)', 'NOT EQUIVALENT (OVER-CORRECTION)', 'EQUIVALENT'], '; '.join(labs))
    f_pass = [T('capture', 0.6, 0.25, 0.95, True)]
    c1 = dec.compare_labels('PASS', 'FAIL', f_pass, [T('capture', 0.7, 0.35, 1.05, False)])
    c2 = dec.compare_labels('PASS', 'FAIL', [T('capture', 0.2, -0.1, 0.5, True)], [T('capture', 0.8, 0.5, 1.1, False)])
    c3 = dec.compare_labels('PASS', 'FAIL', [T('capture', 0.4, 0.05, 0.75, True)], [T('capture', 0.66, 0.31, 1.02, False)])
    c4 = dec.compare_labels('PASS', 'PASS', f_pass, [T('capture', 0.65, 0.3, 0.99, True)])
    check('rule: boundary flip (float end 0.95 -> 1.05) / changed (0.5 -> 1.1; 0.75 -> 1.02) / same',
          [c1['status'], c2['status'], c3['status'], c4['status']] == ['BOUNDARY FLIP', 'CHANGED', 'CHANGED', 'same'],
          f"{c1['status']}; {c2['status']}; {c3['status']}; {c4['status']}")
    # 7
    import tempfile
    res7, POL7, inst7 = ea.simulate(lambda s_: task, model, list(range(10)), write_times, dts, A['F_G_candidates'], A['I_G'],
                                    A['phases'], A['ratio'], ratio_index, R['clock_ratio_num'], R['clock_ratio_den'],
                                    R['clock_entries'], log=lambda m: None)
    h7 = ep.canonical_sha256(cfg)
    K7 = len(Pm['write_days']) - 1
    lab7 = dec.float_labels(dec.as_e2({m: res7[m] for m in dec.TESTS}), POL7, K7, e2cfg_r['primary']['eval_offset_names'],
                            A['phases'], A['ratio'], ['S2'], e2cfg_r)
    with tempfile.TemporaryDirectory() as tmp:
        def write_all(bad_tag=None, bad_label_tag=None):
            for ds in A['datasets']:
                for rep, mname in A['settings']:
                    tag = f'{ds}_{rep}_{mname}'
                    e2lab = dict(lab7)
                    if tag == bad_label_tag:
                        e2lab['Q3_r'] = 'PASS' if lab7['Q3_r'] == 'FAIL' else 'FAIL'
                    meta = dict(dataset=ds, representation=rep, device_model=mname, policies=POL7, seeds=list(range(10)),
                                e2_labels=e2lab,
                                dts=dts, write_days=Pm['write_days'], config_sha256=(h7 if tag != bad_tag else '0' * 64),
                                features_sha256=cfg['depends_on']['features_sha256_of_arrays'][ds], features_as_pinned=True,
                                inputs_ok=True, e2_regression=dict(status='PASSED'), e2_arrays_sha256='fake',
                                e2_arrays_as_linux_reference=True, code_pin_mismatch=[], kid_confirmed='fake test',
                                hw_instants={f'{p:g}': inst7[p] for p in A['phases']}, n_hw_reads=res7['n_hw_reads'].tolist())
                    np.savez_compressed(os.path.join(tmp, f'e4a_{tag}.npz'), meta_json=json.dumps(meta),
                                        **{m: res7[m] for m in ea.METRICS})
        import contextlib
        import io
        write_all()
        with contextlib.redirect_stdout(io.StringIO()):
            D7 = dec.decide(tmp, check_pins=False)
        n_lab = sum(1 for row in D7.get('A2b', {}).get('settings', {}).values() for k in ('Q1', 'Q3_r', 'secondary') if k in row)
        ok7 = (D7['valid'] and D7['A1']['F_star'] in A['F_G_candidates'] and D7['A1']['tested'][0] == max(A['F_G_candidates'])
               and len(D7['A2']['cases']) == 32 and n_lab == 24 and len(D7['A3']) == 8 and len(D7['report_only_W_Z']) == 2
               and os.path.exists(os.path.join(tmp, 'E4_partA_decision.txt')))
        check('decision script end to end on fake result files: every section produced', ok7,
              f"F* = {D7.get('A1', {}).get('F_star')}, tested {D7.get('A1', {}).get('tested')}, A2 {D7.get('A2', {}).get('verdict')}, "
              f"A2b {D7.get('A2b', {}).get('verdict')} ({n_lab} labels) (fake data, not a result)")
        write_all(bad_tag='cifar100_L2_Hermes')
        with contextlib.redirect_stdout(io.StringIO()):
            D8 = dec.decide(tmp, check_pins=False)
        check('decision script: a file made with another configuration -> INVALID', (not D8['valid']) and
              any('another configuration' in x for x in D8['problems']), '; '.join(D8['problems']))
        write_all(bad_label_tag='mini_imagenet_L2_PCMLike')
        with contextlib.redirect_stdout(io.StringIO()):
            D9 = dec.decide(tmp, check_pins=False)
        check('decision script: E2 verdicts recomputed from the arrays must equal those stored in the E2 file -> else INVALID',
              (not D9['valid']) and any('recomputed E2 verdicts differ' in x for x in D9['problems']), '; '.join(D9['problems']))
    print(f"\nE4 Part A self-test: {'ALL PASSED' if not FAIL else str(len(FAIL)) + ' FAILED: ' + '; '.join(FAIL)}")
    sys.exit(1 if FAIL else 0)


if __name__ == '__main__':
    main()
