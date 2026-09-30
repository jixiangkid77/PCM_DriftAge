"""Write the E5 pins into e5_config.json (depends_on) and print its canonical SHA-256. Run once, when the E5 plan is
frozen (before KID's confirmation); any later change of a pinned file makes the E5 run refuse to start.
  configs_canonical_sha256  canonical SHA-256 of the E4, E4.1 and E2 configurations that E5 reads
  files_sha256              E4 Part C costs, E4.1 results, the PCM model code (LF-normalized) and the two E2 result files
                            of the primary setting (binary)
  sram_sha256               the SRAM macro files (LEF and TT liberty; LF-normalized) in sram_macros/
  pdk_sha256                the sky130 tt liberty pinned by E4.1 (flip-flop area and leakage)
  code_sha256_lf            e5_cost.py and this file
Usage: python e5_freeze.py --pdk <folder of sky130_fd_sc_hd__tt_025C_1v80.lib>"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e5_cost as e5   # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--pdk', required=True)
a = ap.parse_args()
path = os.path.join(HERE, 'e5_config.json')
cfg = e5.read_json(path)
cfg['depends_on'] = e5.current_pins(cfg, e5.PROJ_DEFAULT, e5.SRAM_DIR_DEFAULT, a.pdk)
json.dump(cfg, open(path, 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
n = sum(len(v) for v in cfg['depends_on'].values())
print(f'pinned {n} items: ' + ', '.join(f'{k} {len(v)}' for k, v in cfg['depends_on'].items()))
print(f'e5_config.json SHA-256 (canonical) {e5.canonical_sha256(cfg)}')
