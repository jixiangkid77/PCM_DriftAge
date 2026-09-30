"""Write the pins into e4_config.json (depends_on) and print its canonical SHA-256. Run once, when the plan is frozen
(before KID's confirmation); any later change of a pinned file makes every E4 run stop or INVALID.
  code_sha256_lf             every file that produces or checks an E4 number (sim/e4_pins.py PIN_FILES)
  config_sha256              E1 and E2 frozen configurations
  features_sha256_of_arrays  the E1.1 features of both datasets, as recorded in the E1.1 manifests
  e2_arrays_sha256_linux     the E2 metric arrays of S2, Hs, S2r1.2_p* (IND) in the 8 E2 result files of Claude's
                             Linux re-run (a reference: E4 Part A records the value of the files it uses)"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import e4_pins as ep          # noqa: E402
import e4_parta_sim as ea     # noqa: E402

cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
A = cfg['part_a']
feats, e2h = {}, {}
for ds in A['datasets']:
    man = json.load(open(os.path.join(ep.PROJ, 'e1_fscil', 'features', f'e1_1_manifest_{ds}.json'), encoding='utf-8'))
    feats[ds] = man['features_sha256_of_arrays']
    for rep, mname in A['settings']:
        tag = f'{ds}_{rep}_{mname}'
        names = ['S2', 'Hs'] + [ea.es.clock_name(A['ratio'], p) for p in A['phases']]
        e2h[tag] = ep.e2_arrays_sha256(os.path.join(ea.E2_DIR, 'results', f'e2_{tag}.npz'), names, ea.METRICS)
cfg['depends_on']['features_sha256_of_arrays'] = feats
cfg['depends_on']['e2_arrays_sha256_linux'] = e2h
code, confs = ep.current()
cfg['depends_on']['code_sha256_lf'] = code
cfg['depends_on']['config_sha256'] = confs
json.dump(cfg, open(os.path.join(ROOT, 'e4_config.json'), 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
print(f'pinned {len(code)} code files, {len(confs)} configurations, {len(feats)} feature files, {len(e2h)} E2 result files; '
      f'e4_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg)}')
print('mismatches now:', ep.mismatches(cfg))
