"""Numbers and tables of PCM_DriftAge, read only from the finished result files (no simulation here).

Writes, into the folder LATEX (default: out/ next to this script; set LATEX to a LaTeX project to use them there):
  numbers.tex            \\defV{key}{value} for every number the text uses through \\V{key}
  tables/tab_*.tex       tables built from the result files
  numbers_ledger.csv     key, value, source (file and field) for every number
Every value is asserted against the value recorded in the results records where one exists, so that a wrong field path
fails loudly. Run: python gen_numbers.py
R is the folder that holds e1_fscil/, e2_comp/, ... (default: the parent folder of this script).
"""
import csv
import json
import math
import os
import sys
from decimal import Decimal, ROUND_HALF_UP

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.environ.get('R', os.path.dirname(HERE))
LATEX = os.environ.get('LATEX', os.path.join(HERE, 'out'))
sys.path.insert(0, f'{R}/e1_fscil')
from pcm_model import PCMLikeModel, HermesModel  # noqa: E402

V, LEDGER = {}, []
MINUS = '\\ensuremath{-}'
PLUS = '\\ensuremath{+}'


def rnd(x, nd):
    """Python's correctly rounded formatting of the stored float, the rounding used by every decision file and results
    record of the experiments, so that each reported number equals the number printed there"""
    return Decimal(f'{float(x):.{nd}f}')


def num(x, nd=2, sign=False, sep=True):
    d = rnd(x, nd)
    if d == 0:
        d = abs(d)
    neg = d < 0
    s = f'{abs(d):,.{nd}f}' if sep else f'{abs(d):.{nd}f}'
    if neg:
        return MINUS + s
    return (PLUS + s) if sign else s


def ci(lo, hi, nd=2):
    return f'[{num(lo, nd)}, {num(hi, nd)}]'


def put(key, value, src):
    assert key not in V, f'duplicate key {key}'
    V[key] = str(value)
    LEDGER.append((key, str(value), src))


def check(x, expected, tol, what):
    assert abs(x - expected) <= tol, f'{what}: {x} differs from the recorded {expected}'


def as_used(path):
    """Full path of a result file as it was used for the numbers and figures. E2 and the miniImageNet part of E3 were run
    on Windows (results/) and again on Linux (results_linux/); the Linux files are the ones used here, as in E4 and E5."""
    alt = path.replace('/results/', '/results_linux/', 1)
    return f'{R}/{alt}' if os.path.exists(f'{R}/{alt}') else f'{R}/{path}'


def J(path):
    return json.load(open(as_used(path)))


# ------------------------------------------------------------------ inputs
E1 = J('e1_fscil/results/E1_G0_decision_cifar100.json')
E2C = J('e2_comp/results/E2_decision_cifar100.json')
E2M = J('e2_comp/results/E2_replication_mini_imagenet.json')
NC, NM = E2C['verdicts'], E2M['numbers']
E3C = J('e3_sens/results/E3_decision_cifar100.json')
E3M = J('e3_sens/results/E3_decision_mini_imagenet.json')
E32C = J('e3_sens/results/E32_decision_cifar100.json')
E32M = J('e3_sens/results/E32_decision_mini_imagenet.json')
E34I = J('e3_sens/results/E34_decision_imagenet.json')
E34B = J('e3_sens/results/E34_decision_cub200.json')
E33B = J('e3_sens/results/E33_decision_cub200_invalid.json')
E4CFG = J('e4_hw/e4_config.json')
E4A = J('e4_hw/results/E4_partA_decision.json')
E41 = J('e4_hw/results/E41_results.json')
E43 = J('e4_hw/results/E43_results.json')
E5 = J('e5_cost/results/E5_results.json')
E2CFG = J('e2_comp/e2_config.json')
E3CFG = J('e3_sens/e3_config.json')
E34CFG = J('e3_sens/e34_config.json')
PUB = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'published_baselines.json')))
MAN = {ds: J(f'e1_fscil/features/e1_1_manifest_{ds}.json') for ds in ('cifar100', 'mini_imagenet', 'cub200', 'imagenet')}


def npz(ds, setting='CL2N_PCMLike'):
    z = np.load(as_used(f'e2_comp/results/e2_{ds}_{setting}.npz'), allow_pickle=True)
    m = json.loads(str(z['meta_json']))
    return z, m, {p: i for i, p in enumerate(m['policies'])}


def npz_decisions(ds, setting):
    z = np.load(as_used(f'e2_comp/results/e2_{ds}_{setting}.npz'), allow_pickle=True)
    return json.loads(str(z['decisions_json']))


ZC, MC, IXC = npz('cifar100')
ZM, MM, IXM = npz('mini_imagenet')
IND = 0
assert MC['read_models'][IND] == 'IND' and MM['read_models'][IND] == 'IND'
W8, K1H = MC['decision_point']                      # ninth session, 1 h
assert (W8, K1H) == (8, 2) and MC['dt_names'][K1H] == '1 h' and MM['decision_point'] == [8, 2]

# ------------------------------------------------------------------ Section III-V: model, protocol, clock
pcm, herm = PCMLikeModel(), HermesModel()
put('pcm.gmax', f'{pcm.g_max:g}', 'e1_fscil/pcm_model.py PCMLikeModel.g_max')
put('pcm.t0', f'{pcm.t_0:g}', 'pcm_model.py PCMLikeModel.t_0')
mu_hi, _ = pcm.nu_params(np.array([1e-9]))
mu_lo, _ = pcm.nu_params(np.array([pcm.g_max]))
put('pcm.mulo', f'{float(mu_lo[0]):g}', 'pcm_model.py nu_params at g_max (clip floor)')
put('pcm.muhi', f'{float(mu_hi[0]):g}', 'pcm_model.py nu_params at small conductance (clip ceiling)')
flat = math.exp((0.0244 - float(mu_lo[0])) / 0.0155)
g_test = np.array([flat * 1.0001, flat * 0.999]) * pcm.g_max
mu_t, _ = pcm.nu_params(g_test)
assert abs(mu_t[0] - mu_lo[0]) < 1e-12 and mu_t[1] > mu_lo[0]
put('pcm.flat', f'{flat:.4f}', 'pcm_model.py: conductance (relative to g_max) below which the mean exponent rises')
check(flat, 0.20452, 1e-5, 'flat threshold of the PCM-like mean exponent')
put('herm.gmax', f'{herm.g_max:g}', 'pcm_model.py HermesModel.g_max')
put('herm.t0', f'{herm.t_0:g}', 'pcm_model.py HermesModel.t_0')
delay = E2CFG['calibration']['delay_s']
assert int(delay) == 60 and E3CFG['calibration_delay_s'] == 60
put('cal.delay', f'{int(delay)}', 'e2_config.json (reference read and first calibration 60 s after programming)')
put('nseeds', f'{len(MC["seeds"])}', 'e2 npz meta seeds')
put('dp.offset', '1~h', 'e2 npz meta decision_point')
put('dp.day', f'{MC["write_days"][W8]}', 'e2 npz meta write_days')
names = MC['dt_names']
pretty = {'1 min': '1~min', '10 min': '10~min', '1 h': '1~h', '6 h': '6~h', '1 day': '1~day', '3 days': '3~days',
          '7 days': '7~days'}
put('offsets', ', '.join(pretty[n] for n in names[:-1]) + ', and ' + pretty[names[-1]], 'e2 npz meta dt_names')
horizon = MC['write_days'][-1] + MC['dts'][-1] / 86400
put('clock.horizon', f'{round(horizon)}', 'write_days[-1] + last offset (7 days)')
eq_margin = E2CFG['rules']['equivalence_margin_pp']
put('eq.margin', f'{eq_margin:g}', 'e2_config.json rules.equivalence_margin_pp')
q1c = NC['IND']['Q1']
put('ntests', f'{len(q1c["tests"])}', 'E2_decision_cifar100.json Q1 tests')
assert len(q1c['tests']) == 28
put('clock.rs', ', '.join(f'{r:g}' for r in MC['ratios']), 'e2 npz meta ratios')
put('clock.ps', ', '.join(f'{p:g}' for p in MC['phases']), 'e2 npz meta phases')
put('clock.r', '1.2', 'rule ratio (e4_config.json rule.clock_ratio)')
assert E4CFG['rule']['clock_ratio'] == 1.2
cnt = [v for d in (MC['counts'], MM['counts']) for k, vv in d.items() if k.startswith('S2r1.2_') for v in vv]
put('clock.max', f'{max(cnt)}', 'e2 npz meta counts (S2r1.2, all phases and sessions, both datasets)')
assert max(cnt) == 64 and NM['abstract_numbers']['Z_calibrations_per_session'] == 64
put('clock.p0', f'{MC["counts"]["S2r1.2_p0"][0]}', 'e2 npz meta counts S2r1.2_p0, base session')
ages = 60.0 * 1.2 ** np.arange(0, 200)
put('clock.day1', f'{int((ages <= 86400).sum())}', 'rule: ages 60 s x 1.2^m within the first day')
put('clock.day2', f'{int(((ages > 86400) & (ages <= 2 * 86400)).sum())}', 'rule: ages on the second day')
assert int((ages <= 63 * 86400).sum()) == MC['counts']['S2r1.2_p0'][0]


def q3row(n, r):
    return next(x for x in n['IND']['Q3']['rows'] if x['ratio'] == r)


for key, n, r in (('wge.12.c', NC, 1.2), ('wge.12.m', NM, 1.2), ('wge.15.c', NC, 1.5), ('wge.15.m', NM, 1.5), ('wge.2.m', NM, 2)):
    put(key, num(100 * q3row(n, r)['analytic_worst_gain_error'], 2), f'E2 Q3 row r={r} analytic_worst_gain_error')
check(100 * q3row(NC, 1.2)['analytic_worst_gain_error'], 1.02, 0.005, 'wge 1.2 CIFAR')
check(100 * q3row(NM, 2)['analytic_worst_gain_error'], 4.11, 0.005, 'wge 2 mini')
assert q3row(NM, 2)['passes_vs_S2'] and q3row(NC, 1.2)['passes_vs_S2'] and q3row(NM, 1.2)['passes_vs_S2']
assert q3row(NC, 1.5)['passes_vs_S2'] is False            # VI-C: r = 1.5 fails the secondary comparison on CIFAR-100
# IV-B, analytic: a uniform clock with the worst-case error of the logarithmic clock needs a period <= (r - 1)(delay + t_0)
p_uni = (float(V['clock.r']) - 1) * (delay + pcm.t_0)
n_uni = float(V['clock.horizon']) * 86400 / p_uni
put('uni.p', f'{p_uni:g}', '(r - 1) x (calibration delay + PCM-like t_0), s')
_e = int(np.floor(np.log10(n_uni)))
put('uni.n', f'${n_uni / 10 ** _e:.1f}\\times10^{{{_e}}}$', 'calibrations of a uniform clock over the horizon')
check(p_uni, 16.0, 1e-9, 'uniform period'); check(n_uni, 340200, 1, 'uniform count')
dl2 = npz_decisions('cifar100', 'L2_PCMLike')
row = next(x for x in dl2['IND']['Q3']['rows'] if x['ratio'] == 1.2)
assert row['passes_vs_S2'] is False
put('wge.12.cl2', num(100 * row['analytic_worst_gain_error'], 2), 'e2_cifar100_L2_PCMLike.npz decisions Q3 r=1.2')
check(100 * row['analytic_worst_gain_error'], 0.99, 0.005, 'wge CIFAR L2')
for ds in ('cifar100', 'mini_imagenet'):          # no ratio passes the primary comparison in the secondary settings
    for st in ('L2_PCMLike', 'CL2N_Hermes', 'L2_Hermes'):
        assert npz_decisions(ds, st)['IND']['Q3']['verdict'] == 'NONE', (ds, st)

# ------------------------------------------------------------------ inputs of Section V
for ds, key in (('cifar100', 'inp.cifar'), ('mini_imagenet', 'inp.mini')):
    ours = MAN[ds]['sanity_checks']['software_acc_class_mean_cosine_per_session']
    pub = PUB['cec_decoupled_cosine'][ds]['sessions_pct']
    dev = max(abs(a - b) for a, b in zip(ours[1:], pub[1:]))
    put(key, num(dev, 2), f'e1_1_manifest_{ds}.json vs published_baselines.json, sessions 2-9')
check(float(V['inp.cifar']), 0.01, 1e-9, 'CIFAR input check')
check(float(V['inp.mini']), 0.04, 1e-9, 'mini input check')
sc = MAN['cub200']['sanity_checks']
devs = sc['cec_style_minus_table2_pp'][1:]
put('cub.nfail', f'{sum(abs(x) > 1.0 for x in devs)}', 'e1_1_manifest_cub200.json cec_style_minus_table2_pp, sessions 2-11')
put('cub.ninc', f'{len(devs)}', 'CUB-200 incremental sessions')
put('cub.maxdev', num(max(devs), 2), 'e1_1_manifest_cub200.json')
assert V['cub.nfail'] == '2' and V['cub.maxdev'] == '1.40'
imcfg = E34CFG['datasets']['imagenet']['split']
put('in.nclass', f'{imcfg["n_classes"]:,}', 'e34_config.json datasets.imagenet.split.n_classes')

# ------------------------------------------------------------------ VI-A size and redistribution
put('g0.c', num(E1['delta_pp'], 2), 'E1_G0_decision_cifar100.json delta_pp')
put('g0se.c', num(E1['se_pp'], 2), 'E1 se_pp')
put('g0min.c', num(min(E1['per_seed_delta_pp']), 2), 'E1 per_seed_delta_pp min')
put('cap.s1.c', num(np.mean(E1['capture_S1']), 2), 'E1 capture_S1 mean')
put('cap.h.c', num(np.mean(E1['capture_H']), 2), 'E1 capture_H mean')
put('capd.c', num(E1['capture_diff_pp'], 2), 'E1 capture_diff_pp')
put('capdse.c', num(E1['capture_se_pp'], 2), 'E1 capture_se_pp')
check(E1['delta_pp'], 8.36, 1e-9, 'G0'); check(np.mean(E1['capture_S1']), 17.78, 0.005, 'capture S1')
g0m = NM['G0_recomputed']
put('g0.m', num(g0m['mean'], 2), 'E2_replication_mini_imagenet.json G0_recomputed')
put('g0se.m', num(g0m['se'], 2), 'E2 mini G0_recomputed se')
bc = next(b for b in NM['bootstrap_context'] if b['contrast'] == 'S1 - H' and b['metric'] == 'acc_base' and b['offset'] == '1 h')
put('g0cls.m', num(-bc['classes_95'][1], 2), 'E2 mini bootstrap_context S1 - H acc_base 1 h classes_95 (upper end, sign flipped)')
check(-bc['classes_95'][1], 1.66, 0.005, 'class resampling end')


def pol_diff(z, ix, metric, a, b, w=W8, k=None):
    """per-seed paired difference a - b (percent) at write w; k = offset index or None for all offsets"""
    x = z[metric][:, IND, ix[a], w] - z[metric][:, IND, ix[b], w]
    return (x if k is None else x[:, k]) * 100


d = pol_diff(ZC, IXC, 'acc_base', 'H', 'S1')
put('g0t1.c', num(d[:, 0].mean(), 2), 'e2_cifar100 npz acc_base H - S1, ninth session, 1 min')
put('g0t7.c', num(d[:, -1].mean(), 2), 'e2_cifar100 npz acc_base H - S1, ninth session, 7 days')
check(d[:, K1H].mean(), 8.36, 1e-6, 'npz G0')
for ds, z, ix in (('c', ZC, IXC), ('m', ZM, IXM)):
    put(f'nov1h.{ds}', num(pol_diff(z, ix, 'acc_novel', 'S1', 'H', k=K1H).mean(), 2), f'e2 npz acc_novel S1 - H 1 h ({ds})')
    put(f'all1h.{ds}', num(pol_diff(z, ix, 'acc_all', 'H', 'S1', k=K1H).mean(), 2), f'e2 npz acc_all H - S1 1 h ({ds})')
    ab = z['acc_base'][:, IND, :, W8, K1H]
    an = z['acc_novel'][:, IND, :, W8, K1H]
    hm = 2 * ab * an / (ab + an)
    put(f'hm.{ds}', num(((hm[:, ix['S1']] - hm[:, ix['H']]) * 100).mean(), 2), f'e2 npz HM(S1) - HM(H) per seed, 1 h ({ds})')
check(float(V['nov1h.c']), 5.33, 1e-9, 'novel CIFAR'); check(float(V['nov1h.m']), 2.94, 1e-9, 'novel mini')
for ds, n in (('c', NC), ('m', NM)):
    ra = n['reallocation']
    put(f'newest.{ds}', num(ra['newest']['mean'], 2), f'E2 reallocation.newest ({ds})')
    put(f'slope.{ds}', num(ra['trend_slope']['mean'], 2), f'E2 reallocation.trend_slope ({ds})')
    put(f'older.{ds}', num(ra['older_mean']['mean'], 2, sign=(ds == 'm')), f'E2 reallocation.older_mean ({ds})')
    ps = [p['mean'] for p in ra['per_session']]
    check(np.mean(ps[1:8]), ra['older_mean']['mean'], 1e-9, 'older mean = sessions 2-8')
put('older.cabs', num(-NC['reallocation']['older_mean']['mean'], 2), 'E2 CIFAR reallocation.older_mean (loss, sign flipped)')
put('olderci.c', ci(NC['reallocation']['older_mean']['lo95'], NC['reallocation']['older_mean']['hi95']), 'E2 reallocation.older_mean 95% CI')
assert NC['reallocation']['older_verdict'] == 'SUPPORTED' and NM['reallocation']['older_verdict'] == 'NOT SUPPORTED'
R2C, R2M = NC['R2'], NM['R2']
put('r2.seeds', f'{R2C["n_device_seeds"]}', 'E2 R2 n_device_seeds')
put('r2.pts', f'{np.array(R2C["resid"]).size}', 'E2 R2 resid (8 sessions x 7 offsets)')
put('r2.tol', f'{100 * R2C["tolerance"]:g}', 'E2 R2 tolerance')
put('r2.max.c', num(100 * R2C['max_abs_resid'], 2), 'E2 CIFAR R2 max_abs_resid')
put('r2.max.m', num(100 * R2M['max_abs_resid'], 2), 'E2 mini R2 max_abs_resid')
put('mueff.c', num(R2C['mu_eff'], 4), 'E2 CIFAR R2 mu_eff')
put('mueff.m', num(R2M['mu_eff'], 4), 'E2 mini R2 mu_eff')
assert R2C['verdict'] == 'FAIL' and R2M['verdict'] == 'PASS'
put('cappred.c', num(R2C['capture_predicted_last_session'][0], 1), 'E2 CIFAR R2 capture_predicted_last_session 1 min')
put('capsim.c', num(R2C['capture_simulated_S1_last_session'][0], 1), 'E2 CIFAR R2 capture_simulated_S1_last_session 1 min')

# ------------------------------------------------------------------ VI-B policies
mis = 0
for ds in ('cifar100', 'mini_imagenet'):
    for st in ('CL2N_PCMLike', 'L2_PCMLike', 'CL2N_Hermes', 'L2_Hermes'):
        z = np.load(as_used(f'e2_comp/results/e2_{ds}_{st}.npz'), allow_pickle=True)
        mis += int(z['s0_s1_pred_mismatch'].sum())
for E in (E3C, E3M):
    for part in ('M',):
        for m in E['results'][part]:
            mis += sum(int(v['s0_s1_mismatch']) for v in m['variants'].values())
    mis += sum(int(s['s0_s1_mismatch']) for s in E['results']['S']) if E['results'].get('S') else 0
for E in (E34I, E34B):
    mis += sum(int(r['s0_s1_mismatch']) for r in E['results']['records'])
put('s0s1.mis', f'{mis}', 'sum of S0/S1 prediction mismatches over the E2 npz, E3 M and S parts, and E3.4 records')
assert mis == 0
for ds, n in (('c', NC), ('m', NM)):
    s3 = n['IND']['S3_reversal']
    put(f's3.{ds}', num(-s3['mean'], 2), f'E2 S3_reversal mean (sign flipped: amount below S2) ({ds})')
    put(f's3ci.{ds}', ci(s3['lo95'], s3['hi95']), f'E2 S3_reversal 95% CI ({ds})')
    assert s3['verdict'] == 'REPLICATED'


def level(n, name):
    return next(x for x in n['IND']['Q2']['levels'] if x['level'] == name)


def rmax(tests):
    return max(abs(t['mean']) for t in tests)


for ds, n in (('c', NC), ('m', NM)):
    r1 = rmax(level(n, 'global')['age_tests'])
    r2 = rmax(level(n, 'session')['age_tests'])
    put(f'rmax.s1.{ds}', num(r1, 2), f'E2 Q2 global age_tests max |mean| ({ds})')
    put(f'rmax.s2.{ds}', num(r2, 2), f'E2 Q2 session age_tests max |mean| ({ds})')
    put(f'rem.{ds}', num(100 * (1 - r2 / r1), 1), f'1 - rmax(S2-Hs)/rmax(S1-H) ({ds})')
check(float(V['rem.c']), 97.1, 1e-9, 'removal CIFAR'); check(float(V['rem.m']), 97.3, 1e-9, 'removal mini')
check(rmax(level(NM, 'session')['age_tests']), 0.432, 0.0005, 'mini S2-Hs rmax (E3 M primary r_max 0.432)')
q1m = NM['IND']['Q1']
assert q1m['verdict'] == 'EQUIVALENT' and q1c['verdict'] == 'NOT EQUIVALENT' and NC['SAME']['Q1']['verdict'] == 'EQUIVALENT'
ends = [e for t in q1m['tests'] for e in (t['lo90'], t['hi90'])]
e_near = max(ends, key=abs)
put('q1near.m', num(e_near, 2), 'E2 mini Q1 tests: CI end nearest to the margin')
check(e_near, -0.497, 0.001, 'mini nearest end')
assert len(q1c['failing']) == 1
f = q1c['failing'][0]
assert f['metric'] == 'capture' and f['offset'] == '1 min'
put('q1fail.c', num(-f['mean'], 2), 'E2 CIFAR Q1 failing test (newest-session misassignment, 1 min), magnitude')
put('q1failci.c', ci(f['lo90'], f['hi90']), 'E2 CIFAR Q1 failing test 90% CI')
put('q1exc.c', num(abs(f['lo90']) - eq_margin, 3), 'E2 CIFAR Q1 failing test: |lo90| - margin (exceedance)')
check(abs(f['lo90']) - eq_margin, 0.011, 0.0005, 'exceedance 0.011')
put('W.c', num(NC['abstract_numbers']['W_pp'], 2), 'E2 CIFAR abstract_numbers.W_pp (S2 - Hs, base, largest |90% end|)')
put('W.m', num(NM['abstract_numbers']['W_pp'], 2), 'E2 mini abstract_numbers.W_pp (S2r1.2, four phases, - Hs)')
wb = max(abs(e) for t in q1m['tests'] if t['metric'] == 'acc_base' for e in (t['lo90'], t['hi90']))
put('Ws2.m', num(wb, 2), 'E2 mini Q1 tests acc_base largest |90% end| (S2 - Hs)')
check(wb, 0.1997, 0.0005, 'mini S2 base bound')

# ------------------------------------------------------------------ VI-C granularity and clock
for ds, n in (('c', NC), ('m', NM)):
    ty = [t['mean'] for t in level(n, 'newest')['age_tests'] if t['metric'] == 'to_younger']
    put(f's2n.{ds}', num(max(ty), 2), f'E2 Q2 newest level: largest later-session misassignment difference ({ds})')
    abs_t = level(n, 'session')['abs_tests']
    best = max(abs_t, key=lambda t: t['hi90'])
    assert best['contrast'] == 'S2c - S2' and best['metric'] == 'acc_novel'
    put(f'fine.{ds}', num(best['hi90'], 2), f'E2 Q2 session level abs_tests: largest upper 90% bound ({ds})')
check(float(V['s2n.c']), 3.14, 1e-9, 's2n CIFAR'); check(float(V['s2n.m']), 2.64, 1e-9, 's2n mini')
check(float(V['fine.c']), 0.94, 1e-9, 'fine CIFAR'); check(float(V['fine.m']), 0.47, 1e-9, 'fine mini')
herm_best, herm_st = None, None
for st in ('CL2N_Hermes', 'L2_Hermes'):
    dd = npz_decisions('cifar100', st)
    lv = next(x for x in dd['IND']['Q2']['levels'] if x['level'] == 'session')
    t = max((t for t in lv['abs_tests'] if t['contrast'] == 'S2c - S2' and t['metric'] == 'acc_base'), key=lambda t: t['mean'])
    if herm_best is None or t['mean'] > herm_best['mean']:
        herm_best, herm_st = t, st
put('fineherm.c', num(herm_best['mean'], 2), 'e2_cifar100_*_Hermes.npz decisions Q2 session level, S2c - S2 acc_base, largest mean')
put('fineherm.up', num(herm_best['hi90'], 2), 'same test, upper 90% bound')
check(herm_best['mean'], 0.99, 0.005, 'Hermes per-column gain'); check(herm_best['hi90'], 1.56, 0.005, 'upper')
assert herm_st == 'L2_Hermes'
for ds_ in ('cifar100', 'mini_imagenet'):                # secondary settings: a benefit beyond 1 pp is not excluded only for CIFAR-100 Hermes
    for st in ('L2_PCMLike', 'CL2N_Hermes', 'L2_Hermes'):
        lv_ = next(x for x in npz_decisions(ds_, st)['IND']['Q2']['levels'] if x['level'] == 'session')
        top_ = max(t['hi90'] for t in lv_['abs_tests'])
        assert (top_ >= 1.0) == (ds_ == 'cifar100' and st.endswith('Hermes')), (ds_, st, top_)
col = level(NC, 'column')['worst_age']
assert col['metric'] == 'capture' and col['offset'] == '1 min'
put('colfail.c', num(col['mean'], 2), 'E2 CIFAR Q2 column level worst_age (capture, 1 min)')
nfail_col = sum(1 for t in level(NC, 'column')['age_tests'] if not t['equivalent'])
put('colfail.n', f'{nfail_col}', 'E2 CIFAR Q2 column level age_tests not equivalent (count)')
assert nfail_col == 4
assert NC['IND']['Q3']['verdict'] == 'NONE' and NM['IND']['Q3']['verdict'] == 1.2
r15 = q3row(NM, 1.5)
wt = r15['worst']
assert wt['metric'] == 'acc_novel' and not r15['passes'] and not q3row(NC, 1.5)['passes']
put('r15.m', num(wt['mean'], 2), 'E2 mini Q3 r=1.5 worst test mean')
put('r15ci.m', ci(wt['lo90'], wt['hi90']), 'E2 mini Q3 r=1.5 worst test 90% CI')
put('r15off.m', pretty[wt['offset']], 'E2 mini Q3 r=1.5 worst test offset')
put('r15ph.m', wt['contrast'].split('_p')[1].split(' ')[0], 'E2 mini Q3 r=1.5 worst test contrast phase')
assert V['r15ph.m'] == '0.75'
check(wt['mean'], -1.06, 0.005, 'r=1.5 mini')
for n in (NC, NM):                               # ratios of 10 and more fail with recency-direction tests
    for r in (10, 100):
        rw = q3row(n, r)
        rec = [t for t in rw['tests'] if (t['metric'] == 'acc_base' and t['hi90'] < -1) or
               (t['metric'] in ('acc_novel', 'capture', 'to_younger') and t['lo90'] > 1)]
        assert rec, f'no recency-direction failure at r={r}'

# ------------------------------------------------------------------ VI-D residual
for ds, E in (('c', E3C), ('m', E3M)):
    m0 = next(m for m in E['results']['M'] if m['representation'] == 'CL2N' and m['device_model'] == 'PCMLike')
    put(f'resn.{ds}', num(-m0['variants']['1']['session8_IND']['1 h']['mean'], 2), f'E3 M CL2N PCMLike session8_IND 1 h (sign flipped) ({ds})')
ml2h = next(m for m in E3C['results']['M'] if m['representation'] == 'L2' and m['device_model'] == 'Hermes')
put('resn.l2h.c', num(-ml2h['variants']['1']['session8_IND']['1 h']['mean'], 2), 'E3 CIFAR M L2 Hermes session8_IND 1 h')
put('resn.l2h7.c', num(-ml2h['variants']['1']['session8_IND']['7 days']['mean'], 2), 'E3 CIFAR M L2 Hermes session8_IND 7 days')
check(float(V['resn.c']), 2.02, 1e-9, 'residual CIFAR'); check(float(V['resn.m']), 1.26, 1e-9, 'residual mini')
check(float(V['resn.l2h.c']), 10.50, 1e-9, 'residual L2 Hermes')
evaluated = [m for E in (E3C, E3M) for m in E['results']['M'] if m['role'] in ('confirmation',) and m['verdict'] != 'NOT EVALUATED']
assert len(evaluated) == 6
v = sorted(m['verdict'] for m in evaluated)
assert v.count('CONFIRMED') == 5 and v.count('PARTIALLY CONFIRMED') == 1
assert all(m['predictions']['P1'] == 'HOLDS' for m in evaluated)
r4 = [m['ratios']['4'] for m in evaluated]
put('p1.lo', num(100 * min(r4), 1), 'E3 M confirmation settings ratios[4] min')
put('p1.hi', num(100 * max(r4), 1), 'E3 M confirmation settings ratios[4] max')
evald = [m for E in (E3C, E3M) for m in E['results']['M'] if m['precondition']]
rs = [m['ratios'][k] for m in evald for k in ('3', '5')]
put('sp.lo', num(min(rs), 2), 'E3 M ratios 3 (no spread) and 5 (no read noise), evaluated settings, min')
put('sp.hi', num(max(rs), 2), 'E3 M ratios 3 and 5, evaluated settings, max')
check(min(rs), 0.93, 0.005, 'spread/noise ratio min'); check(max(rs), 1.51, 0.005, 'spread/noise ratio max')
mprim = next(m for m in E3M['results']['M'] if m['role'] == 'primary confirmation')
assert mprim['verdict'] == 'NOT EVALUATED' and not mprim['precondition']
thr = E3CFG['parts']['M']['thresholds']['precondition_min_pp']
put('p.thresh', f'{thr:g}', 'e3_config.json parts.M.thresholds.precondition_min_pp')
fp = next(x for x in E3C['results']['F'] if x['representation'] == 'CL2N')
assert fp['verdict'] == 'NOT SUPPORTED'
put('floor.gb', f"{fp['g_b'] / pcm.g_max if fp['g_b'] > 1 else fp['g_b']:.4f}", 'E3 CIFAR F g_b (floor, relative to g_max)')
put('floor.r0.c', num(fp['S2_Hs_default']['r_max'], 2), 'E3 CIFAR F CL2N S2_Hs_default r_max')
put('floor.r1.c', num(fp['S2_Hs_floor']['r_max'], 2), 'E3 CIFAR F CL2N S2_Hs_floor r_max')
put('floor.a0.c', num(fp['accuracy_1h']['default']['S2'], 2), 'E3 CIFAR F accuracy_1h default S2')
put('floor.a1.c', num(fp['accuracy_1h']['floor']['S2'], 2), 'E3 CIFAR F accuracy_1h floor S2')
assert fp['S2_Hs_floor']['reading'] == 'RESIDUAL RECENCY'
E31 = J('e3_sens/results/e31_floor_results.json')
assert E31['variants']['2']['label'].startswith('device-to-device spread 0') and abs(E31['variants']['1']['r_max'] - fp['S2_Hs_floor']['r_max']) < 1e-12
put('e31.r2', num(E31['variants']['2']['r_max'], 2), 'e31_floor_results.json variant 2 (spread 0) r_max (exploratory)')

# ------------------------------------------------------------------ VI-E open loop
Oc = sorted(E3C['results']['O'], key=lambda o: o['drift_scale'])
Om = sorted(E32M['results']['O'], key=lambda o: o['drift_scale'])
for ds, O in (('c', Oc), ('m', Om)):
    mism = [o for o in O if o['drift_scale'] != 1.0]
    assert all(o['outcome'] == 'MISMATCH-SENSITIVE' for o in mism) and all(o['O3_outcome'] == 'HOLDS' for o in O)
    nf = [o['OL2_OL2t']['n_failing'] for o in mism]
    put(f'ol.nf.{ds}', ', '.join(str(x) for x in nf[:-1]) + ', and ' + str(nf[-1]), f'E3/E3.2 O parts OL2 - OL2t n_failing at 0.5, 0.8, 1.25, 2 ({ds})')
    put(f'o3.{ds}', num(max(o['O3']['worst']['hi90'] for o in O), 2, sign=True), f'O3 worst hi90 max over scales ({ds})')
    s0 = [-o['static']['S0_minus_H_base_1h']['mean'] for o in O]
    s3 = [-o['static']['S3_minus_S2_novel_7days']['mean'] for o in O]
    put(f's0.{ds}', f'{num(min(s0), 2)} to {num(max(s0), 2)}', f'O parts static S0 - H base 1 h over five scales ({ds})')
    put(f's3r.{ds}', f'{num(min(s3), 2)} to {num(max(s3), 2)}', f'O parts static S3 - S2 novel 7 days over five scales ({ds})')
assert V['ol.nf.c'] == '28, 16, 23, and 28' and V['ol.nf.m'] == '18, 7, 10, and 26'
o1 = next(o for o in Oc if o['drift_scale'] == 1.0)
put('o1.nf.c', f'{o1["OL2_S2"]["n_failing"]}', 'E3 CIFAR O ref OL2_S2 n_failing')
put('o1.all.c', num(o1['OL2_minus_S2_acc_all_mean_pp'], 2), 'E3 CIFAR O ref OL2_minus_S2_acc_all_mean_pp')
assert next(o for o in Om if o['drift_scale'] == 1.0)['outcome'] == 'EQUIVALENT'

# ------------------------------------------------------------------ VI-F robustness
S = E3C['results']['S']
assert len(S) == 9 and all(s['SE1'] and s['SE2'] for s in S)
put('sen.g0lo', num(min(s['g0']['mean'] for s in S), 2), 'E3 CIFAR S g0 min over nine conditions')
put('sen.g0hi', num(max(s['g0']['mean'] for s in S), 2), 'E3 CIFAR S g0 max')
put('sen.remlo', num(100 * min(s['removal'] for s in S), 1), 'E3 CIFAR S removal min')
put('sen.remhi', num(100 * max(s['removal'] for s in S), 1), 'E3 CIFAR S removal max')
sm = [o['sensitivity'] for o in Om]
put('senm.g0lo', num(min(x['g0']['mean'] for x in sm), 2), 'E3.2 mini O sensitivity g0 min')
put('senm.g0hi', num(max(x['g0']['mean'] for x in sm), 2), 'E3.2 mini O sensitivity g0 max')
put('senm.remlo', num(100 * min(x['removal'] for x in sm), 1), 'E3.2 mini O sensitivity removal min')
put('senm.remhi', num(100 * max(x['removal'] for x in sm), 1), 'E3.2 mini O sensitivity removal max')
below = [o['drift_scale'] for o, x in zip(Om, sm) if x['g0']['mean'] < 2.0]
assert below == [0.5]
put('senm.nabove', {4: 'four'}[sum(1 for x in sm if x['SE1'])], 'E3.2 mini O sensitivity SE1 count (of five)')
assert sum(1 for x in sm if x['SE1']) == 4
teen = [(ds, t, t['variants'][v]['T']) for ds, E in (('c', E32C), ('m', E32M)) for t in E['results']['T'] for v in ('teen_code', 'teen_paper')]
assert len(teen) == 16 and all(T['T1']['outcome'] == 'PERSISTS' and T['T3']['outcome'] == 'REVERSES' for _, _, T in teen)
pdv = [T['T1']['change_vs_plain']['mean'] for _, _, T in teen]
assert all(T['T1']['change_vs_plain']['lo95'] > 0 for _, _, T in teen)
put('teen.pd.lo', num(min(pdv), 2, sign=True), 'E3.2 T1 change_vs_plain min (16)')
put('teen.pd.hi', num(max(pdv), 2, sign=True), 'E3.2 T1 change_vs_plain max (16)')
code_pn = [(ds, t, t['variants']['teen_code']['T']) for ds, E in (('c', E32C), ('m', E32M)) for t in E['results']['T'] if t['role'] in ('primary', 'native')]
rem = [T['T2']['removal'] for _, _, T in code_pn]
put('teen.rem.lo', num(100 * min(rem), 1), 'E3.2 teen_code primary+native T2 removal min')
put('teen.rem.hi', num(100 * max(rem), 1), 'E3.2 teen_code primary+native T2 removal max')
rm = [T['T2']['S2_Hs']['r_max'] for _, _, T in code_pn]
put('teen.rmax.lo', num(min(rm), 3), 'E3.2 teen_code primary+native S2_Hs r_max min')
put('teen.rmax.hi', num(max(rm), 3), 'E3.2 teen_code primary+native S2_Hs r_max max')
eqv = [(ds, t['role']) for ds, t, T in code_pn if T['T2']['S2_Hs']['verdict'] == 'EQUIVALENT']
assert eqv == [('m', 'primary')]
wa = []
for E in (E32C, E32M):
    for t in E['results']['T']:
        W = t['variants']['plain']['W']
        assert W['W1']['outcome'] == 'RESIDUAL RECENCY'
        wa.append(1 - W['W1']['block']['r_max'] / W['S1_H_r_max'])
assert len(wa) == 8
put('wa.lo', num(100 * min(wa), 0), 'E3.2 plain W1 block r_max / S1_H_r_max, removal min')
put('wa.hi', num(100 * max(wa), 0), 'E3.2 plain W1 removal max')
check(100 * min(wa), 80.1, 0.05, 'WA min'); check(100 * max(wa), 88.0, 0.05, 'WA max')
for tag, E in (('in', E34I), ('cub', E34B)):
    recs = E['results']['records']
    Rr = [r['point']['R'] for r in recs]
    assert all(x['R1']['outcome'] == 'PRESENT' and x['R3']['outcome'] == 'REVERSES' and x['R5']['outcome'] == 'RESIDUAL RECENCY' for x in Rr)
    assert all(x['R4']['HM']['outcome'] == 'LOWERS' for x in Rr)
    g = [x['R1']['g0']['mean'] for x in Rr]
    put(f'{tag}.g0lo', num(min(g), 2), f'E3.4 {tag} R1 g0 min'); put(f'{tag}.g0hi', num(max(g), 2), f'E3.4 {tag} R1 g0 max')
    rr = [x['R2']['removal'] for x in Rr]
    put(f'{tag}.remlo', num(100 * min(rr), 1), f'E3.4 {tag} R2 removal min'); put(f'{tag}.remhi', num(100 * max(rr), 1), f'E3.4 {tag} R2 removal max')
    if tag == 'in':
        assert all(x['R2']['S2_Hs']['verdict'] == 'NOT EQUIVALENT' and x['R2']['S2_Hs']['reading'] == 'OVER-CORRECTION' for x in Rr)
        rmx = [x['R2']['S2_Hs']['r_max'] for x in Rr]
        put('in.rmaxlo', num(min(rmx), 2), 'E3.4 ImageNet S2_Hs r_max min'); put('in.rmaxhi', num(max(rmx), 2), 'E3.4 ImageNet S2_Hs r_max max')
        s3v = [-x['R3']['mean'] for x in Rr]
        put('in.s3lo', num(min(s3v), 2), 'E3.4 ImageNet R3 min'); put('in.s3hi', num(max(s3v), 2), 'E3.4 ImageNet R3 max')
    else:
        lab = {(r['representation']): r['point']['R']['R2']['S2_Hs'] for r in recs}
        cl2n = [r['point']['R']['R2']['S2_Hs'] for r in recs if r['representation'] == 'CL2N']
        l2 = [r['point']['R']['R2']['S2_Hs'] for r in recs if r['representation'] == 'L2']
        assert all(x['verdict'] == 'EQUIVALENT' for x in cl2n) and all(x['reading'] == 'OVER-CORRECTION' for x in l2)
        put('cub.rmax.l2', ' and '.join(num(x['r_max'], 2) for x in l2), 'E3.4 CUB-200 L2 settings S2_Hs r_max')
check(float(V['in.remlo']), 96.0, 1e-9, 'ImageNet removal'); check(float(V['cub.remhi']), 98.5, 1e-9, 'CUB removal')
# HM direction on CIFAR-100 and miniImageNet (prototype class vectors, 8 settings): raised in all
hm_up = 0
for E in (E32C, E32M):
    for t in E['results']['T']:
        p = t['variants']['plain']['plain']
        hm_up += int(p['S1_minus_H_1h']['HM']['mean'] > 0) if 'HM' in p['S1_minus_H_1h'] else 0
assert hm_up == 8, hm_up

# ------------------------------------------------------------------ VI-G hardware and full reprogramming
runs41 = {r['id']: r for r in E41['runs']}
runs43 = {r['id']: r for r in E43['runs']}
A = E41['A']
put('hw.A1', f'{int(rnd(A["X_um2_one_lane"], 0)):,}', 'E41_results.json A.X_um2_one_lane')
put('hw.A8', f'{int(rnd(A["Y_um2_per_additional_lane"], 0)):,}', 'E41_results.json A.Y_um2_per_additional_lane')
assert V['hw.A1'] == '83,096' and V['hw.A8'] == '6,962'
met = [i for i, r in runs41.items() if r['timing_met']]
assert met == ['B1', 'B2', 'B3', 'B4', 'B5']
put('hw.met.pre', 'five', 'E41 runs timing_met (B1-B5)')
ng = {i: r['params']['N_G'] for i, r in runs41.items()}
put('hw.ng', f'{ng["B1"]}', 'E41 params N_G B1'); put('hw.ng.b5', f'{ng["B5"]}', 'E41 params N_G B5'); put('hw.ng.b6', f'{ng["B6"]}', 'E41 params N_G B6')
put('hw.f.b6', num(runs41['B6']['f_max_mhz'], 1), 'E41 B6 f_max_mhz (tt)')
ss = [r['ss']['f_max_mhz'] for r in runs41.values()]
put('hw.ss.lo', num(min(ss), 1), 'E41 ss f_max min'); put('hw.ss.hi', num(max(ss), 1), 'E41 ss f_max max')
b1, b2 = runs43['B1'], runs43['B2']
put('hw.P1', f'{int(rnd(b1["cell_area_um2"], 0)):,}', 'E43 B1 cell_area_um2')
put('hw.P8', f'{int(rnd((b2["cell_area_um2"] - b1["cell_area_um2"]) / 7, 0)):,}', 'E43 (B2 - B1) / 7')
check(b1['cell_area_um2'], 93314.5, 0.05, 'E43 B1 area'); check((b2['cell_area_um2'] - b1['cell_area_um2']) / 7, 7791.4, 0.05, 'per lane')
for i, key in (('B1', 'hw.drv.b1'), ('B2', 'hw.drv.b2')):
    dv = runs43[i]['tt']['drv_violations']
    put(key, f'{dv["max_slew"]} and {dv["max_capacitance"]}', f'E43 {i} tt drv_violations (max slew, max capacitance)')
    assert dv['max_fanout'] == 0 and runs43[i]['tt']['classes']['reg2reg_max'] >= 0
hold = min((runs43[i]['tt']['worst_hold_slack_ns'], i) for i in ('B1', 'B2'))
assert hold[1] == 'B2' and runs43['B2']['tt']['classes']['in2reg_min'] == min(runs43['B2']['tt']['classes'][k] for k in runs43['B2']['tt']['classes'] if k.endswith('_min'))
put('hw.hold', num(hold[0], 3), 'E43 B2 tt worst_hold_slack_ns (in2reg class)')
ok_all = [i for i, r in runs43.items() if r['tt']['setup_met'] and r['tt']['hold_met'] and r['tt']['drv_ok']]
assert ok_all == ['B5'], ok_all
put('hw.fpost.b6', num(runs43['B6']['tt']['f_max_mhz'], 1), 'E43 B6 tt f_max_mhz')
put('hw.util.b1', num(100 * b1['utilization_final'], 1), 'E43 B1 utilization_final')
e42 = E43['reporting']['e42']
assert e42['valid'] == ['B5'] and sorted(e42['not_valid']) == ['B1', 'B2', 'B3', 'B4', 'B6']
put('e42.dens', f"{e42['target_density']:.2f}", 'E43 reporting.e42.target_density (first layout run)')
put('e42.util', f"{e42['records']['B5']['utilization_percent']}", 'E43 reporting.e42.records.B5.utilization_percent')
put('hw.fstar', f'{E4A["A1"]["F_star"]}', 'E4_partA_decision.json A1.F_star')
seq = E4A['A1']['sequence']
assert seq == E4A['A1']['tested'] and all(E4A['A1']['per_F'][str(F)]['pass_'] for F in seq) and seq[-1] == E4A['A1']['F_star']
put('hw.fseq', ', '.join(str(F) for F in seq[:-1]) + f', and {seq[-1]}', 'E4_partA_decision.json A1.sequence (all tested, all passed)')
assert E4A['A1']['found'] and E4A['A2']['verdict'] == 'EQUIVALENT' and E4A['A2b']['verdict'] == 'UNCHANGED'
put('hw.a1m', f'{E4CFG["part_a"]["margin_A1_pp"]:g}', 'e4_config.json part_a.margin_A1_pp')
put('hw.a2m', f'{E4CFG["part_a"]["margin_A2_pp"]:g}', 'e4_config.json part_a.margin_A2_pp')
put('hw.ig', f'{E4CFG["rtl"]["I_G"]}', 'e4_config.json rtl.I_G')
put('hw.lut', f'{E4CFG["rule"]["clock_entries"]}', 'e4_config.json rule.clock_entries')
_ru = E4CFG['rule']
lut_yr = _ru['delay_s'] * _ru['clock_ratio'] ** (_ru['clock_entries'] - 1) / (365.25 * 86400)
put('hw.lut.yr', num(lut_yr, 1), 'e4_config rule: last clock-table instant delay_s x clock_ratio^(entries - 1), years')
check(lut_yr, 10.2, 0.05, 'clock table span')
put('hw.ws', f'{runs41["B1"]["params"]["W_S"]}', 'E41 B1 params W_S')
Rc = E5['datasets']['cifar100']['R']
put('r.cal.c', f'{Rc["calibrations"]:,}', 'E5 cifar100 R.calibrations')
put('r.reads.c', f'{Rc["row_reads"]:,}', 'E5 cifar100 R.row_reads')
er = b1['compare']['energy_per_cycle_ratio']
put('hw.e.lo', num(min(er.values()), 2), 'E43 B1 compare.energy_per_cycle_ratio min')
put('hw.e.hi', num(max(er.values()), 2), 'E43 B1 compare.energy_per_cycle_ratio max')
put('hw.leak', num(b1['compare']['leakage_ratio'], 2), 'E43 B1 compare.leakage_ratio')
D5 = E5['datasets']
put('e5.ratio.c', f'{D5["cifar100"]["W"]["ratio"]:g}', 'E5 cifar100 W.ratio')
assert all(D5[k]['W']['ratio'] == 7.2 for k in ('cifar100', 'mini_imagenet', 'imagenet'))
put('e5.ratio.b', f'{D5["cub200"]["W"]["ratio"]:g}', 'E5 cub200 W.ratio')
Aacc = E5['A']
for ds, k in (('c', 'cifar100'), ('m', 'mini_imagenet')):
    P = Aacc[k]['policies']
    put(f'e5.acc.{ds}', num(P['F']['acc_all']['mean_pct'] - P['S2r1.2_p0']['acc_all']['mean_pct'], 2), f'E5 A {k} F - S2r1.2_p0 acc_all')
check(float(V['e5.acc.c']), 0.91, 1e-9, 'F gain CIFAR'); check(float(V['e5.acc.m']), 0.32, 1e-9, 'F gain mini')
ec = E5['endurance_cycles']
put('e5.endu.lo', f'$10^{{{int(round(math.log10(ec[0])))}}}$', 'E5 endurance_cycles (Zheng 2025 quoted range)')
put('e5.endu.hi', f'$10^{{{int(round(math.log10(ec[1])))}}}$', 'E5 endurance_cycles')
mi = [D5[k]['L']['limits']['1e+06']['min_interval_s_pulse_counted'] / 3600 for k in D5]
assert max(mi) - min(mi) < 1e-9
put('e5.minint', num(mi[0], 2), 'E5 L limits 1e6 min_interval_s_pulse_counted / 3600')
put('e5.days.c', f'{round(D5["cifar100"]["E"]["horizon_days"])}', 'E5 cifar100 E.horizon_days')
put('e5.days.b', f'{round(D5["cub200"]["E"]["horizon_days"])}', 'E5 cub200 E.horizon_days')

# ------------------------------------------------------------------ Sections I and VII
ra = {int(float(V['rem.c']) + 0.5), int(float(V['rem.m']) + 0.5)}
assert ra == {97}
put('rem.about', '97', 'rounded removal on both benchmarks (97.1% and 97.3%)')
scales = [o['drift_scale'] for o in Oc]
assert 0.8 in scales and 1.25 in scales
put('ol.dev.lo', f'{round(100 * (1 - 0.8)):d}', 'E3 O drift_scale 0.8 (-20%)')
put('ol.dev.hi', f'{round(100 * (1.25 - 1)):d}', 'E3 O drift_scale 1.25 (+25%)')
words = {9: 'nine', 11: 'eleven'}
put('e5.nses.c', words[D5['cifar100']['N_S']], 'E5 cifar100 N_S (sessions)')
dmh = npz_decisions('mini_imagenet', 'CL2N_Hermes')
put('r2.max.mh', num(100 * dmh['R2']['max_abs_resid'], 2), 'e2_mini_imagenet_CL2N_Hermes.npz decisions R2 max_abs_resid')
check(100 * dmh['R2']['max_abs_resid'], 4.66, 0.005, 'R2 mini Hermes')
E33 = {ds: J(f'e3_sens/results/E33_decision_{ds}.json') for ds in ('cifar100', 'mini_imagenet')}
cnd = []
for ds, E in E33.items():
    for r in E['results']['records']:
        C = r['variants']['plain']['C']['IND']
        loss = min(C['CA2']['offsets'], key=lambda o: o['mean'])
        cnd.append(dict(ds=ds, rep=r['representation'], dev=r['device_model'], role=r['role'], ca1=C['CA1']['at_decision']['mean'],
                        ca1_out=C['CA1']['outcome'], ca2_out=C['CA2']['outcome'], loss=loss['mean'], loss_off=loss['offset'],
                        rnew=C['CB2']['r_new'], cb2=C['CB2']['outcome'], s2new=C['S2_newest']['r_new'], s2new_out=C['S2_newest']['outcome']))
assert len(cnd) == 8 and all(c['ca1_out'] == 'SUPERIOR' and c['cb2'].startswith('NEWEST-SESSION RESIDUAL (HIGHER)') and
                             c['s2new_out'].startswith('NEWEST-SESSION RESIDUAL (LOWER)') for c in cnd)
put('cnd.ca1.lo', num(min(c['ca1'] for c in cnd), 2, sign=True), 'E3.3 C CA1 at 1 h, min over 8 settings (prototype class vectors)')
put('cnd.ca1.hi', num(max(c['ca1'] for c in cnd), 2, sign=True), 'E3.3 C CA1 at 1 h, max')
worst = min(cnd, key=lambda c: c['loss'])
assert (worst['ds'], worst['rep'], worst['dev'], worst['loss_off']) == ('cifar100', 'L2', 'Hermes', '10 min')
put('cnd.base.max', num(-worst['loss'], 2), 'E3.3 C CA2 largest mean base-class loss (CIFAR-100, L2, Hermes, 10 min)')
ni = [c for c in cnd if c['ca2_out'] == 'NON-INFERIOR']
assert [(c['ds'], c['role']) for c in ni] == [('cifar100', 'primary')]
mp = next(c for c in cnd if c['ds'] == 'mini_imagenet' and c['role'] == 'primary')
put('cnd.base.mp', num(-mp['loss'], 2), 'E3.3 miniImageNet primary largest mean base-class loss')
put('cnd.base.mpoff', pretty[mp['loss_off']], 'offset of that loss')
put('cnd.rnew.lo', num(min(c['rnew'] for c in cnd), 2), 'E3.3 CB2 r_new min (CNd newest higher)')
put('cnd.rnew.hi', num(max(c['rnew'] for c in cnd), 2), 'E3.3 CB2 r_new max')
put('cnd.s2new.lo', num(min(c['s2new'] for c in cnd), 2), 'E3.3 S2_newest r_new min (S2 newest lower)')
put('cnd.s2new.hi', num(max(c['s2new'] for c in cnd), 2), 'E3.3 S2_newest r_new max')
put('cnd.rnew.mp', num(mp['rnew'], 2), 'E3.3 miniImageNet primary CNd r_new')
put('cnd.s2new.mp', num(mp['s2new'], 2), 'E3.3 miniImageNet primary S2 r_new')
check(mp['rnew'], 3.96, 0.005, 'CNd mini primary'); check(mp['s2new'], 2.24, 0.005, 'S2 mini primary')
tc = {ds: [row['CA1'] for row in E33[ds]['verdict_summary']['C'] if row['variant'] == 'teen_code'] for ds in E33}
put('cnd.teen.c', f"{sum(x == 'SUPERIOR' for x in tc['cifar100'])}", 'E3.3 teen_code CA1 SUPERIOR count, CIFAR-100 (of 4)')
put('cnd.teen.m', f"{sum(x == 'SUPERIOR' for x in tc['mini_imagenet'])}", 'E3.3 teen_code CA1 SUPERIOR count, miniImageNet (of 4)')
assert V['cnd.teen.c'] == '4' and V['cnd.teen.m'] == '0'
put('cnd.teen.cw', 'all four', 'cnd.teen.c = 4 of 4 (words)')
put('cnd.teen.mw', 'none of the four', 'cnd.teen.m = 0 of 4 (words)')
pat = E34CFG['d_pattern']['e33_patterns']
assert pat['cifar100']['pattern'] == 'CNd RECOMMENDED' and pat['mini_imagenet']['pattern'] == 'CNd AS AN ALTERNATIVE'
assert E34I['verdict_summary']['claims']['D_pattern_primary']['pattern'] == 'CNd RECOMMENDED'
assert E34B['verdict_summary']['claims']['D_pattern_primary']['pattern'] == 'S2 KEPT'
lit = PUB.get('literature', {})
put('zheng.confined', lit['zheng2025_confined_cycles_tex'], 'published_baselines.json literature (Zheng 2025 main result)')

# ------------------------------------------------------------------ tables
os.makedirs(f'{LATEX}/tables', exist_ok=True)


def write(name, body):
    open(f'{LATEX}/tables/{name}.tex', 'w', newline='\n').write(body)


# Table: benchmarks
spl = {'cifar100': (60, 8, 5), 'mini_imagenet': (60, 8, 5), 'cub200': (100, 10, 10), 'imagenet': (600, 8, 50)}
e33s = J('e3_sens/e33_config.json')['datasets']
for k in ('cifar100', 'mini_imagenet', 'cub200'):
    s = e33s[k]['split']
    assert (s['n_base'], s['n_sessions'], s['way']) == spl[k]
assert (imcfg['n_base'], imcfg['n_sessions'], imcfg['way']) == spl['imagenet']
ntest = {k: MAN[k]['sanity_checks']['n_test'] for k in ('cifar100', 'mini_imagenet', 'cub200')}
assert ntest == {'cifar100': 10000, 'mini_imagenet': 10000, 'cub200': 5794}
cubpc = MAN['cub200']['sanity_checks']['test_images_per_class_min_max']
basepc = {k: MAN[k]['sanity_checks']['n_train_base'] // spl[k][0] for k in ('cifar100', 'mini_imagenet', 'cub200')}
wd = {'cifar100': MC['write_days'], 'mini_imagenet': MM['write_days'], 'cub200': e33s['cub200']['write_days'],
      'imagenet': E34CFG['datasets']['imagenet'].get('write_days', MC['write_days'])}
rows = [
    ('CIFAR-100', 'cifar100', f'{basepc["cifar100"]}, 5', 'ResNet-20 (64), CEC', f'100 per class', 'primary'),
    ('miniImageNet', 'mini_imagenet', f'{basepc["mini_imagenet"]}, 5', 'ResNet-18 (512), CEC', f'100 per class', 'replication'),
    ('CUB-200', 'cub200', f'{basepc["cub200"]}, 5', 'ResNet-18 (512), CEC', f'{cubpc[0]} to {cubpc[1]} per class', 'supporting$^{\\dagger}$'),
    ('ImageNet', 'imagenet', f'{imcfg["n_base_vector_images"]}, {imcfg["n_shot"]}', 'ResNet-18 (512), torchvision',
     f'{imcfg["n_test_per_class"]} per class', 'stress test$^{\\ddagger}$'),
]
body = ['\\setlength{\\tabcolsep}{4pt}', '\\small', '\\begin{tabular}{@{}llllll l@{}}', '\\hline',
        'Benchmark & Classes & \\begin{tabular}[c]{@{}l@{}}Images per class\\\\vector (base, novel)\\end{tabular} & Backbone (feature dim.) & Test images & \\begin{tabular}[c]{@{}l@{}}Programming\\\\days\\end{tabular} & Role\\\\', '\\hline']
for lab, k, img, bb, test, role in rows:
    b, n, w = spl[k]
    days = wd[k]
    body.append(f'{lab} & {b} + {n} $\\times$ {w} & {img} & {bb} & {test} & {days[0]}, {days[1]}, \\dots, {days[-1]} & {role}\\\\')
body += ['\\hline', '\\end{tabular}']
write('tab_bench', '\n'.join(body) + '\n')

# Table: policies at the decision point
POLS = [('H', 'H'), ('Hs', 'Hs'), ('Hc', 'Hc'), ('S1', 'S1'), ('S2n', 'S2n'), ('S2', 'S2'), ('S2b', 'S2b'), ('S2c', 'S2c'),
        ('S2r1.2_p0', 'S2r ($r=1.2$, phase 0)'), ('S3', 'S3'), ('F', 'F')]
MET = ('acc_base', 'acc_novel', 'acc_all', 'capture', 'to_younger')
body = ['\\setlength{\\tabcolsep}{4.5pt}', '\\small', '\\begin{tabular}{@{}l rrrrr c rrrrr@{}}', '\\hline',
        ' & \\multicolumn{5}{c}{CIFAR-100} && \\multicolumn{5}{c}{miniImageNet}\\\\', '\\cline{2-6}\\cline{8-12}',
        'Policy & Base & Novel & All & Newest & Later && Base & Novel & All & Newest & Later\\\\', '\\hline']
for p, lab in POLS:
    cells = []
    for z, ix in ((ZC, IXC), (ZM, IXM)):
        vals = [z[m][:, IND, ix[p], W8, K1H].mean() * 100 for m in MET]
        cells.append(' & '.join(num(v, 2) for v in vals))
    body.append(f'{lab} & {cells[0]} && {cells[1]}\\\\')
    if p in ('Hc', 'S2c'):
        body.append('\\hline')
body += ['\\hline', '\\end{tabular}']
assert np.allclose(ZC['acc_base'][:, IND, IXC['S0'], W8, K1H], ZC['acc_base'][:, IND, IXC['S1'], W8, K1H])
write('tab_policyres', '\n'.join(body) + '\n')

# Table: hardware
body = ['\\setlength{\\tabcolsep}{3pt}', '\\footnotesize', '\\begin{tabular}{@{}l c rrr c rrrrrr r@{}}', '\\hline',
        ' & & \\multicolumn{3}{c}{Pre-layout} && \\multicolumn{7}{c}{Post-layout}\\\\', '\\cline{3-5}\\cline{7-13}',
        'Cfg. & \\begin{tabular}[c]{@{}c@{}}Slots, lanes,\\\\score bits\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}Area\\\\($\\upmu$m$^{2}$)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}tt $f_{\\max}$\\\\(MHz)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}ss $f_{\\max}$\\\\(MHz)\\end{tabular} && '
        '\\begin{tabular}[c]{@{}c@{}}Cell area\\\\($\\upmu$m$^{2}$)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}Util.\\\\(\\%)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}tt $f_{\\max}$\\\\(MHz)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}ss $f_{\\max}$\\\\(MHz)\\end{tabular} & '
        '\\begin{tabular}[c]{@{}c@{}}Slew/cap.\\\\viol.\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}Worst\\\\hold (ns)\\end{tabular} & \\begin{tabular}[c]{@{}c@{}}Energy/cycle (pJ):\\\\active, clock, idle\\end{tabular}\\\\', '\\hline']
for i in ('B1', 'B2', 'B3', 'B4', 'B5', 'B6'):
    a, b = runs41[i], runs43[i]
    pr = a['params']
    dv = b['tt']['drv_violations']
    pw = b['power']
    epc = [pw[s]['energy_per_cycle_pj'] if 'energy_per_cycle_pj' in pw[s] else pw[s]['groups_w']['total']['total'] * 10e-9 * 1e12
           for s in ('active', 'clock_only', 'idle_scan')]
    body.append(f'{i} & {pr["N_G"]}, {pr["P"]}, {pr["W_S"]} & {int(rnd(a["area_um2"], 0)):,} & {num(a["f_max_mhz"], 1)} & {num(a["ss"]["f_max_mhz"], 1)} && '
                f'{int(rnd(b["cell_area_um2"], 0)):,} & {num(100 * b["utilization_final"], 1)} & {num(b["tt"]["f_max_mhz"], 1)} & {num(b["ss"]["f_max_mhz"], 1)} & '
                f'{dv["max_slew"]}/{dv["max_capacitance"]} & {num(b["tt"]["worst_hold_slack_ns"], 3, sign=True)} & {", ".join(num(e, 1) for e in epc)}\\\\')
body += ['\\hline', '\\end{tabular}']
check(runs43['B1']['power']['active']['groups_w']['total']['total'] * 1e-8 * 1e12, 289.0, 0.05, 'B1 active pJ per cycle')
write('tab_hw', '\n'.join(body) + '\n')


# Table: full reprogramming versus the rule
def eng(x):
    """engineering format with SI prefix, three significant digits (as in the E5 sentences)"""
    pre = [(1, ''), (1e-3, 'm'), (1e-6, '$\\upmu$'), (1e-9, 'n'), (1e-12, 'p'), (1e-15, 'f')]
    for f, p in pre:
        if abs(x) >= f * 0.9995:
            v = x / f
            s = f'{v:.3g}'
            return s, p
    return f'{x:.3g}', ''


def ej(x, unit='J'):
    s, p = eng(x)
    return f'{s}~{p}{unit}'


DS5 = ('cifar100', 'mini_imagenet', 'cub200', 'imagenet')
ff = lambda k, f: ' & '.join(f(D5[d]) for d in DS5)
BE = lambda d, M, S: d['E']['break_even'][M][S]['4phase_2ops']
lines = [
    ('Sessions', lambda d: f'{d["N_S"]}'),
    ('Weight programmings, F / rule', lambda d: f'{d["W"]["weight_programmings_F"]:,} / {d["W"]["weight_programmings_incremental"]:,}'),
    ('Ratio F / rule', lambda d: f'{d["W"]["ratio"]:g}'),
    ('Copy of the class vectors (8-bit), bits', lambda d: f'{d["D"]["copy_bits"]["primary"]:,}'),
    ('State of the rule (implemented), bits', lambda d: f'{d["D"]["rule_state_bits_implemented"]:,}'),
    ('Copy as flip-flops / $A_{\\mathrm{B1}}$', lambda d: f'{num(d["D"]["ff_area_over_A"], 1)}'),
    ('Copy as SRAM macros / $A_{\\mathrm{B1}}$', lambda d: f'{num(d["D"]["sram_area_over_A"], 1)}'),
    ('Serial pulse time of F, last session (s)', lambda d: f'{d["T"]["F_last_session_s"][1]:.3g}'),
    ('Rule: calibrations / single-row reads', lambda d: f'{d["R"]["calibrations"]:,} / {d["R"]["row_reads"]:,}'),
]
body = ['\\setlength{\\tabcolsep}{4pt}', '\\small', '\\begin{tabular}{@{}l rrrr@{}}', '\\hline',
        ' & CIFAR-100 & miniImageNet & CUB-200 & ImageNet\\\\', '\\hline']
for lab, f in lines:
    body.append(f'{lab} & ' + ' & '.join(f(D5[d]) for d in DS5) + '\\\\')
body.append('\\hline')
groups = [
    ('Energy, unit always clocked (a reference)', [
        ('Copy on chip: $E^{*}$', lambda d: ej(BE(d, 'M1', 'S_on')['E_star_w_j'])),
        ('Copy not counted: $E^{*}$', lambda d: ej(BE(d, 'M1', 'S_nv')['E_star_w_j']))]),
    ('Energy, unit clock-gated when idle', [
        ('Copy on chip: margin', lambda d: ej(BE(d, 'M2', 'S_on')['margin_j'])),
        ('Copy not counted: $E^{*}$', lambda d: ej(BE(d, 'M2', 'S_nv')['E_star_w_j']))]),
    ('Energy, unit power-gated between calibrations (a lower bound)', [
        ('Copy on chip: margin', lambda d: ej(BE(d, 'M3', 'S_on')['margin_j'])),
        ('Copy not counted: $E^{*}$', lambda d: ej(BE(d, 'M3', 'S_nv')['E_star_w_j'])),
        ('Copy not counted: supply above which the rule wins', lambda d: f'{BE(d, "M3", "S_nv")["supply_v_rule_wins"]:.3g}~V')]),
    ('Sensitivities', [
        ('$E^{*}$: rise per $\\upmu$W of uncounted always-on power', lambda d: ej(BE(d, 'M2', 'S_nv')['slope_j_per_w'] * 1e-6)),
        ('$E^{*}$: rise per query', lambda d: ej(BE(d, 'M2', 'S_nv')['per_query_j'])),
        ('Margin: energy of one query of the unit (one lane)', lambda d: ej(d['E']['energy_per_query_j']['one_lane']))]),
]
for title, rowsg in groups:
    body.append('\\multicolumn{5}{@{}l}{\\textit{' + title + '}}\\\\')
    for lab, f in rowsg:
        body.append('\\quad ' + lab + ' & ' + ' & '.join(f(D5[d]) for d in DS5) + '\\\\')
for dd in DS5:                                    # the sensitivities are the same for every mode and storage
    for M, S in (('M1', 'S_on'), ('M1', 'S_nv'), ('M2', 'S_nv'), ('M3', 'S_nv')):
        assert abs(BE(D5[dd], M, S)['slope_j_per_w'] - BE(D5[dd], 'M2', 'S_nv')['slope_j_per_w']) < 1e-12
        assert abs(BE(D5[dd], M, S)['per_query_j'] - BE(D5[dd], 'M2', 'S_nv')['per_query_j']) < 1e-24
body += ['\\hline', '\\end{tabular}']
for dd in DS5:                                    # the copy on chip always favors the rule (E* <= 0)
    for M in ('M2', 'M3'):
        assert BE(D5[dd], M, 'S_on')['E_star_w_j'] <= 0
    for M in ('M1', 'M2'):                        # the supply cannot decide these cases (above 100 V)
        assert BE(D5[dd], M, 'S_nv')['supply_v_rule_wins'] > 100
    assert BE(D5[dd], 'M3', 'S_nv')['supply_v_rule_wins'] < 100 or dd == 'none'
    assert BE(D5[dd], 'M1', 'S_on')['supply_v_rule_wins'] > 100
vpg = [BE(D5[dd], 'M3', 'S_nv')['supply_v_rule_wins'] for dd in DS5]
put('e5.vpg.lo', f'{min(vpg):.3g}', 'E5 M3 S_nv supply_v_rule_wins, min over the four datasets (Table 6 row)')
put('e5.vpg.hi', f'{max(vpg):.3g}', 'E5 M3 S_nv supply_v_rule_wins, max over the four datasets')
wording = E5['energy_wording']['cifar100']['M2']['S_nv']
for token in ('5.04 uJ', '137 uJ', '381 fJ'):
    assert token in wording, token
write('tab_cost', '\n'.join(body) + '\n')
check(BE(D5['cifar100'], 'M2', 'S_nv')['E_star_w_j'], 5.04e-6, 0.005e-6, 'E* CIFAR M2 S_nv')

# ------------------------------------------------------------------ abstract (text kept literal): its numbers must match
import re as _re
if os.path.exists(f'{LATEX}/main.tex'):
    _main = open(f'{LATEX}/main.tex').read()
else:
    print(f'no main.tex in {LATEX}: the check of the abstract numbers is skipped')
    _main = ''
_abs = _main[_main.index('\\begin{abstract}'):_main.index('\\end{abstract}')] if _main else ''
_skip_abstract = not _main
_found = _re.findall(r'\d[\d,]*\.?\d*', _abs)
_resn1 = [f"{float(V['resn.c']):.1f}", f"{float(V['resn.m']):.1f}"]
_nums = [x.rstrip('.').rstrip(',') for x in _found]
for want in (V['g0.c'], V['g0.m'], V['rem.about'], V['W.c'], V['W.m'], V['clock.max'], V['clock.horizon'], _resn1[0], _resn1[1],
             V['hw.A1'], V['hw.A8'], V['e5.ratio.c']):
    assert _skip_abstract or want in _nums, f'abstract lacks {want}'
_allowed = set([V['g0.c'], V['g0.m'], V['rem.about'], V['W.c'], V['W.m'], V['clock.max'], V['clock.horizon'], _resn1[0], _resn1[1],
                V['hw.A1'], V['hw.A8'], V['e5.ratio.c'], '100', '200', '90', '1000', '130', '2'])
assert set(_nums) <= _allowed, f'unexpected numbers in the abstract: {set(_nums) - _allowed}'
assert _skip_abstract or (f"over {V['e5.nses.c']} sessions" in _abs and V['in.nclass'].replace(',', '') + '-class' in _abs)

# ------------------------------------------------------------------ outputs
os.makedirs(LATEX, exist_ok=True)
with open(f'{LATEX}/numbers.tex', 'w', newline='\n') as fh:
    fh.write('% Generated by paper_figs/gen_numbers.py from the result files. Do not edit by hand.\n')
    for k in sorted(V):
        fh.write(f'\\defV{{{k}}}{{{V[k]}}}\n')
with open(f'{LATEX}/numbers_ledger.csv', 'w', newline='') as fh:
    w = csv.writer(fh)
    w.writerow(['key', 'value', 'source'])
    w.writerows(sorted(LEDGER))
print(f'{len(V)} numbers, 4 tables written to {LATEX}')
