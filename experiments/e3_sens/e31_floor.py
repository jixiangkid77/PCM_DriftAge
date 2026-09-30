"""E3.1 (exploratory, not pre-registered): why does the floor mapping of E3 part F fail?

Plan and readings fixed before running (E3 results record v1, section 10, item 2), real CIFAR-100 features only,
primary setting (CL2N, PCMLike), the 10 device seeds of E3, floor mapping (both devices >= 0.2046 g_max):
  1 floor mapping as is (must reproduce the floor run of E3 part F exactly)
  2 device-to-device spread 0 (every target lies in the flat range, so every drift exponent is 0.049 and the two
    devices of a pair drift identically)
  3 no read noise
  4 no programming noise
Readings (fixed before running):
  (a) r_max(2) < r_max(1) / 3 -> the failure comes mainly from the random difference between the drift exponents of
      the two devices of a pair (the conductance at the floor no longer cancels)
  (b) otherwise, variant 3 or 4 does so -> read noise or programming noise
  (c) none of them -> another cause
Added before running, not part of the readings:
  5 spread 0 and no read noise: identity check (pure power law per weight -> S2 - Hs must be exactly 0)
  default-mapping counterparts of variants 2-4 (variant 1: the default run of E3 part F), to show where the accuracy
  cost of the floor mapping comes from
r_max = largest |mean| of the 28 Q1-form tests of S2 - Hs (read model IND), as in E3. Never changes an E3 verdict.
Run:  python run_step.py --tag cifar100 e31_floor.py
"""
import hashlib
import json
import os
import sys
import time
import numpy as np

import e3_sim as e3s
import e3_rules as r3

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, e3s.E1_DIR)
import e1_2_g0_simulation as e12   # noqa: E402

FEAT_HASH = 'e0a2c84f71455f7f7007b620fc281aeb5ece3cefe5a432244168d9066924dd35'   # real E1.1 features (manifest)
POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F']
VARIANTS = [('1', 'floor mapping as is', {}),
            ('2', 'device-to-device spread 0 (all exponents 0.049)', {'sig': 0.0}),
            ('3', 'no read noise', {'read_noise_scale': 0.0}),
            ('4', 'no programming noise', {'prog_noise_scale': 0.0}),
            ('5', 'spread 0 and no read noise (identity check)', {'sig': 0.0, 'read_noise_scale': 0.0})]


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def summary(res, names, cfg, dn, j_dec):
    q = r3.q1_block(res, names, cfg, 'S2', 'Hs', dn)
    cap = [t for t in q['tests'] if t['metric'] == 'capture' and t['offset'] == dn[0]][0]
    acc = {p: float(np.mean(res['acc_all'][:, 0, names.index(p), j_dec]) * 100) for p in ('S0', 'S2', 'H', 'Hs')}
    return dict(r_max=q['r_max'], r_max_test=q['r_max_test'], n_failing=q['n_failing'], reading=q['reading'],
                capture_1min=dict(mean=cap['mean'], lo90=cap['lo90'], hi90=cap['hi90']), acc_all_1h=acc, q1=q)


def main():
    cfg = json.load(open(os.path.join(HERE, 'e3_config.json'), encoding='utf-8'))
    print(f'e3_config.json SHA-256 (canonical) {canonical_sha256(cfg)} (E3.1 uses its common settings and floor level)')
    fpath = os.path.join(e3s.E1_DIR, 'features', 'features_cifar100_cec.npz')
    feat = np.load(fpath)
    fh = hashlib.sha256()
    for k in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[k]).tobytes())
    print(f'features: {fpath} | SHA-256 of arrays {fh.hexdigest()}')
    if fh.hexdigest() != FEAT_HASH:
        raise SystemExit('not the real E1.1 features of the manifest - stop')
    ok, info = e12.check_inputs(fpath, fh.hexdigest(), 'cifar100')
    print(info)
    if not ok:
        raise SystemExit('input checks failed - stop')
    C = cfg['common']
    wt = [d * e3s.DAY for d in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    seeds = C['seeds']
    j_dec = dts.index(float(C['decision_offset_s']))
    floor_rel = cfg['parts']['F']['floor_rel']
    params = C['device_params']['PCMLike']
    task = e12.build_task(feat, 'CL2N')
    zF = np.load(os.path.join(HERE, 'results', 'e3_cifar100_F.npz'))
    out = dict(features_sha256=fh.hexdigest(), e3_config_sha256=canonical_sha256(cfg), floor_rel=floor_rel, seeds=seeds,
               variants={}, default_counterparts={})
    for vid, label, spec in VARIANTS:
        t0 = time.time()
        model = e3s.make_model('PCMLike', params, **spec)
        res = e3s.simulate_last(task, model, seeds, wt, dts, POLICIES, floor_rel=floor_rel)
        rec = summary(res, POLICIES, cfg, dn, j_dec)
        rec.update(label=label, spec=spec, s0_s1_mismatch=int(res['s0_s1_pred_mismatch'].sum()),
                   min_target_ok=bool(np.nanmin(res['min_target']) >= floor_rel * model.g_max * (1 - 1e-12)))
        if vid == '1':
            same = all(np.array_equal(res[m], zF[f'CL2N_PCMLike_floor_{m}'], equal_nan=True) for m in list(e3s.METRICS) + ['acc_sess'])
            rec['reproduces_E3_floor_run'] = bool(same)
            d_acc = {p: float(np.mean(zF['CL2N_PCMLike_default_acc_all'][:, 0, POLICIES.index(p), j_dec]) * 100) for p in ('S0', 'S2', 'H', 'Hs')}
            out['default_counterparts'][vid] = dict(source='E3 part F default run', acc_all_1h=d_acc)
        else:
            rd = e3s.simulate_last(task, model, seeds, wt, dts, POLICIES)
            dsum = summary(rd, POLICIES, cfg, dn, j_dec)
            out['default_counterparts'][vid] = dict(source='default mapping, same variant', r_max=dsum['r_max'],
                                                    reading=dsum['reading'], acc_all_1h=dsum['acc_all_1h'])
        cost = out['default_counterparts'][vid]['acc_all_1h']['S2'] - rec['acc_all_1h']['S2']
        rec['accuracy_cost_S2_1h_pp'] = float(cost)
        q = rec.pop('q1')
        rec['tests'] = q['tests']
        out['variants'][vid] = rec
        c = rec['capture_1min']
        print(f"variant {vid} ({label}): S2 - Hs r_max {rec['r_max']:.3f} ({rec['r_max_test']}, {rec['n_failing']} of 28 outside +-1 pp"
              + (f", {rec['reading']}" if rec['reading'] else '') + f") | capture 1 min {c['mean']:+.2f} [{c['lo90']:+.2f}, {c['hi90']:+.2f}] | "
              f"all-class 1 h S0/S2/H/Hs {rec['acc_all_1h']['S0']:.2f}/{rec['acc_all_1h']['S2']:.2f}/{rec['acc_all_1h']['H']:.2f}/"
              f"{rec['acc_all_1h']['Hs']:.2f} | S2 cost vs default mapping {cost:+.2f} pp"
              + (f" | default mapping of this variant: r_max {out['default_counterparts'][vid]['r_max']:.3f}" if vid != '1' else '')
              + (f" | reproduces E3 floor run: {rec['reproduces_E3_floor_run']}" if vid == '1' else '')
              + f" | {time.time() - t0:.0f} s", flush=True)
    v = out['variants']
    r1 = v['1']['r_max']
    a = v['2']['r_max'] < r1 / 3
    b = (not a) and (v['3']['r_max'] < r1 / 3 or v['4']['r_max'] < r1 / 3)
    ident = v['5']['r_max'] <= cfg['parts']['M']['thresholds']['identity_tolerance_pp']
    reading = ('(a) random difference of the drift exponents of the two devices' if a else
               ('(b) read noise or programming noise' if b else '(c) another cause'))
    out['readings'] = dict(a_spread_is_main_cause=bool(a), b_noise_is_cause=bool(b), result=reading,
                           identity_variant5_ok=bool(ident), reproduces_E3=bool(v['1']['reproduces_E3_floor_run']))
    print(f"reading: {reading} (r_max variant 2 {v['2']['r_max']:.3f} vs 1/3 of variant 1 {r1 / 3:.3f}; variant 3 {v['3']['r_max']:.3f}, "
          f"variant 4 {v['4']['r_max']:.3f}) | identity (variant 5) {'ok' if ident else 'FAILED'} | variant 1 reproduces E3: "
          f"{v['1']['reproduces_E3_floor_run']}")
    path = os.path.join(HERE, 'results', 'e31_floor_results.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1)
    print('written', path)


if __name__ == '__main__':
    main()
