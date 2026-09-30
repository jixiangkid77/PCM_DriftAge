"""E3.4 scale series (descriptive only): the same quantities on four benchmarks with 100, 100, 200 and 1000 classes,
all from plain class vectors and device seeds 10-19, computed with the E3.3 rule functions from the stored runs:
  CIFAR-100, miniImageNet  results/e33_<dataset>_runs.npz  (E3.3; its valid decision file, made with the frozen
                           e33_config.json and the code pinned there, is required)
  CUB-200, ImageNet        results/e34_<dataset>_runs.npz  (E3.4; its valid decision file, made with the frozen
                           e34_config.json and the code pinned there, is required)
The code running here must also be the code pinned in e34_config.json (otherwise it stops).
No test is made across benchmarks: they differ in backbone and feature dimension (CIFAR-100: ResNet-20, 64-d), in the
number of writes (CUB-200: 11, the others 9), in the classes per write (5, 5, 10, 50), in the test images per class and
in the images per base class vector, so no trend over the number of classes is identified. CUB-200 lines carry the
limitation of its features; ImageNet is a stress evaluation of the memory, not an FSCIL benchmark.
Usage (from the e3_sens folder, after both E3.4 runs): python run_step.py e34_scale.py
Writes E34_scale_series.txt / .json into results/ (or --results_dir).
"""
import argparse
import json
import os
import numpy as np

import e3_sim as e3s   # noqa: F401  (puts the E1 and E2 folders on sys.path before the rule modules are imported)
import e33_rules as r33
import e3_simulation as e3sim
import e33_simulation as e33sim
import e34_simulation as e34sim

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = (('cifar100', 'E33', 'e33'), ('mini_imagenet', 'E33', 'e33'), ('cub200', 'E34', 'e34'), ('imagenet', 'E34', 'e34'))
IMAGENET_NOTE = ('ImageNet: stress evaluation of the explicit memory with 1000 class vectors; the backbone was trained on all 1000 classes, '
                 'so it is not an FSCIL benchmark')


def load_runs(results_dir, ds, prefix, low, cfg_hash_expected, code_pins):
    """(npz, meta, decision json, file names) of a valid decision file made with the expected configuration and the pinned
    code, else (None, note)."""
    dpath = os.path.join(results_dir, f'{prefix}_decision_{ds}.json')
    npath = os.path.join(results_dir, f'{low}_{ds}_runs.npz')
    if not (os.path.exists(dpath) and os.path.exists(npath)):
        return None, f'{ds}: {os.path.basename(dpath)} or {os.path.basename(npath)} not found'
    J = e3sim.load_json(dpath)
    if J.get('dataset') != ds:
        return None, f'{ds}: {os.path.basename(dpath)} belongs to another benchmark ({J.get("dataset")})'
    if not (J.get('validity') or {}).get('verdicts_allowed') or J.get('code_test'):
        return None, f'{ds}: {os.path.basename(dpath)} is not a valid decision file'
    if J.get('config_sha256') != cfg_hash_expected:
        return None, f'{ds}: {os.path.basename(dpath)} was made with another configuration'
    lf = J.get('code_sha256_lf') or {}
    if any(lf.get(k) != v for k, v in code_pins.items()):
        return None, f'{ds}: {os.path.basename(dpath)} was made with other code than the pinned one'
    z = np.load(npath)
    meta = json.loads(str(z['meta_json']))
    if meta.get('dataset') != ds or meta.get('config_sha256') != cfg_hash_expected or meta.get('features_sha256') != J.get('features_sha256'):
        return None, f'{ds}: {os.path.basename(npath)} does not belong to {os.path.basename(dpath)}'
    return (z, meta, J, dict(decision=os.path.basename(dpath), runs=os.path.basename(npath), features_sha256=J.get('features_sha256'),
                             config_sha256=cfg_hash_expected)), None


def quantities(res, pols, cfg, dn, j_dec):
    r = r33.r_point(res, pols, cfg, dn, j_dec)
    c = r33.c_point(res, pols, cfg, dn, j_dec)['IND']
    return dict(g0=r['R1']['g0'], r1_present=bool(r['R1']['g0']['effect_present']), removal=r['R2']['removal'],
                removal_evaluated=not r['R2']['outcome'].startswith('NOT EVALUATED'),
                s3_minus_s2_novel_7d=dict((k, r['R3'][k]) for k in ('mean', 'lo95', 'hi95')),
                cnd_minus_s2_all_1h=c['CA1']['at_decision'], r_new_cnd=c['CB2']['r_new'], r_new_s2=c['S2_newest']['r_new'],
                software_all=r['software']['acc_all'])


def runs_of(z, rep, mname):
    pre = f'{rep}_{mname}_plain_'
    return {k[len(pre):]: z[k] for k in z.files if k.startswith(pre)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--results_dir', default='results')
    args = ap.parse_args(argv)
    out_dir = args.results_dir if os.path.isabs(args.results_dir) else os.path.join(HERE, args.results_dir)
    cfg = e3sim.load_json(os.path.join(HERE, 'e34_config.json'))
    cfg33 = e3sim.load_json(os.path.join(HERE, 'e33_config.json'))
    h34, h33 = e3sim.canonical_sha256(cfg), e3sim.canonical_sha256(cfg33)
    code_lf = e34sim.code_hashes_lf()
    pin = e33sim.code_pin_mismatch(cfg, code_lf)
    if pin:
        raise SystemExit(f'code files differ from the versions pinned in e34_config.json (LF-normalized SHA-256): {pin}: stop')
    pins = dict(E33=cfg33['depends_on']['code_sha256_lf'], E34=cfg['depends_on']['code_sha256_lf'])
    C = cfg['common']
    dts = [float(x) for x in C['eval_offsets_s']]
    dn, j_dec = C['eval_offset_names'], dts.index(float(C['decision_offset_s']))
    rows, notes, sources, limitation = [], [], {}, None
    for ds, prefix, low in SOURCES:
        got, note = load_runs(out_dir, ds, prefix, low, h34 if prefix == 'E34' else h33, pins[prefix])
        if got is None:
            notes.append(note)
            continue
        z, meta, J, src = got
        pols = meta['policies']
        if meta['seeds'] != C['seeds_confirmation']:
            notes.append(f'{ds}: seeds {meta["seeds"]} differ from {C["seeds_confirmation"]}')
            continue
        sources[ds] = src
        if ds == 'cub200':
            limitation = J.get('limitation')
        for rep, mname, role in cfg['scale_series']['settings']:
            q = quantities(runs_of(z, rep, mname), pols, cfg, dn, j_dec)
            rows.append(dict(dataset=ds, n_classes=cfg['scale_series']['n_classes'][ds], representation=rep, device_model=mname, role=role, **q))
    complete = not notes
    L = ['E3.4 SCALE SERIES (descriptive; plain class vectors; device seeds 10-19; G0-type effect with the SAME read model as R1, the other '
         'quantities IND; no test across benchmarks)',
         '  the benchmarks differ in backbone / feature dimension, number of writes, classes per write, test images per class and images',
         '  per base class vector: no trend over the number of classes is identified']
    for r in rows:
        rem = (f"removal by S2 {r['removal'] * 100:.1f} %" if r['removal_evaluated']
               else 'removal by S2 not evaluated (G0-type effect below the threshold)')
        L.append(f"  {r['dataset']:<13} ({r['n_classes']:>4} classes) {r['representation']:<4} {r['device_model']:<7} ({r['role']}): G0-type effect "
                 f"{e3sim.fmt_ci(r['g0'])} pp | {rem} | S3 - S2 novel 7 days {r['s3_minus_s2_novel_7d']['mean']:+.2f} | "
                 f"CNd - S2 all 1 h {r['cnd_minus_s2_all_1h']['mean']:+.2f} | r_new CNd {r['r_new_cnd']:.2f}, S2 {r['r_new_s2']:.2f} | software all "
                 f"{r['software_all']:.2f} %")
    if 'cub200' in sources:
        L.append(f'  CUB-200 LIMITATION: {limitation}')
    if 'imagenet' in sources:
        L.append(f'  NOTE: {IMAGENET_NOTE}')
    for n in notes:
        L.append(f'  note: {n}')
    L.append(f'  complete: {"yes" if complete else "no (missing or invalid inputs)"} | e34_config SHA-256 {h34} | e33_config SHA-256 {h33}')
    txt = '\n'.join(L) + '\n'
    print(txt)
    with open(os.path.join(out_dir, 'E34_scale_series.txt'), 'w', encoding='utf-8') as f:
        f.write(txt)
    with open(os.path.join(out_dir, 'E34_scale_series.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(rows=e3sim.jsonable(rows), notes=notes, complete=complete, sources=sources, cub200_limitation=limitation,
                       imagenet_note=IMAGENET_NOTE if 'imagenet' in sources else None, e34_config_sha256=h34, e33_config_sha256=h33,
                       code_sha256_lf=code_lf, runtime=e3sim.jsonable(e34sim.runtime_info())), f, indent=1)
    return dict(rows=rows, notes=notes, complete=complete, text=txt, sources=sources)


if __name__ == '__main__':
    main()
