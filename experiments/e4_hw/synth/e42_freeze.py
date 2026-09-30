"""Write the E4.2 pins into e42_config.json (depends_on) and print its canonical SHA-256. Run once, when the E4.2 plan is
frozen (before KID's confirmation); any later change of a pinned file stops the E4.2 run.
  e4_config_sha256, e41_config_sha256   canonical SHA-256 of the E4 and E4.1 frozen plans (both confirmed by KID)
  e41_outputs_sha256                    the E4.1 files that E4.2 reads: results/E41_results.json and the netlists
                                        synth/work_e41/<id>/netlist.v of B1-B6 (SHA-256, line endings normalized to LF)
  e41_code_sha256_lf, e42_code_sha256_lf  the E4.1 code that E4.2 imports and the E4.2 code, including the capacity check (the E4 code is pinned in
                                        e4_config.json and checked with sim/e4_pins.py)"""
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
outs = ['results/E41_results.json'] + [f'synth/work_e41/{c["id"]}/netlist.v' for c in cfg4['part_b']['configs']]
cfg42['depends_on'] = dict(
    e4_config_sha256=ep.canonical_sha256(cfg4),
    e41_config_sha256=ep.canonical_sha256(cfg41),
    e41_outputs_sha256={f: ep.sha256_lf(os.path.join(ROOT, f)) for f in outs},
    e41_code_sha256_lf={f: ep.sha256_lf(os.path.join(ROOT, f[len('e4_hw/'):])) for f in ('e4_hw/synth/run_synth_e41.py',)},
    e42_code_sha256_lf={f: ep.sha256_lf(os.path.join(ROOT, f[len('e4_hw/'):]))
                        for f in ('e4_hw/synth/run_pnr_e42.py', 'e4_hw/synth/e42_freeze.py', 'e4_hw/synth/e42_capacity.py')})
json.dump(cfg42, open(os.path.join(ROOT, 'e42_config.json'), 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
print(f"pinned e4_config.json, e41_config.json, {len(outs)} E4.1 files and {len(cfg42['depends_on']['e42_code_sha256_lf'])} E4.2 code files; "
      f"E4 pinned files changed since E4: {ep.mismatches(cfg4) or 'none'}")
print(f'e42_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg42)}')
