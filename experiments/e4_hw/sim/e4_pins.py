"""E4 code pins: SHA-256 of every file that produces or checks an E4 number (line endings normalized to LF, so that
a Windows checkout gives the same value), and of the configurations E4 depends on. Written once into e4_config.json
(depends_on) by sim/e4_freeze.py when the plan is frozen; the drivers stop or mark the run INVALID on any mismatch."""
import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
PROJ = os.path.normpath(os.path.join(ROOT, '..'))
PIN_FILES = ['e4_hw/rtl/swr_lut.v', 'e4_hw/rtl/swr_div.v', 'e4_hw/rtl/swr_lane.v', 'e4_hw/rtl/swr_unit.v',
             'e4_hw/tb/tb_swr_div.v', 'e4_hw/tb/tb_swr_lane.v', 'e4_hw/tb/tb_swr_unit.v', 'e4_hw/tb/tb_swr_abort.v',
             'e4_hw/sim/swr_golden.py', 'e4_hw/sim/gen_swr_lut.py', 'e4_hw/sim/e4_parta_sim.py', 'e4_hw/sim/e4_parta.py',
             'e4_hw/sim/e4_decide.py', 'e4_hw/sim/e4_cost.py', 'e4_hw/sim/e4_pins.py', 'e4_hw/sim/e4_selftest_rtl.py',
             'e4_hw/sim/e4_parta_selftest.py', 'e4_hw/synth/run_synth.py', 'e4_hw/run_step.py',
             'e4_hw/sim/e4_freeze.py',
             'e2_comp/e2_sim.py', 'e2_comp/e2_rules.py', 'e1_fscil/fscil_sim.py', 'e1_fscil/pcm_model.py',
             'e1_fscil/e1_2_g0_simulation.py']
CONFIGS = {'e1_config': 'e1_fscil/e1_config.json', 'e2_config': 'e2_comp/e2_config.json'}


def sha256_lf(path):
    return hashlib.sha256(open(path, 'rb').read().replace(b'\r\n', b'\n')).hexdigest()


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def e2_arrays_sha256(e2_file, names, metrics):
    """SHA-256 of the E2 metric arrays of the given policies (IND; every seed, session and offset; float64 little endian)."""
    import numpy as np
    e2 = np.load(e2_file)
    meta = json.loads(str(e2['meta_json']))
    ri = meta['read_models'].index('IND')
    hh = hashlib.sha256()
    for name in names:
        b = meta['policies'].index(name)
        for m in metrics:
            hh.update(f'{name}|{m}|'.encode())
            hh.update(np.ascontiguousarray(e2[m][:, ri, b], dtype='<f8').tobytes())
    return hh.hexdigest()


def current():
    code = {f: sha256_lf(os.path.join(PROJ, f)) for f in PIN_FILES}
    confs = {k: canonical_sha256(json.load(open(os.path.join(PROJ, v), encoding='utf-8'))) for k, v in CONFIGS.items()}
    return code, confs


def mismatches(cfg):
    code, confs = current()
    dep = cfg.get('depends_on', {})
    pc, pf = dep.get('code_sha256_lf', {}), dep.get('config_sha256', {})
    out = sorted(k for k in set(pc) | set(code) if pc.get(k) != code.get(k))
    out += sorted(k for k in set(pf) | set(confs) if pf.get(k) != confs.get(k))
    return out
