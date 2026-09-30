"""E3.1b (post hoc: added after seeing the E3.1 result, not part of the readings fixed before running E3.1).

E3.1 variant 2 set the spread of the drift exponents to 0 for every device. That removes two things at once:
  - the random difference between the exponents of the two devices of one pair (their floor parts g_b no longer cancel),
  - the random spread across pairs (each weight drifting with its own exponent).
This check separates them. Real CIFAR-100 features, primary setting (CL2N, PCMLike), the 10 device seeds of E3.
  6  floor mapping, spread as model, but both devices of a pair use the same standard-normal draw for the exponent
     (z of G- set equal to z of G+): nu = |0.049 + sigma(g) z|; the two exponents of a pair then differ only through
     sigma(g+) vs sigma(g-) (0.0139 at the floor, 0.008 at g_max), the spread across pairs is kept
  6d the same for the default mapping (context only)
Reading (written before running this script): r_max(6) < r_max(E3.1 variant 1) / 3 -> the random difference within a
pair is the main cause; otherwise the spread across pairs contributes substantially.
Gain diagnostic (context): gain of the newest session / gain of the base session at 1 h (E1 definition, from the
programmed weights and the read at evaluation, mean over the 10 seeds) for the floor runs of E3.1 variants 1, 2, 5,
variant 6 and the default mapping. With a pure power law (variant 5) this is the true ratio; a larger ratio means that
the base session is under-compensated relative to the newest one (recency left over).
Never changes an E3 verdict or the E3.1 reading.
Run:  python run_step.py --tag cifar100 e31b_pair.py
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
_program_as_is = e3s.program


def program_pair_same_draw(model, task, seed, floor_rel=None):
    """e3_sim.program, then the exponent draw of G- replaced by that of G+ (same programming, same targets)."""
    arr, n_clipped = _program_as_is(model, task, seed, floor_rel)
    z = np.array(arr.z_nu, copy=True)
    z[1] = z[0]
    arr.z_nu = z
    arr.nu = model.drift_coefficients(arr.g_target, z)
    return arr, n_clipped


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def run(task, model, seeds, wt, dts, floor_rel, same_draw):
    e3s.program = program_pair_same_draw if same_draw else _program_as_is
    try:
        return e3s.simulate_last(task, model, seeds, wt, dts, POLICIES, floor_rel=floor_rel)
    finally:
        e3s.program = _program_as_is


def main():
    cfg = json.load(open(os.path.join(HERE, 'e3_config.json'), encoding='utf-8'))
    print(f'e3_config.json SHA-256 (canonical) {canonical_sha256(cfg)} (common settings and floor level of E3)')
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
    e31 = json.load(open(os.path.join(HERE, 'results', 'e31_floor_results.json'), encoding='utf-8'))
    C = cfg['common']
    wt = [d * e3s.DAY for d in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = C['eval_offset_names']
    seeds = C['seeds']
    j_dec = dts.index(float(C['decision_offset_s']))
    floor_rel = cfg['parts']['F']['floor_rel']
    params = C['device_params']['PCMLike']
    task = e12.build_task(feat, 'CL2N')
    runs = [('1', 'floor mapping as is (E3.1 variant 1)', {}, floor_rel, False),
            ('2', 'floor mapping, spread 0 (E3.1 variant 2)', {'sig': 0.0}, floor_rel, False),
            ('5', 'floor mapping, spread 0, no read noise (E3.1 variant 5)', {'sig': 0.0, 'read_noise_scale': 0.0}, floor_rel, False),
            ('6', 'floor mapping, same exponent draw for both devices of a pair', {}, floor_rel, True),
            ('6d', 'default mapping, same exponent draw for both devices of a pair', {}, None, True),
            ('d', 'default mapping as is', {}, None, False)]
    out = dict(post_hoc=True, features_sha256=fh.hexdigest(), e3_config_sha256=canonical_sha256(cfg), floor_rel=floor_rel,
               seeds=seeds, runs={})
    for rid, label, spec, fr, same in runs:
        t0 = time.time()
        model = e3s.make_model('PCMLike', params, **spec)
        res = run(task, model, seeds, wt, dts, fr, same)
        q = r3.q1_block(res, POLICIES, cfg, 'S2', 'Hs', dn)
        cap = [t for t in q['tests'] if t['metric'] == 'capture' and t['offset'] == dn[0]][0]
        acc = {p: float(np.mean(res['acc_all'][:, 0, POLICIES.index(p), j_dec]) * 100) for p in ('S0', 'S2', 'H', 'Hs')}
        gr = e3s.gain_ratios_last(res)[:, j_dec, -1]
        rec = dict(label=label, spec=spec, floor_rel=fr, same_draw_in_pair=same, r_max=q['r_max'], r_max_test=q['r_max_test'],
                   n_failing=q['n_failing'], reading=q['reading'], capture_1min=dict(mean=cap['mean'], lo90=cap['lo90'], hi90=cap['hi90']),
                   acc_all_1h=acc, gain_newest_over_base_1h=dict(mean=float(gr.mean()), sd=float(gr.std(ddof=1))), tests=q['tests'])
        if rid in ('1', '2', '5'):
            rec['same_r_max_as_E31'] = bool(abs(rec['r_max'] - e31['variants'][rid]['r_max']) < 1e-12)
        out['runs'][rid] = rec
        print(f"run {rid} ({label}): S2 - Hs r_max {q['r_max']:.3f} ({q['r_max_test']}, {q['n_failing']} of 28 outside +-1 pp"
              + (f", {q['reading']}" if q['reading'] else '') + f") | capture 1 min {cap['mean']:+.2f} [{cap['lo90']:+.2f}, {cap['hi90']:+.2f}] | "
              f"all-class 1 h S0/S2/H/Hs {acc['S0']:.2f}/{acc['S2']:.2f}/{acc['H']:.2f}/{acc['Hs']:.2f} | gain newest/base 1 h "
              f"{gr.mean():.4f} (sd {gr.std(ddof=1):.4f})" + (f" | same r_max as E3.1: {rec['same_r_max_as_E31']}" if 'same_r_max_as_E31' in rec else '')
              + f" | {time.time() - t0:.0f} s", flush=True)
    r1, r6 = out['runs']['1']['r_max'], out['runs']['6']['r_max']
    within = r6 < r1 / 3
    out['reading'] = dict(within_pair_difference_is_main_cause=bool(within),
                          result=('the random difference within a pair is the main cause' if within else
                                  'the spread across pairs contributes substantially'))
    print(f"reading (post hoc): {out['reading']['result']} (r_max run 6 {r6:.3f} vs 1/3 of run 1 {r1 / 3:.3f})")
    path = os.path.join(HERE, 'results', 'e31b_pair_results.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1)
    print('written', path)


if __name__ == '__main__':
    main()
