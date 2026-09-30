"""Write the E4.1 pins into e41_config.json (depends_on) and print its canonical SHA-256. Run once, when the E4.1 plan is
frozen (before KID's confirmation); any later change of a pinned file stops the E4.1 run.
  e4_config_sha256     canonical SHA-256 of e4_config.json (E4 frozen plan, confirmed by KID 2026-09-29 22:02)
  e4_outputs_sha256    E4 files that E4.1 reads (Part A decision for F*, Part B results, the E4 Yosys scripts and
                       netlists of B1-B6); SHA-256 with line endings normalized to LF
  e41_code_sha256_lf   the E4.1 code (this file and synth/run_synth_e41.py); the E4 code that E4.1 imports
                       (synth/run_synth.py, sim/*) is pinned in e4_config.json and checked with sim/e4_pins.py"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import e4_pins as ep          # noqa: E402

cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
outs = ['results/E4_partA_decision.json', 'results/E4_partB_results.json']
outs += [f'synth/work/{c["id"]}/{f}' for c in cfg4['part_b']['configs'] for f in ('synth.ys', 'netlist.v')]
code = ['e4_hw/synth/run_synth_e41.py', 'e4_hw/synth/e41_freeze.py']
cfg41['depends_on'] = dict(
    e4_config_sha256=ep.canonical_sha256(cfg4),
    e4_outputs_sha256={f: ep.sha256_lf(os.path.join(ROOT, f)) for f in outs},
    e41_code_sha256_lf={f: ep.sha256_lf(os.path.join(ep.PROJ, f)) for f in code})
json.dump(cfg41, open(os.path.join(ROOT, 'e41_config.json'), 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
print(f"pinned e4_config.json ({cfg41['depends_on']['e4_config_sha256']}), {len(outs)} E4 output files, {len(code)} E4.1 code files; "
      f"E4 pinned files changed since E4: {ep.mismatches(cfg4) or 'none'}")
print(f'e41_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg41)}')
