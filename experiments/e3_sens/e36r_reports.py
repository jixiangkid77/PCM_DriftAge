"""E3.6R: descriptive tables that only re-read frozen result files of E2-E9 (plan in e36r_config.json). No simulation,
no device seed, no verdict.

Items (every quantity is defined in the plan before it is computed on the real arrays):
  Z5     per-write table at 1 h: H - S1 base accuracy, S2 - Hs on the newest session and the number of the 28 tests
         inside +-1 pp after each write 2..9 (E2, seeds 0-9; the newest session also from E5.1, seeds 10-19)
  Z12    base / older novel / newest accuracy with software and F as common references (E3.6 run T, seeds 10-19;
         E9, 50 episodes x devices 20-29)
  R2C4   the consolidated table: accuracies with 95 % intervals, worst over the 7 offsets, residual against the own
         control, reads over the 63 days, weights programmed and state bits, every cell with its source file
  R1Q3d  decomposition of the harmonic mean on CUB-200 and ImageNet (E3.4), with descriptive statistics
  R2Q3d  spread of the per-column gains inside a session against the spread of the session gains (E7.1, E7)
  E35    harm report of the second backbone (E3.5), newest session relative to the control's own accuracy
  E37    trajectories, per-session table and the 7-day deviation of E3.7.1 / E3.7.2
  CNdr   what the arrays of E3.6 say about the control of CNdr1.2_p0
The two pre-specified parts that compute new numbers have their own scripts: CNdr_run (controls held on the clock,
device seeds 300-309, e36r_cndr.py) and SW (software margins and assignments, no device, e36r_software.py).
Before any table I recompute published numbers from the arrays and compare them bit for bit; the numbers quoted in
the working notes and in the revision plan are compared at their printed precision. If a bit-for-bit check fails I
stop and write nothing.

Usage:  python run_step.py --tag regression e36r_reports.py --regression-only    (allowed while the plan is a DRAFT)
        python run_step.py e36r_reports.py                                      (after the freeze)
        python e36r_reports.py --synthetic <folder> --results_dir <folder>      (code test on synthetic arrays)
Outputs (results/): E36R_summary.json, E36R_summary.txt; a code test writes E36R_summary_synthetic.* elsewhere.
"""
import argparse
import hashlib
import json
import math
import os
import sys
from fractions import Fraction
from itertools import permutations

import numpy as np

import e3_sim as e3s                # first: it puts ../e1_fscil and ../e2_comp on the path
import e2_rules as er
import e3_rules as r3
import e3_simulation as e3sim      # canonical SHA-256, JSON helpers (E3 code, unchanged)
import e33_simulation as e33sim    # LF-normalized file hash (E3.3 code, unchanged)
import e36_simulation as e36sim    # describe() of the E3.6 summary (E3.6 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
for _sub in ('e9_sampling', 'e37_frontier'):
    _p = os.path.join(EXP, _sub)
    if _p not in sys.path:
        sys.path.insert(0, _p)
import e9_sim as e9s                # noqa: E402  two_way interval (E9 code, unchanged)
import e371_sim as s371             # noqa: E402  summarise() of E3.7.1 / E3.7.2 (unchanged)

say = e3sim.say
IND = 0                             # read-model axis: IND is index 0 in every file read here
GROUPS = ('base', 'older', 'newest')


# ------------------------------------------------------------------ small helpers
def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def meta_of(z):
    return json.loads(str(z['meta_json']))


def r4(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 4)


def st10(x, cfg):
    """mean, SE, 90 % and 95 % intervals over 10 devices (e2_rules.paired, t of the plan's rules)."""
    s = er.paired(np.asarray(x, dtype=float), cfg)
    return {k: float(s[k]) for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95')}


def stn(x, tq):
    """the same for n devices with the t quantiles of n - 1 degrees of freedom from a table (E7.1: 99)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    t = tq[str(n - 1)]
    m, se = float(x.mean()), float(x.std(ddof=1) / np.sqrt(n))
    return dict(mean=m, se=se, lo90=m - t['0.95'] * se, hi90=m + t['0.95'] * se, lo95=m - t['0.975'] * se, hi95=m + t['0.975'] * se)


def tw(y):
    """mean over the 50 random episodes x 10 devices with the two-way interval of E9 (e9_sim.two_way)."""
    s = e9s.two_way(np.asarray(y, dtype=float))
    return {k: s[k] for k in ('mean', 'se', 'lo90', 'hi90', 'lo95', 'hi95', 'df_used', 'fallback', 'sd_episode', 'sd_device', 'sd_residual')}


def welch(a, b, t975):
    """difference of the means of two independent sets of devices, SE sqrt(s_a^2/n_a + s_b^2/n_b), 95 % interval with
    t(0.975, 9): 9 = min(n_a, n_b) - 1, the conservative choice (never more degrees of freedom than the smaller set
    has). Only for independent sets; arms on the same devices use the paired interval (st10)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    assert min(len(a), len(b)) - 1 == 9, 'the t quantile of the plan is that of 9 degrees of freedom'
    m = float(a.mean() - b.mean())
    se = float(np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b)))
    return dict(mean=m, se=se, lo95=m - t975 * se, hi95=m + t975 * se)


def fmt(s, d=2):
    if s is None:
        return 'n/a'
    if 'lo95' in s:
        return f"{s['mean']:+.{d}f} [{s['lo95']:+.{d}f}, {s['hi95']:+.{d}f}]"
    return f"{s['mean']:+.{d}f}"


def lvl(s, d=2):
    return 'n/a' if s is None else f"{s['mean']:.{d}f} [{s['lo95']:.{d}f}, {s['hi95']:.{d}f}]"


def cell(value, *src, note=None):
    """one cell of a table: its value (a number, a statistic or a text) and the source file(s) with the field."""
    out = dict(value=value, src=list(src))
    if note:
        out['note'] = note
    return out


# ------------------------------------------------------------------ definitions of the plan (tested by e36r_selftest.py)
def lcm_denominator(values, max_den=100000):
    """least common multiple of the denominators of the reduced fractions c / n that the values are (exact for
    float64 values of c / n with n <= max_den)."""
    v = np.asarray(values, dtype=float).ravel()
    v = np.unique(v[np.isfinite(v)])
    den = 1
    for x in v:
        q = Fraction(float(x)).limit_denominator(max_den).denominator
        den = den * q // math.gcd(den, q)
    return int(den)


def recover_sizes(acc_sess, acc_base, acc_novel, acc_all):
    """number of test queries per session (session 0 = base) from the per-device accuracies: n_s = least common
    denominator of acc_sess[..., s]; checked against acc_base, acc_novel and acc_all at every entry (in queries).
    Returns (sizes, check dict)."""
    K = acc_sess.shape[-1] - 1
    n = np.array([lcm_denominator(acc_sess[..., s]) for s in range(K + 1)], dtype=np.int64)
    nb, nn, na = lcm_denominator(acc_base), lcm_denominator(acc_novel), lcm_denominator(acc_all)
    w = n.astype(float)
    dev_base = float(np.nanmax(np.abs(acc_sess[..., 0] - acc_base)))
    dev_novel = float(np.nanmax(np.abs((acc_sess[..., 1:] * w[1:]).sum(-1) - acc_novel * w[1:].sum())))
    dev_all = float(np.nanmax(np.abs((acc_sess * w).sum(-1) - acc_all * w.sum())))
    # the denominators of acc_novel / acc_all divide the session totals (they are reduced fractions)
    ok = bool(dev_base < 1e-12 and dev_novel < 1e-6 and dev_all < 1e-6 and int(w[1:].sum()) % nn == 0 and int(w.sum()) % na == 0
              and int(n[0]) % nb == 0)
    return n, dict(ok=ok, sizes=[int(x) for x in n], base_vs_session0=dev_base, novel_identity_queries=dev_novel,
                   all_identity_queries=dev_all, denominators=dict(base=nb, novel=nn, all=na))


def groups_of(sess, w):
    """base, older novel (sessions 1 .. K-1, weighted by their test queries), newest (session K), novel, all-class
    from per-session accuracies [..., session] (the expressions of e371_sim.summarise)."""
    return s371.summarise(sess, w)


def hm(b, n):
    """harmonic mean of base and novel accuracy of one device (e2_rules.harmonic_mean)."""
    return 2 * b * n / (b + n)


def shapley(f, x_from, x_to):
    """exact additive decomposition of f(x_to) - f(x_from) into one part per factor: the mean over all orders of
    the change of f when that factor is switched (Shapley value). Elementwise on arrays."""
    k = len(x_from)
    parts = [0.0] * k
    orders = list(permutations(range(k)))
    for order in orders:
        cur = list(x_from)
        prev = f(*cur)
        for i in order:
            cur[i] = x_to[i]
            val = f(*cur)
            parts[i] = parts[i] + (val - prev)
            prev = val
    return [p / len(orders) for p in parts]


def hm3(w_older, w_newest):
    """HM as a function of base, older-novel and newest-session accuracy (novel = their query-weighted mean)."""
    return lambda b, o, e: hm(b, (w_older * o + w_newest * e) / (w_older + w_newest))


def older_into_newest(old_to_new, capture, n_base, n_older):
    """share of the queries of the older novel sessions predicted into the newest session, from the E2 metrics
    old_to_new (queries of sessions 0..K-1 into the newest) and capture (base queries into the newest)."""
    return (old_to_new * (n_base + n_older) - capture * n_base) / n_older


def rel_diff(d, ctrl_mean):
    """a difference (pp, statistic over the devices) relative to the control's own mean accuracy (%), in %."""
    return dict(mean=100 * d['mean'] / ctrl_mean, lo95=100 * d['lo95'] / ctrl_mean, hi95=100 * d['hi95'] / ctrl_mean,
                margin_pct=100.0 / ctrl_mean)


def worst(means, names):
    """smallest mean over the offsets, with its offset."""
    i = int(np.nanargmin(means))
    return dict(value=float(means[i]), offset=names[i])


def bilinear(A, G, H, g, h):
    """A[..., g index, h index, ...] (axes -3, -2 hold g and h, last axis sessions) at (g, h) by bilinear
    interpolation between the grid values (the randomized classifier of e371_sim.match_two)."""
    G, H = np.asarray(G, dtype=float), np.asarray(H, dtype=float)
    i = int(np.searchsorted(G, g) - 1)
    k = int(np.searchsorted(H, h) - 1)
    assert 0 <= i < len(G) - 1 and 0 <= k < len(H) - 1, 'pair outside the grid'
    a, b = (g - G[i]) / (G[i + 1] - G[i]), (h - H[k]) / (H[k + 1] - H[k])
    q = lambda ii, kk: A[..., ii, kk, :].astype(np.float64)
    return (1 - a) * (1 - b) * q(i, k) + a * (1 - b) * q(i + 1, k) + (1 - a) * b * q(i, k + 1) + a * b * q(i + 1, k + 1)


def slope_h(A, G, H, g, h):
    """derivative of the bilinear surface in h at (g, h) [per unit of h]: the difference between the two grid rows
    in h that bracket h, at g interpolated linearly."""
    G, H = np.asarray(G, dtype=float), np.asarray(H, dtype=float)
    i = int(np.searchsorted(G, g) - 1)
    k = int(np.searchsorted(H, h) - 1)
    a = (g - G[i]) / (G[i + 1] - G[i])
    row = lambda kk: (1 - a) * A[..., i, kk, :].astype(np.float64) + a * A[..., i + 1, kk, :].astype(np.float64)
    return (row(k + 1) - row(k)) / (H[k + 1] - H[k])


# ------------------------------------------------------------------ inputs and pins
def resolve(cfg, root):
    return {k: os.path.join(root, *v['path'].split('/')) for k, v in cfg['depends_on']['inputs'].items()}


def load_inputs(paths):
    F = {}
    for k, p in paths.items():
        if p.endswith('.npz'):
            F[k] = np.load(p, allow_pickle=False)
        else:
            with open(p, encoding='utf-8') as f:
                F[k] = json.load(f)
    return F


def check_pins(cfg, paths, real):
    dep = cfg['depends_on']
    problems = []
    for name, c in dep['configs'].items():
        got = e3sim.canonical_sha256(e3sim.load_json(os.path.join(EXP, *c['path'].split('/'))))
        if got != c['canonical_sha256']:
            problems.append(f'config {name}')
    code = {rel: e33sim.sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    problems += [f'code {k}' for k, v in dep['code_sha256_lf'].items() if code[k] != v]
    loaded = sorted({os.path.relpath(m.__file__, EXP).replace(os.sep, '/') for m in list(sys.modules.values())
                     if getattr(m, '__file__', None) and os.path.abspath(m.__file__).startswith(EXP + os.sep)})
    problems += [f'module not pinned {k}' for k in loaded if k not in dep['code_sha256_lf']]
    inputs = {}
    for k, p in paths.items():
        h = sha_file(p)
        inputs[k] = h
        if real and h != dep['inputs'][k]['sha256']:
            problems.append(f'input {k}')
        if not real and h == dep['inputs'][k]['sha256']:
            problems.append(f'input {k} is the real file (a code test must not use it)')
    return problems, code, inputs


# ------------------------------------------------------------------ regression: published numbers, bit for bit
def check(rows, name, ok, detail=''):
    rows.append(dict(name=name, ok=bool(ok), detail=detail))


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def e2_res(z):
    return {m: z[m] for m in list(er.es.METRICS) + ['acc_sess']}


def regression(F, cfg, cfg2, cfg3, cfg36, cfg372, sizes):
    rows = []
    # E2: Q1 tests (IND) and the G0 number after the last write, and the reallocation per session (CIFAR-100)
    for ds, jk, path in (('cifar100', 'e2_cifar100_json', ('verdicts',)), ('mini_imagenet', 'e2_mini_imagenet_json', ('numbers',))):
        z = F[f'e2_{ds}_npz']
        m = meta_of(z)
        names, dn = list(m['policies']), list(m['dt_names'])
        K = len(m['write_days']) - 1
        J = F[jk]
        for p in path:
            J = J[p]
        q1 = er.q1(e2_res(z), names, cfg2, K, dn, 'IND')
        check(rows, f'E2 {ds}: the 28 Q1 tests (S2 - Hs, IND) after the last write', same(e3sim.jsonable(q1['tests']), J['IND']['Q1']['tests']))
        rm_s = er.es.READ_MODELS.index('SAME')
        j_dec = dn.index('1 h')
        d = (z['acc_base'][:, rm_s, names.index('H'), K, j_dec] - z['acc_base'][:, rm_s, names.index('S1'), K, j_dec]) * 100
        g0 = er.paired(d, cfg2)
        if 'G0_recomputed' in J:
            check(rows, f'E2 {ds}: G0 (H - S1 base accuracy at 1 h)', all(g0[k] == J['G0_recomputed'][k] for k in ('mean', 'se', 'lo95', 'hi95')))
        if 'reallocation' in J:
            ra = e3sim.jsonable(er.reallocation(e2_res(z), names, cfg2, K, j_dec))
            exact = all(same(ra[k], J['reallocation'][k]) for k in ra if k != 'trend_slope')
            # trend_slope comes from np.polyfit (LAPACK of the machine): compared to 1e-12
            slope = all(abs(ra['trend_slope'][k] - J['reallocation']['trend_slope'][k]) < 1e-12 for k in ('mean', 'se', 'lo95', 'hi95'))
            check(rows, f'E2 {ds}: S1 - H per session (reallocation; the polyfit trend to 1e-12)', exact and slope)
        qs = z['q_sessions'].astype(int)
        check(rows, f'E2 {ds}: test queries per session (q_sessions) equal the sizes recovered from the E3.6 arrays',
              [int(x) for x in np.bincount(qs)] == sizes[ds])
    # E3.6 and E3.5: the summaries are reproduced by the unchanged E3.6 code from the arrays
    keys36 = list(e3s.METRICS) + ['acc_sess', 'clock_gain_error', 'acc_nodrift', 'n_clipped']
    dn36 = cfg36['common']['eval_offset_names']
    for ds in ('cifar100', 'mini_imagenet'):
        z, J = F[f'e36_{ds}_npz'], F[f'e36_{ds}_json']
        bad = []
        for rid, run in J['runs'].items():
            res = {k: z[f'{rid}_{k}'] for k in keys36}
            d = e3sim.jsonable(e36sim.describe(res, cfg36, cfg3, dn36))
            if not all(same(d[k], run[k]) for k in d):
                bad.append(rid)
        check(rows, f'E3.6 {ds}: every run of the summary from the arrays (e36_simulation.describe)', not bad, ', '.join(bad))
    z, J = F['e35_cifar100_npz'], F['e35_cifar100_json']
    bad = []
    for sid, srec in J['settings'].items():
        res = {k: z[f'{sid}_{k}'] for k in keys36}
        d = e3sim.jsonable(e36sim.describe(res, cfg36, cfg3, dn36))
        if not all(same(d[k], srec[k]) for k in d):
            bad.append(sid)
    check(rows, 'E3.5: every setting of the summary from the arrays (e36_simulation.describe)', not bad, ', '.join(bad))
    # E3.4: the level means at 1 h of the decision files
    for ds in ('cub200', 'imagenet'):
        z, J = F[f'e34_{ds}_npz'], F[f'e34_{ds}_json']
        m = meta_of(z)
        pols, dn = list(m['policies']), list(m['dt_names'])
        j = dn.index('1 h')
        bad = []
        for rec in J['results']['records']:
            pre = f"{rec['representation']}_{rec['device_model']}_plain_"
            got = dict(base_1h={p: float(np.mean(z[pre + 'acc_base'][:, 0, pols.index(p), j]) * 100) for p in pols},
                       novel_1h={p: float(np.mean(z[pre + 'acc_novel'][:, 0, pols.index(p), j]) * 100) for p in pols},
                       all_1h={p: float(np.mean(z[pre + 'acc_all'][:, 0, pols.index(p), j]) * 100) for p in pols},
                       newest_1h={p: float(np.mean(z[pre + 'acc_sess'][:, 0, pols.index(p), j, -1]) * 100) for p in pols})
            if not all(same(got[k], rec[k]) for k in got):
                bad.append(pre)
        check(rows, f'E3.4 {ds}: base, novel, all-class and newest-session means at 1 h of the decision file', not bad, ', '.join(bad))
    # E9: levels at 1 h and software with the two-way interval
    for ds in ('cifar100', 'mini_imagenet'):
        z, J = F[f'e9_{ds}_npz'], F[f'e9_{ds}_json']
        m = meta_of(z)
        POL = list(m['policies'])
        j = list(m['dt_names']).index('1 h')
        bad = []
        for sid, srec in J['settings'].items():
            pre = f'{sid}_'

            def y9(p, mm):
                a = z[pre + 'acc_sess'][:, :, IND, POL.index(p), j, -1] if mm == 'newest' else z[pre + mm][:, :, IND, POL.index(p), j]
                return np.asarray(a) * 100                                    # e9_simulation.pp
            lv = {p: {mm: e9s.two_way(y9(p, mm)[1:], y9(p, mm)[0]) for mm in ('acc_all', 'acc_base', 'acc_novel', 'newest')}
                  for p in srec['levels_1h_IND_pct']}
            sw = {k: e9s.two_way((np.asarray(z[pre + 'acc_nodrift'][:, :, i]) * 100)[1:], (np.asarray(z[pre + 'acc_nodrift'][:, :, i]) * 100)[0])
                  for i, k in enumerate(('base', 'novel', 'all'))}
            if not (same(e3sim.jsonable(lv), srec['levels_1h_IND_pct']) and same(e3sim.jsonable(sw), srec['software_pct'])):
                bad.append(sid)
        check(rows, f'E9 {ds}: levels at 1 h and software (two-way intervals) of the summary', not bad, ', '.join(bad))
    # E5.1: newest session against the control, and the link to E3.6 (same devices and draws)
    for ds in ('cifar100', 'mini_imagenet'):
        z, J = F[f'e51_{ds}_npz'], F[f'e51_{ds}_json']
        m = meta_of(z)
        R = list(m['rows'])
        j = list(m['dt_names']).index('1 h')
        bad = []
        for sid, srec in J['settings'].items():
            v = lambda row, mm: z[f'{sid}_{mm}'][:, R.index(row), :, j] * 100
            for row, rrec in srec['rows'].items():
                if row.startswith('control/'):
                    continue
                ctrl = 'control/' + ('S2' if row.endswith('global') else row.split('/')[1])
                d = v(row, 'newest') - v(ctrl, 'newest')
                st_w = {k: round(float(er.paired(d.mean(1), cfg3)[k]), 4) for k in ('mean', 'se', 'lo95', 'hi95')}
                st_l = {k: round(float(er.paired(d[:, -1], cfg3)[k]), 4) for k in ('mean', 'se', 'lo95', 'hi95')}
                if not (same(st_w, rrec['newest_minus_control']['writes']) and same(st_l, rrec['newest_minus_control']['last'])):
                    bad.append(f'{sid} {row}')
        check(rows, f'E5.1 {ds}: newest session minus control (writes 2-9 and last) of the summary', not bad, ', '.join(bad))
        z36 = F[f'e36_{ds}_npz']
        P36 = list(meta_of(z36)['policies'])
        link = True
        for row, pol in (('none/S2', 'S2'), ('control/S2', 'Hs'), ('none/CNd', 'CNd'), ('control/CNd', 'HCNd'), ('full/global', 'F')):
            a = z['CL2N_PCMLike_newest'][:, R.index(row), -1, :]
            b = z36['T_CL2N_PCMLike_acc_sess'][:, IND, P36.index(pol), :, -1]
            c = z['CL2N_PCMLike_acc_all'][:, R.index(row), -1, :]
            e = z36['T_CL2N_PCMLike_acc_all'][:, IND, P36.index(pol), :]
            link = link and np.array_equal(a, b) and np.array_equal(c, e)
        check(rows, f'E5.1 {ds}: S2, CNd, their controls and full/global (= F) after the 9th write equal E3.6 run T (same devices and draws)', link)
    # software references of E7 against the software accuracy of E3.6 and E9
    for ds in ('cifar100', 'mini_imagenet'):
        sw = F[f'e7s_{ds}_cec_json']['blocks']['std_CL2N_PCMLike']['software']
        a36 = F[f'e36_{ds}_npz']['T_CL2N_PCMLike_acc_nodrift']
        ok = bool(np.all(a36 == a36[0]) and all(abs(sw[k] - a36[0, i]) < 1e-12 for i, k in enumerate(('acc_base', 'acc_novel', 'acc_all'))))
        check(rows, f'E7 {ds}: software base, novel, all-class of the standard split equal E3.6 (to 1e-12)', ok)
        sw_e = F[f'e7e_{ds}_cec_json']['blocks']['std_CL2N_PCMLike']['software_mean_over_episodes']
        a9 = F[f'e9_{ds}_npz']['CL2N_PCMLike_acc_nodrift']
        # E7 computes the software accuracy with the written (clipped) class vectors, E9 without clipping: they may differ
        # only in episodes where E9 clipped a weight; in the one such episode (miniImageNet) the novel mean is identical and
        # base and all-class differ by about 1e-5, so I require the novel mean identical and base and all-class within 1e-4
        n_ep_clip = int((F[f'e9_{ds}_npz']['CL2N_PCMLike_n_clipped'][1:, 0] > 0).sum())
        tol = 1e-12 if n_ep_clip == 0 else 1e-4
        diffs = [abs(sw_e[k] - a9[1:, 0, i].mean()) for i, k in enumerate(('acc_base', 'acc_novel', 'acc_all'))]
        cfg7 = e3sim.load_json(os.path.join(EXP, *cfg['depends_on']['configs']['e7']['path'].split('/')))
        m9 = meta_of(F[f'e9_{ds}_npz'])
        same_eps = (list(cfg7['parts']['E']['episodes']) == list(range(1, int(m9['n_episodes']) + 1)) and a9.shape[0] == int(m9['n_episodes']) + 1)
        ok = bool(np.all(a9 == a9[:, :1]) and diffs[0] < tol and diffs[1] < 1e-12 and diffs[2] < tol and same_eps)
        check(rows, f'E7 {ds}: E7 part E holds the episodes 1-{m9["n_episodes"]} of E9, and its software means equal those of E9 ({n_ep_clip} episodes with a '
                    f'clipped weight; novel identical, base and all-class within {tol:g}; largest difference {max(diffs):.2e})', ok)
    # E7.1: the within-session spread and the destinations of the wrong newest-session queries
    for fs_ in cfg['items']['R2Q3d']['feature_sets']:
        z, J = F[f'e71s_{fs_}_npz'], F[f'e71s_{fs_}_json']
        bad = []
        for st in cfg['items']['R2Q3d']['settings']:
            pre = f'model_{st}_'
            dg = J['blocks'][f'model_{st}']['diagnostics']
            got = dict(spread_percent={s: (z[pre + 'spread'][:, i].mean(0) * 100).tolist() for i, s in enumerate(('S', 'H'))},
                       spread0_percent={s: (z[pre + 'spread0'][:, i].mean(0) * 100).tolist() for i, s in enumerate(('S', 'H'))},
                       errors_percent={g: {s: (z[pre + 'errors'][:, i, gi].mean(0) * 100).tolist() for i, s in enumerate(('S', 'H'))}
                                       for gi, g in enumerate(('score', 'colscore', 'score0', 'colscore0'))})
            if not all(same(got[k], dg[k]) for k in got):
                bad.append(st)
        check(rows, f'E7.1 {fs_}: spread, spread0 and errors of the summary', not bad, ', '.join(bad))
    # E3.7.2: trajectories (2 decimals as stored) and the per-session table (bit for bit)
    w = np.asarray(sizes['cifar100'], dtype=float)
    PE = cfg372['parts']['E']
    hold = [i for i, e in enumerate(PE['episodes']) if e in PE['held_out_episodes']]
    for part, feats in (('A', ('cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil')), ('E', ('cifar100_cec', 'mini_imagenet_cec'))):
        for fs_ in feats:
            z, J = F[f'e372{part.lower()}_{fs_}_npz'], F[f'e372{part.lower()}_{fs_}_json']
            bad = []
            for v, rec in J['results'].items():
                if 'trajectories' not in rec:
                    continue
                for k, T in rec['trajectories'].items():
                    arr = z[k].astype(np.float64)
                    if v == 'episodes_held_out':
                        arr = arr[hold]
                    S = {mm: x * 100.0 for mm, x in s371.summarise(arr, w).items()}
                    # the summary rounded float64 values to 2 decimals; the arrays were saved as float32, so the unrounded
                    # recomputation must lie within the rounding (0.005 pp) plus the float32 storage error (1e-4 pp)
                    for mm in T:
                        got = S[mm].reshape(-1, S[mm].shape[-1]).mean(0)
                        if any((x is None) != bool(np.isnan(y)) or (x is not None and abs(y - x) > 0.005 + 1e-4) for x, y in zip(T[mm], got)):
                            bad.append(f'{v}/{k}/{mm}')
            check(rows, f'E3.7.2 {part} {fs_}: trajectories of the summary (within the 2-decimal rounding of the summary and the float32 storage)', not bad, ', '.join(bad[:6]))
    J = F['e372_per_session_json']
    t95 = cfg3['rules']['t_quantiles_df9']['0.975']
    bad = []
    for key, rec in J.items():
        part, rest = key.split('_', 1)
        fs_, v = rest.rsplit('_', 2)[0], '_'.join(rest.rsplit('_', 2)[1:])
        z = F[f'e372{part.lower()}_{fs_}_npz']
        stat = ((lambda y: {k: float(er.paired(y, cfg3)[k]) for k in ('mean', 'lo95', 'hi95')}) if part == 'A'
                else (lambda y: {k: float(e9s.two_way(y)[k]) for k in ('mean', 'lo95', 'hi95')}))
        d = (z[v].astype(np.float64) - z['S1'].astype(np.float64)) * 100.0
        K = d.shape[-1] - 1
        for j, r in enumerate(rec['by_offset']):
            if not same([stat(d[..., j, k]) for k in range(1, K + 1)], r['sessions']):
                bad.append(f'{key} {r["offset"]}')
    check(rows, 'E3.7.2: per-session table (S2 with a table of pairs minus S1) of E372_per_session.json', not bad, ', '.join(bad[:6]))
    # E4 part C: the read counts of the clock agree with the calibration counts of E2
    J = F['e4c_json']['datasets']
    ok = True
    for ds in ('cifar100', 'mini_imagenet'):
        c = J[ds]
        counts = meta_of(F[f'e2_{ds}_npz'])['counts']['S2r1.2_p0']
        ok = ok and c['reads_total'] == sum(c['reads_per_session']) == sum(counts) and c['reads_per_session'] == counts
        ok = ok and c['array_reads_per_weight'] == c['reads_total'] * c['per_eval_array_reads'] and c['array_reads_one_read'] == c['reads_total']
    check(rows, 'E4 part C: clock reads per session equal the E2 calibration counts of S2r1.2_p0; array reads = reads x rows', ok)
    # the Welch comparisons of item E37 need disjoint device sets; the episode one also the same episodes in both files
    sA, s1A = meta_of(F['e372a_cifar100_cec_npz'])['seeds'], meta_of(F['e371a_cifar100_cec_npz'])['seeds']
    sE, m1E = meta_of(F['e372e_cifar100_cec_npz'])['seeds'], meta_of(F['e371e_cifar100_cec_npz'])
    ok = (not set(sA) & set(s1A) and not set(sE) & set(m1E['seeds']) and len(sA) == len(s1A) == len(sE) == len(m1E['seeds']) == 10
          and list(m1E['episodes']) == list(cfg372['parts']['E']['episodes']) and F['e372e_cifar100_cec_npz']['S1'].shape[0] == len(cfg372['parts']['E']['episodes']))
    check(rows, f"E3.7.1 / E3.7.2 (CIFAR-100, CEC): devices {sA[0]}-{sA[-1]} and {s1A[0]}-{s1A[-1]} are disjoint sets of 10 (part A and part E), and part E of both "
                f"holds the same {len(m1E['episodes'])} episodes (E3.7.1 meta = e372_config.json parts.E.episodes)", ok)
    return rows


# ------------------------------------------------------------------ numbers of the working notes, printed precision
def known_numbers(F, cfg, cfg2, cfg3, sizes):
    KN = cfg['known_numbers']
    out = []

    def cmp(name, known, got, dec):
        g = None if got is None else round(float(got), dec)
        out.append(dict(name=name, known=known, recomputed=g, match=bool(g is not None and abs(g - known) < 0.5 * 10 ** (-dec) + 1e-9)))

    # Z5: per-write numbers of the working notes (E2, seeds 0-9, 1 h, IND)
    for ds in ('cifar100', 'mini_imagenet'):
        z = F[f'e2_{ds}_npz']
        m = meta_of(z)
        names, dn = list(m['policies']), list(m['dt_names'])
        j = dn.index('1 h')
        res = e2_res(z)
        for k in range(1, 9):
            b = st10((z['acc_base'][:, IND, names.index('H'), k, j] - z['acc_base'][:, IND, names.index('S1'), k, j]) * 100, cfg2)
            nw = st10((z['acc_sess'][:, IND, names.index('S2'), k, j, k] - z['acc_sess'][:, IND, names.index('Hs'), k, j, k]) * 100, cfg2)
            cmp(f'Z5 {ds} write {k + 1}: H - S1 base', KN['Z5'][ds]['bias'][k - 1], b['mean'], 2)
            cmp(f'Z5 {ds} write {k + 1}: S2 - Hs newest', KN['Z5'][ds]['newest'][k - 1], nw['mean'], 2)
            if ds == 'mini_imagenet' and k == 7:
                cmp('Z5 mini_imagenet write 8: S2 - Hs newest, lower 95 %', KN['Z5'][ds]['write8_ci95'][0], nw['lo95'], 2)
                cmp('Z5 mini_imagenet write 8: S2 - Hs newest, upper 95 %', KN['Z5'][ds]['write8_ci95'][1], nw['hi95'], 2)
        patt = ''
        for k in range(1, 9):
            tests = er.equivalence_block(res, names, cfg2, 'S2', 'Hs', list(cfg2['rules']['Q1']['metrics']), 'IND', k, dn)
            patt += 'Y' if all(t['equivalent'] for t in tests) else 'n'
        out.append(dict(name=f'Z5 {ds}: all 28 tests inside after writes 2..9', known=KN['Z5'][ds]['all28'], recomputed=patt, match=patt == KN['Z5'][ds]['all28']))
    # R1-Q3d: the table and text of the revision plan (CIFAR-100 and miniImageNet: E2 seeds 0-9; CUB-200, ImageNet: E3.4)
    kh = KN['R1Q3d']
    for ds in ('cifar100', 'mini_imagenet', 'cub200', 'imagenet'):
        if ds in ('cifar100', 'mini_imagenet'):
            z = F[f'e2_{ds}_npz']
            m = meta_of(z)
            names = list(m['policies'])
            j = list(m['dt_names']).index('1 h')
            K = len(m['write_days']) - 1
            A = lambda key, p: z[key][:, IND, names.index(p), K, j]
            S = lambda p: z['acc_sess'][:, IND, names.index(p), K, j, :K + 1]
            oc = lambda p: (z['old_to_new'][:, IND, names.index(p), K, j], z['capture'][:, IND, names.index(p), K, j])
        else:
            z = F[f'e34_{ds}_npz']
            m = meta_of(z)
            names = list(m['policies'])
            j = list(m['dt_names']).index('1 h')
            pre = 'CL2N_PCMLike_plain_'
            A = lambda key, p: z[pre + key][:, IND, names.index(p), j]
            S = lambda p: z[pre + 'acc_sess'][:, IND, names.index(p), j, :]
            oc = lambda p: (z[pre + 'old_to_new'][:, IND, names.index(p), j], z[pre + 'capture'][:, IND, names.index(p), j])
        w = np.asarray(sizes[ds], dtype=float)
        K = len(w) - 1
        g = {p: groups_of(S(p), w) for p in ('S1', 'H')}
        plain_older = {p: S(p)[:, 1:K].mean(1) for p in ('S1', 'H')}
        hm_ = {p: hm(A('acc_base', p) * 100, A('acc_novel', p) * 100) for p in ('S1', 'H')}
        rec = kh['table'][ds]
        cmp(f'R1Q3d {ds}: S1 - H base', rec['base'], ((A('acc_base', 'S1') - A('acc_base', 'H')) * 100).mean(), 2)
        cmp(f'R1Q3d {ds}: S1 - H novel', rec['novel'], ((A('acc_novel', 'S1') - A('acc_novel', 'H')) * 100).mean(), 2)
        cmp(f'R1Q3d {ds}: S1 - H newest', rec['newest'], ((g['S1']['newest'] - g['H']['newest']) * 100).mean(), 2)
        cmp(f'R1Q3d {ds}: S1 - H older novel (query-weighted)', rec['older'], ((g['S1']['older'] - g['H']['older']) * 100).mean(), 2)
        cmp(f'R1Q3d {ds}: S1 - H older novel (plain mean over sessions)', rec['older'], ((plain_older['S1'] - plain_older['H']) * 100).mean(), 2)
        cmp(f'R1Q3d {ds}: S1 - H HM (mean of the per-device HM)', rec['HM'], (hm_['S1'] - hm_['H']).mean(), 2)
        bm = {p: A('acc_base', p).mean() * 100 for p in ('S1', 'H')}
        nm = {p: A('acc_novel', p).mean() * 100 for p in ('S1', 'H')}
        cmp(f'R1Q3d {ds}: S1 - H HM (HM of the mean accuracies)', rec['HM'], hm(bm['S1'], nm['S1']) - hm(bm['H'], nm['H']), 2)
        if ds in kh['older_into_newest']:
            n_o = w[1:K].sum()
            x = {p: older_into_newest(*oc(p), w[0], n_o) * 100 for p in ('S1', 'H')}
            cmp(f'R1Q3d {ds}: share of older-novel queries predicted into the newest session, S1', kh['older_into_newest'][ds], x['S1'].mean(), 1)
        if ds in kh['sensitivity']:
            b, n = bm['H'], nm['H']
            for key, val in kh['sensitivity'][ds].items():
                got = 2 * n * n / (b + n) ** 2 if key == 'dHM_dbase' else 2 * b * b / (b + n) ** 2
                cmp(f'R1Q3d {ds}: {key} at the means of H', val, got, 3)
        if ds in kh['levels_H']:
            cmp(f'R1Q3d {ds}: base accuracy of H', kh['levels_H'][ds]['base'], bm['H'], 1)
            cmp(f'R1Q3d {ds}: novel accuracy of H', kh['levels_H'][ds]['novel'], nm['H'], 1)
        if ds in kh['exact_two_factor']:
            f2 = lambda b_, n_: hm(b_, n_)
            qb, qn = shapley(f2, [A('acc_base', 'H') * 100, A('acc_novel', 'H') * 100], [A('acc_base', 'S1') * 100, A('acc_novel', 'S1') * 100])
            cmp(f'R1Q3d {ds}: HM change from the base (Shapley per device, mean: definitions.shapley2)', kh['exact_two_factor'][ds]['base'], qb.mean(), 2)
            cmp(f'R1Q3d {ds}: HM change from the novel classes (Shapley per device, mean: definitions.shapley2)', kh['exact_two_factor'][ds]['novel'], qn.mean(), 2)
            pb, pn = shapley(f2, [bm['H'], nm['H']], [bm['S1'], nm['S1']])
            cmp(f'R1Q3d {ds}: HM change from the base (Shapley of the means)', kh['exact_two_factor'][ds]['base'], pb, 2)
            cmp(f'R1Q3d {ds}: HM change from the novel classes (Shapley of the means)', kh['exact_two_factor'][ds]['novel'], pn, 2)
            cmp(f'R1Q3d {ds}: HM change from the base (base first)', kh['exact_two_factor'][ds]['base'], hm(bm['S1'], nm['H']) - hm(bm['H'], nm['H']), 2)
            cmp(f'R1Q3d {ds}: HM change from the novel classes (base first)', kh['exact_two_factor'][ds]['novel'], hm(bm['S1'], nm['S1']) - hm(bm['S1'], nm['H']), 2)
            cmp(f'R1Q3d {ds}: HM change from the base (novel first)', kh['exact_two_factor'][ds]['base'], hm(bm['S1'], nm['S1']) - hm(bm['H'], nm['S1']), 2)
            cmp(f'R1Q3d {ds}: HM change from the novel classes (novel first)', kh['exact_two_factor'][ds]['novel'], hm(bm['H'], nm['S1']) - hm(bm['H'], nm['H']), 2)
            b, n = bm['H'], nm['H']
            cmp(f'R1Q3d {ds}: linear HM change from the base', kh['linear'][ds]['base'], 2 * n * n / (b + n) ** 2 * (bm['S1'] - bm['H']), 2)
            cmp(f'R1Q3d {ds}: linear HM change from the novel classes', kh['linear'][ds]['novel'], 2 * b * b / (b + n) ** 2 * (nm['S1'] - nm['H']), 2)
    # E3.5: the numbers of its post-run review (CL2N + PCMLike unless stated)
    ke = KN['E35']
    z = F['e35_cifar100_npz']
    m = meta_of(z)
    P = list(m['policies'])
    j = list(m['dt_names']).index('1 h')
    A = lambda st, key, p: z[f'{st}_{key}'][:, IND, P.index(p), j]
    cmp('E35 CL2N_PCMLike: S1 - H all-class at 1 h', ke['S1_minus_H_all'], ((A('CL2N_PCMLike', 'acc_all', 'S1') - A('CL2N_PCMLike', 'acc_all', 'H')) * 100).mean(), 2)
    for p, val in ke['HM'].items():
        b, n = A('CL2N_PCMLike', 'acc_base', p) * 100, A('CL2N_PCMLike', 'acc_novel', p) * 100
        cmp(f'E35 CL2N_PCMLike: HM of {p} (mean of the per-device HM)', val, hm(b, n).mean(), 1)
        cmp(f'E35 CL2N_PCMLike: HM of {p} (HM of the mean accuracies)', val, hm(b.mean(), n.mean()), 1)
    for st, val in ke['newest_S2_minus_Hs'].items():
        d = (z[f'{st}_acc_sess'][:, IND, P.index('S2'), j, -1] - z[f'{st}_acc_sess'][:, IND, P.index('Hs'), j, -1]) * 100
        cmp(f'E35 {st}: S2 - Hs newest at 1 h', val, d.mean(), 2)
    z = F['e71s_cifar100_cfscil_npz']
    j71 = list(meta_of(z)['dt_names']).index('1 h')
    cand = []
    for gi, gname in enumerate(('score', 'colscore', 'score0', 'colscore0')):
        for si, s in enumerate(('S', 'H')):
            v = float(z['model_CL2N_PCMLike_errors'][:, si, gi, j71, 0].mean() * 100)
            if round(v, 1) == ke['novel_to_base_pct']:
                cand.append(f'{gname} {s} {v:.2f}')
    out.append(dict(name=('E35: 84.8 % of novel queries into base classes (not in the E3.5 files; E7.1, C-FSCIL features, 1 h: newest-session queries that are '
                          'wrong and predicted into a base class, in % of all newest-session queries)'),
                    known=ke['novel_to_base_pct'], recomputed='; '.join(cand) if cand else None, match=bool(cand)))
    # E3.7.2: the 7-day deviation
    k7 = KN['E37']
    t = F['e372_per_session_json']
    a = t['A_cifar100_cec_standard_table']['by_offset'][-1]['sessions'][-1]
    e = t['E_cifar100_cec_standard_table']['by_offset'][-1]['sessions'][-1]
    cmp('E37 A cifar100_cec: table minus S1, newest at 7 days', k7['A_7days'][0], a['mean'], 2)
    cmp('E37 A cifar100_cec: lower 95 %', k7['A_7days'][1], a['lo95'], 2)
    cmp('E37 A cifar100_cec: upper 95 %', k7['A_7days'][2], a['hi95'], 2)
    cmp('E37 E cifar100_cec: table minus S1, newest at 7 days', k7['E_7days'], e['mean'], 2)
    return out


# ------------------------------------------------------------------ the items
def item_z5(F, cfg, cfg2, sizes):
    P = cfg['items']['Z5']
    out, T = {}, ['[Z5] per-write table at 1 h; IND; seeds 0-9 (E2, every write evaluated); newest session also on seeds 10-19 (E5.1)',
                   '  write | H - S1 base [95 %] | S2 - Hs newest [95 %] | tests inside +-1 pp (of 28) | S2 - Hs newest, seeds 10-19 [95 %]']
    for ds in P['datasets']:
        z, z51 = F[f'e2_{ds}_npz'], F[f'e51_{ds}_npz']
        m, m51 = meta_of(z), meta_of(z51)
        names, dn, rows51 = list(m['policies']), list(m['dt_names']), list(m51['rows'])
        j = dn.index(P['offset'])
        j51 = list(m51['dt_names']).index(P['offset'])
        res = e2_res(z)
        K = len(m['write_days']) - 1
        rows, bias_ps, newest_ps = [], [], []
        for k in range(1, K + 1):
            db = (z['acc_base'][:, IND, names.index('H'), k, j] - z['acc_base'][:, IND, names.index('S1'), k, j]) * 100
            dnw = (z['acc_sess'][:, IND, names.index('S2'), k, j, k] - z['acc_sess'][:, IND, names.index('Hs'), k, j, k]) * 100
            tests = er.equivalence_block(res, names, cfg2, 'S2', 'Hs', P['test_metrics'], 'IND', k, dn)
            A51 = z51[f"{P['e51_setting']}_newest"]
            d51 = (A51[:, rows51.index('none/S2'), k - 1, j51] - A51[:, rows51.index('control/S2'), k - 1, j51]) * 100
            bias_ps.append(db)
            newest_ps.append(dnw)
            rows.append(dict(write=k + 1,
                             bias_H_minus_S1_base=cell(st10(db, cfg2), f"{cfg['depends_on']['inputs'][f'e2_{ds}_npz']['path']}:acc_base"),
                             newest_S2_minus_Hs=cell(st10(dnw, cfg2), f"{cfg['depends_on']['inputs'][f'e2_{ds}_npz']['path']}:acc_sess"),
                             tests_inside_margin=cell(int(sum(t['equivalent'] for t in tests)), f"{cfg['depends_on']['inputs'][f'e2_{ds}_npz']['path']}:acc_base, acc_novel, capture, to_younger"),
                             failing_tests=[f"{t['metric']} {t['offset']}" for t in tests if not t['equivalent']],
                             newest_S2_minus_Hs_seeds_10_19=cell(st10(d51, cfg2), f"{cfg['depends_on']['inputs'][f'e51_{ds}_npz']['path']}:{P['e51_setting']}_newest rows none/S2 - control/S2")))
        bm = [r['bias_H_minus_S1_base']['value']['mean'] for r in rows]
        summ = dict(bias_min=min(bm), bias_max=max(bm), write_of_bias_max=int(rows[int(np.argmax(bm))]['write']),
                    rank_of_the_decision_write=int(1 + sum(x > bm[-1] for x in bm)),
                    writes_with_all_28_inside=int(sum(r['tests_inside_margin']['value'] == 28 for r in rows)),
                    bias_mean_over_writes=float(np.mean(bias_ps)), newest_mean_over_writes=float(np.mean(newest_ps)),
                    note='means over the writes 2-9 of the per-device values: 8 points of one split, not replicates, so no interval (comparisons.no_interval)')
        out[ds] = dict(rows=rows, summary=summ)
        T.append(f'  {ds}:')
        for r in rows:
            T.append(f"    {r['write']} | {fmt(r['bias_H_minus_S1_base']['value'])} | {fmt(r['newest_S2_minus_Hs']['value'])} | "
                     f"{r['tests_inside_margin']['value']} | {fmt(r['newest_S2_minus_Hs_seeds_10_19']['value'])}")
        T.append(f"    bias from {summ['bias_min']:.2f} to {summ['bias_max']:.2f} pp (largest after write {summ['write_of_bias_max']}; the decision write 9 ranks "
                 f"{summ['rank_of_the_decision_write']} of 8); mean over the writes {summ['bias_mean_over_writes']:+.2f} pp (no interval); "
                 f"all 28 inside after {summ['writes_with_all_28_inside']} of 8 writes; newest, mean over the writes {summ['newest_mean_over_writes']:+.2f} pp (no interval)")
    return out, T


def series_std(F, ds, pol, j, w):
    z = F[f'e36_{ds}_npz']
    P = list(meta_of(z)['policies'])
    pre = 'T_CL2N_PCMLike_'
    pi = P.index(pol)
    g = groups_of(z[pre + 'acc_sess'][:, IND, pi, j, :], w)
    g['base'] = z[pre + 'acc_base'][:, IND, pi, j]
    g['novel'] = z[pre + 'acc_novel'][:, IND, pi, j]
    g['all'] = z[pre + 'acc_all'][:, IND, pi, j]
    return {k: v * 100 for k, v in g.items()}


def series_ep(F, ds, pol, j, w):
    z = F[f'e9_{ds}_npz']
    P = list(meta_of(z)['policies'])
    pre = 'CL2N_PCMLike_'
    pi = P.index(pol)
    g = groups_of(z[pre + 'acc_sess'][1:, :, IND, pi, j, :], w)
    g['base'] = z[pre + 'acc_base'][1:, :, IND, pi, j]
    g['novel'] = z[pre + 'acc_novel'][1:, :, IND, pi, j]
    g['all'] = z[pre + 'acc_all'][1:, :, IND, pi, j]
    return {k: v * 100 for k, v in g.items()}


def item_z12(F, cfg, cfg3, sizes):
    P = cfg['items']['Z12']
    inp = cfg['depends_on']['inputs']
    out, T = {}, ['[Z12] base / older novel / newest at 1 h after the last write, CL2N + PCMLike, IND, with software and F as common references',
                   '  policy | base | older novel | newest | all-class (level [95 %]; then minus software, minus F, pp)']
    keys = ('base', 'older', 'newest', 'all', 'novel')
    for ds in P['datasets']:
        w = np.asarray(sizes[ds], dtype=float)
        dn = list(meta_of(F[f'e36_{ds}_npz'])['dt_names'])
        j = dn.index(P['offset'])
        sw = F[f'e7s_{ds}_cec_json']['blocks']['std_CL2N_PCMLike']['software']
        swv = dict(base=sw['acc_base'] * 100, older=sw['old_novel'] * 100, newest=sw['newest'] * 100, all=sw['acc_all'] * 100, novel=sw['acc_novel'] * 100)
        src_sw = f"{inp[f'e7s_{ds}_cec_json']['path']}:blocks.std_CL2N_PCMLike.software"
        Fs = series_std(F, ds, 'F', j, w)
        std = dict(software=cell(swv, src_sw))
        for pol in P['policies']:
            x = series_std(F, ds, pol, j, w)
            std[pol] = cell({k: dict(level=st10(x[k], cfg3), minus_software=st10(x[k] - swv[k], cfg3),
                                     minus_F=None if pol == 'F' else st10(x[k] - Fs[k], cfg3)) for k in keys},
                            f"{inp[f'e36_{ds}_npz']['path']}:T_CL2N_PCMLike_*")
        # episodes (E9): software base / novel / all per episode; older / newest software only as means (E7 part E)
        z9 = F[f'e9_{ds}_npz']
        dn9 = list(meta_of(z9)['dt_names'])
        j9 = dn9.index(P['offset'])
        sw9 = z9['CL2N_PCMLike_acc_nodrift'][1:] * 100
        swe = F[f'e7e_{ds}_cec_json']['blocks']['std_CL2N_PCMLike']['software_mean_over_episodes']
        sw_ep = dict(base=sw9[..., 0], novel=sw9[..., 1], all=sw9[..., 2])
        sw_mean = dict(base=float(sw9[..., 0].mean()), novel=float(sw9[..., 1].mean()), all=float(sw9[..., 2].mean()),
                       older=swe['old_novel'] * 100, newest=swe['newest'] * 100)
        Fe = series_ep(F, ds, 'F', j9, w)
        ep = dict(software=cell(sw_mean, f"{inp[f'e9_{ds}_npz']['path']}:CL2N_PCMLike_acc_nodrift (episodes 1-50)",
                                f"{inp[f'e7e_{ds}_cec_json']['path']}:blocks.std_CL2N_PCMLike.software_mean_over_episodes (older, newest)"))
        for pol in P['policies']:
            x = series_ep(F, ds, pol, j9, w)
            d = {}
            for k in keys:
                ms = tw(x[k] - sw_ep[k]) if k in sw_ep else dict(mean=float(x[k].mean() - sw_mean[k]))
                d[k] = dict(level=tw(x[k]), minus_software=ms, minus_F=None if pol == 'F' else tw(x[k] - Fe[k]))
            ep[pol] = cell(d, f"{inp[f'e9_{ds}_npz']['path']}:CL2N_PCMLike_* (episodes 1-50 x devices 20-29)")
        out[ds] = dict(standard_split=std, episodes=ep)
        T.append(f'  {ds}, standard split (devices 10-19); software {swv["base"]:.2f} / {swv["older"]:.2f} / {swv["newest"]:.2f} / {swv["all"]:.2f} %')
        for pol in P['policies']:
            v = std[pol]['value']
            T.append(f"    {pol:11s} " + ' | '.join(f"{lvl(v[k]['level'])}, {fmt(v[k]['minus_software'], 2)}, {fmt(v[k]['minus_F'], 2)}" for k in ('base', 'older', 'newest', 'all')))
        T.append(f"  {ds}, 50 episodes x devices 20-29 (two-way intervals); software means {sw_mean['base']:.2f} / {sw_mean['older']:.2f} / {sw_mean['newest']:.2f} / {sw_mean['all']:.2f} %")
        for pol in P['policies']:
            v = ep[pol]['value']
            T.append(f"    {pol:11s} " + ' | '.join(f"{lvl(v[k]['level'])}, {fmt(v[k]['minus_software'], 2)}, {fmt(v[k]['minus_F'], 2)}" for k in ('base', 'older', 'newest', 'all')))
    return out, T


def cost_cells(row, c4, e4, refresh, n_writes, ds, src4, src36cfg):
    """Reads over the 63 days, state bits and area of one row of R2C4, by the rules items.R2C4.reads_rules, state_rules and
    area_rules of the plan (e36r_selftest.py checks every row against them). c4: E4 part C of the data set; e4: its top level."""
    per_eval = c4['per_eval_array_reads']
    control = row in ('H', 'Hs', 'HCNd')
    s2_like = row in ('S2', 'S2c') or (row in refresh and row.endswith('/S2'))
    cnd_like = row in ('CNd', 'CNs') or (row in refresh and row.endswith('/CNd'))
    na = 'not applicable (simultaneous-write control)'
    # reads (from the first write to 7 days after the last)
    if row == 'software':
        reads = cell('none')
    elif control:
        reads = cell(na)
    elif row in ('S1', 'F'):
        reads = cell(dict(per_evaluation=per_eval, needed=0), f'{src4}:datasets.{ds}.per_eval_array_reads',
                     note='one gain for the whole array leaves every prediction unchanged; the reads are what measuring it would take')
    elif s2_like:
        reads = cell(dict(per_evaluation=per_eval), f'{src4}:datasets.{ds}.per_eval_array_reads', note='every evaluation; not a frequency')
    elif cnd_like:
        reads = cell(dict(per_evaluation=c4['cnd_array_reads_per_eval']), f'{src4}:datasets.{ds}.cnd_array_reads_per_eval', note='every evaluation; not a frequency')
    elif row == 'S3':
        reads = cell(dict(calibrations=n_writes, array_reads_per_weight=n_writes * per_eval), f'{src36cfg}:runs.T.write_days',
                     f'{src4}:datasets.{ds}.per_eval_array_reads', note='one calibration 60 s after each write x the rows of the array (derived)')
    elif row in ('S2r1.2_p0', 'CNdr1.2_p0'):
        be = c4['array_reads_per_weight'] / per_eval
        reads = cell(dict(calibrations=c4['reads_total'], array_reads_per_weight=c4['array_reads_per_weight'],
                          array_reads_one_read=(c4['array_reads_one_read'] if row == 'S2r1.2_p0' else 'not applicable: an L2 norm needs the per-weight read-out'),
                          break_even_evaluations=be),
                     f'{src4}:datasets.{ds}.reads_total, array_reads_per_weight, array_reads_one_read, per_eval_array_reads',
                     note=(('the clock reads of S2r1.2_p0 (e36_config.json policies.CNdr1.2_p0); ' if row == 'CNdr1.2_p0' else '')
                           + f'per-evaluation calibration reads fewer weights than this clock only below {be:g} evaluations in the 63 days (derived)'))
    else:
        reads = cell('not in the files')
    # state bits
    if row == 'software':
        state = cell('none')
    elif control:
        state = cell(na)
    elif row == 'S1':
        state = cell('none needed (a global gain changes no prediction)')
    elif row == 'S2r1.2_p0':
        state = cell(dict(implemented=c4['rule_state_bits_implemented'], minimal=c4['rule_state_bits_minimal']),
                     f'{src4}:datasets.{ds}.rule_state_bits_implemented, rule_state_bits_minimal')
    elif row == 'S2c':
        state = cell(dict(implemented=c4['s2c_state_bits_implemented'], minimal=c4['s2c_state_bits_minimal']),
                     f'{src4}:datasets.{ds}.s2c_state_bits_implemented, s2c_state_bits_minimal')
    elif row == 'CNd' or (row in refresh and row.endswith('/CNd')):
        state = cell(dict(factors=c4['cnd_factor_bits']), f'{src4}:datasets.{ds}.cnd_factor_bits')
    elif row == 'CNdr1.2_p0':
        state = cell(dict(factors=c4['cnd_factor_bits'], clock='not costed'), f'{src4}:datasets.{ds}.cnd_factor_bits')
    else:
        state = cell('not in the files')
    # area (E4 part C): its status says what it is; the synthesized cost of the updated unit and of the CNd normalizer is E4.4
    if row == 'S2r1.2_p0':
        area = cell(dict(one_lane=e4['area_one_lane_um2'], per_additional_lane=e4['area_per_additional_lane_um2'],
                         status='synthesized, pre-layout sum of cell areas (open-source 130 nm)'), f'{src4}:area_one_lane_um2, area_per_additional_lane_um2')
    elif row in ('CNd', 'CNdr1.2_p0') or (row in refresh and row.endswith('/CNd')):
        area = cell(dict(registers=c4['cnd_register_area_um2'], status='lower bound: registers of the factors only; the datapath is not synthesized'
                         + ('; the clock is not costed' if row == 'CNdr1.2_p0' else '')), f'{src4}:datasets.{ds}.cnd_register_area_um2')
    elif row == 'S2c':
        area = cell(dict(registers_implemented=c4['s2c_register_area_um2_implemented'], registers_minimal=c4['s2c_register_area_um2_minimal'],
                         status='lower bound: registers only; not synthesized'), f'{src4}:datasets.{ds}.s2c_register_area_um2_implemented, s2c_register_area_um2_minimal')
    elif row == 'software':
        area = cell('not applicable')
    elif control:
        area = cell(na)
    elif row == 'S1':
        area = cell('none needed (a global gain changes no prediction)')
    else:
        area = cell('not in the files')
    return reads, state, area


def item_r2c4(F, cfg, cfg3, cfg36, sizes):
    P = cfg['items']['R2C4']
    inp = cfg['depends_on']['inputs']
    out, T = {}, ['[R2C4] consolidated table: 1 h after the last write, devices 10-19, CL2N + PCMLike, IND; every cell carries its source']
    for ds in P['datasets']:
        w = np.asarray(sizes[ds], dtype=float)
        z = F[f'e36_{ds}_npz']
        Pol = list(meta_of(z)['policies'])
        dn = list(meta_of(z)['dt_names'])
        j = dn.index(P['offset'])
        z51 = F[f'e51_{ds}_npz']
        m51 = meta_of(z51)
        R51 = list(m51['rows'])
        c4 = F['e4c_json']['datasets'][ds]
        J51 = F[f'e51_{ds}_json']['settings']['CL2N_PCMLike']['rows']
        src36 = inp[f'e36_{ds}_npz']['path']
        src4 = inp['e4c_json']['path']
        src51 = inp[f'e51_{ds}_json']['path']
        sw = F[f'e7s_{ds}_cec_json']['blocks']['std_CL2N_PCMLike']['software']
        n_writes = len(cfg36['runs']['T']['write_days'])
        rows = {}
        refresh = list(P['refresh_rows'])
        roles = dict(P['roles'])
        for row in list(P['rows']) + refresh:
            r = {'role': roles['refresh rows'] if row in refresh else roles[row]}
            if row == 'software':
                r['accuracy'] = {k: cell(dict(mean=sw[f] * 100), f"{inp[f'e7s_{ds}_cec_json']['path']}:blocks.std_CL2N_PCMLike.software.{f}")
                                 for k, f in (('all', 'acc_all'), ('base', 'acc_base'), ('older', 'old_novel'), ('newest', 'newest'))}
                r['worst_over_offsets'] = cell('the same at every offset (no device)')
                r['residual'] = cell('none (reference)')
            elif row in refresh:
                r['note'] = P['refresh_note']
                A = lambda mm, jj: z51[f'CL2N_PCMLike_{mm}'][:, R51.index(row), -1, jj] * 100
                Kn = len(w) - 1
                older = lambda jj: (Kn * A('acc_novel', jj) - A('newest', jj)) / (Kn - 1)
                assert np.allclose(w[1:], w[1]), 'equal novel sessions needed for the older-novel identity of E5.1'
                get = dict(all=lambda jj: A('acc_all', jj), base=lambda jj: A('acc_base', jj), older=older, newest=lambda jj: A('newest', jj))
                srcs = f"{inp[f'e51_{ds}_npz']['path']}:CL2N_PCMLike_* row {row}, after the 9th write"
                r['accuracy'] = {k: cell(st10(f(j), cfg3), srcs, note='older = (K novel - newest) / (K - 1), equal session sizes' if k == 'older' else None)
                                 for k, f in get.items()}
                r['worst_over_offsets'] = {k: cell(worst([f(jj).mean() for jj in range(len(dn))], dn), srcs) for k, f in get.items()}
                nm = J51[row]['newest_minus_control']['last']
                r['residual'] = cell(dict(newest_minus_control_1h=nm, tests_inside_margin='not in the files (E5.1 saves no capture or to_younger)'),
                                     f'{src51}:settings.CL2N_PCMLike.rows.{row}.newest_minus_control.last')
                fF = lambda mm, jj: z51[f'CL2N_PCMLike_{mm}'][:, R51.index('full/global'), -1, jj] * 100                     # noqa: E731
                getF = dict(all=lambda jj: fF('acc_all', jj), base=lambda jj: fF('acc_base', jj),
                            older=lambda jj: (Kn * fF('acc_novel', jj) - fF('newest', jj)) / (Kn - 1), newest=lambda jj: fF('newest', jj))
                r['minus_F'] = {k: cell(st10(get[k](j) - getF[k](j), cfg3), srcs, f"{inp[f'e51_{ds}_npz']['path']}:row full/global") for k in get}
                xH = series_std(F, ds, 'H', j, w)                       # E5.1 runs on the devices and draws of E3.6 run T (checked by the regression)
                r['minus_H'] = {k: cell(st10(get[k](j) - xH[k], cfg3), srcs, f'{src36}:T_CL2N_PCMLike_* (H)') for k in get}
            else:
                x = {jj: series_std(F, ds, row, jj, w) for jj in range(len(dn))}
                r['accuracy'] = {k: cell(st10(x[j][k], cfg3), f'{src36}:T_CL2N_PCMLike_*') for k in ('all', 'base', 'older', 'newest')}
                for ref_ in ('H', 'F'):                                 # paired differences on the same devices and draws (run T)
                    xr = series_std(F, ds, ref_, j, w)
                    r[f'minus_{ref_}'] = (cell(f'is {ref_}') if row == ref_ else
                                          {k: cell(st10(x[j][k] - xr[k], cfg3), f'{src36}:T_CL2N_PCMLike_* ({row} - {ref_})') for k in ('all', 'base', 'older', 'newest')})
                r['worst_over_offsets'] = {k: cell(worst([x[jj][k].mean() for jj in range(len(dn))], dn), f'{src36}:T_CL2N_PCMLike_*')
                                           for k in ('all', 'base', 'older', 'newest')}
                ctrl = dict(P['controls']).get(row)
                if ctrl:
                    res = {mm: z[f'T_CL2N_PCMLike_{mm}'] for mm in list(e3s.METRICS) + ['acc_sess']}
                    blk = r3.q1_block(res, Pol, cfg3, row, ctrl, dn)
                    nwd = st10((z['T_CL2N_PCMLike_acc_sess'][:, IND, Pol.index(row), j, -1] - z['T_CL2N_PCMLike_acc_sess'][:, IND, Pol.index(ctrl), j, -1]) * 100, cfg3)
                    r['residual'] = cell(dict(control=ctrl, tests_inside_margin=28 - blk['n_failing'], r_max=blk['r_max'], r_max_test=blk['r_max_test'],
                                              newest_minus_control_1h=nwd), f'{src36}:T_CL2N_PCMLike_* (e3_rules.q1_block)',
                                         note='the control is not held on the clock' if row in P['clock_rows'] else None)
                else:
                    r['residual'] = cell('none (reference or control)')
            r['reads_63_days'], r['state_bits'], r['area_um2'] = cost_cells(row, c4, F['e4c_json'], refresh, n_writes, ds, src4,
                                                                             cfg['depends_on']['configs']['e36']['path'])
            # weights programmed over the 9 writes
            if row == 'software':
                r['programmed_weights'] = cell('none')
            elif row == 'F':
                r['programmed_weights'] = cell(J51['full/global']['programmed_weights'], f'{src51}:settings.CL2N_PCMLike.rows.full/global.programmed_weights')
            elif row in refresh:
                r['programmed_weights'] = cell(J51[row]['programmed_weights'], f'{src51}:settings.CL2N_PCMLike.rows.{row}.programmed_weights')
            else:
                r['programmed_weights'] = cell(J51['none/S2']['programmed_weights'], f'{src51}:settings.CL2N_PCMLike.rows.none/S2.programmed_weights',
                                               note='every column programmed once')
            r['needs'] = cell(P['needs']['refresh rows'] if row in refresh else P['needs'][row], note='derived from the definition of the policy (no file)')
            rows[row] = r
        out[ds] = rows
        T.append(f'  {ds}: row (role) | all-class | base | older novel | newest (mean [95 %], %) | all-class minus H, minus F (pp) | worst over the 7 offsets '
                 '(all, base, older, newest) | tests inside (control) | reads | weights programmed | state bits | area | needs')
        T.append(f"    refresh rows of E5.1 ({', '.join(refresh)}): {P['refresh_note']}")
        for row, r in rows.items():
            acc = ' | '.join(lvl(r['accuracy'][k]['value']) if 'lo95' in r['accuracy'][k]['value'] else f"{r['accuracy'][k]['value']['mean']:.2f}"
                             for k in ('all', 'base', 'older', 'newest'))
            wv = r['worst_over_offsets']
            wtxt = (', '.join(f"{wv[k]['value']['value']:.2f} ({wv[k]['value']['offset']})" for k in ('all', 'base', 'older', 'newest'))
                    if isinstance(wv, dict) and 'all' in wv else wv['value'])
            res_ = r['residual']['value']
            rtxt = (f"{res_['tests_inside_margin']} ({res_['control']}" + ('; control not held on the clock' if r['residual'].get('note') else '') + ')'
                    if isinstance(res_, dict) and 'control' in res_ else
                    ('n/a' if not isinstance(res_, dict) else 'newest ' + fmt(res_['newest_minus_control_1h']) + ' [95 %]'))
            dif = '; '.join(f"{k[6:]} {fmt(r[k]['all']['value'])}" if isinstance(r.get(k), dict) and 'all' in r[k] else f"{k[6:]} {r[k]['value']}"
                            for k in ('minus_H', 'minus_F') if k in r)
            fc = lambda v: ('; '.join(f'{k} {x:,.0f}' if isinstance(x, float) and not float(x).is_integer() and abs(x) > 100 else f'{k} {x}' for k, x in v.items())   # noqa: E731
                            if isinstance(v, dict) else str(v))
            T.append(f"    {row:11s} ({r['role']}) | {acc} | {dif or 'n/a'} | {wtxt} | {rtxt} | {fc(r['reads_63_days']['value'])} | {r['programmed_weights']['value']} | "
                     f"{fc(r['state_bits']['value'])} | {fc(r['area_um2']['value'])} | {r['needs']['value']}")
    return out, T


def runs_for_hm(F, ds, sizes):
    """per-device arrays of the primary setting at 1 h (IND) for the HM items: from E3.4 (CUB-200, ImageNet) or E3.6
    run T (CIFAR-100, miniImageNet), both devices 10-19; '<dataset>_e2' gives CIFAR-100 or miniImageNet from E2 (devices
    0-9, after the 9th write), the runs behind the numbers of the manuscript."""
    e2 = ds.endswith('_e2')
    base_ds = ds[:-3] if e2 else ds
    if base_ds in ('cub200', 'imagenet'):
        z = F[f'e34_{base_ds}_npz']
        pre = 'CL2N_PCMLike_plain_'
    elif e2:
        z = F[f'e2_{base_ds}_npz']
        pre = ''
    else:
        z = F[f'e36_{base_ds}_npz']
        pre = 'T_CL2N_PCMLike_'
    m = meta_of(z)
    names, dn = list(m['policies']), list(m['dt_names'])
    j = dn.index('1 h')
    w = np.asarray(sizes[base_ds], dtype=float)
    K = len(w) - 1
    sel = (lambda a: a[:, IND, :, K, j]) if e2 else (lambda a: a[:, IND, :, j])                  # E2 keeps every write: the 9th

    def get(p):
        pi = names.index(p)
        A = lambda key: sel(z[pre + key])[:, pi]                                                  # noqa: E731
        g = groups_of(A('acc_sess')[..., :K + 1] if e2 else A('acc_sess'), w)
        return dict(base=A('acc_base') * 100, novel=A('acc_novel') * 100, older=g['older'] * 100, newest=g['newest'] * 100,
                    all=A('acc_all') * 100, capture=A('capture') * 100, old_to_new=A('old_to_new') * 100)
    return get, w, pre


def item_r1q3d(F, cfg, cfg3, sizes):
    P = cfg['items']['R1Q3d']
    inp = cfg['depends_on']['inputs']
    out, T = {}, ['[R1Q3d] harmonic mean of base and novel accuracy at 1 h, CL2N + PCMLike, IND, devices 10-19 (rows <data set>_e2: E2, devices 0-9, '
                   'after the 9th write, the runs behind the numbers of the manuscript); decomposition (Shapley, exact) '
                   'into base, older novel and newest parts; descriptive statistics']
    for ds in list(P['datasets']) + [f'{d}_e2' for d in P['datasets_e2']]:
        get, w, pre = runs_for_hm(F, ds, sizes)
        K = len(w) - 1
        n_o, n_k, n_b = float(w[1:K].sum()), float(w[K]), float(w[0])
        b_ds = ds[:-3] if ds.endswith('_e2') else ds
        src = (inp[f'e34_{b_ds}_npz']['path'] + f':{pre}*' if b_ds in ('cub200', 'imagenet') else
               inp[f'e2_{b_ds}_npz']['path'] + f':{pre}* (devices 0-9, 9th write)' if ds.endswith('_e2') else inp[f'e36_{b_ds}_npz']['path'] + f':{pre}*')
        X = {p: get(p) for p in P['policies']}
        for p in P['policies']:
            X[p]['HM'] = hm(X[p]['base'], X[p]['novel'])
            X[p]['older_into_newest'] = older_into_newest(X[p]['old_to_new'], X[p]['capture'], n_b, n_o)
        levels = {p: {k: st10(X[p][k], cfg3) for k in ('base', 'older', 'newest', 'novel', 'HM', 'capture', 'older_into_newest')} for p in P['policies']}
        for p in P['policies']:                                       # the HM of the mean accuracies, next to the mean of the per-device HM
            levels[p]['HM_of_means'] = float(hm(X[p]['base'].mean(), X[p]['novel'].mean()))
        f3 = hm3(n_o, n_k)
        con = {}
        for a, b in P['contrasts']:
            xa, xb = X[a], X[b]
            p3 = shapley(f3, [xb['base'], xb['older'], xb['newest']], [xa['base'], xa['older'], xa['newest']])
            p2 = shapley(hm, [xb['base'], xb['novel']], [xa['base'], xa['novel']])
            bm, nm = xb['base'].mean(), xb['novel'].mean()
            sens = dict(dHM_dbase=float(2 * nm * nm / (bm + nm) ** 2), dHM_dnovel=float(2 * bm * bm / (bm + nm) ** 2))
            db, dnv = float((xa['base'] - xb['base']).mean()), float((xa['novel'] - xb['novel']).mean())
            do, de = float((xa['older'] - xb['older']).mean()), float((xa['newest'] - xb['newest']).mean())
            dcap = float((xa['capture'] - xb['capture']).mean())
            con[f'{a} - {b}'] = dict(
                differences={k: st10(xa[k] - xb[k], cfg3) for k in ('base', 'older', 'newest', 'novel', 'HM', 'capture', 'older_into_newest')},
                HM_of_means_difference=float(hm(xa['base'].mean(), xa['novel'].mean()) - hm(xb['base'].mean(), xb['novel'].mean())),
                shapley3=dict(base=st10(p3[0], cfg3), older=st10(p3[1], cfg3), newest=st10(p3[2], cfg3)),
                shapley2=dict(base=st10(p2[0], cfg3), novel=st10(p2[1], cfg3)),
                sensitivity_at_reference=sens, linear=dict(base=sens['dHM_dbase'] * db, novel=sens['dHM_dnovel'] * dnv),
                capture_share_of_base_loss=None if db >= 0 else dcap / (-db),
                older_newest_balance=None if de == 0 else -do * n_o / (de * n_k))
        out[ds] = cell(dict(sizes=dict(base=n_b, older=n_o, newest=n_k), newest_share_of_novel=n_k / (n_o + n_k), levels=levels, contrasts=con), src)
        T.append(f'  {ds} (queries: base {int(n_b)}, older novel {int(n_o)}, newest {int(n_k)}):')
        for p in P['policies']:
            L = levels[p]
            T.append(f"    {p:3s} base {lvl(L['base'])}, older {lvl(L['older'])}, newest {lvl(L['newest'])}, novel {lvl(L['novel'])}, HM {lvl(L['HM'])} "
                     f"(HM of the means {L['HM_of_means']:.2f}); "
                     f"older queries into the newest {lvl(L['older_into_newest'])} %, base queries into the newest {lvl(L['capture'])} %")
        for name, c in con.items():
            D, S3, S2_ = c['differences'], c['shapley3'], c['shapley2']
            T.append(f"    {name}: base {fmt(D['base'])}, older {fmt(D['older'])}, newest {fmt(D['newest'])}, novel {fmt(D['novel'])}, HM {fmt(D['HM'])} pp")
            T.append(f"      HM parts (three factors): base {fmt(S3['base'])}, older {fmt(S3['older'])}, newest {fmt(S3['newest'])}; (two factors): base {fmt(S2_['base'])}, "
                     f"novel {fmt(S2_['novel'])}; dHM/db {c['sensitivity_at_reference']['dHM_dbase']:.3f}, dHM/dn {c['sensitivity_at_reference']['dHM_dnovel']:.3f}; "
                     f"older-novel correct lost per newest correct gained {c['older_newest_balance'] if c['older_newest_balance'] is None else round(c['older_newest_balance'], 2)}")
    return out, T


def item_r2q3d(F, cfg, cfg71):
    P = cfg['items']['R2Q3d']
    inp = cfg['depends_on']['inputs']
    tq = cfg71['common']['t_quantiles']
    out, T = {}, ['[R2Q3d] spread of the per-column score gain inside a session (E7.1, devices 140-239, standard split) against the spread '
                   'of the session gains (E7 analytic gains, no random numbers); %']
    for fs_ in P['feature_sets']:
        z = F[f'e71s_{fs_}_npz']
        dn = list(meta_of(z)['dt_names'])
        an = F[f'e7s_{fs_}_json']['blocks']
        out[fs_] = {}
        for st in P['settings']:
            res = {}
            for sci, sc in enumerate(('S', 'H')):
                res[sc] = {}
                for on in P['offsets']:
                    j = dn.index(on)
                    within = {}
                    for key in ('spread0', 'spread'):
                        A = z[f'model_{st}_{key}'][:, sci, j, :] * 100
                        K = A.shape[-1] - 1
                        within[key] = dict(per_session=[stn(A[:, s], tq) for s in range(K + 1)], base=stn(A[:, 0], tq),
                                           older=stn(A[:, 1:K].mean(1), tq), newest=stn(A[:, K], tq), all_sessions=stn(A.mean(1), tq))
                    between = {}
                    for wt in P['weightings']:
                        g = np.asarray(an[f'std_{st}']['analytic_gain'][wt][sci][j], dtype=float)
                        between[wt] = dict(cv_pct=float(100 * g.std(ddof=1) / g.mean()), max_over_min=float(g.max() / g.min()),
                                           newest_over_base=float(g[-1] / g[0]))
                    ratio = {wt: between[wt]['cv_pct'] / within['spread0']['all_sessions']['mean'] for wt in P['weightings']}
                    res[sc][on] = dict(within=cell(within, f"{inp[f'e71s_{fs_}_npz']['path']}:model_{st}_spread0, model_{st}_spread"),
                                       between=cell(between, f"{inp[f'e7s_{fs_}_json']['path']}:blocks.std_{st}.analytic_gain"),
                                       between_over_within_noise_free=ratio)
            out[fs_][st] = res
            for sc in ('S', 'H'):
                for on in P['offsets']:
                    r = res[sc][on]
                    wv, bv = r['within']['value'], r['between']['value']
                    T.append(f"  {fs_} {st} {sc} {on}: within, no read noise: base {fmt(wv['spread0']['base'])}, older {fmt(wv['spread0']['older'])}, newest "
                             f"{fmt(wv['spread0']['newest'])}; with read noise: all sessions {fmt(wv['spread']['all_sessions'])} | between (CV of the session gains): "
                             + ', '.join(f"{k} {v['cv_pct']:.2f} (newest/base {v['newest_over_base']:.3f})" for k, v in bv.items()))
    return out, T


def item_e35(F, cfg, cfg3, sizes):
    P = cfg['items']['E35']
    inp = cfg['depends_on']['inputs']
    z = F['e35_cifar100_npz']
    m = meta_of(z)
    Pol, dn = list(m['policies']), list(m['dt_names'])
    j = dn.index('1 h')
    out, T = {}, ['[E35] second backbone (C-FSCIL, CIFAR-100, devices 30-39, standard split, IND): harm measures and the newest session relative to the control']
    z36 = F['e36_cifar100_npz']
    P36 = list(meta_of(z36)['policies'])
    for st in P['settings']:
        A = lambda key, p, jj=j: z[f'{st}_{key}'][:, IND, Pol.index(p), jj] * 100
        Nw = lambda p, jj=j: z[f'{st}_acc_sess'][:, IND, Pol.index(p), jj, -1] * 100
        sw = z[f'{st}_acc_nodrift'][0] * 100
        r = dict(software=dict(base=float(sw[0]), novel=float(sw[1]), all=float(sw[2]), HM=float(hm(sw[0], sw[1]))))
        r['S1_minus_H_all'] = st10(A('acc_all', 'S1') - A('acc_all', 'H'), cfg3)
        r['HM'] = {p: dict(per_device=st10(hm(A('acc_base', p), A('acc_novel', p)), cfg3), of_means=float(hm(A('acc_base', p).mean(), A('acc_novel', p).mean())))
                   for p in P['policies_hm']}
        rel = {}
        for a, b in P['newest_pairs']:
            rows = []
            for jj, on in enumerate(dn):
                d = st10(Nw(a, jj) - Nw(b, jj), cfg3)
                cm = float(Nw(b, jj).mean())
                rows.append(dict(offset=on, control_mean=cm, difference_pp=d, relative=rel_diff(d, cm)))
            rel[f'{a} - {b}'] = rows
        r['newest_relative'] = rel
        # the same reading on the CEC features (E3.6 run T, devices 10-19)
        relc = {}
        for a, b in P['newest_pairs']:
            if a in P36 and b in P36:
                pa = lambda p, jj=j: z36[f'T_{st}_acc_sess'][:, IND, P36.index(p), jj, -1] * 100
                d = st10(pa(a) - pa(b), cfg3)
                relc[f'{a} - {b}'] = dict(control_mean=float(pa(b).mean()), difference_pp=d, relative=rel_diff(d, float(pa(b).mean())))
        r['cec_newest_relative_1h'] = cell(relc, f"{inp['e36_cifar100_npz']['path']}:T_{st}_acc_sess")
        out[st] = cell(r, f"{inp['e35_cifar100_npz']['path']}:{st}_*")
        T.append(f"  {st}: software base / novel / all {sw[0]:.2f} / {sw[1]:.2f} / {sw[2]:.2f} %; S1 - H all-class at 1 h {fmt(r['S1_minus_H_all'])} pp; HM at 1 h "
                 + ', '.join(f"{p} {v['per_device']['mean']:.2f} (of means {v['of_means']:.2f})" for p, v in r['HM'].items()))
        for name, rows in rel.items():
            x = rows[j]
            c = relc.get(name)
            T.append(f"    {name}, newest at 1 h: {fmt(x['difference_pp'])} pp on a control of {x['control_mean']:.2f} % = {fmt(x['relative'], 1)} % of the control "
                     f"(+-1 pp = {x['relative']['margin_pct']:.1f} %)" + (f" | CEC: {fmt(c['difference_pp'])} pp on {c['control_mean']:.2f} % = {fmt(c['relative'], 1)} %" if c else ''))
    # where the wrong newest-session queries go on the C-FSCIL features (E7.1, devices 140-239)
    z71 = F['e71s_cifar100_cfscil_npz']
    j71 = list(meta_of(z71)['dt_names']).index('1 h')
    errs = {}
    for st in P['errors_settings']:
        E = z71[f'model_{st}_errors']
        errs[st] = {g: {s: (E[:, si, gi, j71].mean(0) * 100).tolist() for si, s in enumerate(('S', 'H'))} for gi, g in enumerate(('score', 'colscore', 'score0', 'colscore0'))}
    out['errors_newest_1h_e71'] = cell(errs, f"{inp['e71s_cifar100_cfscil_npz']['path']}:model_*_errors")
    for st, e in errs.items():
        T.append(f"  E7.1 C-FSCIL {st}, wrong newest-session queries at 1 h (% of the newest queries into base / older novel / newest), gain score: "
                 f"S {', '.join(f'{v:.2f}' for v in e['score']['S'])} | H {', '.join(f'{v:.2f}' for v in e['score']['H'])}")
    return out, T


def item_e37(F, cfg, cfg3, sizes):
    P = cfg['items']['E37']
    inp = cfg['depends_on']['inputs']
    t975 = cfg3['rules']['t_quantiles_df9']['0.975']
    w = np.asarray(sizes['cifar100'], dtype=float)
    out, T = {'trajectories': {}, 'per_session_1h': {}}, ['[E37] E3.7.1 / E3.7.2: trajectories (%), per-session table at 1 h and the 7-day deviation']
    for part, feats in (('A', P['trajectories']['A']), ('E', P['trajectories']['E'])):
        for fs_ in feats:
            z = F[f'e372{part.lower()}_{fs_}_npz']
            dn = list(meta_of(z)['dt_names'])
            stat = (lambda y: st10(y, cfg3)) if part == 'A' else tw
            tr = {}
            for ser in P['trajectories']['series'][part]:
                g = {k: v * 100 for k, v in s371.summarise(z[ser].astype(np.float64), w).items()}
                tr[ser] = {k: [stat(g[k][..., jj]) for jj in range(len(dn))] for k in ('base', 'older', 'newest', 'all')}
            out['trajectories'][f'{part}_{fs_}'] = cell(tr, f"{inp[f'e372{part.lower()}_{fs_}_npz']['path']}:{', '.join(P['trajectories']['series'][part])}")
            T.append(f'  trajectories {part} {fs_} (1 min ... 7 days):')
            for ser, v in tr.items():
                T.append(f"    {ser:15s} " + ' | '.join(f"{k} " + ' '.join(f"{x['mean']:.1f}" for x in v[k]) for k in ('base', 'older', 'newest')))
            j = dn.index(P['per_session']['offset'])
            ps = {}
            for v in P['per_session']['variants']:
                d = (z[v].astype(np.float64) - z['S1'].astype(np.float64)) * 100.0
                K = d.shape[-1] - 1
                ps[v] = [stat(d[..., j, s]) for s in range(K + 1)]
            out['per_session_1h'][f'{part}_{fs_}'] = cell(ps, f"{inp[f'e372{part.lower()}_{fs_}_npz']['path']}:S1, {', '.join(P['per_session']['variants'])}")
            for v, rows in ps.items():
                T.append(f"    {v} minus S1 at 1 h, sessions 0 (base) .. {len(rows) - 1}: " + '; '.join(f"{x['mean']:+.2f}" for x in rows))
    # the 7-day deviation (CIFAR-100, CEC features, standard split)
    D = P['seven_day']
    zA, z1 = F['e372a_cifar100_cec_npz'], F['e371a_cifar100_cec_npz']
    mA, m1 = meta_of(zA), meta_of(z1)
    jA, j1 = list(mA['dt_names']).index(D['offset']), list(m1['dt_names']).index(D['offset'])
    x1 = list(m1['s1_gains']).index(1.0)
    g7, h7 = mA['pairs']['standard'][jA]
    G, H = m1['g'], m1['h']
    s = int(D['session'])
    c1 = (zA['standard_table'][:, jA, s].astype(np.float64) - zA['S1'][:, jA, s].astype(np.float64)) * 100
    grid = z1['CL2N_PCMLike_grid'][:, j1]
    tab70 = bilinear(grid, G, H, g7, h7)[:, s] * 100
    s1_70 = z1['CL2N_PCMLike_S1'][:, j1, x1, s].astype(np.float64) * 100
    s1_80 = zA['S1'][:, jA, s].astype(np.float64) * 100
    tab80 = zA['standard_table'][:, jA, s].astype(np.float64) * 100
    gap = (z1['CL2N_PCMLike_two'][:, j1, x1, s].astype(np.float64) - z1['CL2N_PCMLike_two_exact'][:, j1, x1, s].astype(np.float64))
    slope = slope_h(grid, G, H, g7, h7)[:, s] * 100
    hs = z1['CL2N_PCMLike_pair'][:, j1, x1, 1].astype(np.float64)
    sd_pred = float(np.abs(slope.mean()) * hs.std(ddof=1))
    C = dict(pair=[g7, h7],
             C1_new_devices=dict(per_device=[float(x) for x in c1], below_zero=int((c1 < 0).sum()), median=float(np.median(c1)), stat=st10(c1, cfg3)),
             C2_S1_new_minus_old_devices=welch(s1_80, s1_70, t975),
             C2b_table_new_minus_old_devices=welch(tab80, tab70, t975),
             C3_in_sample_old_devices=st10(tab70 - s1_70, cfg3),
             interpolation_gap_pp=dict(mean=float(gap.mean()), max_abs=float(np.abs(gap).max())),
             C4_slope_pp_per_unit_h=st10(slope, cfg3), sd_matched_h_old_devices=float(hs.std(ddof=1)),
             C5_predicted_sd_per_device_pp=sd_pred, C5_predicted_se_of_10_devices_pp=sd_pred / np.sqrt(10), observed_sd_per_device_pp=float(c1.std(ddof=1)))
    lim = D['reading_limit_pp']
    if abs(C['C3_in_sample_old_devices']['mean'] - C['C1_new_devices']['stat']['mean']) <= lim and C['C3_in_sample_old_devices']['hi95'] < 0:
        reading = 'PAIR: the deviation is already there on the devices the pair was taken from'
    elif C['C3_in_sample_old_devices']['lo95'] <= 0 <= C['C3_in_sample_old_devices']['hi95'] and (C['C2_S1_new_minus_old_devices']['lo95'] > 0 or C['C2b_table_new_minus_old_devices']['hi95'] < 0):
        reading = 'DEVICES: the deviation comes with the new devices (' + ', '.join(
            x for x, ok in (('S1 higher on the new devices', C['C2_S1_new_minus_old_devices']['lo95'] > 0),
                            ('the table lower on the new devices', C['C2b_table_new_minus_old_devices']['hi95'] < 0)) if ok) + ')'
    else:
        reading = 'NOT RESOLVED: reported with the diagnostics as a stated limitation'
        C['limitation'] = dict(wording=D['not_resolved_limitation'], numbers_used=['C1_new_devices', 'C2_S1_new_minus_old_devices', 'C2b_table_new_minus_old_devices',
                                                                              'C3_in_sample_old_devices', 'C4_slope_pp_per_unit_h', 'C5_predicted_sd_per_device_pp', 'episodes'])
    C['reading'] = reading
    # episodes: S1 at 7 days on the episodes of E3.7.2 (devices 80-89) and of E3.7.1 part E (devices 70-79)
    zE, z1E = F['e372e_cifar100_cec_npz'], F['e371e_cifar100_cec_npz']
    jE = list(meta_of(zE)['dt_names']).index(D['offset'])
    m1E = meta_of(z1E)
    j1E = list(m1E['offsets']).index(D['offset'])
    x1E = list(m1E['s1_gains']).index(1.0)
    dE = (zE['standard_table'][:, :, jE, s].astype(np.float64) - zE['S1'][:, :, jE, s].astype(np.float64)) * 100
    # the same 50 episodes in both files (checked in the regression), other devices: Welch on the per-device means over the episodes
    s1E_80 = zE['S1'][:, :, jE, s].astype(np.float64).mean(0) * 100
    s1E_70 = z1E['S1'][:, :, j1E, x1E, s].astype(np.float64).mean(0) * 100
    C['episodes'] = dict(C1=tw(dE), C2_S1_new_minus_old=welch(s1E_80, s1E_70, t975), C3='not available: E3.7.1 part E saved no grid of pairs')
    out['seven_day_deviation'] = cell(C, f"{inp['e372a_cifar100_cec_npz']['path']}:S1, standard_table", f"{inp['e371a_cifar100_cec_npz']['path']}:CL2N_PCMLike_S1, _grid, _pair, _two, _two_exact",
                                      f"{inp['e372e_cifar100_cec_npz']['path']}:S1, standard_table", f"{inp['e371e_cifar100_cec_npz']['path']}:S1")
    T.append(f"  7-day deviation, CIFAR-100 (CEC), newest session, pair {g7}, {h7}: new devices {fmt(C['C1_new_devices']['stat'])} pp ({C['C1_new_devices']['below_zero']} of 10 below 0); "
             f"in-sample on the devices of the pair {fmt(C['C3_in_sample_old_devices'])} (interpolation gap {C['interpolation_gap_pp']['mean']:+.2f} pp); S1 new minus old devices "
             f"{fmt(C['C2_S1_new_minus_old_devices'])}; table new minus old {fmt(C['C2b_table_new_minus_old_devices'])}; slope {fmt(C['C4_slope_pp_per_unit_h'], 1)} pp per unit h, "
             f"SD of the matched h {C['sd_matched_h_old_devices']:.4f} -> predicted SD per device {sd_pred:.2f} pp (observed {C['observed_sd_per_device_pp']:.2f}) | reading: {reading}")
    T.append(f"    episodes: {fmt(C['episodes']['C1'])} pp; S1 new minus old devices {fmt(C['episodes']['C2_S1_new_minus_old'])} pp")
    return out, T


def item_cndr(F, cfg, cfg3):
    P = cfg['items']['CNdr']
    inp = cfg['depends_on']['inputs']
    out, T = {}, ['[CNdr] the control of CNdr1.2_p0 (E3.6 run T, devices 10-19, IND)']
    for ds in P['datasets']:
        z = F[f'e36_{ds}_npz']
        Pol = list(meta_of(z)['policies'])
        dn = list(meta_of(z)['dt_names'])
        j = dn.index('1 h')
        out[ds] = {'available_policies': Pol, 'fair_control_in_the_files': bool(set(P['fair_controls']) & set(Pol))}
        for st in P['settings']:
            res = {mm: z[f'T_{st}_{mm}'] for mm in list(e3s.METRICS) + ['acc_sess']}
            rows = {}
            for a, b in P['pairs']:
                blk = r3.q1_block(res, Pol, cfg3, a, b, dn)
                nwd = st10((z[f'T_{st}_acc_sess'][:, IND, Pol.index(a), j, -1] - z[f'T_{st}_acc_sess'][:, IND, Pol.index(b), j, -1]) * 100, cfg3)
                rows[f'{a} - {b}'] = dict(tests_inside_margin=28 - blk['n_failing'], r_max=blk['r_max'], r_max_test=blk['r_max_test'], newest_1h=nwd)
            out[ds][st] = cell(rows, f"{inp[f'e36_{ds}_npz']['path']}:T_{st}_*")
            T.append(f'  {ds} {st}: ' + '; '.join(f"{k} {v['tests_inside_margin']}/28, r_max {v['r_max']:.2f}, newest {fmt(v['newest_1h'])}" for k, v in rows.items()))
        T.append(f"  {ds}: a simultaneous-write control held on the clock ({', '.join(P['fair_controls'])}) is "
                 + ('in the files' if out[ds]['fair_control_in_the_files'] else 'not in the E3.6 files: it is the pre-specified part CNdr_run of the plan (e36r_cndr.py)'))
    return out, T


# ------------------------------------------------------------------ main
def session_sizes(F, cfg):
    """sizes per data set, recovered from the arrays and checked (plan: definitions.n_s)."""
    S, checks = {}, {}
    for ds, key, pre, shape in (('cifar100', 'e36_cifar100_npz', 'T_CL2N_PCMLike_', None), ('mini_imagenet', 'e36_mini_imagenet_npz', 'T_CL2N_PCMLike_', None),
                                ('cub200', 'e34_cub200_npz', 'CL2N_PCMLike_plain_', None), ('imagenet', 'e34_imagenet_npz', 'CL2N_PCMLike_plain_', None)):
        z = F[key]
        n, c = recover_sizes(z[pre + 'acc_sess'], z[pre + 'acc_base'], z[pre + 'acc_novel'], z[pre + 'acc_all'])
        exp = cfg['common']['session_sizes_expected'].get(ds)
        if exp is not None:
            c['expected'] = exp
            c['ok'] = bool(c['ok'] and c['sizes'] == exp)
        tot = cfg['common']['test_set_sizes'].get(ds)
        if tot is not None:
            c['ok'] = bool(c['ok'] and sum(c['sizes']) == tot)
        S[ds], checks[ds] = c['sizes'], c
    # E9 episodes: the same sizes (same test images; 5 classes per session)
    z = F['e9_cifar100_npz']
    n, c = recover_sizes(z['CL2N_PCMLike_acc_sess'][:3], z['CL2N_PCMLike_acc_base'][:3], z['CL2N_PCMLike_acc_novel'][:3], z['CL2N_PCMLike_acc_all'][:3])
    checks['e9_cifar100_first_episodes'] = dict(c, ok=bool(c['ok'] and c['sizes'] == S['cifar100']))
    return S, checks


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--regression-only', action='store_true', help='recompute the published numbers and stop (allowed before the freeze)')
    ap.add_argument('--synthetic', default=None, help='code test only: a folder with synthetic copies of the input files at the same relative paths')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    cfg = e3sim.load_json(os.path.join(HERE, 'e36r_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'e36r_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"][:60]}')
    test = args.synthetic is not None
    if not test and not args.regression_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is not frozen: no table on the real result files (use --regression-only): stop')
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    if test and os.path.abspath(out_dir).startswith(EXP + os.sep):
        raise SystemExit('a code test writes outside the experiment tree: give --results_dir: stop')
    root = os.path.abspath(args.synthetic) if test else EXP
    if test and root == EXP:
        raise SystemExit('the synthetic folder is the experiment tree: stop')
    paths = resolve(cfg, root)
    missing = [k for k, p in paths.items() if not os.path.exists(p)]
    if missing:
        raise SystemExit(f'input files missing: {missing}: stop')
    problems, code_lf, inputs = check_pins(cfg, paths, real=not test)
    if problems:
        raise SystemExit(f'pins differ: {problems}: stop')
    say(f"pins: {len(cfg['depends_on']['configs'])} configs, {len(code_lf)} code files" + ('' if test else f", {len(inputs)} input files") + ' as in the plan')
    cfg2 = e3sim.load_json(os.path.join(EXP, 'e2_comp', 'e2_config.json'))
    cfg3 = e3sim.load_json(os.path.join(HERE, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(HERE, 'e36_config.json'))
    cfg71 = e3sim.load_json(os.path.join(EXP, 'e7_readout', 'e71_config.json'))
    cfg372 = e3sim.load_json(os.path.join(EXP, 'e37_frontier', 'e372_config.json'))
    F = load_inputs(paths)
    sizes, size_checks = session_sizes(F, cfg)
    say('session sizes (test queries; recovered from the arrays and checked): ' + '; '.join(f"{k} {v['sizes'] if 'sizes' in v else ''} {'ok' if v['ok'] else 'FAILED'}" for k, v in size_checks.items()))
    if not all(v['ok'] for v in size_checks.values()):
        raise SystemExit('session sizes could not be recovered: stop. No new number was written.')
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, inputs_sha256=inputs, code_test=test, session_sizes=size_checks)
    if not test:
        reg = regression(F, cfg, cfg2, cfg3, cfg36, cfg372, sizes)
        for r in reg:
            say(f"  regression {'IDENTICAL' if r['ok'] else 'DIFFERENT'}: {r['name']}" + (f" ({r['detail']})" if r['detail'] and not r['ok'] else ''))
        if not all(r['ok'] for r in reg):
            raise SystemExit('regression check failed: stop. No new number was written.')
        kn = known_numbers(F, cfg, cfg2, cfg3, sizes)
        for r in kn:
            say(f"  quoted number {'reproduced' if r['match'] else 'DIFFERS'}: {r['name']}: quoted {r['known']}, recomputed {r['recomputed']}")
        say(f"regression: {sum(r['ok'] for r in reg)} of {len(reg)} checks identical; quoted numbers: {sum(r['match'] for r in kn)} of {len(kn)} reproduced")
        record.update(regression=reg, quoted_numbers=kn)
        if args.regression_only:
            say('regression only: no table computed, nothing written.')
            return dict(regression=reg, quoted_numbers=kn)
    else:
        say('code test on synthetic arrays: pins of the inputs, the regression and the quoted numbers are skipped')
    items, text = {}, [f"E3.6R{' (SYNTHETIC ARRAYS: code test, no statements)' if test else ''} | config {cfg_hash}",
                       'Descriptive tables from frozen result files; no simulation, no verdict. Intervals: 95 % over the devices unless stated.', '']
    for name, fn in (('Z5', lambda: item_z5(F, cfg, cfg2, sizes)), ('Z12', lambda: item_z12(F, cfg, cfg3, sizes)),
                     ('R2C4', lambda: item_r2c4(F, cfg, cfg3, cfg36, sizes)), ('R1Q3d', lambda: item_r1q3d(F, cfg, cfg3, sizes)),
                     ('R2Q3d', lambda: item_r2q3d(F, cfg, cfg71)), ('E35', lambda: item_e35(F, cfg, cfg3, sizes)),
                     ('E37', lambda: item_e37(F, cfg, cfg3, sizes)), ('CNdr', lambda: item_cndr(F, cfg, cfg3))):
        items[name], T = fn()
        text += T + ['']
        say(f'item {name}: done')
    record['items'] = items
    record['not_included'] = cfg['not_included']
    os.makedirs(out_dir, exist_ok=True)
    sfx = '_synthetic' if test else ''
    with open(os.path.join(out_dir, f'E36R_summary{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, f'E36R_summary{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(text) + '\n')
    say('\n' + '\n'.join(text))
    say(f'E3.6R finished: E36R_summary{sfx}.json and .txt written')
    return record


if __name__ == '__main__':
    main()
