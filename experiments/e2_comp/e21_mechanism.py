"""E2.1 (exploratory, not pre-registered): where does the residual of session-wise recalibration come from?

Plan written before running (E2 results record v1.1, section 8). Real CIFAR-100 features of E1.1, primary setting
of E2 (CL2N, aihwkit PCMLike defaults), the 10 device seeds of E2. One part of the device model is changed per variant:
  1 PCMLike as is (must reproduce the E2 run exactly)
  2 mean drift exponent independent of conductance (0.0573 = target-conductance-weighted mean reported by E2), spread as is
  3 mean drift exponent as is, device-to-device spread 0
  4 one exponent for all devices (0.0573, spread 0)
  5 PCMLike as is, no read noise
  6 one exponent for all devices, no read noise (pure power law: S2 - Hs and the R2 error must be 0)
Reported per variant: S2 - Hs for the 4 Q1 metrics at the 7 offsets (IND and SAME, paired 90 % intervals),
the accuracy of session 8 (IND) and the R2 maximum error with 200 device seeds.
Readings fixed before running:
  (a) |capture 1 min| of variant 4 < 1/3 of variant 1 and its 90 % interval contains 0
      -> drift-exponent heterogeneity is the main source of the residual; otherwise it is not.
  (b) variant 6 must give an R2 error of ~0; R2 error of variant 4 < 1/3 of variant 1
      -> the R2 residual also comes mainly from exponent heterogeneity.
Never changes an E2 verdict.  Run:  python run_step.py --tag cifar100 e21_mechanism.py
"""
import hashlib
import json
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E1 = os.path.normpath(os.path.join(HERE, '..', 'e1_fscil'))
sys.path.insert(0, E1)
import e2_sim as es                  # noqa: E402
import e2_rules as er                # noqa: E402
import pcm_model as pm               # noqa: E402
import e1_2_g0_simulation as e12     # noqa: E402

FEAT_HASH = 'e0a2c84f71455f7f7007b620fc281aeb5ece3cefe5a432244168d9066924dd35'   # real E1.1 features (manifest)
T90 = 1.8331129326536335
MU_CONST = 0.0573
METRICS = ('acc_base', 'acc_novel', 'capture', 'to_younger')


class Variant(pm.PCMLikeModel):
    """aihwkit PCMLike with optional constant mean / spread of the drift exponent."""
    def __init__(self, mu=None, sig=None, **kw):
        super().__init__(**kw)
        self.mu_c, self.sig_c = mu, sig

    def nu_params(self, g_target):
        mu, sig = super().nu_params(g_target)
        if self.mu_c is not None:
            mu = np.full_like(mu, self.mu_c)
        if self.sig_c is not None:
            sig = np.full_like(sig, self.sig_c)
        return mu, sig


VARIANTS = [
    ('1', 'PCMLike as is', Variant()),
    ('2', 'mean exponent independent of conductance (0.0573), spread as is', Variant(mu=MU_CONST)),
    ('3', 'mean exponent as is, device-to-device spread 0', Variant(sig=0.0)),
    ('4', 'one exponent for all devices (0.0573, spread 0)', Variant(mu=MU_CONST, sig=0.0)),
    ('5', 'PCMLike as is, no read noise', Variant(read_noise_scale=0.0)),
    ('6', 'one exponent for all devices, no read noise', Variant(mu=MU_CONST, sig=0.0, read_noise_scale=0.0)),
]


def paired(d):
    d = np.asarray(d, float)
    m, se = d.mean(), d.std(ddof=1) / np.sqrt(len(d))
    return dict(mean=float(m), se=float(se), lo90=float(m - T90 * se), hi90=float(m + T90 * se))


def main():
    fpath = os.path.join(E1, 'features', 'features_cifar100_cec.npz')
    feat = np.load(fpath)
    fh = hashlib.sha256()
    for k in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[k]).tobytes())
    print(f'features: {fpath} | SHA-256 of arrays {fh.hexdigest()}')
    if fh.hexdigest() != FEAT_HASH:
        raise SystemExit('not the real E1.1 features of the manifest - stop')
    with open(os.path.join(HERE, 'e2_config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    P = cfg['primary']
    wt = [d * es.DAY for d in P['write_days']]
    dts = [float(x) for x in P['eval_offsets_s']]
    dn = P['eval_offset_names']
    K = len(wt) - 1
    seeds = list(P['seeds'])
    task = e12.build_task(feat, 'CL2N')
    out = dict(features_sha256=FEAT_HASH, mu_const=MU_CONST, seeds=seeds, variants=[])
    for vid, label, model in VARIANTS:
        t0 = time.time()
        res, POL = es.simulate(lambda s: task, model, seeds, wt, dts, [1.2], [0], primary=(K, 2), log=lambda m: None)
        names = [p[0] for p in POL]
        a, b = names.index('S2'), names.index('Hs')
        rec = dict(id=vid, label=label, tests={})
        for ri, rm in enumerate(es.READ_MODELS):
            for metric in METRICS:
                for j, name in enumerate(dn):
                    d = (res[metric][:, ri, a, K, j] - res[metric][:, ri, b, K, j]) * 100
                    rec['tests'][f'{rm}|{metric}|{name}'] = paired(d)
        rec['session8_IND'] = {dn[j]: paired((res['acc_sess'][:, 0, a, K, j, K] - res['acc_sess'][:, 0, b, K, j, K]) * 100)
                               for j in (0, 2, 6)}
        g = es.gain_ratios(model, task, list(range(cfg['rules']['R2']['device_seeds'])), wt, dts)
        r2 = er.r2(g, cfg, model, task, wt, dts, dn)
        rec['R2'] = dict(max_abs_resid=float(r2['max_abs_resid']), mu_eff=float(r2['mu_eff']),
                         max_abs_semi_dev=float(r2['max_abs_semi_dev']), max_rel_se=float(r2['max_rel_se']))
        out['variants'].append(rec)
        c, s8 = rec['tests']['IND|capture|1 min'], rec['session8_IND']['1 h']
        print(f"variant {vid} ({label}) | IND capture 1 min {c['mean']:+.3f} [{c['lo90']:+.3f}, {c['hi90']:+.3f}] | "
              f"SAME capture 1 min {rec['tests']['SAME|capture|1 min']['mean']:+.3f} | session-8 accuracy 1 h "
              f"{s8['mean']:+.2f} | R2 max error {rec['R2']['max_abs_resid'] * 100:.2f} % (mu_eff {rec['R2']['mu_eff']:.4f}) | "
              f"{time.time() - t0:.0f} s", flush=True)
        for rm in es.READ_MODELS:
            row = []
            for metric in METRICS:
                row.append(metric + ' ' + ' '.join(f"{rec['tests'][f'{rm}|{metric}|{n}']['mean']:+.2f}" for n in dn))
            print(f'    {rm}: ' + ' | '.join(row))
    v = {r['id']: r for r in out['variants']}
    c1, c4 = v['1']['tests']['IND|capture|1 min'], v['4']['tests']['IND|capture|1 min']
    ra = abs(c4['mean']) < abs(c1['mean']) / 3 and c4['lo90'] <= 0 <= c4['hi90']
    rb6 = v['6']['R2']['max_abs_resid'] < 1e-6
    rb = v['4']['R2']['max_abs_resid'] < v['1']['R2']['max_abs_resid'] / 3
    out['readings'] = dict(a_heterogeneity_main_source=bool(ra), b_pure_power_law_exact=bool(rb6),
                           b_r2_residual_from_heterogeneity=bool(rb))
    print(f"reading (a): drift-exponent heterogeneity is the main source of the residual: {ra} "
          f"(|variant 4| {abs(c4['mean']):.3f} vs 1/3 of variant 1 {abs(c1['mean']) / 3:.3f}; interval of variant 4 "
          f"[{c4['lo90']:+.3f}, {c4['hi90']:+.3f}])")
    print(f"reading (b): pure power law exact (variant 6): {rb6}; R2 residual mainly from heterogeneity: {rb} "
          f"(variant 4 {v['4']['R2']['max_abs_resid'] * 100:.2f} % vs 1/3 of variant 1 {v['1']['R2']['max_abs_resid'] * 100 / 3:.2f} %)")
    os.makedirs(os.path.join(HERE, 'results'), exist_ok=True)
    path = os.path.join(HERE, 'results', 'e21_mechanism_results.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1)
    print('written', path)


if __name__ == '__main__':
    main()
