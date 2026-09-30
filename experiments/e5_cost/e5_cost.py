#!/usr/bin/env python3
"""PCM_DriftAge E5 -- cost of full reprogramming at every session (F) versus session-wise recalibration (the rule).

Analytic; no simulation. Reads the frozen inputs listed in e5_config.json (E4 configuration and Part C costs, E4.1
configuration and results, the E2 configuration and the E2 result files of the primary setting, the PCM model code,
the sky130 standard-cell liberty pinned by E4.1, sky130 SRAM macro files) and the literature parameters stored in
e5_config.json. Parts:
  W  weight programmings of F and of incremental writing (the rule writes every column once); periodic refresh (report)
  D  the digital copy that F needs, against the state of the rule; the copy as sky130 flip-flops (area and leakage from
     the pinned liberty) and as OpenRAM SRAM macros (area only); quantization check of an 8-bit copy
  R  calibrations, core row reads and unit cycles of the rule (with the read time of the array)
  E  energy by operating mode of the unit (M1-M3) and storage of F's copy (S_on, S_nv): break-even energy per weight
     programming E*, the headroom or slope for the always-on parts of the rule that are not included, the write
     supply above which the rule uses less energy, per-query and per-evaluation energies; complete sentences
  L  endurance (programmings and pulses per device; the shortest session interval for a reference life)
  T  pulse time and verify reads of the programming
  A  accuracy context from E2 (report only)
  B  the abstract's [B], by the rule of e5_config.json
Every validity check runs before any number is computed; if one fails, no number is computed or written.
Modes:
  --selftest                                          code self-test on fake inputs (fake data); not a result
  --fetch_sram DIR                                    download the SRAM macro files listed in e5_config.json, check SHA-256
  --run --kid_confirmed "YYYY-MM-DD HH:MM" --config_sha <canonical SHA-256> --pdk DIR
                                                      the E5 run on the real inputs; only after KID confirms the plan
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from fractions import Fraction

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ_DEFAULT = os.path.normpath(os.path.join(HERE, '..'))
CFG_DEFAULT = os.path.join(HERE, 'e5_config.json')
SRAM_DIR_DEFAULT = os.path.join(HERE, 'sram_macros')
NUM_WORDS = {2: 'two', 3: 'three', 4: 'four', 5: 'five', 6: 'six', 7: 'seven', 8: 'eight', 9: 'nine', 10: 'ten',
             11: 'eleven', 12: 'twelve', 13: 'thirteen', 14: 'fourteen', 15: 'fifteen', 16: 'sixteen'}
LAB = {'cifar100': 'CIFAR-100', 'mini_imagenet': 'miniImageNet', 'cub200': 'CUB-200', 'imagenet': 'ImageNet'}
KID_FMT = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$')


# ------------------------------------------------------------------------------------------------ hashing and pins
def sha256_file(path, binary=False):
    """SHA-256 of a file; text files with line endings normalized to LF (a Windows checkout gives the same value)."""
    data = open(path, 'rb').read()
    if not binary:
        data = data.replace(b'\r\n', b'\n')
    return hashlib.sha256(data).hexdigest()


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def read_json(path):
    return json.load(open(path, encoding='utf-8-sig'))


def current_pins(cfg, proj, sram_dir, pdk_dir):
    """The values that e5_freeze.py writes into depends_on, computed from the files as they are now."""
    inp = cfg['inputs']
    confs = {inp[k]: canonical_sha256(read_json(os.path.join(proj, inp[k]))) for k in ('e4_config', 'e41_config', 'e2_config')}
    files = {inp[k]: sha256_file(os.path.join(proj, inp[k])) for k in ('e4_partc', 'e41_results', 'pcm_model')}
    for p in inp['e2_npz'].values():
        files[p] = sha256_file(os.path.join(proj, p), binary=True)
    sram = {}
    for m in cfg['sram_macros']['macros']:
        for f in (m['lef'], m['lib']):
            sram[f] = sha256_file(os.path.join(sram_dir, f))
    pdk = {cfg['flipflop']['liberty']: sha256_file(os.path.join(pdk_dir, cfg['flipflop']['liberty']))}
    code = {f: sha256_file(os.path.join(proj, f)) for f in cfg['code_files']}
    return dict(configs_canonical_sha256=confs, files_sha256=files, sram_sha256=sram, pdk_sha256=pdk, code_sha256_lf=code)


def pin_mismatches(cfg, proj, sram_dir, pdk_dir):
    dep = cfg.get('depends_on') or {}
    try:
        cur = current_pins(cfg, proj, sram_dir, pdk_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f'cannot read a pinned file: {exc}']
    out = []
    for group, vals in cur.items():
        pinned = dep.get(group, {})
        for k in sorted(set(vals) | set(pinned)):
            if vals.get(k) != pinned.get(k):
                out.append(f'{group}: {k}')
    for group in set(dep) - set(cur):
        out.append(f'{group}: pinned group not computed')
    return out


# ------------------------------------------------------------------------------------------------ library files
def parse_lef(path, name):
    txt = open(path, encoding='utf-8', errors='replace').read()
    m = re.search(r'MACRO\s+' + re.escape(name) + r'\b(.*?)END\s+' + re.escape(name), txt, re.S)
    if not m:
        raise ValueError(f'{path}: MACRO {name} not found')
    s = re.search(r'SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;', m.group(1))
    if not s:
        raise ValueError(f'{path}: SIZE not found')
    return float(s.group(1)), float(s.group(2))


def _unit_scale(txt, path):
    unit = re.search(r'leakage_power_unit\s*:\s*"?\s*([0-9.]+)\s*(pW|nW|uW|mW|W)\s*"?\s*;', txt)
    if not unit:
        raise ValueError(f'{path}: leakage_power_unit not found')
    return float(unit.group(1)) * {'pW': 1e-12, 'nW': 1e-9, 'uW': 1e-6, 'mW': 1e-3, 'W': 1.0}[unit.group(2)]


def _cell_body(txt, name, path):
    c = re.search(r'cell\s*\(\s*"?' + re.escape(name) + r'"?\s*\)\s*\{', txt)
    if not c:
        raise ValueError(f'{path}: cell {name} not found')
    body, depth = [], 1
    i = c.end()
    while depth and i < len(txt):          # the cell group up to its closing brace
        ch = txt[i]
        depth += (ch == '{') - (ch == '}')
        body.append(ch)
        i += 1
    return ''.join(body)


def _num(key, src, path):
    r = re.search(r'\b' + key + r'\s*:\s*"?([0-9.eE+-]+)"?\s*;', src)
    if not r:
        raise ValueError(f'{path}: {key} not found')
    return float(r.group(1))


def parse_sram_lib(path, name):
    txt = open(path, encoding='utf-8', errors='replace').read()
    body = _cell_body(txt, name, path)
    return dict(address_width=int(_num('address_width', body, path)), word_width=int(_num('word_width', body, path)),
                area_um2=_num('area', body, path), leakage_w_file=_num('cell_leakage_power', body, path) * _unit_scale(txt, path),
                nom_voltage=_num('nom_voltage', txt, path), nom_temperature=_num('nom_temperature', txt, path))


def parse_cell_lib(path, name):
    txt = open(path, encoding='utf-8', errors='replace').read()
    body = _cell_body(txt, name, path)
    return dict(area_um2=_num('area', body, path), leakage_w=_num('cell_leakage_power', body, path) * _unit_scale(txt, path),
                nom_voltage=_num('nom_voltage', txt, path), nom_temperature=_num('nom_temperature', txt, path))


def load_sram(cfg, sram_dir):
    out = {}
    for m in cfg['sram_macros']['macros']:
        w, h = parse_lef(os.path.join(sram_dir, m['lef']), m['name'])
        lib = parse_sram_lib(os.path.join(sram_dir, m['lib']), m['name'])
        bits = (2 ** lib['address_width']) * lib['word_width']
        out[m['name']] = dict(lef_w_um=w, lef_h_um=h, lef_area_um2=w * h, bits=bits, **lib,
                              area_per_bit_um2=lib['area_um2'] / bits)
    return out


# ------------------------------------------------------------------------------------------------ inputs
def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_npz(path, metrics):
    """Eager load (the file is closed afterwards: Windows can then delete it)."""
    with np.load(path) as z:
        return dict(meta=json.loads(str(z['meta_json'])), arrays={m: np.array(z[m]) for m in metrics})


def load_inputs(cfg, proj, sram_dir, pdk_dir):
    inp = cfg['inputs']

    def js(k):
        return read_json(os.path.join(proj, inp[k]))
    ff = cfg['flipflop']
    return dict(e4_config=js('e4_config'), partc=js('e4_partc'), e41_config=js('e41_config'),
                e41=js('e41_results'), e2_config=js('e2_config'),
                npz={ds: load_npz(os.path.join(proj, p), cfg['parameters']['part_a']['metrics']) for ds, p in inp['e2_npz'].items()},
                pcm=load_module(os.path.join(proj, inp['pcm_model']), 'e5_pcm_model'),
                sram=load_sram(cfg, sram_dir),
                ff=dict(cell=ff['cell'], **parse_cell_lib(os.path.join(pdk_dir, ff['liberty']), ff['cell'])),
                pdk_sha=sha256_file(os.path.join(pdk_dir, ff['liberty'])))


# ------------------------------------------------------------------------------------------------ helpers
def si(x, unit='J'):
    """x with an SI prefix and 3 significant digits, e.g. 2.5e-6 -> '2.5 uJ'."""
    if x == 0:
        return f'0 {unit}'
    for f, p in ((1e6, 'M'), (1e3, 'k'), (1.0, ''), (1e-3, 'm'), (1e-6, 'u'), (1e-9, 'n'), (1e-12, 'p'), (1e-15, 'f')):
        if abs(x) >= f:
            return f'{x / f:.3g} {p}{unit}'
    return f'{x:.3g} {unit}'


def fmt_ratio(x):
    x = float(x)
    return f'{x:.0f}' if x >= 100 else f'{x:.3g}'


def n_word(n):
    return NUM_WORDS.get(n, str(n))


def run_by_id(e41, rid):
    for r in e41['runs']:
        if r['id'] == rid:
            return r
    raise KeyError(rid)


def weight_programming(p):
    """One weight programming with the scheme of Joshi 2020: one device iterative (RESET + staircase, then at most
    pv_max_iterations rounds with verify reads and at most one pulse), the other device RESET with one pulse."""
    q_reset = p['reset_uA'] * 1e-6 * p['reset_ns'] * 1e-9
    q_init = q_reset + sum(i * 1e-6 for i in p['staircase_uA']) * p['staircase_ns'] * 1e-9
    t_init = (p['reset_ns'] + len(p['staircase_uA']) * p['staircase_ns']) * 1e-9
    n_init = 1 + len(p['staircase_uA'])
    q_pv = p['pv_max_iterations'] * p['pv_uA_range'][1] * 1e-6 * p['pv_ns'] * 1e-9
    t_pv = p['pv_max_iterations'] * p['pv_ns'] * 1e-9
    other_q, other_t = q_reset, p['reset_ns'] * 1e-9          # the other device: one RESET pulse
    return dict(q_min_C=q_init + other_q, q_max_C=q_init + q_pv + other_q,
                t_min_s=t_init + other_t, t_max_s=t_init + t_pv + other_t,
                pulses_min=n_init + 1, pulses_max=n_init + p['pv_max_iterations'] + 1,
                device_pulses_min=n_init, device_pulses_max=n_init + p['pv_max_iterations'],
                verify_reads_min=p['verify_reads_per_iteration'], verify_reads_max=p['verify_reads_per_iteration'] * p['pv_max_iterations'])


def rect_var(mu, s):
    """Variance of max(mu + s Z, 0), Z standard normal (mu >= 0, s > 0)."""
    a = -mu / s
    Phi = 0.5 * (1 + math.erf(a / math.sqrt(2)))
    phi = math.exp(-a * a / 2) / math.sqrt(2 * math.pi)
    m1 = mu * (1 - Phi) + s * phi
    m2 = (mu * mu + s * s) * (1 - Phi) + mu * s * phi
    return max(m2 - m1 * m1, 0.0)


def mean_se(x):
    x = np.asarray(x, dtype=float)
    return float(x.mean()), float(x.std(ddof=1) / math.sqrt(len(x)))


def layout(sizes, cols):
    """Contiguous layout (increasing column order, as in the RTL): first column and cores touched per session."""
    out, start = [], 0
    for n in sizes:
        out.append(dict(first=start, blocks=(start + n - 1) // cols - start // cols + 1))
        start += n
    return out


# ------------------------------------------------------------------------------------------------ validity
def validate(cfg, I):
    """All checks; none needs an E5 result."""
    P = cfg['parameters']
    checks = []

    def check(name, fn):
        try:
            ok, detail = fn()
        except Exception as exc:              # a malformed input is a failed check, not a crash
            ok, detail = False, f'{type(exc).__name__}: {exc}'
        checks.append(dict(check=name, ok=bool(ok), detail=str(detail)))
    e4_sha = canonical_sha256(I['e4_config'])
    e41_sha = canonical_sha256(I['e41_config'])
    e2_sha = canonical_sha256(I['e2_config'])
    uid, lid = P['unit']['primary'], P['unit']['lanes']
    check('E4 Part C was made with the E4 configuration', lambda: (I['partc'].get('config_sha256') == e4_sha, I['partc'].get('config_sha256')))
    check('E4.1 results were made with the E4.1 configuration', lambda: (I['e41'].get('config_sha256') == e41_sha, I['e41'].get('config_sha256')))
    check('E4.1 used the same E4 configuration', lambda: (I['e41'].get('e4_config_sha256') == e4_sha, I['e41'].get('e4_config_sha256')))
    check('E4.1 results valid (global checks)', lambda: (I['e41'].get('valid') is True and I['e41'].get('global_valid') is True, ''))
    check(f'E4.1 {uid} and {lid} implementation- and power-valid', lambda: (all(
        run_by_id(I['e41'], r)[k] is True for r in (uid, lid) for k in ('impl_valid', 'power_valid')), ''))
    check('[A] of the abstract uses E4.1', lambda: (I['e41']['A'].get('uses') == 'E4.1', I['e41']['A'].get('uses')))
    check('clock period of the unit', lambda: (run_by_id(I['e41'], uid)['period_ns'] == P['clock_period_ns'],
                                               run_by_id(I['e41'], uid)['period_ns']))
    check('horizon of E4 Part C', lambda: (f"({P['horizon_s']} s)" in I['e4_config']['part_c']['horizon'], I['e4_config']['part_c']['horizon']))
    check('flip-flop liberty is the one pinned by E4.1', lambda: (
        I['e41']['pdk_files'].get(cfg['flipflop']['liberty']) == I['pdk_sha'], I['pdk_sha']))
    check('flip-flop liberty at the typical corner (1.8 V, 25 C)', lambda: (
        abs(I['ff']['nom_voltage'] - 1.8) < 1e-9 and abs(I['ff']['nom_temperature'] - 25) < 1e-9, I['ff']))
    check('unit width W_A as in E4 Part C', lambda: (
        run_by_id(I['e41'], uid)['params']['W_A'] == I['partc']['datasets']['cifar100']['widths']['W_A'], ''))
    for name, s in I['sram'].items():
        check(f'SRAM {name}: LEF size equals liberty area', lambda s=s: (
            abs(s['lef_area_um2'] - s['area_um2']) <= 1e-6 * s['area_um2'], f"{s['lef_area_um2']:.4f} vs {s['area_um2']:.4f}"))
    D = I['e4_config']['part_c']['datasets']
    PC = I['partc']['datasets']
    up = run_by_id(I['e41'], uid)['params']
    for ds in P['datasets']:
        def split_ok(ds=ds):
            v = D[ds]
            return (v['n_base'] + (v['N_S'] - 1) * v['way'] == v['C'] and v['N_S'] >= 2 and v['way'] >= 1
                    and len(v['write_days']) == v['N_S'] and all(b > a for a, b in zip(v['write_days'], v['write_days'][1:]))), v
        check(f'{ds}: split consistent (n_base + (N_S - 1) way = C, N_S >= 2, increasing write days)', split_ok)
        check(f'{ds}: Part C has N_S calibration counts and d', lambda ds=ds: (
            len(PC[ds]['reads_per_session']) == D[ds]['N_S'] and PC[ds]['per_eval_array_reads'] == D[ds]['d']
            and PC[ds]['array_reads_per_weight'] == sum(PC[ds]['reads_per_session']) * D[ds]['d'], ''))
        check(f'{ds}: N_S <= N_G and C <= C_MAX of the unit', lambda ds=ds: (
            D[ds]['N_S'] <= up['N_G'] and D[ds]['C'] <= up['C_MAX'], ''))
        check(f'{ds}: constant session interval', lambda ds=ds: (
            len(set(b - a for a, b in zip(D[ds]['write_days'], D[ds]['write_days'][1:]))) == 1, D[ds]['write_days']))
    check('rule_B datasets are E5 datasets', lambda: (all(x in P['datasets'] for x in P['rule_B']['datasets']), ''))
    for ds, z in I['npz'].items():
        def e2_ok(ds=ds, z=z):
            m = z['meta']
            k, j = m['decision_point']
            base = (m.get('config_sha256') == e2_sha and m.get('dataset') == ds and m.get('representation') == 'CL2N'
                    and m.get('device_model') == 'PCMLike' and len(m.get('seeds', [])) == P['part_a']['seeds']
                    and all(p in m['policies'] for p in P['part_a']['policies']) and P['part_a']['read_model'] in m['read_models'])
            dp = (k == D[ds]['N_S'] - 1 and m['dt_names'][j] == P['part_a']['decision_offset'])
            cnt = m.get('counts', {}).get(P['part_a']['clock_policy']) == PC[ds]['reads_per_session']
            return base and dp and cnt, (m.get('config_sha256'), k, m['dt_names'][j])
        check(f'E2 {ds}: primary setting, E2 configuration, decision point, clock counts equal Part C', e2_ok)
    return checks


# ------------------------------------------------------------------------------------------------ the computation
def compute(cfg, I):
    checks = validate(cfg, I)
    if not all(c['ok'] for c in checks):
        return dict(valid=False, checks=checks)
    P = cfg['parameters']
    uid, lid = P['unit']['primary'], P['unit']['lanes']
    u, u8 = run_by_id(I['e41'], uid), run_by_id(I['e41'], lid)
    up = u['params']
    N_G, P_l, W_A, F_G = up['N_G'], up['P'], up['W_A'], up['F_G']
    pw = u['power']
    e_act = pw['active']['energy_per_cycle_pj'] * 1e-12
    e_idle = pw['idle_scan']['energy_per_cycle_pj'] * 1e-12
    e_clk = pw['clock_only']['energy_per_cycle_pj'] * 1e-12
    p_idle = pw['idle_scan']['total_mw'] * 1e-3
    leak_all = {s: pw[s]['leakage_nw'] * 1e-9 for s in ('active', 'clock_only', 'idle_scan')}
    p_leak = max(leak_all.values())
    e_act8 = u8['power']['active']['energy_per_cycle_pj'] * 1e-12
    lanes8 = u8['params']['P']
    A_one = I['e41']['A']['X_um2_one_lane']
    t_clk = P['clock_period_ns'] * 1e-9
    r_row = math.ceil(P['row_read_time_s'] / t_clk - 1e-9) if P['row_read_time_s'] > 0 else 0
    jw = weight_programming(P['joshi2020'])
    q14 = P['legallo2023_programming']
    q14_min = q14['pulse_uA_range'][0] * 1e-6 * q14['pulse_ns'] * 1e-9
    lg = P['legallo2023']
    cols, rows = lg['core_cols'], lg['core_rows']
    e_read = {k: c['ops_per_mac'] * rows * cols * c['efficiency_divisor'] / (lg['tops_per_w'] * 1e12)
              for k, c in lg['conventions'].items()}
    ff = I['ff']

    # ---- quantization of an 8-bit copy against the programming noise of the PCM models, with the clip at 0 (report)
    qchk = {}
    b8 = P['copy_bits']['primary']
    for label, ctor in (('PCMLike', lambda m: m.PCMLikeModel()), ('Hermes2', lambda m: m.HermesModel(num_devices=2))):
        mdl = ctor(I['pcm'])
        grid = np.linspace(0.0, mdl.g_max, P['quantization_grid'])
        sig = np.asarray(mdl.prog_sigma(grid), dtype=float)
        s0 = float(mdl.prog_sigma(np.array([0.0]))[0])
        var0 = rect_var(0.0, s0)                                   # the device with target 0
        pair = np.array([math.sqrt(rect_var(float(g), float(s)) + var0) for g, s in zip(grid, sig)])
        i = int(np.argmin(pair))
        step = 2 * mdl.g_max / (2 ** b8 - 1)
        sq = step / math.sqrt(12)
        qchk[label] = dict(g_max_uS=mdl.g_max, quant_sigma_uS=sq, pair_sigma_min_uS=float(pair[i]), at_target_uS=float(grid[i]),
                           pair_sigma_at_zero_uS=float(pair[0]), ratio=sq / float(pair[i]), ratio_at_zero=sq / float(pair[0]))

    D = I['e4_config']['part_c']['datasets']
    PC = I['partc']['datasets']
    sram = I['sram']
    res = {}
    for ds in P['datasets']:
        v, pc = D[ds], PC[ds]
        C, N_S, d, nb, way, wd = v['C'], v['N_S'], v['d'], v['n_base'], v['way'], v['write_days']
        sizes = [nb] + [way] * (N_S - 1)
        present = [nb + s * way for s in range(N_S)]
        T = wd[-1] * 86400 + P['horizon_s']
        dur = [(wd[s + 1] - wd[s]) * 86400 for s in range(N_S - 1)] + [P['horizon_s']]
        # ---- W
        W_inc, W_F = d * C, d * sum(present)
        R = Fraction(W_F, W_inc)
        extra = W_F - W_inc
        refresh = {}
        for k in P['refresh_every']:
            rew = sum(present[s - 1] for s in range(1, N_S) if s % k == 0)
            refresh[str(k)] = float(Fraction(C + rew, C))
        W = dict(sizes=sizes, present_columns=present, weight_programmings_incremental=W_inc, weight_programmings_F=W_F,
                 ratio=float(R), ratio_fraction=f'{R.numerator}/{R.denominator}', extra_weight_programmings=extra,
                 iterative_device_programmings_F=W_F, reset_only_pulses_F=W_F,
                 iterative_device_programmings_incremental=W_inc, reset_only_pulses_incremental=W_inc,
                 max_programmings_per_device_F=N_S, max_programmings_per_device_incremental=1,
                 F_read_then_write_row_reads=(N_S - 1) * d, refresh_ratio=refresh)
        # ---- D
        bits = {k: C * d * b for k, b in P['copy_bits'].items()}
        rs_i, rs_m = pc['rule_state_bits_implemented'], pc['rule_state_bits_minimal']
        mac = {n: math.ceil(bits['primary'] / s['bits']) * s['area_um2'] for n, s in sram.items()}
        best = min(mac, key=lambda n: (mac[n], n))
        Dd = dict(copy_bits=bits, rule_state_bits_implemented=rs_i, rule_state_bits_minimal=rs_m,
                  copy_over_state_implemented=bits['primary'] / rs_i, copy_over_state_minimal=bits['primary'] / rs_m,
                  ff_area_um2=bits['primary'] * ff['area_um2'], ff_area_over_A=bits['primary'] * ff['area_um2'] / A_one,
                  ff_leakage_w=bits['primary'] * ff['leakage_w'], ff_leakage_over_unit=bits['primary'] * ff['leakage_w'] / p_leak,
                  sram_macro=best, sram_macros=math.ceil(bits['primary'] / sram[best]['bits']), sram_area_um2=mac[best],
                  sram_area_over_A=mac[best] / A_one, A_um2_one_lane=A_one, unit_leakage_w=p_leak)
        # ---- R (calibrations of the rule: log clock, phase 0)
        reads = pc['reads_per_session']
        lay = layout(sizes, cols)
        per_session, e_cal, cyc_tot, core_reads = [], {k: 0.0 for k in e_read}, 0, 0
        for j, (n_j, r_j) in enumerate(zip(sizes, reads)):
            beats_row = math.ceil(n_j / P_l)
            waits_row = r_row                                        # read the row, then stream it (no pipelining)
            scan = (N_G + 1) + N_G                                   # before the request and after the calibration
            div = W_A + F_G + 3
            cycles_ref = scan + d * (beats_row + waits_row)
            e_ref = scan * e_idle + d * (beats_row * e_act + waits_row * e_clk)
            n_non = max(r_j - 1, 0)
            n_ref = 1 if r_j > 0 else 0
            cyc = n_ref * cycles_ref + n_non * (cycles_ref + div)
            e_unit = n_ref * e_ref + n_non * (e_ref + div * e_act)
            cr = r_j * d * lay[j]['blocks']
            for k in e_read:
                e_cal[k] += e_unit + cr * e_read[k]
            cyc_tot += cyc
            core_reads += cr
            per_session.append(dict(session=j, columns=n_j, first_column=lay[j]['first'], cores_touched=lay[j]['blocks'],
                                    calibrations=r_j, unit_cycles=cyc, unit_energy_j=e_unit, core_row_reads=cr))
        e_unit_tot = sum(s['unit_energy_j'] for s in per_session)
        Rr = dict(calibrations=sum(reads), row_reads=sum(reads) * d, core_row_reads=core_reads, unit_cycles=cyc_tot,
                  row_read_cycles=r_row, per_session=per_session, energy_unit_j=e_unit_tot,
                  energy_reads_j={k: core_reads * e for k, e in e_read.items()}, energy_calibrations_j=e_cal)
        # ---- E
        ticks = math.floor(T / P['tick_s'])
        standby = dict(M1=p_idle * T, M2=p_leak * T + (N_G + 1) * e_idle * ticks, M3=0.0)
        e_rule = {M: {k: standby[M] + e_cal[k] for k in e_read} for M in standby}
        qblocks = math.ceil(d / rows) * math.ceil(C / cols)
        e_q = dict(one_lane=math.ceil(C / P_l) * e_act, lanes=math.ceil(C / lanes8) * e_act8)
        e_q_mvm = {k: qblocks * e for k, e in e_read.items()}
        beats_eval = math.ceil(C / P_l)
        e_eval = {k: d * (beats_eval * e_act + r_row * e_clk) + N_S * (W_A + F_G + 3) * e_act
                  + d * math.ceil(C / cols) * e for k, e in e_read.items()}
        n_eval_eq = {k: e_cal[k] / e_eval[k] for k in e_read}
        bits_s = [present[s] * d * b8 for s in range(N_S)]
        f_standby = dict(S_on=sum(b * ff['leakage_w'] * t for b, t in zip(bits_s, dur)), S_nv=0.0)
        be = {}
        for M in standby:
            be[M] = {}
            for S in f_standby:
                be[M][S] = {}
                for k in e_read:
                    es = (e_rule[M][k] - f_standby[S]) / extra
                    row = dict(E_rule_j=e_rule[M][k], E_F_standby_j=f_standby[S], E_star_w_j=es,
                               standby_share=(standby[M] / e_rule[M][k]) if e_rule[M][k] > 0 else 0.0)
                    if es > 0:
                        row.update(supply_v_rule_wins=es / jw['q_min_C'], supply_v_rule_wins_14nm=es / q14_min,
                                   supply_v_all_rounds=es / jw['q_max_C'], slope_j_per_w=T / extra,
                                   per_query_j=e_q['one_lane'] / extra)
                    else:
                        row.update(margin_j=f_standby[S] - e_rule[M][k], headroom_w=(f_standby[S] - e_rule[M][k]) / T,
                                   queries_max=(f_standby[S] - e_rule[M][k]) / e_q['one_lane'],
                                   queries_max_per_day=(f_standby[S] - e_rule[M][k]) / e_q['one_lane'] / (T / 86400))
                    be[M][S][k] = row
        E = dict(horizon_s=T, horizon_days=T / 86400, ticks=ticks, standby_j=standby, rule_energy_j=e_rule,
                 copy_bits_per_session=bits_s, session_durations_s=dur, energy_per_query_j=e_q, mvm_energy_per_query_j=e_q_mvm,
                 energy_per_evaluation_j=e_eval, evaluations_equal_log_clock=n_eval_eq,
                 evaluations_equal_log_clock_per_day={k: x / (T / 86400) for k, x in n_eval_eq.items()},
                 F_standby_j=f_standby, extra_weight_programmings=extra, break_even=be)
        # ---- L
        dt_days = wd[1] - wd[0]
        per_year = 365.25 / dt_days
        life_s = P['lifetime_years'] * 365.25 * 86400
        L = dict(session_interval_days=dt_days, sessions_per_year=per_year,
                 F_programmed_device_programmings=N_S, F_programmed_device_pulses_max=N_S * jw['device_pulses_max'],
                 F_reset_device_pulses=N_S, F_programmings_per_year=per_year,
                 F_pulses_per_year_max=per_year * jw['device_pulses_max'], incremental_programmings_per_device=1, limits={})
        for endc in P['endurance_cycles']:
            L['limits'][f'{endc:.0e}'] = dict(
                years_programming_counted=endc / per_year, years_pulse_counted=endc / (per_year * jw['device_pulses_max']),
                min_interval_s_programming_counted=life_s / endc,
                min_interval_s_pulse_counted=life_s * jw['device_pulses_max'] / endc,
                scenario_fraction_pulse_counted=N_S * jw['device_pulses_max'] / endc)
        # ---- T
        Tt = dict(per_weight_s=[jw['t_min_s'], jw['t_max_s']], verify_reads_per_weight=[jw['verify_reads_min'], jw['verify_reads_max']],
                  F_last_session_weights=d * C, F_last_session_s=[d * C * jw['t_min_s'], d * C * jw['t_max_s']],
                  rule_session_weights=d * way, rule_session_s=[d * way * jw['t_min_s'], d * way * jw['t_max_s']],
                  F_over_rule_columns_last_session=C / way,
                  F_scenario_s=[W_F * jw['t_min_s'], W_F * jw['t_max_s']],
                  incremental_scenario_s=[W_inc * jw['t_min_s'], W_inc * jw['t_max_s']])
        res[ds] = dict(C=C, N_S=N_S, d=d, n_base=nb, way=way, write_days=wd, W=W, D=Dd, R=Rr, E=E, L=L, T=Tt)

    s0 = D[P['scaling_dataset']]
    growth = []
    for K in range(1, N_G + 1):
        pres = [s0['n_base'] + s * s0['way'] for s in range(K)]
        growth.append(dict(sessions=K, columns=pres[-1], ratio=sum(pres) / pres[-1]))

    # ---- A: accuracy context from E2 (report only)
    A = {}
    pa = P['part_a']
    for ds, z in I['npz'].items():
        m, arr = z['meta'], z['arrays']
        ri = m['read_models'].index(pa['read_model'])
        k, j = m['decision_point']
        pol = {p: m['policies'].index(p) for p in pa['policies']}
        row = dict(decision_point=dict(session_index=k, write_number=k + 1, offset=m['dt_names'][j]), policies={},
                   differences={}, largest_over_offsets={})
        for p, b in pol.items():
            row['policies'][p] = {mt: dict(zip(('mean_pct', 'se_pct'), mean_se(arr[mt][:, ri, b, k, j] * 100)))
                                  for mt in pa['metrics']}
        for a, b in pa['differences']:
            key = f'{a} - {b}'
            row['differences'][key] = {mt: dict(zip(('mean_pp', 'se_pp'), mean_se((arr[mt][:, ri, pol[a], k, j]
                                                                                  - arr[mt][:, ri, pol[b], k, j]) * 100)))
                                       for mt in pa['metrics']}
            row['largest_over_offsets'][key] = {}
            for mt in pa['metrics']:
                means = [float(((arr[mt][:, ri, pol[a], k, jj] - arr[mt][:, ri, pol[b], k, jj]) * 100).mean())
                         for jj in range(len(m['dt_names']))]
                jj = int(np.argmax(np.abs(means)))
                row['largest_over_offsets'][key][mt] = dict(mean_pp=means[jj], offset=m['dt_names'][jj])
        A[ds] = row

    # ---- B
    c1, c2 = P['rule_B']['datasets']
    r1, r2 = Fraction(res[c1]['W']['ratio_fraction']), Fraction(res[c2]['W']['ratio_fraction'])
    n1, n2 = res[c1]['N_S'], res[c2]['N_S']
    tail, lab = P['rule_B']['tail'], P['rule_B']['labels']
    if r1 == r2 and n1 == n2:
        text = f'{fmt_ratio(r1)} times as many weight programmings over {n_word(n1)} sessions {tail}'
    elif n1 == n2:
        text = (f'{fmt_ratio(r1)} ({lab[c1]}) and {fmt_ratio(r2)} ({lab[c2]}) times as many weight programmings over '
                f'{n_word(n1)} sessions {tail}')
    else:
        text = (f'{fmt_ratio(r1)} ({lab[c1]}, {n_word(n1)} sessions) and {fmt_ratio(r2)} ({lab[c2]}, {n_word(n2)} sessions) '
                f'times as many weight programmings {tail}')
    B = dict(text=text, ratios={c1: float(r1), c2: float(r2)}, sessions={c1: n1, c2: n2})
    out = dict(valid=True, checks=checks,
               unit=dict(id=uid, lanes_id=lid, N_G=N_G, P=P_l, W_A=W_A, F_G=F_G, e_active_j=e_act, e_idle_scan_j=e_idle,
                         e_clock_only_j=e_clk, p_idle_scan_w=p_idle, leakage_w=leak_all, leakage_used_w=p_leak,
                         e_active_lanes_j=e_act8, lanes=lanes8, A_um2_one_lane=A_one, row_read_cycles=r_row),
               weight_programming=jw, q_min_14nm_C=q14_min, read_energy_j=e_read, flipflop=ff, sram=sram,
               quantization=qchk, datasets=res, growth=growth, A=A, B=B, endurance_cycles=list(P['endurance_cycles']))
    out['energy_wording'] = energy_wording(out, P)
    return out


def supply(v, cap, short=False):
    """The one-sided supply statement; above the cap no realistic write supply reaches the threshold."""
    if v <= cap:
        return f"{v:.3g} V" if short else f"so a write supply above {v:.3g} V means the rule uses less energy within the counted terms"
    return (f"above {cap:g} V, out of reach" if short else
            f"so the threshold needs a write supply above {cap:g} V, which no realistic supply reaches: the supply voltage "
            f"cannot decide this case")


def energy_wording(R, P):
    """The only energy sentences allowed in the body (primary read convention): one per dataset, mode and storage;
    all six of a dataset are reported together."""
    W = P['wording']
    k = P['legallo2023']['primary']
    out = {}
    for ds, r in R['datasets'].items():
        out[ds] = {}
        for M, rows in r['E']['break_even'].items():
            out[ds][M] = {}
            for S, row in rows.items():
                b = row[k]
                head = (f"{LAB.get(ds, ds)}, {r['E']['horizon_days']:.0f} days from the first write to 7 days after the last; "
                        f"unit {W['modes'][M]} ({W['unit_qualifier']}); {W['storages'][S]}; {W['reads']}: ")
                if b['E_star_w_j'] > 0:
                    body = (f"at zero queries and within the counted terms, full reprogramming uses less energy than the rule "
                            f"if and only if one weight programming (pulses, verify reads and drivers) costs less than "
                            f"{si(b['E_star_w_j'])}; this threshold rises by {si(b['slope_j_per_w'] * 1e-6)} for each µW of "
                            f"average power of the always-on parts of the rule not included here ({W['omitted_rule']}) and by "
                            f"{si(b['per_query_j'])} for each query (one lane), and costs of F not included lower it; every weight "
                            f"programming draws at least {R['weight_programming']['q_min_C'] * 1e12:.0f} pC ({W['charge_source']}), "
                            + supply(b['supply_v_rule_wins'], W['supply_cap_v']) +
                            f" (with one 14 nm programming pulse of {R['q_min_14nm_C'] * 1e12:.1f} pC, {W['charge_source_14nm']}: "
                            + supply(b['supply_v_rule_wins_14nm'], W['supply_cap_v'], short=True) + ")")
                else:
                    body = (f"within the counted terms, the rule uses less energy than full reprogramming for any programming "
                            f"energy as long as the energy of the always-on parts of the rule not included here "
                            f"({W['omitted_rule']}) and of the queries of the unit (one lane, {si(r['E']['energy_per_query_j']['one_lane'])} "
                            f"each) together stays below {si(b['margin_j'])} over the horizon (for example {si(b['headroom_w'], 'W')} "
                            f"of average power with no queries, or {b['queries_max']:.3g} queries, {b['queries_max_per_day']:.3g} "
                            f"per day, with no such power)")
                out[ds][M][S] = head + body
    return out


# ------------------------------------------------------------------------------------------------ outputs
def summary_lines(cfg_sha, R, kid, P):
    L = [f"E5 | e5_config.json SHA-256 {cfg_sha} | KID confirmation: {kid} | valid: {R['valid']}"]
    bad = [c for c in R['checks'] if not c['ok']]
    L.append('checks: all passed' if not bad else 'checks FAILED: ' + '; '.join(f"{c['check']} ({c['detail']})" for c in bad))
    if not R['valid']:
        L.append('INVALID: no E5 number was computed')
        return L
    u, w = R['unit'], R['weight_programming']
    k = P['legallo2023']['primary']
    L.append(f"unit {u['id']}: active {u['e_active_j'] * 1e12:.1f} pJ/cycle, idle scan {u['e_idle_scan_j'] * 1e12:.1f} pJ/cycle "
             f"({u['p_idle_scan_w'] * 1e3:.3f} mW), clock only {u['e_clock_only_j'] * 1e12:.1f} pJ/cycle, leakage used "
             f"{u['leakage_used_w'] * 1e9:.2f} nW; row read {u['row_read_cycles']} cycles; [A] one lane {u['A_um2_one_lane']:.0f} um2")
    L.append(f"weight programming (Joshi 2020): {w['pulses_min']}-{w['pulses_max']} pulses, charge {w['q_min_C'] * 1e12:,.1f}-"
             f"{w['q_max_C'] * 1e12:,.1f} pC, pulse time {w['t_min_s'] * 1e6:.2f}-{w['t_max_s'] * 1e6:.2f} us, verify reads "
             f"{w['verify_reads_min']}-{w['verify_reads_max']}; one pulse at 14 nm (Le Gallo 2023) {R['q_min_14nm_C'] * 1e12:.2f} pC")
    L.append('core row read energy (Le Gallo 2023 proxy): ' + ', '.join(f"{c} {si(e)}" for c, e in R['read_energy_j'].items())
             + f' (primary {k})')
    ff = R['flipflop']
    L.append(f"flip-flop {ff['cell']}: {ff['area_um2']:.4f} um2, leakage {ff['leakage_w'] * 1e12:.3f} pW (pinned tt liberty)")
    for lab, q in R['quantization'].items():
        L.append(f"{P['copy_bits']['primary']}-bit copy vs programming noise ({lab}, with the clip at 0): quantization sigma "
                 f"{q['quant_sigma_uS']:.4f} uS = {q['ratio']:.3f} x the smallest pair sigma {q['pair_sigma_min_uS']:.4f} uS "
                 f"(target {q['at_target_uS']:.3g} uS)")
    for ds, r in R['datasets'].items():
        W, Dd, Rr, E, Lg, Tt = r['W'], r['D'], r['R'], r['E'], r['L'], r['T']
        L.append(f"{ds}: W F {W['weight_programmings_F']} vs incremental {W['weight_programmings_incremental']} weight "
                 f"programmings (ratio {W['ratio']:.4g} = {W['ratio_fraction']}); per device F {W['max_programmings_per_device_F']} "
                 f"vs 1; refresh every k sessions: " + ', '.join(f"k={kk} {x:.4g}" for kk, x in W['refresh_ratio'].items()))
        L.append(f"{ds}: D copy {Dd['copy_bits']['primary']} bits ({P['copy_bits']['primary']}-bit) / {Dd['copy_bits']['as_simulated']} "
                 f"({P['copy_bits']['as_simulated']}-bit) vs rule state {Dd['rule_state_bits_implemented']} / "
                 f"{Dd['rule_state_bits_minimal']}; flip-flops {Dd['ff_area_um2']:.0f} um2 = {Dd['ff_area_over_A']:.2f} x [A], "
                 f"leakage {si(Dd['ff_leakage_w'], 'W')} = {Dd['ff_leakage_over_unit']:.3g} x the unit; SRAM {Dd['sram_macros']} x "
                 f"{Dd['sram_macro']} {Dd['sram_area_um2']:.0f} um2 = {Dd['sram_area_over_A']:.2f} x [A] (area only)")
        L.append(f"{ds}: R {Rr['calibrations']} calibrations, {Rr['row_reads']} row reads, {Rr['core_row_reads']} core row reads, "
                 f"{Rr['unit_cycles']} unit cycles; energy {si(Rr['energy_calibrations_j'][k])} (unit {si(Rr['energy_unit_j'])}, "
                 f"reads {si(Rr['energy_reads_j'][k])}); other read conventions: " +
                 ', '.join(f"{c} {si(e)}" for c, e in Rr['energy_calibrations_j'].items() if c != k))
        L.append(f"{ds}: E {E['horizon_days']:.2f} days; standby M1 {si(E['standby_j']['M1'])}, M2 {si(E['standby_j']['M2'])}, "
                 f"M3 0; F copy standby S_on {si(E['F_standby_j']['S_on'])}; per query {si(E['energy_per_query_j']['one_lane'])} "
                 f"(one lane), {si(E['energy_per_query_j']['lanes'])} (lanes), MVM per query {si(E['mvm_energy_per_query_j'][k])} "
                 f"(14 nm proxy); per evaluation (per-evaluation recalibration) {si(E['energy_per_evaluation_j'][k])}, equal to "
                 f"the log clock at {E['evaluations_equal_log_clock'][k]:.3g} evaluations; extra weight programmings "
                 f"{E['extra_weight_programmings']}")
        for M, rows in E['break_even'].items():
            for S, row in rows.items():
                b = row[k]
                if b['E_star_w_j'] > 0:
                    L.append(f"  {ds} {M} {S}: E* {si(b['E_star_w_j'])} per weight programming; rule wins above "
                             f"{b['supply_v_rule_wins']:.4g} V ({b['supply_v_rule_wins_14nm']:.4g} V with one 14 nm pulse); slope "
                             f"{b['slope_j_per_w']:.4g} J/W; rule {si(b['E_rule_j'])} (standby {b['standby_share']:.1%}), F standby "
                             f"{si(b['E_F_standby_j'])}")
                else:
                    L.append(f"  {ds} {M} {S}: E* {si(b['E_star_w_j'])} (<= 0); headroom {si(b['headroom_w'], 'W')}; queries up to "
                             f"{b['queries_max']:.4g} ({b['queries_max_per_day']:.4g} per day); rule {si(b['E_rule_j'])}, F standby "
                             f"{si(b['E_F_standby_j'])}")
        l6 = Lg['limits'][f"{min(R['endurance_cycles']):.0e}"]
        L.append(f"{ds}: L programmed device {Lg['F_programmed_device_programmings']} programmings, <= "
                 f"{Lg['F_programmed_device_pulses_max']} pulses in the scenario; shortest session interval for "
                 f"{P['lifetime_years']} years at {min(R['endurance_cycles']):.0e} cycles: "
                 f"{l6['min_interval_s_pulse_counted'] / 3600:.3g} h (every pulse a cycle), "
                 f"{l6['min_interval_s_programming_counted']:.4g} s (every programming a cycle)")
        L.append(f"{ds}: T F last session {si(Tt['F_last_session_s'][0], 's')}-{si(Tt['F_last_session_s'][1], 's')} serial pulse "
                 f"time, rule session {si(Tt['rule_session_s'][0], 's')}-{si(Tt['rule_session_s'][1], 's')}; verify reads per weight "
                 f"{Tt['verify_reads_per_weight'][0]}-{Tt['verify_reads_per_weight'][1]}")
    for ds, a in R['A'].items():
        for key, dd in a['differences'].items():
            L.append(f"A {ds} {key}, {a['decision_point']['offset']} after write {a['decision_point']['write_number']}: " +
                     ', '.join(f"{m} {v['mean_pp']:+.2f} (SE {v['se_pp']:.2f})" for m, v in dd.items()) + '; largest over offsets: ' +
                     ', '.join(f"{m} {v['mean_pp']:+.2f} ({v['offset']})" for m, v in a['largest_over_offsets'][key].items()))
    L.append(f"[B]: {R['B']['text']}")
    return L


def jsonable(x):
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.floating):
        return float(x)
    if isinstance(x, np.integer):
        return int(x)
    return x


# ------------------------------------------------------------------------------------------------ modes
class Tee:
    def __init__(self, path, mode='w'):
        self.f = open(path, mode, encoding='utf-8', newline='\n')

    def __call__(self, *a):
        s = ' '.join(str(x) for x in a)
        try:
            print(s)
        except UnicodeEncodeError:
            print(s.encode('ascii', 'replace').decode('ascii'))
        self.f.write(s + '\n')
        self.f.flush()


def do_run(cfg_path, proj, sram_dir, pdk_dir, kid, config_sha, out_dir, log, running_code=None):
    cfg = read_json(cfg_path)
    cfg_sha = canonical_sha256(cfg)
    log(f'e5_config.json SHA-256 (canonical) {cfg_sha}')
    if not kid or not KID_FMT.match(kid):
        log('REFUSED: --kid_confirmed "YYYY-MM-DD HH:MM" is required (the E5 run on the real inputs starts only after KID confirms the plan)')
        return 2
    if config_sha != cfg_sha:
        log(f'REFUSED: --config_sha {config_sha} is not the canonical SHA-256 of e5_config.json (the confirmed plan)')
        return 5
    if not pdk_dir:
        log('REFUSED: --pdk (folder of the sky130 tt liberty pinned by E4.1) is required')
        return 6
    mm = pin_mismatches(cfg, proj, sram_dir, pdk_dir)
    if running_code is not None:
        pinned = (cfg.get('depends_on') or {}).get('code_sha256_lf', {})
        if sha256_file(running_code) != pinned.get('e5_cost/e5_cost.py'):
            mm.append('the running e5_cost.py is not the pinned one')
    if mm:
        log('REFUSED: pinned files changed or missing: ' + '; '.join(mm))
        return 3
    t0 = time.time()
    R = compute(cfg, load_inputs(cfg, proj, sram_dir, pdk_dir))
    if not R['valid']:
        for s in summary_lines(cfg_sha, R, kid, cfg['parameters']):
            log(s)
        log('INVALID: no number was computed or written')
        return 1
    R = jsonable(dict(config_sha256=cfg_sha, kid_confirmed=kid, pins=cfg['depends_on'], **R))
    os.makedirs(out_dir, exist_ok=True)
    json.dump(R, open(os.path.join(out_dir, 'E5_results.json'), 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
    lines = summary_lines(cfg_sha, R, kid, cfg['parameters'])
    lines += [f"wording {ds} {M} {S}: {t}" for ds, x in R['energy_wording'].items() for M, y in x.items() for S, t in y.items()]
    open(os.path.join(out_dir, 'E5_results.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    for s in lines:
        log(s)
    log(f'done in {time.time() - t0:.1f} s; valid {R["valid"]}')
    return 0


def do_fetch(cfg_path, dest, log):
    import urllib.request
    cfg = read_json(cfg_path)
    os.makedirs(dest, exist_ok=True)
    pins = (cfg.get('depends_on') or {}).get('sram_sha256', {})
    base = cfg['sram_macros']['raw_base_url']
    bad = 0
    for m in cfg['sram_macros']['macros']:
        for f in (m['lef'], m['lib']):
            p = os.path.join(dest, f)
            urllib.request.urlretrieve(f"{base}/{m['name']}/{f}", p)
            ok = sha256_file(p) == pins.get(f)
            bad += not ok
            log(f"{f}: {'OK' if ok else 'SHA-256 MISMATCH'}")
    return 0 if bad == 0 else 4


# ------------------------------------------------------------------------------------------------ self-test (fake data)
FAKE_DS = {'cifar100': dict(C=12, N_S=3, d=4, write_days=[0, 7, 14], n_base=6, way=3),
           'mini_imagenet': dict(C=12, N_S=3, d=8, write_days=[0, 7, 14], n_base=6, way=3),
           'cub200': dict(C=10, N_S=3, d=4, write_days=[0, 7, 14], n_base=4, way=3),
           'imagenet': dict(C=300, N_S=3, d=300, write_days=[0, 7, 14], n_base=250, way=25)}
FAKE_READS = {'cifar100': [3, 2, 1], 'mini_imagenet': [3, 2, 0], 'cub200': [1, 1, 1], 'imagenet': [2, 1, 1]}


def _fake_project(tmp, cfg_real):
    """Fake inputs with the structure of the real ones (fake data). Returns (cfg, proj, sram_dir, pdk_dir, fake)."""
    proj = os.path.join(tmp, 'proj')
    for sub in ('e4_hw/results', 'e2_comp/results', 'e1_fscil', 'e5_cost'):
        os.makedirs(os.path.join(proj, sub), exist_ok=True)
    sram_dir, pdk_dir = os.path.join(tmp, 'sram'), os.path.join(tmp, 'pdk')
    os.makedirs(sram_dir)
    os.makedirs(pdk_dir)
    shutil.copy(os.path.join(PROJ_DEFAULT, cfg_real['inputs']['pcm_model']), os.path.join(proj, 'e1_fscil', 'pcm_model.py'))
    for f in cfg_real['code_files']:
        shutil.copy(os.path.join(PROJ_DEFAULT, f), os.path.join(proj, f))
    e4c = dict(name='fake E4', part_c=dict(datasets=FAKE_DS, horizon='7 days (604799 s) after the last write'))
    pc = dict(config_sha256=canonical_sha256(e4c), per_register_bit_um2=25.0,
              datasets={ds: dict(reads_per_session=FAKE_READS[ds], per_eval_array_reads=v['d'],
                                 array_reads_per_weight=sum(FAKE_READS[ds]) * v['d'], rule_state_bits_implemented=100,
                                 rule_state_bits_minimal=80, widths=dict(W_A=8)) for ds, v in FAKE_DS.items()})
    e41c = dict(name='fake E4.1')
    lib_name = cfg_real['flipflop']['liberty']
    ff_cell = cfg_real['flipflop']['cell']
    lib_txt = (f'library (fake) {{\n  leakage_power_unit : "1nW";\n  nom_voltage : 1.8;\n  nom_temperature : 25;\n'
               f'  cell ("other_cell") {{\n    area : 99.0;\n    cell_leakage_power : 9.0;\n  }}\n'
               f'  cell ("{ff_cell}") {{\n    area : 20.0;\n    cell_leakage_power : 0.01;\n    pin ("Q") {{ direction : output; }}\n  }}\n}}\n')
    open(os.path.join(pdk_dir, lib_name), 'w', encoding='utf-8', newline='\n').write(lib_txt)

    def pw(act, clk, idle, leak):
        return dict(active=dict(energy_per_cycle_pj=act, total_mw=act / 10, leakage_nw=leak),
                    clock_only=dict(energy_per_cycle_pj=clk, total_mw=clk / 10, leakage_nw=leak - 1),
                    idle_scan=dict(energy_per_cycle_pj=idle, total_mw=idle / 10, leakage_nw=leak - 2))
    e41 = dict(config_sha256=canonical_sha256(e41c), e4_config_sha256=canonical_sha256(e4c), valid=True, global_valid=True,
               pdk_files={lib_name: sha256_file(os.path.join(pdk_dir, lib_name))},
               A=dict(uses='E4.1', X_um2_one_lane=1000.0),
               runs=[dict(id='B1', impl_valid=True, power_valid=True, period_ns=10.0,
                          params=dict(N_G=4, P=1, W_A=8, F_G=2, C_MAX=1024), power=pw(100.0, 40.0, 50.0, 10.0)),
                     dict(id='B2', impl_valid=True, power_valid=True, period_ns=10.0,
                          params=dict(N_G=4, P=8, W_A=8, F_G=2, C_MAX=1024), power=pw(200.0, 60.0, 70.0, 12.0))])
    e2c = dict(name='fake E2')
    pols = ['S0', 'S2', 'S2r1.2_p0', 'Hs', 'F']
    rng = np.random.default_rng(5)
    npz_expect = {}
    for ds in ('cifar100', 'mini_imagenet'):
        shape = (10, 2, len(pols), 3, 4)
        arrs = {m: rng.uniform(0.2, 0.8, size=shape) for m in ('acc_base', 'acc_novel', 'acc_all')}
        meta = dict(config_sha256=canonical_sha256(e2c), dataset=ds, representation='CL2N', device_model='PCMLike',
                    seeds=list(range(10)), read_models=['IND', 'SAME'], policies=pols, decision_point=[2, 1],
                    dt_names=['1 min', '1 h', '1 day', '7 days'], counts={'S2r1.2_p0': FAKE_READS[ds]})
        np.savez(os.path.join(proj, 'e2_comp/results', f'e2_{ds}_CL2N_PCMLike.npz'), meta_json=json.dumps(meta), **arrs)
        npz_expect[ds] = arrs
    for rel, obj in (('e4_hw/e4_config.json', e4c), ('e4_hw/results/E4_partC_cost.json', pc), ('e4_hw/e41_config.json', e41c),
                     ('e4_hw/results/E41_results.json', e41), ('e2_comp/e2_config.json', e2c)):
        json.dump(obj, open(os.path.join(proj, rel), 'w', encoding='utf-8'), indent=1)
    # fake SRAM macros: A 1024 bits 20000 um2, B 4096 bits 50000 um2 (B has the smaller area per bit)
    macros = [dict(name='fake_sram_a', lef='fake_sram_a.lef', lib='fake_sram_a_TT.lib', aw=5, ww=32, w=200.0, h=100.0),
              dict(name='fake_sram_b', lef='fake_sram_b.lef', lib='fake_sram_b_TT.lib', aw=7, ww=32, w=250.0, h=200.0)]
    for m in macros:
        open(os.path.join(sram_dir, m['lef']), 'w').write(
            f"VERSION 5.4 ;\nMACRO {m['name']}\n   CLASS BLOCK ;\n   SIZE {m['w']} BY {m['h']} ;\nEND {m['name']}\n")
        open(os.path.join(sram_dir, m['lib']), 'w').write(
            f"library (x){{\n    leakage_power_unit : \"1mW\" ;\n    nom_voltage : 1.8;\n    nom_temperature : 25;\n"
            f"cell ({m['name']}){{\n    memory(){{\n    type : ram;\n    address_width : {m['aw']};\n    word_width : {m['ww']};\n"
            f"    }}\n    area : {m['w'] * m['h']};\n    cell_leakage_power : 0.001;\n}}\n}}\n")
    cfg = json.loads(json.dumps(cfg_real))
    cfg['sram_macros']['macros'] = [dict(name=m['name'], lef=m['lef'], lib=m['lib']) for m in macros]
    cfg['depends_on'] = current_pins(cfg, proj, sram_dir, pdk_dir)
    return cfg, proj, sram_dir, pdk_dir, dict(e41=e41, macros=macros, npz=npz_expect, pols=pols, ff=dict(area=20.0, leak=0.01e-9))


def _expected(cfg, X):
    """Independent recomputation of the fake case: per-device counters, per-calibration and per-row enumeration,
    day-by-day standby, a Monte Carlo pair sigma, direct formulas for L and T."""
    P = cfg['parameters']
    B1, B2 = X['e41']['runs']
    N_G, Pl, W_A, F_G = (B1['params'][k] for k in ('N_G', 'P', 'W_A', 'F_G'))
    pw = B1['power']
    e_act, e_idle, e_clk = (pw[s]['energy_per_cycle_pj'] * 1e-12 for s in ('active', 'idle_scan', 'clock_only'))
    p_idle = pw['idle_scan']['total_mw'] * 1e-3
    p_leak = max(pw[s]['leakage_nw'] for s in pw) * 1e-9
    jo = P['joshi2020']
    # charge and time of one weight programming, pulse by pulse
    pulses_min = [(jo['reset_uA'], jo['reset_ns'])] + [(a, jo['staircase_ns']) for a in jo['staircase_uA']] + [(jo['reset_uA'], jo['reset_ns'])]
    pulses_max = pulses_min + [(jo['pv_uA_range'][1], jo['pv_ns'])] * jo['pv_max_iterations']
    q_min = sum(a * t for a, t in pulses_min) * 1e-15
    q_max = sum(a * t for a, t in pulses_max) * 1e-15
    t_min = sum(t for a, t in pulses_min) * 1e-9
    t_max = sum(t for a, t in pulses_max) * 1e-9
    lg = P['legallo2023']
    conv = lg['conventions'][lg['primary']]
    e_read = conv['ops_per_mac'] * conv['efficiency_divisor'] * lg['core_rows'] * lg['core_cols'] / lg['tops_per_w'] / 1e12
    r_row = int(round(P['row_read_time_s'] / (P['clock_period_ns'] * 1e-9)))
    ff = X['ff']
    out = {}
    for ds, v in FAKE_DS.items():
        C, N_S, d, nb, way, wd = v['C'], v['N_S'], v['d'], v['n_base'], v['way'], v['write_days']
        cnt = np.zeros((C, d), dtype=int)
        cnt_i = np.zeros((C, d), dtype=int)
        col = 0
        owner = []
        for s in range(N_S):
            new = nb if s == 0 else way
            owner += [s] * new
            cnt_i[col:col + new] += 1
            col += new
            cnt[:col] += 1
        W_F, W_I = int(cnt.sum()), int(cnt_i.sum())
        # calibrations enumerated row by row; cores touched from the column indices of the group
        e_cal, cycles, creads = 0.0, 0, 0
        for j, r_j in enumerate(FAKE_READS[ds]):
            cols_j = [c for c in range(C) if owner[c] == j]
            cores = len({c // lg['core_cols'] for c in cols_j})
            for m in range(r_j):
                cyc = N_G + 1 + N_G
                en = (2 * N_G + 1) * e_idle
                for row in range(d):
                    beats = -(-len(cols_j) // Pl)
                    cyc += beats + r_row                     # read the row (r_row cycles), then stream it
                    en += beats * e_act + r_row * e_clk
                    creads += cores
                    en += cores * e_read
                if m > 0:
                    cyc += W_A + F_G + 3
                    en += (W_A + F_G + 3) * e_act
                cycles += cyc
                e_cal += en
        T = wd[-1] * 86400 + P['horizon_s']
        stand = dict(M1=p_idle * T, M2=p_leak * T + (N_G + 1) * e_idle * int(T), M3=0.0)
        son = 0.0
        for day in range(0, wd[-1] + 7):
            written = sum(1 for c in range(C) if wd[owner[c]] <= day)
            secs = 86400 if day < wd[-1] + 6 else P['horizon_s'] - 6 * 86400
            son += written * d * P['copy_bits']['primary'] * ff['leak'] * secs
        fst = dict(S_on=son, S_nv=0.0)
        e_q = -(-C // Pl) * e_act
        nx = W_F - W_I
        be = {}
        for M in stand:
            for S in fst:
                es = (stand[M] + e_cal - fst[S]) / nx
                be[(M, S)] = dict(es=es, v=es / q_min if es > 0 else None,
                                  head=(fst[S] - stand[M] - e_cal) / T if es <= 0 else None,
                                  qmax=(fst[S] - stand[M] - e_cal) / e_q if es <= 0 else None)
        bits8 = C * d * P['copy_bits']['primary']
        areas = {m['name']: -(-bits8 // (2 ** m['aw'] * m['ww'])) * m['w'] * m['h'] for m in X['macros']}
        per_year = 365.25 / (wd[1] - wd[0])
        dev_pulses_max = 1 + len(jo['staircase_uA']) + jo['pv_max_iterations']
        life = P['lifetime_years'] * 365.25 * 86400
        out[ds] = dict(W_F=W_F, W_I=W_I, max_F=int(cnt.max()), max_I=int(cnt_i.max()), cycles=cycles, creads=creads,
                       e_cal=e_cal, be=be, e_q=e_q, sram=min(areas.values()), ff_area=bits8 * ff['area'],
                       ff_leak=bits8 * ff['leak'], min_int_pulse=life / (min(P['endurance_cycles']) / dev_pulses_max),
                       years_prog=min(P['endurance_cycles']) / per_year, t_last=(d * C * t_min, d * C * t_max),
                       refresh={k: (C + sum(nb + (s - 1) * way for s in range(1, N_S) if s % k == 0)) / C for k in P['refresh_every']})
    return out, dict(q_min=q_min, q_max=q_max, t_min=t_min, t_max=t_max)


def _mc_pair_sigma(pcm, label, n=400000, seed=11):
    """Monte Carlo std of programmed G+ - G- at the target 0 (both devices at 0), with the clip of pcm_model.program."""
    mdl = pcm.PCMLikeModel() if label == 'PCMLike' else pcm.HermesModel(num_devices=2)
    rng = np.random.default_rng(seed)
    g0 = np.zeros(n)
    a = mdl.program(g0, rng.standard_normal(n))
    b = mdl.program(g0, rng.standard_normal(n))
    return float(np.std(a - b))


def selftest(cfg_path, log):
    cfg_real = read_json(cfg_path)
    fails = []

    def ok(name, cond, detail=''):
        log(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f' ({detail})' if detail and not cond else ''))
        if not cond:
            fails.append(name)

    def close(a, b, rel=1e-9):
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))

    with tempfile.TemporaryDirectory() as tmp:
        cfg, proj, sram, pdk, X = _fake_project(tmp, cfg_real)
        log('1. fake project (fake data) built; pins computed for the fake files')
        ok('pins match on the untouched fake project', pin_mismatches(cfg, proj, sram, pdk) == [])
        R = compute(cfg, load_inputs(cfg, proj, sram, pdk))
        ok('all validity checks pass on consistent fake inputs', R['valid'], [c for c in R['checks'] if not c['ok']])
        E, J = _expected(cfg, X)
        k = cfg['parameters']['legallo2023']['primary']
        log('2. parts W, D, R, E, L, T against an independent recomputation')
        wp = R['weight_programming']
        ok('charge and pulse time of one weight programming (pulse by pulse)', close(wp['q_min_C'], J['q_min']) and
           close(wp['q_max_C'], J['q_max']) and close(wp['t_min_s'], J['t_min']) and close(wp['t_max_s'], J['t_max']), (wp, J))
        for ds, e in E.items():
            r = R['datasets'][ds]
            ok(f'{ds}: F and incremental weight programmings', (r['W']['weight_programmings_F'], r['W']['weight_programmings_incremental'])
               == (e['W_F'], e['W_I']))
            ok(f'{ds}: largest programmings per device', (r['W']['max_programmings_per_device_F'],
                                                         r['W']['max_programmings_per_device_incremental']) == (e['max_F'], e['max_I']))
            ok(f'{ds}: refresh ratios', all(close(r['W']['refresh_ratio'][str(kk)], x) for kk, x in e['refresh'].items()))
            ok(f'{ds}: unit cycles (row by row)', r['R']['unit_cycles'] == e['cycles'], (r['R']['unit_cycles'], e['cycles']))
            ok(f'{ds}: core row reads (cores from column indices)', r['R']['core_row_reads'] == e['creads'],
               (r['R']['core_row_reads'], e['creads']))
            ok(f'{ds}: calibration energy', close(r['R']['energy_calibrations_j'][k], e['e_cal']), (r['R']['energy_calibrations_j'][k], e['e_cal']))
            ok(f'{ds}: flip-flop copy area and leakage', close(r['D']['ff_area_um2'], e['ff_area']) and close(r['D']['ff_leakage_w'], e['ff_leak']))
            ok(f'{ds}: SRAM area (smallest total over the macros)', close(r['D']['sram_area_um2'], e['sram']))
            ok(f'{ds}: per-query energy', close(r['E']['energy_per_query_j']['one_lane'], e['e_q']))
            for (M, S), t in e['be'].items():
                b = r['E']['break_even'][M][S][k]
                good = close(b['E_star_w_j'], t['es'])
                if t['es'] > 0:
                    good = good and close(b['supply_v_rule_wins'], t['v']) and 'headroom_w' not in b
                else:
                    good = good and close(b['headroom_w'], t['head']) and close(b['queries_max'], t['qmax']) and 'supply_v_rule_wins' not in b
                ok(f'{ds}: break-even {M} {S}', good, (b, t))
            ok(f'{ds}: endurance interval and years', close(r['L']['limits']['1e+06']['min_interval_s_pulse_counted'], e['min_int_pulse'])
               and close(r['L']['limits']['1e+06']['years_programming_counted'], e['years_prog']))
            ok(f'{ds}: pulse time of F at the last session', close(r['T']['F_last_session_s'][0], e['t_last'][0]) and
               close(r['T']['F_last_session_s'][1], e['t_last'][1]))
        signs = {(ds, M, S) for ds, e in E.items() for (M, S), t in e['be'].items() if t['es'] > 0}
        ok('both signs of the break-even occur in the fake case (both sentence branches tested)',
           0 < len(signs) < sum(len(e['be']) for e in E.values()))
        ok('fake ImageNet session straddles a core boundary (cores from the layout)',
           any(s['cores_touched'] == 2 and s['columns'] < 256 for s in R['datasets']['imagenet']['R']['per_session']))
        log('3. sentences, quantization, part A, growth')
        sents = [t for x in R['energy_wording'].values() for y in x.values() for t in y.values()]
        W_ = cfg['parameters']['wording']
        ok('every energy sentence names the dataset, the horizon, the mode, the storage, the qualifiers and the reads',
           len(sents) == 4 * 3 * 2 and all(('days from the first write' in s and W_['reads'] in s and 'within the counted terms' in s
                                            and W_['unit_qualifier'] in s and W_['omitted_rule'] in s) for s in sents)
           and all(W_['modes'][M] in R['energy_wording']['cifar100'][M][S] and W_['storages'][S] in R['energy_wording']['cifar100'][M][S]
                   for M in ('M1', 'M2', 'M3') for S in ('S_on', 'S_nv')))
        pos = [(ds, M, S) for ds, x in R['datasets'].items() for M, y in x['E']['break_even'].items() for S, z in y.items()
               if z[k]['E_star_w_j'] > 0]
        neg = [(ds, M, S) for ds, x in R['datasets'].items() for M, y in x['E']['break_even'].items() for S, z in y.items()
               if z[k]['E_star_w_j'] <= 0]
        ok('E* > 0 sentences: "if and only if", the rise per µW and per query, the 90 nm and the 14 nm supply statements',
           all('if and only if' in R['energy_wording'][ds][M][S] and 'for each µW' in R['energy_wording'][ds][M][S]
               and 'for each query' in R['energy_wording'][ds][M][S] and 'one 14 nm programming pulse' in R['energy_wording'][ds][M][S]
               and si(R['datasets'][ds]['E']['break_even'][M][S][k]['slope_j_per_w'] * 1e-6) in R['energy_wording'][ds][M][S]
               for ds, M, S in pos))
        ok('E* <= 0 sentences: one shared margin for the omitted power and the queries (margin = headroom x T = queries x e_q)',
           all('together stays below' in R['energy_wording'][ds][M][S] and si(R['datasets'][ds]['E']['break_even'][M][S][k]['margin_j'])
               in R['energy_wording'][ds][M][S] and close(R['datasets'][ds]['E']['break_even'][M][S][k]['headroom_w'] * R['datasets'][ds]['E']['horizon_s'],
                                                           R['datasets'][ds]['E']['break_even'][M][S][k]['margin_j'])
               and close(R['datasets'][ds]['E']['break_even'][M][S][k]['queries_max'] * R['datasets'][ds]['E']['energy_per_query_j']['one_lane'],
                         R['datasets'][ds]['E']['break_even'][M][S][k]['margin_j']) for ds, M, S in neg))
        cap = W_['supply_cap_v']
        big = [(ds, M, S) for ds, M, S in pos if R['datasets'][ds]['E']['break_even'][M][S][k]['supply_v_rule_wins'] > cap]
        small = [(ds, M, S) for ds, M, S in pos if R['datasets'][ds]['E']['break_even'][M][S][k]['supply_v_rule_wins'] <= cap]
        ok('supply thresholds above the cap are not printed as voltages; below the cap they are (both occur in the fake case)',
           big and small and all('no realistic supply reaches' in R['energy_wording'][ds][M][S] for ds, M, S in big)
           and all('so a write supply above' in R['energy_wording'][ds][M][S] for ds, M, S in small))
        for lab in ('PCMLike', 'Hermes2'):
            q = R['quantization'][lab]
            mc = _mc_pair_sigma(I_pcm(proj, cfg), lab)
            ok(f'quantization ({lab}): analytic pair sigma at target 0 equals Monte Carlo with the clip (1 %)',
               abs(q['pair_sigma_at_zero_uS'] - mc) / mc < 0.01, (q['pair_sigma_at_zero_uS'], mc))
            ok(f'quantization ({lab}): minimum over targets is not above the value at 0', q['pair_sigma_min_uS'] <= q['pair_sigma_at_zero_uS'] + 1e-12)
        g = R['growth']
        ok('growth of the ratio: K = 1 gives 1, and it increases', close(g[0]['ratio'], 1.0) and all(b['ratio'] > a['ratio'] for a, b in zip(g, g[1:])))
        for ds, arrs in X['npz'].items():
            a = R['A'][ds]
            iF, i2 = X['pols'].index('F'), X['pols'].index('S2r1.2_p0')
            dv = (arrs['acc_all'][:, 0, iF, 2, 1] - arrs['acc_all'][:, 0, i2, 2, 1]) * 100
            ok(f'{ds}: F - S2r1.2_p0 all-class mean and SE', close(a['differences']['F - S2r1.2_p0']['acc_all']['mean_pp'], float(dv.mean()))
               and close(a['differences']['F - S2r1.2_p0']['acc_all']['se_pp'], float(dv.std(ddof=1) / math.sqrt(10))))
            means = [float(((arrs['acc_all'][:, 0, iF, 2, jj] - arrs['acc_all'][:, 0, i2, 2, jj]) * 100).mean()) for jj in range(4)]
            ok(f'{ds}: largest mean difference over offsets', close(a['largest_over_offsets']['F - S2r1.2_p0']['acc_all']['mean_pp'],
                                                                   max(means, key=abs)))
        log('4. [B] rule')
        ok('[B] with equal ratios', R['B']['text'] == f"{fmt_ratio(Fraction(E['cifar100']['W_F'], E['cifar100']['W_I']))} times as many "
           f"weight programmings over three sessions {cfg['parameters']['rule_B']['tail']}", R['B'])
        cfg2 = json.loads(json.dumps(cfg))
        cfg2['parameters']['rule_B']['datasets'] = ['cifar100', 'cub200']
        cfg2['parameters']['rule_B']['labels']['cub200'] = 'CUB-200'
        R2 = compute(cfg2, load_inputs(cfg2, proj, sram, pdk))
        ok('[B] with different ratios names both datasets', R2['B']['text'].startswith(
            f"{fmt_ratio(Fraction(E['cifar100']['W_F'], E['cifar100']['W_I']))} (CIFAR-100) and "
            f"{fmt_ratio(Fraction(E['cub200']['W_F'], E['cub200']['W_I']))} (CUB-200) times"), R2['B'])
        ok('ratio formatting', (fmt_ratio(Fraction(36, 5)), fmt_ratio(Fraction(33, 4)), fmt_ratio(10), fmt_ratio(Fraction(1, 3)))
           == ('7.2', '8.25', '10', '0.333'))
        log('5. guards: the run refuses, or computes nothing when a check fails')
        out = os.path.join(tmp, 'out')
        csha = canonical_sha256(cfg)
        for rel, binary in ((cfg['inputs']['e4_partc'], False), (cfg['inputs']['e2_npz']['cifar100'], True)):
            p = os.path.join(proj, rel)
            keep = open(p, 'rb').read()
            open(p, 'ab').write(b' ')
            ok(f'a changed pinned input is detected ({os.path.basename(rel)})', any(os.path.basename(rel) in m for m in pin_mismatches(cfg, proj, sram, pdk)))
            open(p, 'wb').write(keep)
        p = os.path.join(sram, cfg['sram_macros']['macros'][0]['lib'])
        keep = open(p, 'rb').read()
        open(p, 'ab').write(b'\n')
        ok('a changed SRAM file is detected', any('sram_sha256' in m for m in pin_mismatches(cfg, proj, sram, pdk)))
        open(p, 'wb').write(keep)
        ok('restored inputs match again', pin_mismatches(cfg, proj, sram, pdk) == [])
        ok('run without --kid_confirmed is refused', do_run_cfg(cfg, proj, sram, pdk, None, csha, out, tmp) == 2 and not os.path.exists(out))
        ok('run with a malformed confirmation is refused', do_run_cfg(cfg, proj, sram, pdk, ' ', csha, out, tmp) == 2)
        ok('run with a wrong --config_sha is refused', do_run_cfg(cfg, proj, sram, pdk, '2026-01-01 00:00', '0' * 64, out, tmp) == 5)
        cfg3 = json.loads(json.dumps(cfg))
        cfg3['parameters']['rule_B']['tail'] = 'edited'
        ok('an edited plan is refused (its SHA differs from the confirmed one)',
           do_run_cfg(cfg3, proj, sram, pdk, '2026-01-01 00:00', csha, out, tmp) == 5)
        ok('run without --pdk is refused', do_run_cfg(cfg, proj, sram, None, '2026-01-01 00:00', csha, out, tmp) == 6)
        ok('a running e5_cost.py that is not the pinned one is refused',
           do_run_cfg(cfg, proj, sram, pdk, '2026-01-01 00:00', csha, out, tmp, running=os.path.join(proj, cfg['code_files'][1])) == 3)
        for label, mutate in (('inconsistent split', lambda b: b['e4_config']['part_c']['datasets']['cifar100'].__setitem__('C', 13)),
                              ('E4.1 power not valid', lambda b: b['e41']['runs'][0].__setitem__('power_valid', False)),
                              ('Part C from another E4 configuration', lambda b: b['partc'].__setitem__('config_sha256', '0' * 64)),
                              ('LEF and liberty areas disagree', lambda b: b['sram']['fake_sram_a'].__setitem__('lef_area_um2', 1.0)),
                              ('[A] not from E4.1', lambda b: b['e41']['A'].__setitem__('uses', 'E4')),
                              ('E2 file from another configuration', lambda b: b['npz']['cifar100']['meta'].__setitem__('config_sha256', 'x')),
                              ('E2 clock counts differ from Part C', lambda b: b['npz']['mini_imagenet']['meta']['counts'].__setitem__('S2r1.2_p0', [9, 9, 9])),
                              ('another flip-flop liberty', lambda b: b.__setitem__('pdk_sha', '0' * 64)),
                              ('one session only', lambda b: b['e4_config']['part_c']['datasets']['cub200'].update(N_S=1, write_days=[0], way=0, C=4))):
            bad = load_inputs(cfg, proj, sram, pdk)
            mutate(bad)
            Rb = compute(cfg, bad)
            ok(f'{label} -> invalid, and no number computed', (not Rb['valid']) and set(Rb) == {'valid', 'checks'})
        ok('run on the fake project writes E5_results.json and .txt',
           do_run_cfg(cfg, proj, sram, pdk, '2026-01-01 00:00', csha, out, tmp) == 0 and
           os.path.exists(os.path.join(out, 'E5_results.json')) and os.path.exists(os.path.join(out, 'E5_results.txt')))
    log(f"SELF-TEST {'PASSED' if not fails else 'FAILED'}: {len(fails)} failure(s)")
    return 0 if not fails else 1


def I_pcm(proj, cfg):
    return load_module(os.path.join(proj, cfg['inputs']['pcm_model']), 'e5_pcm_model_mc')


def do_run_cfg(cfg, proj, sram, pdk, kid, config_sha, out_dir, tmp, running=None):
    """do_run for an in-memory configuration (self-test only)."""
    p = os.path.join(tmp, 'cfg_selftest.json')
    json.dump(cfg, open(p, 'w', encoding='utf-8'))
    return do_run(p, proj, sram, pdk, kid, config_sha, out_dir, lambda *a: None, running_code=running)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', default=CFG_DEFAULT)
    ap.add_argument('--proj', default=PROJ_DEFAULT)
    ap.add_argument('--sram_dir', default=SRAM_DIR_DEFAULT)
    ap.add_argument('--pdk', default=None, help='folder with the sky130 tt liberty pinned by E4.1')
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--fetch_sram', metavar='DIR')
    ap.add_argument('--run', action='store_true')
    ap.add_argument('--kid_confirmed', default=None)
    ap.add_argument('--config_sha', default=None)
    ap.add_argument('--log', default=None)
    a = ap.parse_args()
    os.makedirs(os.path.join(HERE, 'logs'), exist_ok=True)
    mode = 'selftest' if a.selftest else 'fetch' if a.fetch_sram else 'run' if a.run else None
    if mode is None:
        ap.print_help()
        return 64
    log = Tee(a.log or os.path.join(HERE, 'logs', f'e5_{mode}.log'), 'a' if (mode == 'run' and not a.log) else 'w')
    log(f"E5 {mode} | {time.strftime('%Y-%m-%d %H:%M:%S')} | python {sys.version.split()[0]} | numpy {np.__version__}")
    if a.selftest:
        return selftest(a.config, log)
    if a.fetch_sram:
        return do_fetch(a.config, a.fetch_sram, log)
    return do_run(a.config, a.proj, a.sram_dir, a.pdk, a.kid_confirmed, a.config_sha, os.path.join(HERE, 'results'), log,
                  running_code=os.path.abspath(__file__))


if __name__ == '__main__':
    sys.exit(main())
