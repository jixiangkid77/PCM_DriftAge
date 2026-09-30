"""E4 Part A (CPU, NumPy only): the hardware arithmetic of the session-wise recalibration unit on the real features,
next to the floating-point policies of E2 on the same devices and draws.

Usage (from the folder e4_hw, after KID has confirmed the E4 frozen plan):
    python run_step.py --tag parta_cifar100 sim/e4_parta.py --dataset cifar100
    python run_step.py --tag parta_mini sim/e4_parta.py --dataset mini_imagenet
    python run_step.py --tag parta_decide sim/e4_decide.py
Inputs : ../e1_fscil/features/features_<dataset>_cec.npz + e1_1_manifest_<dataset>.json (E1.1, input checks of E1.2;
                                                               the array hash must equal depends_on of the plan)
         ../e2_comp/results/e2_<dataset>_<repr>_<model>.npz   E2 result files (regression: S2, Hs, S2r1.2_p* must equal
                                                               the E2 values bit for bit; the SHA-256 of these arrays is
                                                               recorded and compared with the Linux re-run in depends_on)
         e4_config.json (frozen; its canonical SHA-256 is printed)
Outputs: results/e4a_<dataset>_<repr>_<model>.npz              every metric per seed, policy, session and offset
Guard: the real features (array hash as pinned) are simulated only with --kid_confirmed, also when --features is given.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import e4_parta_sim as ea            # noqa: E402
import e4_pins as ep                 # noqa: E402
es, fs = ea.es, ea.fs
sys.path.insert(0, es.E1_DIR)
import e1_2_g0_simulation as e12     # noqa: E402  (build_task, make_device_model, check_inputs; E1 code, unchanged)

DAY = es.DAY


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def say(*a):
    print(*a, flush=True)


def e2_arrays_sha256(e2_file, names):
    return ep.e2_arrays_sha256(e2_file, names, ea.METRICS)


def e2_labels(e2_file, ratio):
    """the E2 verdicts stored in the E2 result file (decisions_json, IND): Q1 with its reading, Q3 and the secondary
    comparison at the given ratio, and the abstract number [W] with the policies it uses."""
    d = json.loads(str(np.load(e2_file)['decisions_json']))
    q1 = d['IND']['Q1']
    row = next(r for r in d['IND']['Q3']['rows'] if r['ratio'] == ratio)
    an = d.get('abstract_numbers', {})
    return dict(Q1=q1['verdict'] + (f" ({q1['reading']})" if q1.get('reading') else ''),
                Q3_r='PASS' if row['passes'] else 'FAIL', secondary='PASS' if row['passes_vs_S2'] else 'FAIL',
                W_pp=an.get('W_pp'), policies_for_W=an.get('policies_for_W'))


def e2_regression(res, POL, e2_file, names_needed):
    """S2, Hs and the E2 log clocks of Part A must equal the E2 result file (IND) bit for bit, every metric and cell."""
    if not os.path.exists(e2_file):
        return dict(status='MISSING', file=e2_file)
    e2 = np.load(e2_file)
    meta = json.loads(str(e2['meta_json']))
    ri = meta['read_models'].index('IND')
    cells, diff = 0, 0
    for name in names_needed:
        a = POL.index(name)
        b = meta['policies'].index(name)
        for m in ea.METRICS:
            x = res[m][:, a]
            y = e2[m][:, ri, b]
            cells += x.size
            diff += int((~((x == y) | (np.isnan(x) & np.isnan(y)))).sum())
    return dict(status='PASSED' if diff == 0 else 'FAILED', file=os.path.basename(e2_file), cells=cells, cells_differing=diff)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None)
    ap.add_argument('--e1_dir', default=es.E1_DIR)
    ap.add_argument('--e2_results', default=os.path.join(ea.E2_DIR, 'results'))
    ap.add_argument('--results_dir', default=os.path.join(ROOT, 'results'))
    ap.add_argument('--seeds', default=None, help='code self-test only (comma list); the frozen plan uses the config seeds')
    ap.add_argument('--kid_confirmed', default=None, help='time of KID\'s confirmation of the E4 frozen plan (required on the real features)')
    a = ap.parse_args()
    if a.features is None and not a.kid_confirmed:
        sys.exit('E4 Part A runs on the real features only after KID has confirmed the frozen plan: give --kid_confirmed "YYYY-MM-DD HH:MM"')
    if a.kid_confirmed:
        say(f'KID confirmed the E4 frozen plan: {a.kid_confirmed}')
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h = canonical_sha256(cfg)
    say(f"e4_config.json: {cfg['name']} {cfg['version']} | SHA-256 (canonical) {h}")
    pins = ep.mismatches(cfg)
    say('code and configuration pins: ' + ('all as frozen' if not pins else 'MISMATCH (the run is INVALID): ' + ', '.join(pins)))
    A = cfg['part_a']
    e2cfg = json.load(open(os.path.join(ea.E2_DIR, 'e2_config.json'), encoding='utf-8'))
    Pm = e2cfg['primary']
    fpath = a.features or os.path.join(a.e1_dir, 'features', f'features_{a.dataset}_cec.npz')
    feat = np.load(fpath)
    fh = hashlib.sha256()
    for key in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[key]).tobytes())
    ok_in, info = e12.check_inputs(fpath, fh.hexdigest(), a.dataset)
    pinned = cfg['depends_on']['features_sha256_of_arrays'][a.dataset]
    real = fh.hexdigest() in set(cfg['depends_on']['features_sha256_of_arrays'].values())   # real features of any dataset
    say(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fh.hexdigest()} | ' +
        ('the E1.1 features pinned in the plan' if real else 'NOT the pinned E1.1 features (code test only)'))
    say(info)
    if real and not a.kid_confirmed:
        sys.exit('these are the real E1.1 features: E4 Part A runs on them only after KID has confirmed the frozen plan '
                 '(--kid_confirmed "YYYY-MM-DD HH:MM")')
    write_times = [dd * DAY for dd in Pm['write_days']]
    dts = [float(x) for x in Pm['eval_offsets_s']]
    seeds = [int(s) for s in a.seeds.split(',')] if a.seeds else A['seeds']
    assert A['ratio'] in e2cfg['calibration']['log_clock_ratios'] and A['phases'] == e2cfg['calibration']['log_clock_phases']
    ratio_index = e2cfg['calibration']['log_clock_ratios'].index(A['ratio'])
    R = cfg['rule']
    os.makedirs(a.results_dir, exist_ok=True)
    for rep, mname in A['settings']:
        params = Pm['device_params'] if mname == 'PCMLike' else {}
        model = e12.make_device_model(mname, params)
        task = e12.build_task(feat, rep)
        tag = f'{a.dataset}_{rep}_{mname}'
        say(f'\n=== E4 Part A | {tag} | {model.describe()} | seeds {seeds} ===')
        t0 = time.time()
        res, POL, inst = ea.simulate(lambda s: task, model, seeds, write_times, dts, A['F_G_candidates'], A['I_G'],
                                     A['phases'], A['ratio'], ratio_index, R['clock_ratio_num'], R['clock_ratio_den'],
                                     R['clock_entries'], log=lambda m: say(f'{m} ({time.time() - t0:.0f} s)'))
        needed = ['S2', 'Hs'] + [es.clock_name(A['ratio'], p) for p in A['phases']]
        e2_file = os.path.join(a.e2_results, f'e2_{tag}.npz')
        reg = (e2_regression(res, POL, e2_file, needed) if seeds == A['seeds']
               else dict(status='SKIPPED (seeds differ from the config)'))
        say(f'E2 regression (S2, Hs, S2r{A["ratio"]:g}_p*, IND, every metric and cell): {reg}')
        e2h = e2_arrays_sha256(e2_file, needed) if os.path.exists(e2_file) else None
        e2_ref = cfg['depends_on']['e2_arrays_sha256_linux'].get(tag)
        say(f'E2 arrays used: SHA-256 {e2h} | ' + ('equal to the Linux re-run recorded in the plan' if e2h == e2_ref else
            'DIFFERENT from the Linux re-run recorded in the plan (reported; validity is decided by the E2 regression)'))
        e2lab = e2_labels(e2_file, A['ratio']) if os.path.exists(e2_file) else None
        say(f'E2 verdicts stored in the E2 file (checked against the recomputation by e4_decide.py): {e2lab}')
        say('hardware reads per session group until 7 days after the 9th write (sessions 0..8), per phase: ' +
            '; '.join(f'p={p:g}: {res["n_hw_reads"][i].tolist()}' for i, p in enumerate(A['phases'])))
        K = len(write_times) - 1
        for name in POL:
            pi = POL.index(name)
            v = res['acc_base'][:, pi, K, 2] * 100
            say(f'  {name:18s} base accuracy 1 h after the 9th write: {np.mean(v):6.2f} (SE {np.std(v, ddof=1) / np.sqrt(len(v)):.2f})')
        meta = dict(dataset=a.dataset, representation=rep, device_model=mname, device_describe=model.describe(),
                    policies=POL, seeds=seeds, dts=dts, write_days=Pm['write_days'], config_sha256=h,
                    features_sha256=fh.hexdigest(), features_as_pinned=bool(real), inputs_ok=bool(ok_in), e2_regression=reg,
                    e2_arrays_sha256=e2h, e2_arrays_as_linux_reference=bool(e2h is not None and e2h == e2_ref),
                    e2_labels=e2lab, features_pinned_for_dataset=bool(fh.hexdigest() == pinned),
                    code_pin_mismatch=pins, kid_confirmed=a.kid_confirmed,
                    hw_instants={f'{p:g}': inst[p] for p in A['phases']}, n_hw_reads=res['n_hw_reads'].tolist())
        out = os.path.join(a.results_dir, f'e4a_{tag}.npz')
        np.savez_compressed(out, meta_json=json.dumps(meta), **{m: res[m] for m in ea.METRICS})
        say(f'saved {out} ({time.time() - t0:.0f} s)')


if __name__ == '__main__':
    main()
