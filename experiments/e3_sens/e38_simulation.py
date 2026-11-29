"""E3.8: the last two unrun sensitivity analyses named in the E1 plan, mapping headroom 1.25x and drift_scale 1.5
(plan in e38_config.json).

The E1 plan (e1_config.json, later_sensitivity_E3) lists among others "drift_scale 0.5 / 1.5 / 2.0" and "mapping headroom
1.25x". E3 part S ran drift_scale 0.5, 0.8, 1.25 and 2 (1.5 lay between its levels 1.25 and 2) and no mapping headroom.
E3.8 simulates three cells of the part-S design (CL2N + PCMLike, weekly writes, 5 classes per session, the 12 policies,
the 7 offsets after the last write, the part-S metrics, statistics, rules SE1 / SE2 and margins) on the same 10 new
device seeds and the same random streams:
  default   headroom 1, drift_scale 1: the E2 primary setting (the ref cell of part S) on the new devices, the paired control
  h1.25     mapping reference w_ref = 1.25 x the largest |w| of the base class vectors: the largest base weight maps to
            0.8 g_max and every conductance target moves down by the factor 0.8 (nothing is clipped)
  d1.5      drift_scale 1.5 (every drift exponent x 1.5), headroom 1
Statements T1-T3 are judged on h1.25 and d1.5 (the same labels are reported for default). The paired contrasts h1.25 -
default and d1.5 - default (same devices, same draws) describe the effect of the changed factor; the published part-S
cells (device seeds 0-9) are quoted beside them, never pooled.

How the cells are simulated (no frozen file is edited)
  program38            e2_sim.program with w_ref = h x the base maximum (same random streams, same expressions; h = 1
                       gives e2_sim.program bit for bit)
  simulate_last38      e3_sim.simulate_last unchanged; while it runs, its module-level program() is replaced by
                       program38 with the cell's h (and restored afterwards, also after an error); every device seed must
                       pass through program38, otherwise the call stops
  open loop            OL1 / OL2 / OL2t as in part S: nominal model drift_scale 1, true model the cell's drift_scale, on
                       the target conductances of the cell's mapping; mu_nom = the conductance-weighted mean exponent of the
                       nominal model over these targets (part S: a datasheet exponent of the programmed targets)
Before any new number the run reproduces published numbers bit for bit through the same code, otherwise it stops and
writes nothing:
  R1  E3 part S, cell ref (CIFAR-100): the 12 policies, acc_sess, gain_group, the open-loop tables and mu_nom against
      results/e3_cifar100_S.npz and E3_decision_cifar100.json, at the regression seeds (0 and 9)
  R2  E2, CL2N + PCMLike of the run's data set, the 9 policies shared with E2 at the last session, the same seeds:
      metrics and acc_sess against ../e2_comp/results/e2_<dataset>_CL2N_PCMLike.npz, gain_group against the Linux rerun of
      the same file in ../e2_comp/results_linux (the published file was written on another platform, where the continuous
      gain_group differs in the last bits; the accuracies do not; as E3.9)
  R3  E3 part S, cells d1.25 and d2 (CIFAR-100): as R1 (the drift_scale path of the new code)
Identities (any failure stops the run and writes nothing): no target clipped in a cell with headroom > 1 (cells with
headroom 1 report n_clipped, as part S); the largest base target at g_max / h; S0 and
S1 predict the same classes; OL2 = OL2t in the cells with drift_scale 1; the cells of a contrast have the same device
seeds in the same order and the same programming and exponent draws (and, for equal mappings, the same programmed
conductances).

Usage:  python run_step.py --tag cifar100 e38_simulation.py --dataset cifar100 --plan_sha256 <canonical SHA-256 of the plan>
        python run_step.py --tag mini_imagenet e38_simulation.py --dataset mini_imagenet --plan_sha256 <...>
        --regressions_only: R1-R3 and the quoted cells on the published files only (allowed while the plan is a DRAFT)
        --synthetic <folder> --reference <folder>: code test on synthetic features and synthetic reference files
          (device seeds 900-909 only)
Outputs (results/): e38_<dataset>_runs.npz (every per-seed array), E38_<dataset>.json, E38_<dataset>.txt
"""
import argparse
import contextlib
import hashlib
import json
import math
import os
import time
import numpy as np

import e3_sim as e3s                # I import it first: it puts ../e1_fscil and ../e2_comp on the path
import e2_sim as es
import e2_rules as er
import e3_rules as r3
import fscil_sim as fs
import pcm_model as pm
import e1_2_g0_simulation as e12
import e3_simulation as e3sim      # I reuse its helpers (E3 code, unchanged)

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.normpath(os.path.join(HERE, '..'))
PLAN = 'e38_config.json'
DAY = e3s.DAY
READ_MODELS = e3s.READ_MODELS
METRICS = list(e3s.METRICS)
KEYS = METRICS + ['acc_sess']
POLICIES = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']   # I keep the order of e3_simulation.run_part_S
E2_POLICIES = list(e3s.E2_SHARED)                                                       # these are the 9 policies that E2 also simulated
OPEN_LOOP = list(e3s.OPEN_LOOP)
REP, MODEL = 'CL2N', 'PCMLike'
FLAT_BOUNDARY_REL = float(np.exp((0.0244 - 0.049) / 0.0155))     # above this g / g_max the PCMLike mean exponent is constant (0.049)
say = e3sim.say
E3S_PROGRAM = e3s.program                                         # I keep the frozen e3_sim.program and check that every call restores it


# ---------------------------------------------------------------- hashes (as e33_simulation.sha256_lf / arrays_sha256)
def sha256_lf(path):
    """SHA-256 of a text file with CRLF line ends normalized to LF (the same on Windows and Linux checkouts)."""
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read().replace(b'\r\n', b'\n')).hexdigest()


def arrays_sha256(z):
    """SHA-256 of the arrays of a feature file in the order of their sorted names (the hash of E1.1 and E2)."""
    fh = hashlib.sha256()
    for key in sorted(z.files):
        fh.update(np.ascontiguousarray(z[key]).tobytes())
    return fh.hexdigest()


def _sha(*arrays):
    h = hashlib.sha256()
    for a in arrays:
        h.update(np.ascontiguousarray(a).tobytes())
    return h.hexdigest()


# ---------------------------------------------------------------- the mapping
def w_ref_of(task, headroom):
    """Mapping reference: headroom x the largest |w| of the base class vectors (E1-E3: headroom 1)."""
    P, sess = task['P'], task['sess']
    return float(headroom) * np.abs(P[sess == 0]).max()


def program38(model, task, seed, headroom):
    """e2_sim.program (same random streams and expressions) with w_ref = headroom x the base maximum."""
    P = task['P']
    C, d = P.shape
    arr = pm.DifferentialArray(model, C, d, w_ref_of(task, headroom), fs.rng_for(seed, es.STREAM_PROG).standard_normal((2, C, d)),
                               fs.rng_for(seed, es.STREAM_NU).standard_normal((2, C, d)))
    n_clipped = arr.program_columns(np.arange(C), P)
    return arr, n_clipped


def active_targets38(model, task, headroom):
    """e3_sim.active_targets with the mapping of the cell: active-device target of every weight, per session."""
    P, sess = task['P'], task['sess']
    w_ref = w_ref_of(task, headroom)
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max)
    return [g[sess == s].ravel() for s in range(int(sess.max()) + 1)]


def weighted_mean_mu38(model, task, headroom):
    """e3_sim.weighted_mean_mu with the mapping of the cell: conductance-weighted mean of the mean drift exponent over the
    active-device targets of all class vectors."""
    P = task['P']
    w_ref = w_ref_of(task, headroom)
    g = np.minimum(np.abs(P) * (model.g_max / w_ref), model.g_max).ravel()
    mu, _ = model.nu_params(g)
    return float((g * mu).sum() / g.sum())


def open_loop_tables38(nominal, true_model, task, write_times, dts, mu_nom, headroom):
    """e3_sim.open_loop_tables on the targets of the cell's mapping: dict name -> array (n_offsets, K + 1)."""
    K = len(write_times) - 1
    g_nom, g_true = active_targets38(nominal, task, headroom), active_targets38(true_model, task, headroom)
    out = {n: np.empty((len(dts), K + 1)) for n in OPEN_LOOP}
    for j, dt in enumerate(dts):
        for s in range(K + 1):
            age = write_times[K] + dt - write_times[s]
            out['OL1'][j, s] = ((age + nominal.t_0) / nominal.t_0) ** (mu_nom * nominal.drift_scale)
            f = nominal.mean_drift_factor(g_nom[s], age)
            out['OL2'][j, s] = g_nom[s].sum() / (g_nom[s] * f).sum()
            ft = true_model.mean_drift_factor(g_true[s], age)
            out['OL2t'][j, s] = g_true[s].sum() / (g_true[s] * ft).sum()
    return out


def target_stats(model, task, headroom):
    """Target conductances of the active devices (no random numbers): design quantities of a mapping. relative_prog_sigma:
    sum of the programming-noise SD over sum of the targets (active devices with a target above 0); relative_prog_sigma_pair:
    the same with both devices of every pair (the idle device is programmed at 0 and has the SD prog_sigma(0)); relative_read_q:
    the conductance-weighted mean of the relative 1/f read-noise coefficient read_q of the device model; weighted_sigma_nu: the
    conductance-weighted mean of the device-to-device spread sigma_nu of the drift exponent over the active targets."""
    P, sess = task['P'], task['sess']
    w_ref = w_ref_of(task, headroom)
    rel = np.abs(P) / w_ref                                               # this is target / g_max before clipping
    g = np.minimum(rel, 1.0)
    mu, _ = model.nu_params(g * model.g_max)
    gw = g.ravel()
    gp = np.minimum(np.maximum(P, 0.0) / w_ref, 1.0).ravel() * model.g_max           # target of G+ (0 for a negative weight)
    gm = np.minimum(np.maximum(-P, 0.0) / w_ref, 1.0).ravel() * model.g_max          # target of G- (0 for a positive weight)
    _, sig = model.nu_params(gw[gw > 0] * model.g_max)
    return dict(headroom=float(headroom), max_base_target_rel=float(g[sess == 0].max()), max_target_rel=float(g.max()),
                mean_target_rel=float(g.mean()), median_target_rel=float(np.median(g)),
                share_below_flat_boundary=float((g < FLAT_BOUNDARY_REL).mean()), flat_boundary_rel=FLAT_BOUNDARY_REL,
                share_clipped=float((rel > 1.0 + 1e-9).mean()), share_zero=float((g == 0).mean()),
                weighted_mean_mu=float((gw * mu.ravel()).sum() / gw.sum()), mean_mu=float(mu.mean()),
                relative_prog_sigma=float(model.prog_sigma(gw[gw > 0] * model.g_max).sum() / (gw[gw > 0] * model.g_max).sum()),
                relative_read_q=float((model.read_q(gw[gw > 0] * model.g_max) * gw[gw > 0]).sum() / gw[gw > 0].sum()),
                relative_prog_sigma_pair=float((model.prog_sigma(gp) + model.prog_sigma(gm)).sum() / (gw * model.g_max).sum()),
                weighted_sigma_nu=float((gw[gw > 0] * sig).sum() / gw[gw > 0].sum()))


@contextlib.contextmanager
def headroom_mapping(headroom, calls):
    """Replace e3_sim.program by program38 with this headroom while the block runs (restored afterwards, also after an
    error). Every call is recorded in `calls` (with hashes of its draws and of its programmed conductances)."""
    original = e3s.program
    if getattr(original, 'e38_headroom', None) is not None:
        raise RuntimeError('the headroom mapping is already in place: nested use is not allowed')

    def program(model, task, seed, floor_rel=None):
        if floor_rel is not None:
            raise ValueError('the floor mapping is not part of E3.8')
        arr, n_clipped = program38(model, task, seed, headroom)
        calls.append(dict(seed=int(seed), w_ref=float(arr.w_ref[0]), n_clipped=int(n_clipped),
                          max_base_target_rel=float(arr.g_target[:, task['sess'] == 0].max() / model.g_max),
                          max_target_rel=float(arr.g_target.max() / model.g_max),
                          draws_sha256=_sha(arr.z_prog, arr.z_nu), g_prog_sha256=_sha(arr.g_prog)))
        return arr, n_clipped
    program.e38_headroom = float(headroom)
    e3s.program = program
    try:
        yield
    finally:
        e3s.program = original


def simulate_last38(task, model, seeds, write_times, dts, policies, headroom, ol=None):
    """e3_sim.simulate_last (unchanged) with the mapping of the cell. res gets 'programmed': one record per device seed."""
    calls = []
    with headroom_mapping(headroom, calls):
        res = e3s.simulate_last(task, model, seeds, write_times, dts, policies, ol=ol)
    if [c['seed'] for c in calls] != [int(s) for s in seeds]:
        raise RuntimeError('the headroom mapping was not applied to every device seed')
    res['programmed'] = calls
    return res


def run_cell(task, nominal, seeds, write_times, dts, headroom, drift_scale):
    """One cell of the part-S design: the true model (drift_scale of the cell), mu_nom of the nominal model on the
    cell's targets, the open-loop tables and the 12 policies."""
    model = e3s.make_model(MODEL, dict(nominal_params(nominal)), drift_scale=float(drift_scale))
    mu_nom = round(weighted_mean_mu38(nominal, task, headroom), 4)
    ol = open_loop_tables38(nominal, model, task, write_times, dts, mu_nom, headroom)
    res = simulate_last38(task, model, seeds, write_times, dts, POLICIES, headroom, ol=ol)
    return res, ol, mu_nom


def nominal_params(model):
    """The device parameters of a PCMLike model (as in e3_config.json common.device_params.PCMLike)."""
    return dict(g_max=model.g_max, t_0=model.t_0, t_read=model.t_read, prog_noise_scale=model.prog_noise_scale,
                read_noise_scale=model.read_noise_scale, drift_scale=model.drift_scale)


# ---------------------------------------------------------------- the record of a cell (part S rules, unchanged)
def newest_per_seed(res, names, K, rm='IND'):
    """S2 - Hs on the accuracy of the newest session (session K), per seed and offset (pp)."""
    ri = READ_MODELS.index(rm)
    return (res['acc_sess'][:, ri, names.index('S2'), :, K] - res['acc_sess'][:, ri, names.index('Hs'), :, K]) * 100


def newest_residual(res, names, cfg3, K, rm='IND'):
    """S2 - Hs on the newest-session accuracy at the 7 offsets (pp, paired over the devices)."""
    d = newest_per_seed(res, names, K, rm)
    return [er.paired(d[:, j], cfg3) for j in range(d.shape[1])]


def cell_record(res, names, cfg3, dn, j_dec, K, ol=None):
    """e3_rules.sensitivity_point (g0, SE1, S2 - Hs, S1 - H, removal, SE2, OL1 - Hs, OL2 - Hs) plus the newest-session
    residual and the reported quantities of part S. names: the policies of res (12 for a part-S cell, 9 for an E2 cell)."""
    pt = r3.sensitivity_point(res, names, cfg3, dn, j_dec)
    pt['newest_S2_minus_Hs'] = newest_residual(res, names, cfg3, K)
    pt['capture_1min'] = {p: float(np.mean(res['capture'][:, 0, names.index(p), 0]) * 100) for p in names}
    pt['acc_all_1h'] = {p: float(np.mean(res['acc_all'][:, 0, names.index(p), j_dec]) * 100) for p in names}
    pt['levels_1h_IND'] = {p: {m: float(np.mean(res[m][:, 0, names.index(p), j_dec]) * 100) for m in ('acc_base', 'acc_novel', 'acc_all')}
                           for p in ('S0', 'S2', 'H', 'Hs') if p in names}
    pt['newest_level_1h_IND'] = {p: float(np.mean(res['acc_sess'][:, 0, names.index(p), j_dec, K]) * 100) for p in ('S2', 'Hs')}
    if ol is not None:
        pt['open_loop_model_error'] = e3sim.open_loop_model_error(res, ol)
    if 's0_s1_pred_mismatch' in res:
        pt['s0_s1_mismatch'] = int(np.asarray(res['s0_s1_pred_mismatch']).sum())
    if 'OL2' in names and 'OL2t' in names:
        pt['ol2_equals_ol2t'] = bool(all(np.array_equal(res[m][:, :, names.index('OL2')], res[m][:, :, names.index('OL2t')], equal_nan=True)
                                         for m in METRICS))
    return pt


def identities(res, headroom, drift_scale, rec):
    """The identities of one cell; returns the list of failures (empty: all hold)."""
    bad = []
    pr = res['programmed']
    if headroom > 1.0 and (any(c['n_clipped'] for c in pr) or int(np.asarray(res['n_clipped']).sum())):
        bad.append('targets clipped under the headroom mapping')       # at headroom 1 I only report clipping: it is the E1 design for later columns
    if any(abs(c['max_base_target_rel'] * headroom - 1.0) > 1e-12 for c in pr):
        bad.append('the largest base target is not at g_max / headroom')
    if rec.get('s0_s1_mismatch', 0):
        bad.append('S0 and S1 predict different classes')
    if drift_scale == 1.0 and not rec.get('ol2_equals_ol2t', False):
        bad.append('OL2 differs from OL2t without a drift-parameter mismatch')
    return bad


# ---------------------------------------------------------------- paired contrasts between cells (same devices)
def direction(st):
    """UP / DOWN if the 90 % interval lies entirely above / below 0, otherwise NOT SHOWN (pre-specified quantities only)."""
    return 'UP' if st['lo90'] > 0 else ('DOWN' if st['hi90'] < 0 else 'NOT SHOWN')


def excludes_0(st):
    return bool(st['lo90'] > 0 or st['hi90'] < 0)


def within_margin(st, margin):
    """the 90 % interval lies inside (-margin, +margin)"""
    return bool(st['lo90'] > -margin and st['hi90'] < margin)


def pairing_ok(res_a, res_b, same_mapping):
    """The two cells have the same device seeds in the same order and the same programming and exponent draws; with the
    same mapping they also have the same programmed conductances."""
    pa, pb = res_a['programmed'], res_b['programmed']
    if [c['seed'] for c in pa] != [c['seed'] for c in pb]:
        return False
    if any(a['draws_sha256'] != b['draws_sha256'] for a, b in zip(pa, pb)):
        return False
    if same_mapping and any(a['g_prog_sha256'] != b['g_prog_sha256'] for a, b in zip(pa, pb)):
        return False
    return True


def paired_contrast(res_a, res_b, cfg3, dn, j_dec, K, rec_a, rec_b, directions=True):
    """cell a - cell b on the same devices. Every per-seed quantity gets the interval of part F (e3_rules.diff between two
    runs on the same seeds, then e2_rules.paired: mean, SE over the 10 devices, 90 % CI = mean +- t(0.95, 9) SE).
    Pre-specified (a direction and the margin clause): g0, the newest-session S2 - Hs (signed) and the all-class accuracy of
    S2, each at the decision offset. Values only (whether the interval excludes 0, counted as k of N; no direction): the
    other offsets and the 28 per-test contrasts of S2 - Hs. |newest S2 - Hs| of each cell at the decision offset and its
    change are values (no interval). r_max and removal are statistics over all devices: point differences, no interval.
    directions=False (a reported data set): the pre-specified quantities keep their values, intervals and margin flag, and
    their direction is None (no direction may be stated)."""
    P_ = POLICIES
    mg = float(cfg3['rules']['equivalence_margin_pp'])

    def g0_seed(res):
        return r3.diff(res, P_, 'H', res, P_, 'S1', 'acc_base', 'SAME')[:, j_dec]

    def val(d):
        st = er.paired(d, cfg3)
        return dict(st, excludes_0=excludes_0(st))

    def pre(d):
        st = val(d)
        return dict(st, direction=direction(st) if directions else None, within_margin=within_margin(st, mg))
    out = dict(method='part F: per-seed difference of the two cells (same device seeds and draws), e2_rules.paired, 90 % CI = mean +- t(0.95, 9) SE',
               prespecified_offset=dn[j_dec])
    out['g0'] = pre(g0_seed(res_a) - g0_seed(res_b))
    na, nb = newest_per_seed(res_a, P_, K), newest_per_seed(res_b, P_, K)
    out['newest_S2_minus_Hs'] = [dict(val(na[:, j] - nb[:, j]), offset=dn[j]) for j in range(len(dn))]
    out['newest_S2_minus_Hs_1h'] = dict(pre(na[:, j_dec] - nb[:, j_dec]), offset=dn[j_dec])
    ma, mb = abs(rec_a['newest_S2_minus_Hs'][j_dec]['mean']), abs(rec_b['newest_S2_minus_Hs'][j_dec]['mean'])
    out['newest_abs_1h'] = dict(a=float(ma), b=float(mb), difference=float(ma - mb), interval=None, claim='value only')
    s2 = r3.diff(res_a, P_, 'S2', res_b, P_, 'S2', 'acc_all', 'IND')
    out['S2_acc_all'] = [dict(val(s2[:, j]), offset=dn[j]) for j in range(len(dn))]
    out['S2_acc_all_1h'] = dict(pre(s2[:, j_dec]), offset=dn[j_dec])
    tests = []
    for metric in r3.Q1_METRICS:
        da = r3.diff(res_a, P_, 'S2', res_a, P_, 'Hs', metric, 'IND')
        db = r3.diff(res_b, P_, 'S2', res_b, P_, 'Hs', metric, 'IND')
        for j, name in enumerate(dn):
            tests.append(dict(val(da[:, j] - db[:, j]), metric=metric, offset=name))
    out['S2_minus_Hs_tests'] = tests
    other = [j for j in range(len(dn)) if j != j_dec]
    out['values_only'] = dict(
        newest_other_offsets=dict(k=sum(out['newest_S2_minus_Hs'][j]['excludes_0'] for j in other), n=len(other)),
        S2_acc_all_other_offsets=dict(k=sum(out['S2_acc_all'][j]['excludes_0'] for j in other), n=len(other)),
        S2_minus_Hs_tests=dict(k=sum(t['excludes_0'] for t in tests), n=len(tests)))
    for key, a, b in (('r_max_S2_minus_Hs', rec_a['S2_Hs']['r_max'], rec_b['S2_Hs']['r_max']),
                      ('r_max_S1_minus_H', rec_a['S1_H']['r_max'], rec_b['S1_H']['r_max']),
                      ('removal_pct', rec_a['removal'] * 100, rec_b['removal'] * 100)):
        out[key] = dict(a=float(a), b=float(b), difference=float(a - b), interval=None, direction='NO INTERVAL')
    return out


# ---------------------------------------------------------------- published cells (quoted, never pooled)
def e2_cell(path, seeds_all, K):
    """The 9 policies shared with E2 at the last session from an E2 result file, as a res dict of simulate_last."""
    with np.load(path) as z:
        meta = json.loads(str(z['meta_json']))
        names2 = [p[0] if isinstance(p, list) else p for p in meta['policies']]
        if list(meta.get('seeds', [])) != list(seeds_all) or not all(p in names2 for p in E2_POLICIES):
            raise SystemExit(f'{os.path.basename(path)}: seeds or policies are not those of the plan: stop')
        res = {m: np.stack([z[m][:, :, names2.index(p), K] for p in E2_POLICIES], axis=2) for m in KEYS}
    return res


def quoted_cell(qid, files, cfg, cfg3, dn, j_dec, K):
    """A published cell quoted beside a cell of E3.8: a part-S cell (ref, d1.25, d2; CIFAR-100, device seeds 0-9) from
    results/e3_cifar100_S.npz with the part-S rules, whose numbers must equal E3_decision_cifar100.json, or the E2 cell
    CL2N + PCMLike (qid e2; device seeds 0-9) of the run's data set."""
    seeds_q = cfg['quoted']['seeds'] if not files.get('test') else cfg['common']['seeds_code_test']
    if qid != 'e2':
        with np.load(files['e3_S']) as z:
            res = {m: z[f'{qid}_{m}'] for m in KEYS + ['gain_group']}
            ol = {n: z[f'{qid}_table_{n}'] for n in OPEN_LOOP}
        rec = cell_record(res, POLICIES, cfg3, dn, j_dec, K, ol=ol)
        dec = e3sim.load_json(files['e3_decision'])
        pub = [p for p in dec['results']['S'] if p['id'] == qid][0]
        same = all(abs(a - b) == 0 for a, b in ((rec['g0']['mean'], pub['g0']['mean']), (rec['S2_Hs']['r_max'], pub['S2_Hs']['r_max']),
                                                 (rec['S1_H']['r_max'], pub['S1_H']['r_max']), (rec['removal'], pub['removal'])))
        if not same or rec['SE1'] != pub['SE1'] or rec['SE2'] != pub['SE2']:
            raise SystemExit(f'the quoted part-S cell {qid} computed from e3_cifar100_S.npz differs from E3_decision_cifar100.json: stop')
        rec.update(source=f'E3 part S, cell {qid} (results/e3_cifar100_S.npz, E3_decision_cifar100.json)', mu_nom=pub['mu_nom'],
                   n_clipped=pub['n_clipped'], policies=POLICIES, spec=pub.get('spec'))
    else:
        res = e2_cell(files['e2'], seeds_q, K)
        rec = cell_record(res, E2_POLICIES, cfg3, dn, j_dec, K)
        rec.update(source=f'E2, CL2N + PCMLike ({os.path.basename(files["e2"])})', policies=E2_POLICIES)
    rec['id'] = qid
    rec['device_seeds'] = seeds_q
    return rec


def quote_against_plan(quote, cfg, dataset, j_dec):
    """Real run: the quoted cell at the rounding of known_before_freezing equals the numbers the plan records."""
    k = cfg['known_before_freezing']['quoted_cells'][dataset][quote['id']]
    pairs = [('g0', round(quote['g0']['mean'], 2), k['g0_H_minus_S1_base_1h']['mean']),
             ('r_max S1 - H', round(quote['S1_H']['r_max'], 3), k['r_max_S1_minus_H']),
             ('r_max S2 - Hs', round(quote['S2_Hs']['r_max'], 3), k['r_max_S2_minus_Hs']),
             ('removal', round(quote['removal'] * 100, 1), k['removal_pct']),
             ('newest 1 h', round(quote['newest_S2_minus_Hs'][j_dec]['mean'], 2), k['newest_S2_minus_Hs_1h']['mean']),
             ('T3 inside', 28 - quote['S2_Hs']['n_failing'], k['S2_minus_Hs_inside'])]
    return [n for n, a, b in pairs if a != b]


# ---------------------------------------------------------------- regressions (published numbers, bit for bit)
def regression_partS(gid, drift_scale, task, nominal, seeds_reg, rows, wt, dts, files, fhash, dep):
    """R1 (gid ref) / R3 (gid d1.25, d2): the part-S cell through run_cell with headroom 1 = results/e3_cifar100_S.npz at
    the given rows (every metric, acc_sess, gain_group, the three open-loop tables) and mu_nom = the decision file."""
    t0 = time.time()
    dec = e3sim.load_json(files['e3_decision'])
    pub = [p for p in dec['results']['S'] if p['id'] == gid]
    meta_ok = bool(dec.get('config_sha256') == dep['configs']['e3']['canonical_sha256'] and dec.get('features_sha256') == fhash
                   and dec.get('validity', {}).get('verdicts_allowed') is True and len(pub) == 1
                   and float(pub[0].get('spec', {}).get('drift_scale', 1.0)) == float(drift_scale))
    res, ol, mu_nom = run_cell(task, nominal, seeds_reg, wt, dts, 1.0, drift_scale)
    bad, n = [], 0
    with np.load(files['e3_S']) as z:
        for m in KEYS + ['gain_group']:
            b = z[f'{gid}_{m}'][rows]
            n += b.size
            if res[m].shape != b.shape or not np.array_equal(res[m], b, equal_nan=True):
                bad.append(m)
        for nm in OPEN_LOOP:
            b = z[f'{gid}_table_{nm}']
            n += b.size
            if ol[nm].shape != b.shape or not np.array_equal(ol[nm], b, equal_nan=True):
                bad.append(f'table_{nm}')
    if not pub or mu_nom != pub[0]['mu_nom']:
        bad.append(f'mu_nom {mu_nom}')
    return dict(ok=bool(meta_ok and not bad), file_matches=meta_ok, mismatching=bad, values=int(n), seconds=round(time.time() - t0, 1))


def regression_R2(task, model, seeds_reg, rows, wt, dts, files, fhash, dep):
    """R2: the 9 policies shared with E2 at the last session through simulate_last38 with headroom 1 = the E2 file."""
    t0 = time.time()
    K = len(wt) - 1
    res = simulate_last38(task, model, seeds_reg, wt, dts, E2_POLICIES, 1.0)
    bad, n, meta_ok = [], 0, True
    for key, ms in (('e2', KEYS), ('e2_gain', ['gain_group'])):
        with np.load(files[key]) as z:
            meta = json.loads(str(z['meta_json']))
            names2 = [p[0] if isinstance(p, list) else p for p in meta['policies']]
            ok = bool(meta.get('config_sha256') == dep['configs']['e2']['canonical_sha256'] and meta.get('features_sha256') == fhash
                      and all(p in names2 for p in E2_POLICIES))
            meta_ok = meta_ok and ok
            if not ok:
                continue
            for m in ms:
                if m == 'gain_group':
                    b = z[m][rows][:, K]
                    n += b.size
                    if res[m].shape != b.shape or not np.array_equal(res[m], b, equal_nan=True):
                        bad.append(m)
                    continue
                for pi, p in enumerate(E2_POLICIES):
                    b = z[m][rows][:, :, names2.index(p), K]
                    n += b.size
                    if res[m][:, :, pi].shape != b.shape or not np.array_equal(res[m][:, :, pi], b, equal_nan=True):
                        bad.append(f'{m}/{p}')
    return dict(ok=bool(meta_ok and not bad), file_matches=meta_ok, mismatching=bad, values=int(n), seconds=round(time.time() - t0, 1))


# ---------------------------------------------------------------- statements
def statements(rec, cfg, dataset, cid):
    """Labels T1-T3 and the reported T4 of one cell. A label counts as a statement only for a statement cell on the
    statement data set; every cell flagged in_all_tested_conditions on that data set enters 'in all tested conditions'."""
    q = rec['S2_Hs']
    sd = dataset == cfg['statements']['statement_dataset']
    C = cfg['cells'][cid]
    return dict(cell=cid, dataset=dataset, role=C['role'] if sd else 'reported',
                T1='PRESENT' if rec['SE1'] else 'NOT PRESENT',
                T2='REMOVED' if rec['SE2'] else 'NOT REMOVED',
                T3=q['verdict'], T3_reading=q['reading'], T3_inside=28 - q['n_failing'],
                T4=[dict(offset=dn, mean=round(float(s['mean']), 4), lo90=round(float(s['lo90']), 4), hi90=round(float(s['hi90']), 4))
                    for dn, s in zip(cfg['common']['eval_offset_names'], rec['newest_S2_minus_Hs'])],
                extends=bool(rec['SE1'] and rec['SE2']),
                counts_as_statement=bool(sd and C['role'] == 'statement'),
                in_all_tested_conditions=bool(sd and C['in_all_tested_conditions']))


def all_tested_conditions(sts):
    """The part-S phrase 'in all tested conditions' is kept only if T1 and T2 hold in every counted cell."""
    cells = [s for s in sts.values() if s['in_all_tested_conditions']]
    return dict(cells=[s['cell'] for s in cells], holds=bool(cells and all(s['extends'] for s in cells)),
                failing=[s['cell'] for s in cells if not s['extends']])


def sg(x, d=3):
    """a signed number with d decimals; a value that prints as zero is printed without a sign"""
    t = f'{x:+.{d}f}'
    return f'{0.0:.{d}f}' if float(t) == 0.0 else t


def sgd(x, d=3):
    """a signed bound for a direction sentence or the pre-specified line: a nonzero bound that rounds to zero keeps its
    sign (+0.000 / -0.000), so that a bound above 0 never reads as 0; an exact zero is printed without a sign"""
    return f'{0.0:.{d}f}' if x == 0 else f'{x:+.{d}f}'


def ci3d(st):
    """the mean as in ci3 and the 90 % bounds with sgd (direction sentences and the pre-specified line)"""
    return f"{sg(st['mean'])} [{sgd(st['lo90'])}, {sgd(st['hi90'])}]"


def ci3(st):
    """mean and 90 % bounds with 3 decimals (the format of every sentence and summary)"""
    return f"{sg(st['mean'])} [{sg(st['lo90'])}, {sg(st['hi90'])}]"


def removal_text(x):
    """the removal share in %: 1 decimal; 2 decimals within 0.05 of the 90 % threshold; 3 decimals, truncated, in
    [89.995, 90), so that a share below 90 % never prints as 90"""
    p = x * 100
    if 89.995 <= p < 90.0:
        return f'{math.floor(p * 1000) / 1000:.3f}'
    return f'{p:.2f}' if 89.95 <= p < 90.05 else f'{p:.1f}'


def removal_diff_text(a_pct, b_pct):
    """the difference of two removal shares (%), computed from the shares as printed by removal_text and given with the
    larger number of their decimals, so that the three printed numbers add up"""
    ta, tb = removal_text(a_pct / 100), removal_text(b_pct / 100)
    d = max(len(ta.split('.')[1]), len(tb.split('.')[1]))
    return sg(float(ta) - float(tb), d)


def quote_label(q):
    return 'the E2 cell' if q['id'] == 'e2' else f"part-S cell {q['id']}"


def sentences(st, rec, quotes, cfg, cid):
    """The wording of the plan for the labels of one cell, filled with the numbers of the run."""
    W = cfg['statements']['wording']
    g, q, j = rec['g0'], rec['S2_Hs'], cfg['common']['eval_offset_names'].index('1 h')
    qtxt = '; '.join(f"{quote_label(x)} (device seeds 0-9) {sg(x['newest_S2_minus_Hs'][j]['mean'])} pp" for x in quotes) or 'no published cell'
    vals = dict(condition=cfg['cells'][cid]['text'], g0=ci3(g), removal=removal_text(rec['removal']), inside=28 - q['n_failing'],
                reading=q['reading'] or '', r_max=f"{q['r_max']:.3f}", r_max_test=q['r_max_test'], newest=ci3(rec['newest_S2_minus_Hs'][j]),
                quoted=qtxt)
    return [W['T1'][st['T1']].format(**vals), W['T2'][st['T2']].format(**vals), W['T3'][st['T3']].format(**vals), W['T4'].format(**vals)]


PRESPECIFIED = (('g0', 'the H - S1 base accuracy at 1 h (the recency bias)'),
                ('newest_S2_minus_Hs_1h', 'S2 - Hs on the newest-session accuracy at 1 h (signed; negative = S2 below Hs)'),
                ('S2_acc_all_1h', 'the all-class accuracy of S2 at 1 h'))


def contrast_sentences(con, cfg, cid, j_dec, statement=True):
    """The wording of the plan for the paired contrast cid - default: the three pre-specified quantities at the decision
    offset (on the statement data set a direction or a not-shown sentence, on a reported data set the reported sentence
    without a direction; the margin clause whenever the 90 % interval lies inside the margin), |newest S2 - Hs| as values,
    the count of the values-only intervals, and the point differences of r_max and removal."""
    W = cfg['contrasts']['wording']
    C = cfg['cells'][cid]
    out = []
    for key, name in PRESPECIFIED:
        st = con[key]
        v = dict(change=C['change'], condition=C['text'], quantity=name, unit='pp', mean=sg(st['mean']), abs_mean=f"{abs(st['mean']):.3f}",
                 lo90=sg(st['lo90']), hi90=sg(st['hi90']), verb='raised' if st['direction'] == 'UP' else 'lowered',
                 margin_clause=W['margin_clause'] if st['within_margin'] else '')
        if not statement:
            out.append(W['reported'].format(**v))
        elif st['direction'] in ('UP', 'DOWN'):
            out.append(W['direction'].format(**dict(v, lo90=sgd(st['lo90']), hi90=sgd(st['hi90']))))
        else:
            out.append(W['not_shown'].format(**v))
    x = con['newest_abs_1h']
    out.append(W['size_value'].format(condition=C['text'], a=f"{x['a']:.3f}", b=f"{x['b']:.3f}", difference=sg(x['difference'])))
    vo = con['values_only']
    out.append(W['values_only'].format(k_newest=vo['newest_other_offsets']['k'], n_newest=vo['newest_other_offsets']['n'],
                                       k_s2=vo['S2_acc_all_other_offsets']['k'], n_s2=vo['S2_acc_all_other_offsets']['n'],
                                       k_tests=vo['S2_minus_Hs_tests']['k'], n_tests=vo['S2_minus_Hs_tests']['n']))
    x = con['r_max_S2_minus_Hs']
    out.append(W['point_only'].format(quantity='r_max of S2 - Hs', condition=C['text'], a=f"{x['a']:.3f}", b=f"{x['b']:.3f}", unit='pp',
                                      difference=sg(x['difference']), diff_unit='pp'))
    x = con['removal_pct']
    out.append(W['point_only'].format(quantity='The share of the bias removed', condition=C['text'], a=removal_text(x['a'] / 100),
                                      b=removal_text(x['b'] / 100), unit='%', difference=removal_diff_text(x['a'], x['b']), diff_unit='percentage points'))
    return out


def wording(cfg, dataset, sts, recs, quotes, cons, atc, j_dec):
    """The wording of one run: the T1-T4 sentences of every cell counted in 'in all tested conditions', the contrast
    sentences (reported form on a reported data set) and the all-tested-conditions sentence. main() calls it in every
    run; a code test stores the result labelled synthetic."""
    cells = {cid: sentences(sts[cid], recs[cid], [quotes[q] for q in quotes_for(cfg, cid, dataset)], cfg, cid)
             for cid in cfg['cells'] if sts[cid]['in_all_tested_conditions']}
    cons_w = {a: contrast_sentences(cons[f'{a} - {b}'], cfg, a, j_dec, statement=sts[a]['counts_as_statement'])
              for a, b in cfg['contrasts']['pairs']}
    W = cfg['statements']['wording']['all_tested_conditions']
    atc_w = [W[str(atc['holds']).lower()].format(failing=', '.join(atc['failing']))] if atc['cells'] else []
    return dict(cells=cells, contrasts=cons_w, all_tested_conditions=atc_w)


# ---------------------------------------------------------------- plan, inputs and refusals
def load_arrays(path):
    """The feature file (the self-test replaces this function where a run must refuse before it reads any feature)."""
    return np.load(path)


def check_plan_against_e3(cfg, cfg3):
    """The values the plan shares with e3_config.json (plan field must_equal_e3: plan path -> e3 path) and the cells;
    else stop."""
    bad = [k for k, v in cfg['must_equal_e3'].items() if e3sim.dotted(cfg, k) != e3sim.dotted(cfg3, v)]
    if bad:
        raise SystemExit(f'the plan differs from e3_config.json in {bad}: stop')
    grid = {g[0]: g[2] for g in cfg3['parts']['S']['grid']}
    if grid.get('ref') != {}:
        raise SystemExit('e3_config.json has no ref cell without changes in part S: stop')
    for cid, c in cfg['cells'].items():
        for qid in c['quoted'].get('cifar100', []):
            if qid not in grid or float(grid[qid].get('drift_scale', 1.0)) <= 0 or set(grid[qid]) - {'drift_scale'}:
                raise SystemExit(f'cell {cid}: the quoted part-S cell {qid} is not a drift_scale cell of part S: stop')
    if list(cfg['common']['policies']) != POLICIES or cfg['common']['setting'] != [REP, MODEL]:
        raise SystemExit('the policies or the setting of the plan are not those of part S: stop')
    if cfg['cells'].get('default', {}).get('headroom') != 1.0 or cfg['cells']['default'].get('drift_scale') != 1.0:
        raise SystemExit('the paired control is not the default cell (headroom 1, drift_scale 1): stop')
    if any(b != 'default' for _, b in cfg['contrasts']['pairs']):
        raise SystemExit('every contrast of the plan is taken against the default cell: stop')


def input_files(cfg, args, dataset, test):
    """Paths of the features and of the published files (real run) or of the synthetic ones (code test)."""
    if test:
        S, R = args.synthetic, args.reference
        return dict(feat=os.path.join(S, f'features_{dataset}_cec.npz'), feat_c100=os.path.join(S, 'features_cifar100_cec.npz'),
                    e3_S=os.path.join(R, 'e3_cifar100_S.npz'), e3_decision=os.path.join(R, 'E3_decision_cifar100.json'),
                    e2=os.path.join(R, f'e2_{dataset}_CL2N_PCMLike.npz'), e2_gain=os.path.join(R, f'e2_{dataset}_CL2N_PCMLike.npz'), test=True)
    rf = cfg['result_files']
    p = lambda rel: os.path.join(EXP, *rel.split('/'))      # noqa: E731  (a path of the plan, relative to the experiment tree)
    return dict(feat=p(cfg['features'][dataset]['path']), feat_c100=p(cfg['features']['cifar100']['path']),
                e3_S=p(rf['e3_S']['path']), e3_decision=p(rf['e3_decision']['path']),
                e2=p(rf[f'e2_{dataset}']['path']), e2_gain=p(rf[f'e2_{dataset}_linux']['path']), test=False)


def check_result_files(cfg, files, dataset):
    """Real run: the published files must have the SHA-256 the plan pins."""
    rf = cfg['result_files']
    want = dict(e3_S=rf['e3_S'], e3_decision=rf['e3_decision'], e2=rf[f'e2_{dataset}'], e2_gain=rf[f'e2_{dataset}_linux'])
    return [k for k, v in want.items() if e3sim.file_sha256(files[k]) != v['sha256']]


def outputs_of(out_dir, dataset, sfx):
    return [os.path.join(out_dir, f) for f in (f'e38_{dataset}_runs{sfx}.npz', f'E38_{dataset}{sfx}.json', f'E38_{dataset}{sfx}.txt')]


def fmt(st):
    return f"{sg(st['mean'], 2)} [{sg(st['lo90'], 2)}, {sg(st['hi90'], 2)}]"


def quotes_for(cfg, cid, dataset):
    return list(cfg['cells'][cid]['quoted'].get(dataset, []))


def summary_rows(cols, j):
    """The rows of the summary table: (name, one string per column) for the cells of the run and the quoted cells."""
    rows = [('H - S1 base 1 h (SAME), pp', lambda r: ci3(r['g0'])), ('r_max S1 - H, pp', lambda r: f"{r['S1_H']['r_max']:.3f}"),
            ('r_max S2 - Hs, pp', lambda r: f"{r['S2_Hs']['r_max']:.3f} ({r['S2_Hs']['r_max_test']})"),
            ('share of the bias removed, %', lambda r: removal_text(r['removal'])),
            ('S2 - Hs tests inside +-1 pp', lambda r: f"{28 - r['S2_Hs']['n_failing']}/28 {r['S2_Hs']['reading'] or ''}".strip()),
            ('newest S2 - Hs 1 h, pp (signed)', lambda r: ci3(r['newest_S2_minus_Hs'][j])),
            ('all-class accuracy S2 1 h, %', lambda r: f"{r['levels_1h_IND']['S2']['acc_all']:.3f}"),
            ('mu_nom (OL1)', lambda r: f"{r.get('mu_nom', '')}")]
    return [(name, [f(r) for _, r in cols]) for name, f in rows]


def targets_line(ts):
    return 'Targets (no random numbers): ' + '; '.join(
        f"headroom {t['headroom']:g}: mean {t['mean_target_rel']:.4f} g_max, {t['share_below_flat_boundary'] * 100:.1f} % below "
        f"{t['flat_boundary_rel']:.4f} g_max, clipped {t['share_clipped'] * 100:.2f} %, weighted mean exponent {t['weighted_mean_mu']:.5f}, "
        f"weighted exponent spread {t['weighted_sigma_nu']:.5f}, relative programming noise {t['relative_prog_sigma']:.4f} "
        f"(both devices {t['relative_prog_sigma_pair']:.4f}), relative read-noise coefficient {t['relative_read_q']:.4f}" for t in ts.values())


def contrast_lines(a, b, c, statement):
    """The lines of one paired contrast in the text (the pre-specified line without a direction on a reported data set)."""
    vo = c['values_only']
    names = {'g0': 'the H - S1 base accuracy at 1 h', 'newest_S2_minus_Hs_1h': 'newest-session S2 - Hs (signed)', 'S2_acc_all_1h': 'the all-class accuracy of S2 at 1 h'}
    margin = lambda st: ', within the +-1 pp margin' if st['within_margin'] else ''      # noqa: E731  (the note follows the 90 % interval only)
    if statement:
        head = '  pre-specified at 1 h (a direction may be stated): '
        pre = '; '.join(f"{names[k]} {ci3d(c[k])} {c[k]['direction']}{margin(c[k])}" for k, _ in PRESPECIFIED)
    else:
        head = '  at 1 h (reported data set: values and intervals only, no direction): '
        pre = '; '.join(f"{names[k]} {ci3(c[k])}{margin(c[k])}" for k, _ in PRESPECIFIED)
    x = c['newest_abs_1h']
    return ['', f'Paired contrast {a} - {b} (same devices; {c["method"]}):', head + pre,
            f"  |newest-session S2 - Hs| at 1 h (values only): {x['a']:.3f} against {x['b']:.3f} pp, change {sg(x['difference'])}",
            '  values, not a statement: newest-session S2 - Hs by offset ' + ', '.join(f"{s['offset']} {ci3(s)}" for s in c['newest_S2_minus_Hs']) +
            f" ({vo['newest_other_offsets']['k']} of {vo['newest_other_offsets']['n']} other offsets exclude 0)",
            '  values, not a statement: all-class accuracy of S2 by offset ' + ', '.join(f"{s['offset']} {ci3(s)}" for s in c['S2_acc_all']) +
            f" ({vo['S2_acc_all_other_offsets']['k']} of {vo['S2_acc_all_other_offsets']['n']} other offsets exclude 0)",
            f"  values, not a statement: {vo['S2_minus_Hs_tests']['k']} of {vo['S2_minus_Hs_tests']['n']} per-test contrasts of S2 - Hs exclude 0",
            f"  point differences (no interval): r_max S2 - Hs {sg(c['r_max_S2_minus_Hs']['difference'])} pp, r_max S1 - H {sg(c['r_max_S1_minus_H']['difference'])} pp, "
            f"removal {removal_diff_text(c['removal_pct']['a'], c['removal_pct']['b'])} percentage points"]


def labels_line(sts, test=False):
    """the labels of the cells; in a code test a statement cell is tagged as what it would be in a real run"""
    tag = lambda s: ('would be a statement in a real run' if test else 'statement') if s['counts_as_statement'] else 'reported'   # noqa: E731
    return 'Labels: ' + '; '.join(f"{c}: T1 {s['T1']}, T2 {s['T2']}, T3 {s['T3']}{' (' + s['T3_reading'] + ')' if s['T3_reading'] else ''} "
                                  f"{s['T3_inside']}/28 [{tag(s)}]" for c, s in sts.items())


def header_of(dataset, cfg_hash, test):
    """the first line of the text: a code test says so in the header"""
    return f'E3.8 {dataset}{" (SYNTHETIC FEATURES: code test, no statement)" if test else ""} | plan {cfg_hash}'


def label_of(test, dataset, cfg):
    """the label of the wording block: synthetic in a code test on either data set; on a real run 'Allowed wording' on the
    statement data set and the reported label on a reported data set"""
    if test:
        return 'Wording a real run would print (SYNTHETIC code test: not a statement)'
    if dataset == cfg['statements']['statement_dataset']:
        return 'Allowed wording'
    return 'Reported wording (reported data set: values and intervals only, no direction, no statement)'


def statements_count_of(test, dataset, cfg):
    """the record field statements_count: true only for a real run on the statement data set"""
    return bool(not test and dataset == cfg['statements']['statement_dataset'])


def atc_line(atc):
    if not atc['cells']:
        return "'in all tested conditions' of part S: not judged (no counted cell on this data set)"
    return (f"'in all tested conditions' of part S kept with the cells {', '.join(atc['cells'])}: "
            f"{'yes' if atc['holds'] else 'no (not at ' + ', '.join(atc['failing']) + ')'}")


def text_of(dataset, cfg_hash, test, seeds, reg, ts, recs, quotes, sts, cons, atc, wd, cfg, dn):
    j = dn.index('1 h')
    cids = list(cfg['cells'])
    statement = dataset == cfg['statements']['statement_dataset']
    L = [header_of(dataset, cfg_hash, test),
         'CL2N + PCMLike, weekly writes, 5 classes per session; cells ' +
         ', '.join(f"{c} (headroom {cfg['cells'][c]['headroom']:g}, drift_scale {cfg['cells'][c]['drift_scale']:g})" for c in cids) +
         f"; device seeds {seeds[0]}-{seeds[-1]} in every cell (paired); read model IND unless stated; +-1 pp margin, 90 % intervals over the devices.",
         'Regression (published cells through the E3.8 code): ' + '; '.join(f"{k} {'IDENTICAL' if v['ok'] else 'DIFFERENT'}" for k, v in reg.items()),
         targets_line(ts), '']
    cols = [(c, recs[c]) for c in cids] + [(f"quoted {q['id']} (0-9)", q) for q in quotes.values()]
    L.append(f"{'':<34}" + ''.join(f'{n:<30}' for n, _ in cols))
    for name, vals in summary_rows(cols, j):
        L.append(f'  {name:<32}' + ''.join(f'{v:<30}' for v in vals))
    L.append('  The quoted cells come from other device seeds and are not tested against the cells of this run.')
    for a, b in cfg['contrasts']['pairs']:
        L += contrast_lines(a, b, cons[f'{a} - {b}'], statement)
    L += ['', labels_line(sts, test), atc_line(atc), '', wd['label'] + ':']
    L += [f'  {x}' for c in wd['cells'] for x in wd['cells'][c]] + [f'  {x}' for c in wd['contrasts'] for x in wd['contrasts'][c]]
    L += [f'  {x}' for x in wd['all_tested_conditions']]
    return '\n'.join(L) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', required=True, choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--plan_sha256', required=True, help='canonical SHA-256 of e38_config.json that this run must use')
    ap.add_argument('--regressions_only', action='store_true', help='R1-R3 and the quoted cells only (allowed while the plan is a DRAFT); writes nothing')
    ap.add_argument('--synthetic', default=None, help='code test only: folder with synthetic feature files (device seeds 900-909)')
    ap.add_argument('--reference', default=None, help='code test only: folder with synthetic reference files for R1-R3')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, PLAN))
    cfg_hash = e3sim.canonical_sha256(cfg)
    say(f'{PLAN}: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash} | frozen: {cfg["frozen"]}')
    if cfg_hash != args.plan_sha256:
        raise SystemExit(f'the plan has the SHA-256 {cfg_hash}, not the one given ({args.plan_sha256}): stop')
    dep = cfg['depends_on']
    cfgs = {}
    for name, c in dep['configs'].items():
        cfgs[name] = e3sim.load_json(os.path.join(EXP, *c['path'].split('/')))
        if e3sim.canonical_sha256(cfgs[name]) != c['canonical_sha256']:
            raise SystemExit(f"{c['path']} is not the frozen file named in {PLAN}: stop")
    cfg3 = cfgs['e3']
    code_lf = {rel: sha256_lf(os.path.join(EXP, *rel.split('/'))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in {PLAN} (LF-normalized SHA-256): {pin}: stop')
    check_plan_against_e3(cfg, cfg3)
    test = args.synthetic is not None
    if test != (args.reference is not None):
        raise SystemExit('a code test needs --synthetic and --reference; a real run takes neither: stop')
    if not test and not args.regressions_only and str(cfg['frozen']).startswith('DRAFT'):
        raise SystemExit('the plan is a DRAFT: no run on the real features (only --regressions_only): stop')
    if args.dataset not in cfg['datasets']:
        raise SystemExit(f'the plan has no run on {args.dataset}: stop')
    C = cfg['common']
    cells = {cid: (float(c['headroom']), float(c['drift_scale'])) for cid, c in cfg['cells'].items()}
    seeds = [int(x) for x in (C['seeds_code_test'] if test else C['seeds'])]
    seeds_reg = [int(x) for x in (C['seeds_code_test_regression'] if test else cfg['regression']['seeds'])]
    pub_seeds = [int(x) for x in (C['seeds_code_test'] if test else cfg['quoted']['seeds'])]
    if set(int(x) for x in C['seeds']) & set(int(x) for x in C['seeds_code_test']) or not set(seeds_reg) <= set(pub_seeds):
        raise SystemExit('the device seeds of the plan overlap the code-test seeds, or the regression seeds are not published seeds: stop')
    if test and not all(900 <= s <= 909 for s in seeds + seeds_reg):
        raise SystemExit('a code test uses the device seeds 900-909 only: stop')
    if any(h < 1.0 for h, _ in cells.values()):
        raise SystemExit('a headroom of the plan is below 1 (targets would be clipped): stop')
    rows = [pub_seeds.index(s) for s in seeds_reg]
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    outs = outputs_of(out_dir, args.dataset, sfx)
    if not args.regressions_only and any(os.path.exists(f) for f in outs):
        raise SystemExit('this run has already written its results: it is not run again: stop')

    # ---------------------------------------------------------------- inputs
    files = input_files(cfg, args, args.dataset, test)
    feat = load_arrays(files['feat'])
    feat_c = feat if args.dataset == 'cifar100' else load_arrays(files['feat_c100'])
    fhash, fhash_c = arrays_sha256(feat), arrays_sha256(feat_c)
    pinned = {cfg['features'][d]['sha256_of_arrays'] for d in cfg['features']}
    if test and (fhash in pinned or fhash_c in pinned):
        raise SystemExit('a code test must not use the real feature files: stop')
    if not test and (fhash != cfg['features'][args.dataset]['sha256_of_arrays'] or fhash_c != cfg['features']['cifar100']['sha256_of_arrays']):
        raise SystemExit('the features are not those the plan pins: stop')
    for path, h, ds in ((files['feat'], fhash, args.dataset), (files['feat_c100'], fhash_c, 'cifar100')):
        ok, info = e12.check_inputs(path, h, ds)
        if not ok:
            raise SystemExit(f'input check failed: {info}: stop')
    say(f"features: {os.path.basename(files['feat'])} | SHA-256 of arrays {fhash} | " + ('SYNTHETIC: code test' if test else 'the published features'))
    if not test:
        bad = check_result_files(cfg, files, args.dataset)
        if bad:
            raise SystemExit(f'the published result files are not those the plan pins: {bad}: stop')
    wt = [d * DAY for d in C['write_days']]
    dts = [float(x) for x in C['eval_offsets_s']]
    dn = list(C['eval_offset_names'])
    j_dec = dts.index(float(C['decision_offset_s']))
    K = len(wt) - 1
    nominal = e3s.make_model(MODEL, C['device_params'][MODEL])
    task = e12.build_task(feat, REP)
    task_c = task if args.dataset == 'cifar100' else e12.build_task(feat_c, REP)

    # ---------------------------------------------------------------- regressions R1-R3 and the quoted cells (before any new number)
    reg = {'R1 E3 part S ref (cifar100)': regression_partS('ref', 1.0, task_c, nominal, seeds_reg, rows, wt, dts, files, fhash_c, dep),
           f'R2 E2 CL2N PCMLike ({args.dataset})': regression_R2(task, nominal, seeds_reg, rows, wt, dts, files, fhash, dep)}
    for gid in cfg['regression']['R3_cells']:
        ds_ = float(dict((g[0], g[2]) for g in cfg3['parts']['S']['grid'])[gid].get('drift_scale', 1.0))
        reg[f'R3 E3 part S {gid} (cifar100)'] = regression_partS(gid, ds_, task_c, nominal, seeds_reg, rows, wt, dts, files, fhash_c, dep)
    for k, v in reg.items():
        say(f"{k}: device seeds {', '.join(str(s) for s in seeds_reg)}, {v['values']} values against the "
            f"{'synthetic reference' if test else 'published'} file: "
            f"{'IDENTICAL' if v['ok'] else 'DIFFERENT ' + str(v['mismatching'][:5]) + ('' if v['file_matches'] else ' (file of another plan or features)')} ({v['seconds']:.0f} s)")
    if not all(v['ok'] for v in reg.values()):
        raise SystemExit('regression check failed: stop. No new number was written.')
    qids = sorted({q for cid in cells for q in quotes_for(cfg, cid, args.dataset)})
    quotes = {q: quoted_cell(q, files, cfg, cfg3, dn, j_dec, K) for q in qids}
    if not test:
        for q in quotes.values():
            bad = quote_against_plan(q, cfg, args.dataset, j_dec)
            if bad:
                raise SystemExit(f"the quoted cell {q['id']} differs from known_before_freezing of the plan in {bad}: stop")
    for q in quotes.values():
        say(f"quoted cell {q['id']} ({q['source']}; device seeds {q['device_seeds'][0]}-{q['device_seeds'][-1]}): H - S1 base 1 h {fmt(q['g0'])}, "
            f"r_max S2 - Hs {q['S2_Hs']['r_max']:.3f}, removal {q['removal'] * 100:.1f} %, newest S2 - Hs 1 h {fmt(q['newest_S2_minus_Hs'][j_dec])}")
    if args.regressions_only:
        say(f'regressions only: nothing written ({time.time() - t_all:.0f} s).')
        return dict(regression=reg, quoted=quotes)

    # ---------------------------------------------------------------- the cells (device seeds of the plan)
    runs, recs = {}, {}
    for cid, (h, dsc) in cells.items():
        t0 = time.time()
        res, ol, mu_nom = run_cell(task, nominal, seeds, wt, dts, h, dsc)
        rec = cell_record(res, POLICIES, cfg3, dn, j_dec, K, ol=ol)
        rec.update(mu_nom=mu_nom, headroom=h, drift_scale=dsc, n_clipped=[int(c['n_clipped']) for c in res['programmed']],
                   programmed=res['programmed'], seconds=round(time.time() - t0, 1))
        bad = identities(res, h, dsc, rec)
        if bad:
            raise SystemExit(f'identity check failed in cell {cid}: {bad}: stop. No new number was written.')
        if e3s.program is not E3S_PROGRAM:
            raise SystemExit('the mapping of e3_sim was not restored: stop. No new number was written.')
        runs[cid], recs[cid] = (res, ol), rec
        say(f'cell {cid}: headroom {h:g}, drift_scale {dsc:g}, mu_nom {mu_nom}: done ({rec["seconds"]:.0f} s)')
    cons = {}
    for a, b in cfg['contrasts']['pairs']:
        if not pairing_ok(runs[a][0], runs[b][0], cells[a][0] == cells[b][0]):
            raise SystemExit(f'the cells {a} and {b} are not paired (seeds or draws differ): stop. No new number was written.')
        cons[f'{a} - {b}'] = paired_contrast(runs[a][0], runs[b][0], cfg3, dn, j_dec, K, recs[a], recs[b],
                                             directions=args.dataset == cfg['statements']['statement_dataset'])
    ts = {f'{h:g}': target_stats(nominal, task, h) for h in sorted({h for h, _ in cells.values()})}
    sts = {cid: statements(recs[cid], cfg, args.dataset, cid) for cid in cells}
    atc = all_tested_conditions(sts)
    wd = wording(cfg, args.dataset, sts, recs, quotes, cons, atc, j_dec)
    wd['label'] = label_of(test, args.dataset, cfg)
    record = dict(config_sha256=cfg_hash, frozen=cfg['frozen'], code_sha256_lf=code_lf, features_sha256=fhash, features_sha256_cifar100=fhash_c,
                  dataset=args.dataset, code_test=test, cells_run={c: dict(headroom=h, drift_scale=d) for c, (h, d) in cells.items()},
                  seeds=seeds, seeds_regression=seeds_reg, regression=reg, targets=ts, cells=recs, contrasts=cons, quoted=quotes,
                  statements=sts, all_tested_conditions=atc, wording=wd, statements_count=statements_count_of(test, args.dataset, cfg), valid=True,
                  mu_nom_default_mapping=recs['default']['mu_nom'], wall_time_s=round(time.time() - t_all, 1))
    txt = text_of(args.dataset, cfg_hash, test, seeds, reg, ts, recs, quotes, sts, cons, atc, wd, cfg, dn)
    os.makedirs(out_dir, exist_ok=True)
    arrays = {}
    for cid, (res, ol) in runs.items():
        for m in KEYS + ['gain_group', 'acc_nodrift', 'n_clipped', 'min_target', 's0_s1_pred_mismatch']:
            arrays[f'{cid}_{m}'] = res[m]
        arrays.update({f'{cid}_table_{n}': ol[n] for n in OPEN_LOOP})
    np.savez_compressed(outs[0], meta_json=json.dumps(e3sim.jsonable(dict(
        dataset=args.dataset, read_models=list(READ_MODELS), metrics=METRICS, dt_names=dn, seeds=seeds, policies=POLICIES,
        cells={c: dict(headroom=h, drift_scale=d) for c, (h, d) in cells.items()}, config_sha256=cfg_hash, features_sha256=fhash,
        keys='<cell>_<array>: metric arrays (seeds, read models, policies, offsets); acc_sess (..., offsets, sessions); gain_group '
             '(seeds, offsets, sessions); <cell>_table_<OL> (offsets, sessions)'))), **arrays)
    with open(outs[1], 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    with open(outs[2], 'w', encoding='utf-8') as f:
        f.write(txt)
    say('\n' + txt)
    say(f'E3.8 finished ({time.time() - t_all:.0f} s).')
    return record


if __name__ == '__main__':
    main()
