"""E3.6 self-test on synthetic data (no real features, no result of the paper).

quick_checks() is run by e36_simulation.py before every run:
  1. simulate_last36 = e33_sim.simulate_last33 for the 17 policies of E3.3 (every array)
  2. S2r1.2_p0 of simulate_last36 = S2r1.2_p0 of e2_sim.simulate at the last session (every metric, both read models)
  3. col_step_s = 0 given explicitly = default; column_offsets() on a small example
  4. without drift and without read noise the time since programming cannot matter, so a column-by-column write
     (col_step_s = 60) gives the arrays of the simultaneous one, and the held clock gains equal the fresh ones
Usage:  python e36_selftest.py
"""
import numpy as np

import e3_sim as e3s             # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es
import e33_sim as e33s
import e36_sim as e36s
import e33_selftest as st33

P17 = list(e33s.E33_POLICIES)
P19 = list(e36s.E36_POLICIES)
ARRAY_KEYS = list(es.METRICS) + ['acc_sess']
ALL_KEYS = ['gain_group', 's0_s1_pred_mismatch', 'n_clipped', 'acc_nodrift', 'min_target', 'max_target_mu_dev', 'wa_gamma']


def quick_checks(wt, dts, device_params):
    out = []
    K = len(wt) - 1
    task = st33.synthetic_task_split(60, 5, K, d=16, n_test=10)
    model = e3s.make_model('PCMLike', device_params['PCMLike'])
    ra = e33s.simulate_last33(task, model, [0], wt, dts, P17)
    rb = e36s.simulate_last36(task, model, [0], wt, dts, P19)
    bad = st33.same_arrays(rb, P19, ra, P17, P17) + [k for k in ALL_KEYS if not np.array_equal(ra[k], rb[k], equal_nan=True)]
    out.append(('simulate_last36 = e33_sim.simulate_last33 for the 17 E3.3 policies (every array)', not bad, ', '.join(bad[:4])))

    r2, pol2 = es.simulate(lambda seed: task, model, [0], wt, dts, [e36s.CLOCK_RATIO], [e36s.CLOCK_PHASE], log=lambda *a: None)
    i2 = [p[0] for p in pol2].index('S2r1.2_p0')
    bad = [m for m in ARRAY_KEYS if not np.array_equal(rb[m][:, :, P19.index('S2r1.2_p0')], r2[m][:, :, i2, K], equal_nan=True)]
    out.append(('S2r1.2_p0 = e2_sim.simulate at the last session (every metric, both read models)', not bad, ', '.join(bad)))

    rc = e36s.simulate_last36(task, model, [0], wt, dts, P19, col_step_s=0.0)
    off = e36s.column_offsets(np.array([0, 0, 0, 1, 1, 2]), 6.0)
    bad = [m for m in ARRAY_KEYS + ['clock_gain_error'] if not np.array_equal(rb[m], rc[m], equal_nan=True)]
    ok_off = bool(np.array_equal(off, [12.0, 6.0, 0.0, 6.0, 0.0, 0.0]))
    out.append(('col_step_s = 0 changes nothing; column_offsets example', not bad and ok_off, ', '.join(bad) + ('' if ok_off else ' offsets')))

    still = e3s.make_model('PCMLike', device_params['PCMLike'], drift_scale=0.0, read_noise_scale=0.0)
    r0 = e36s.simulate_last36(task, still, [0], wt, dts, P19)
    r60 = e36s.simulate_last36(task, still, [0], wt, dts, P19, col_step_s=60.0)
    bad = [m for m in ARRAY_KEYS if not np.array_equal(r0[m], r60[m], equal_nan=True)]
    flat = bool(np.nanmax(np.abs(r60['clock_gain_error'])) < 1e-12)
    out.append(('no drift, no read noise: column-by-column write = simultaneous write; held clock gain = fresh gain',
                not bad and flat, ', '.join(bad) + ('' if flat else ' clock gain')))
    return out


if __name__ == '__main__':
    import json
    import os
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e36_config.json'), encoding='utf-8'))
    wt = [d * e3s.DAY for d in cfg['runs']['T']['write_days']]
    res = quick_checks(wt, [float(x) for x in cfg['common']['eval_offsets_s']], cfg['common']['device_params'])
    for name, ok, detail in res:
        print(('PASS  ' if ok else 'FAIL  ') + name + ('' if ok else f' ({detail})'))
    print(f'{sum(ok for _, ok, _ in res)} of {len(res)} checks passed')
    raise SystemExit(0 if all(ok for _, ok, _ in res) else 1)
