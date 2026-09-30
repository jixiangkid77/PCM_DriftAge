"""Write the E4.3 pins into e43_config.json (depends_on) and print its canonical SHA-256. Run when the E4.3 plan is frozen
(before KID's confirmation); any later change of a pinned file stops the E4.3 run.
  e4_config_sha256, e41_config_sha256, e42_config_sha256   canonical SHA-256 of the E4, E4.1 and E4.2 frozen plans
  e41_outputs_sha256     the E4.1 files that E4.3 reads: results/E41_results.json and the netlists synth/work_e41/<id>/netlist.v
  e42_outputs_sha256     the E4.2 file that E4.3 reads: results/E42_results.json (the E4.2 sentence of the reporting rule)
  e41_code_sha256_lf     the E4.1 code that E4.3 imports
  e42_code_sha256_lf     the E4.2 code that the E4.3 capacity check imports (replicate) and the E4.2 flow it was copied from
  e43_code_sha256_lf     the E4.3 code, including this script and the capacity check
(SHA-256 of files with line endings normalized to LF; the E4 code is pinned in e4_config.json and checked with sim/e4_pins.py)"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import e4_pins as ep          # noqa: E402

if os.path.realpath(os.path.join(ep.PROJ, 'e4_hw')) != os.path.realpath(ROOT):
    sys.exit(f'{ROOT} is not the e4_hw folder of the project {ep.PROJ}: not frozen')
cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
cfg42 = json.load(open(os.path.join(ROOT, 'e42_config.json'), encoding='utf-8'))
cfg43 = json.load(open(os.path.join(ROOT, 'e43_config.json'), encoding='utf-8'))
outs41 = ['results/E41_results.json'] + [f'synth/work_e41/{c["id"]}/netlist.v' for c in cfg4['part_b']['configs']]


def lf(files):
    return {f: ep.sha256_lf(os.path.join(ROOT, f[len('e4_hw/'):])) for f in files}


cfg43['depends_on'] = dict(
    e4_config_sha256=ep.canonical_sha256(cfg4),
    e41_config_sha256=ep.canonical_sha256(cfg41),
    e42_config_sha256=ep.canonical_sha256(cfg42),
    e41_outputs_sha256={f: ep.sha256_lf(os.path.join(ROOT, f)) for f in outs41},
    e42_outputs_sha256={f: ep.sha256_lf(os.path.join(ROOT, f)) for f in ('results/E42_results.json',)},
    e41_code_sha256_lf=lf(('e4_hw/synth/run_synth_e41.py',)),
    e42_code_sha256_lf=lf(('e4_hw/synth/run_pnr_e42.py', 'e4_hw/synth/e42_capacity.py')),
    e43_code_sha256_lf=lf(('e4_hw/synth/run_pnr_e43.py', 'e4_hw/synth/e43_freeze.py', 'e4_hw/synth/e43_capacity.py')))
for f, v in cfg43['depends_on']['e42_code_sha256_lf'].items():
    if cfg42.get('depends_on', {}).get('e42_code_sha256_lf', {}).get(f) != v:
        sys.exit(f'{f} differs from its E4.2 pin: not frozen')
json.dump(cfg43, open(os.path.join(ROOT, 'e43_config.json'), 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
print(f"pinned e4_config.json, e41_config.json, e42_config.json, {len(outs41)} E4.1 files, results/E42_results.json, "
      f"{len(cfg43['depends_on']['e42_code_sha256_lf'])} E4.2 and {len(cfg43['depends_on']['e43_code_sha256_lf'])} E4.3 code files; "
      f"E4 pinned files changed since E4: {ep.mismatches(cfg4) or 'none'}")
print(f'e43_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg43)}')
