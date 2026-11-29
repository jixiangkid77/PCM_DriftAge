"""E3.5 step 2: the three core results on a second backbone (plan frozen in e35_config.json).

Input: features/features_cifar100_cfscil.npz from step 1 (C-FSCIL backbone trained with the authors' settings),
accepted only if every check of its manifest holds, including the backbone check against the paper. Everything
after the features is what CIFAR-100 used so far: class vectors by e33_sim.build_task_general, weekly writes,
e36_sim.simulate_last36, the 19 policies, evaluation after the last write. Device seeds 30-39 (never used before).

Statements B1-B3 are evaluated on the primary setting (CL2N + PCMLike) with the rules of E2/E3, unchanged:
  B1  the bias is present                    e3_rules.g0_effect
  B2  the two usual practices leave it       Q1-form tests of S1 - H and S3 - Hs
  B3  session-wise recalibration removes it  removal >= 90 % for S2 and for S2r1.2_p0 (the E3 rule SE2)
The other three settings are reported with the same numbers and carry no statement.

Usage:  python run_step.py e35_simulation.py
Outputs (results/):  e35_cifar100_runs.npz, E35_summary_cifar100.json, E35_summary_cifar100.txt
"""
import argparse
import json
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E3_DIR = os.path.normpath(os.path.join(HERE, '..', 'e3_sens'))
if E3_DIR not in sys.path:
    sys.path.insert(0, E3_DIR)
import e3_sim as e3s                # noqa: E402  first: it puts ../e1_fscil and ../e2_comp on the path
import e3_rules as r3               # noqa: E402
import e33_sim as e33s              # noqa: E402
import e36_sim as e36s              # noqa: E402
import e3_simulation as e3sim       # noqa: E402  helpers (E3 code, unchanged)
import e33_simulation as e33sim     # noqa: E402  file and array hashes (E3.3 code, unchanged)
import e36_simulation as e36sim     # noqa: E402  describe(), text_block() (E3.6 code, unchanged)

DAY = e3s.DAY
POL = list(e36s.E36_POLICIES)
KEYS = list(e3s.METRICS) + ['acc_sess']
SAVE_KEYS = KEYS + ['gain_group', 'clock_gain_error', 'acc_nodrift', 'n_clipped']
say = e3sim.say


def statements(res, cfg3, dn, j_dec):
    g0 = r3.g0_effect(res, POL, cfg3, j_dec)
    blk = {f'{a} - {c}': r3.q1_block(res, POL, cfg3, a, c, dn) for a, c in (('S1', 'H'), ('S3', 'Hs'), ('S2', 'Hs'), ('S2r1.2_p0', 'Hs'))}
    thr = cfg3['parts']['S']['removal_threshold']
    r_s1 = blk['S1 - H']['r_max']
    removal = {p: float(1.0 - blk[f'{p} - Hs']['r_max'] / r_s1) if r_s1 > 0 else float('nan') for p in ('S2', 'S2r1.2_p0')}
    b2 = {k: dict(verdict=blk[k]['verdict'], reading=blk[k]['reading'], r_max=blk[k]['r_max'], n_failing=blk[k]['n_failing'])
          for k in ('S1 - H', 'S3 - Hs')}
    out = dict(
        B1=dict(replicated=bool(g0['effect_present']), mean_pp=g0['mean'], se_pp=g0['se'], lo95=g0['lo95'], hi95=g0['hi95']),
        B2=dict(replicated=bool(all(v['verdict'] == 'NOT EQUIVALENT' for v in b2.values())), tests=b2),
        B3=dict(replicated=(bool(all(removal[p] >= thr for p in removal)) if g0['effect_present'] else None), removal=removal, threshold=thr,
                tests={k: dict(verdict=blk[k]['verdict'], reading=blk[k]['reading'], r_max=blk[k]['r_max'], n_failing=blk[k]['n_failing'])
                       for k in ('S2 - Hs', 'S2r1.2_p0 - Hs')}))
    out['all_replicated'] = bool(out['B1']['replicated'] and out['B2']['replicated'] and out['B3']['replicated'] is True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--synthetic', default=None, help='code test only: folder with a synthetic feature file; suffix _synthetic, no statements')
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    t_all = time.time()
    cfg = e3sim.load_json(os.path.join(HERE, 'e35_config.json'))
    cfg_hash = e3sim.canonical_sha256(cfg)
    cfg3 = e3sim.load_json(os.path.join(E3_DIR, 'e3_config.json'))
    cfg36 = e3sim.load_json(os.path.join(E3_DIR, 'e36_config.json'))
    say(f'e35_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    dep = cfg['depends_on']
    if e3sim.canonical_sha256(cfg3) != dep['e3_config_sha256'] or e3sim.canonical_sha256(cfg36) != dep['e36_config_sha256']:
        raise SystemExit('e3/e36_config.json is not the frozen file named in e35_config.json: stop')
    code_lf = {rel: e33sim.sha256_lf(os.path.normpath(os.path.join(HERE, '..', rel))) for rel in dep['code_sha256_lf']}
    pin = [k for k, v in dep['code_sha256_lf'].items() if code_lf[k] != v]
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e35_config.json (LF-normalized SHA-256): {pin}: stop')
    test = args.synthetic is not None
    fdir = args.synthetic or os.path.join(HERE, 'features')
    feat = np.load(os.path.join(fdir, 'features_cifar100_cfscil.npz'))
    h = __import__('hashlib').sha256()
    for k in sorted(feat.files):
        h.update(np.ascontiguousarray(feat[k]).tobytes())
    fhash = h.hexdigest()
    sfx = '_synthetic' if test else ''
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    os.makedirs(out_dir, exist_ok=True)
    record = dict(config_sha256=cfg_hash, code_sha256_lf=code_lf, features_sha256=fhash, code_test=test)

    def stop(why):
        record.update(valid=False, problem=why, settings=None)
        with open(os.path.join(out_dir, f'E35_summary_cifar100{sfx}_invalid.json'), 'w', encoding='utf-8') as f:
            json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
        say(f'\nE3.5 stopped: {why}. No drift simulation was run.')
        return dict(valid=False, problem=why)

    if not test:
        man = e3sim.load_json(os.path.join(fdir, 'e35_1_manifest_cifar100.json'))
        c = man['checks']
        need = dict(hash=man['features_sha256_of_arrays'] == fhash, data=bool(man['data_md5_matches_official']),
                    split=bool(c['base_set_equals_session_1_list'] and c['session_classes_as_expected']), finite=bool(c['all_finite']),
                    backbone=bool(c['backbone_within_tolerance']), iteration=man['ckpt_train_iter'] == cfg['backbone']['ckpt_train_iter'])
        record['input_checks'] = dict(need, mode1_minus_paper_pp=c['mode1_minus_paper_pp'], ckpt_sha256=man['ckpt_sha256'])
        say('input checks: ' + ', '.join(f"{k} {'ok' if v else 'FAILED'}" for k, v in need.items()))
        if not all(need.values()):
            return stop('input check failed: ' + ', '.join(k for k, v in need.items() if not v))
    C36, C = cfg36['common'], cfg['common']
    dts = [float(x) for x in C36['eval_offsets_s']]
    dn = C36['eval_offset_names']
    j_dec = dts.index(float(C36['decision_offset_s']))
    wt = [d * DAY for d in cfg36['runs']['T']['write_days']]
    arrays, settings = {}, {}
    text = [f'E3.5 CIFAR-100, C-FSCIL backbone{" (SYNTHETIC FEATURES: code test, no statements)" if test else ""} | config {cfg_hash}',
            f'Device seeds {C["seeds"][0]}-{C["seeds"][-1]}; intervals over the device seeds only; standard split.', '']
    for rep, mod, role in C36['settings']:
        t0 = time.time()
        task = e33s.build_task_general(feat, rep, 60, 5)
        res = e36s.simulate_last36(task, e3s.make_model(mod, C36['device_params'][mod]), C['seeds'], wt, dts, POL)
        for k in SAVE_KEYS:
            arrays[f'{rep}_{mod}_{k}'] = res[k]
        d = dict(representation=rep, device_model=mod, role=role, **e36sim.describe(res, cfg36, cfg3, dn))
        primary = role == 'primary'
        if not test:
            d['statements'] = statements(res, cfg3, dn, j_dec)
            d['statements']['counts'] = bool(primary)
        settings[f'{rep}_{mod}'] = d
        text.append(e36sim.text_block(f'[{rep} + {mod}] ({role})', d, dn, j_dec))
        if not test:
            s = d['statements']
            text.append(f"  B1 bias present: {'REPLICATED' if s['B1']['replicated'] else 'NOT REPLICATED'} ({s['B1']['mean_pp']:+.2f} pp, SE {s['B1']['se_pp']:.2f})"
                        f" | B2 usual practices leave it: {'REPLICATED' if s['B2']['replicated'] else 'NOT REPLICATED'}"
                        f" (S1 - H {s['B2']['tests']['S1 - H']['verdict']}, S3 - Hs {s['B2']['tests']['S3 - Hs']['verdict']})"
                        f" | B3 removal: {'NOT EVALUATED' if s['B3']['replicated'] is None else ('REPLICATED' if s['B3']['replicated'] else 'NOT REPLICATED')}"
                        f" (S2 {s['B3']['removal']['S2'] * 100:.1f} %, S2r1.2_p0 {s['B3']['removal']['S2r1.2_p0'] * 100:.1f} %)"
                        + ('' if primary else '  [reported only]'))
        say(f'{rep} + {mod}: done ({time.time() - t0:.0f} s)')
    np.savez_compressed(os.path.join(out_dir, f'e35_cifar100_runs{sfx}.npz'), meta_json=json.dumps(dict(
        dataset='cifar100', backbone='cfscil', policies=POL, read_models=list(e3s.READ_MODELS), metrics=list(e3s.METRICS), dt_names=dn,
        seeds=C['seeds'], config_sha256=cfg_hash, features_sha256=fhash, keys='<repr>_<model>_<array>')), **arrays)
    record.update(valid=True, problem=None, settings=settings)
    with open(os.path.join(out_dir, f'E35_summary_cifar100{sfx}.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(record), f, indent=1, ensure_ascii=False)
    txt = '\n\n'.join(text)
    with open(os.path.join(out_dir, f'E35_summary_cifar100{sfx}.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say('\n' + txt)
    say(f'\nE3.5 finished ({time.time() - t_all:.0f} s).')
    return dict(valid=True, settings=settings)


if __name__ == '__main__':
    main()
