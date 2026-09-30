"""E4 Part B: synthesis (Yosys, sky130_fd_sc_hd) and static timing (OpenROAD's OpenSTA) of the session-wise
recalibration unit, pre-layout. Runs the configurations of e4_config.json part_b with F_G = F* of Part A.

Usage (from the folder e4_hw, after Part A has decided F*):
    python run_step.py --tag partb synth/run_synth.py --yosys <yowasp-yosys> --openroad_python <python with openroadpy> --pdk <dir> --kid_confirmed "<time>"
    python synth/run_synth.py --toy ...      code self-test of the flow on a TOY configuration (not a result)
<dir> holds sky130_fd_sc_hd__tt_025C_1v80.lib, sky130_fd_sc_hd.tlef, sky130_fd_sc_hd_merged.lef (OpenROAD-flow-scripts,
sky130hd platform) and sky130_fd_sc_hd__ss_100C_1v60.lib (SkyWater cell library repository; sources and SHA-256 in
e4_config.json part_b; checked). Outputs: results/E4_partB_results.json and .txt; synth/work/<id>/ (scripts, logs, netlists;
the copy of the cell library is deleted after each run and is never distributed).
Area = sum of the standard-cell areas of the mapped netlist (Yosys stat -liberty, checked against the sum over the
netlist cells with the liberty areas): a pre-layout lower bound (no wiring, no placement density, no clock tree).
Flip-flops and sequential area: cells with an ff group (latches: a latch group) in the liberty file.
Timing: OpenSTA inside OpenROAD on the netlist mapped with the tt library, at the tt corner (25 C, 1.80 V; the timing
statement) and at the ss corner (100 C, 1.60 V; report only), ideal clock, no wire parasitics; reported per corner:
worst slack, total negative slack, critical path = period - worst slack, f_max = 1 / critical path, and the numbers of
max-slew, max-capacitance and max-fanout violations.
Validity (all configurations): frozen code, configuration, PDK files and tool versions; Part A decision valid and made
with this configuration; for every configuration: Yosys and OpenSTA (both corners) ran, no latch, no dont_use cell in the netlist,
netlist cell counts = Yosys statistics, |Yosys chip area - cell-area sum| < 0.5 um2. Otherwise INVALID (exit status 1),
written to the results file with the problems; Part C does not run on invalid results.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
RTL = os.path.join(ROOT, 'rtl')
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import gen_swr_lut as gl      # noqa: E402
import e4_pins as ep          # noqa: E402

LIB, TLEF, MLEF = 'sky130_fd_sc_hd__tt_025C_1v80.lib', 'sky130_fd_sc_hd.tlef', 'sky130_fd_sc_hd_merged.lef'
LIB_SS = 'sky130_fd_sc_hd__ss_100C_1v60.lib'
RTL_FILES = ('swr_lut.v', 'swr_div.v', 'swr_lane.v', 'swr_unit.v')


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def canonical_sha256(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def liberty_cells(lib_text):
    """name -> dict(area, ff, latch) from the cell groups of a liberty file (brace matching per cell group)."""
    out = {}
    for m in re.finditer(r'\bcell\s*\(\s*"?([A-Za-z0-9_]+)"?\s*\)\s*\{', lib_text):
        depth, end = 1, None
        for b in re.finditer(r'[{}]', lib_text[m.end():]):
            depth += 1 if b.group(0) == '{' else -1
            if depth == 0:
                end = m.end() + b.start()
                break
        body = lib_text[m.end():end]
        ma = re.search(r'\barea\s*:\s*"?([0-9.]+)', body)
        out[m.group(1)] = dict(area=float(ma.group(1)) if ma else 0.0, ff=bool(re.search(r'\bff\s*\(', body)),
                               latch=bool(re.search(r'\blatch\s*\(', body)))
    return out


def netlist_cells(netlist_text):
    counts = {}
    for c in re.findall(r'^\s*(sky130_fd_sc_hd__\w+)\s+\S+\s*\(', netlist_text, re.M):
        counts[c] = counts.get(c, 0) + 1
    return counts


def yosys_version(text):
    m = re.search(r'Yosys (\S+) \(git sha1 ([0-9a-f]+)', text)
    return f'{m.group(1)} {m.group(2)}' if m else text.strip()


STA_PY = r'''
import openroadpy as o, sys, json
tech = o.Tech(); d = o.Design(tech)
for c in [f"read_lef {sys.argv[1]}", f"read_lef {sys.argv[2]}", f"read_liberty {sys.argv[3]}", f"read_verilog {sys.argv[4]}",
          "link_design swr_unit", f"create_clock -name clk -period {sys.argv[5]} [get_ports clk]",
          "set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports clk]]",
          "set_output_delay 0 -clock clk [all_outputs]"]:
    d.evalTclString(c)
ws = float(d.evalTclString("sta::worst_slack_cmd max")) * 1e9          # seconds -> ns
tns = float(d.evalTclString("sta::total_negative_slack_cmd max")) * 1e9
drv = {k: int(d.evalTclString(f"sta::{k}_violation_count")) for k in ("max_slew", "max_capacitance", "max_fanout")}
try:
    from importlib.metadata import version
    pip_ver = version("openroad")
except Exception:
    pip_ver = "unknown"
ver = dict(opensta=d.evalTclString("sta::version"), openroad_version=d.evalTclString("ord::openroad_version"),
           openroad_git_describe=d.evalTclString("ord::openroad_git_describe"), openroad_pip=pip_ver)
print("STA_JSON " + json.dumps(dict(worst_slack_ns=ws, tns_ns=tns, drv_violations=drv, versions=ver)), flush=True)
d.evalTclString("report_checks -path_delay max -format full -digits 3")   # printed to stdout (sta.log)
d.evalTclString("report_check_types -max_slew -max_capacitance -max_fanout -violators")
d.evalTclString("report_design_area")
'''


def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def synth_one(cid, params, work, pdk, yosys, orpy, period_ns, dont_use, lut_args):
    os.makedirs(work, exist_ok=True)
    text, _ = gl.render(*lut_args)
    open(os.path.join(work, 'swr_lut.v'), 'w').write(text)
    for f in RTL_FILES[1:]:
        shutil.copy(os.path.join(RTL, f), work)
    lib_copy = os.path.join(work, 'cells.lib')
    shutil.copy(os.path.join(pdk, LIB), lib_copy)       # yowasp-yosys reads files below its cwd; deleted below
    try:
        return _synth_sta(cid, params, work, pdk, yosys, orpy, period_ns, dont_use)
    finally:
        if os.path.exists(lib_copy):
            os.remove(lib_copy)


def _synth_sta(cid, params, work, pdk, yosys, orpy, period_ns, dont_use):
    du = ' '.join(f'-dont_use {c}' for c in dont_use)
    ch = ' '.join(f'-set {k} {v}' for k, v in params.items())
    ys = [f'read_verilog -sv {" ".join(RTL_FILES)}', 'read_liberty -lib cells.lib', f'chparam {ch} swr_unit',
          'synth -top swr_unit -flatten',
          'check -assert', 'select -assert-none t:$dlatch t:$_DLATCH_*', 'opt_clean -purge',
          f'dfflibmap -liberty cells.lib {du}', f'abc -liberty cells.lib {du}',
          'setundef -zero', 'hilomap -hicell sky130_fd_sc_hd__conb_1 HI -locell sky130_fd_sc_hd__conb_1 LO',
          'opt_clean', 'check -assert', 'stat -liberty cells.lib', 'write_verilog -noattr netlist.v']
    open(os.path.join(work, 'synth.ys'), 'w').write('\n'.join(ys) + '\n')
    code, out = run([yosys, '-l', 'yosys.log', 'synth.ys'], work)
    log = open(os.path.join(work, 'yosys.log')).read() if os.path.exists(os.path.join(work, 'yosys.log')) else out
    if code != 0:
        return dict(id=cid, ok=False, problems=['yosys failed: ' + log[-600:]])
    stat = log[log.rfind('Printing statistics'):]
    m = re.search(r'Chip area for (?:module|top module) .*?:\s*([0-9.]+)', stat)
    counts = {c: int(n) for n, c in re.findall(r'^\s+(\d+)\s+(?:[0-9.E+]+\s+)?(sky130_fd_sc_hd__\S+)', stat, re.M)}
    lib = liberty_cells(open(os.path.join(work, 'cells.lib')).read())
    net = netlist_cells(open(os.path.join(work, 'netlist.v')).read())
    tot = sum(lib[c]['area'] * n for c, n in net.items())
    seq_area = sum(lib[c]['area'] * n for c, n in net.items() if lib[c]['ff'] or lib[c]['latch'])
    n_ff = sum(n for c, n in net.items() if lib[c]['ff'])
    n_latch = sum(n for c, n in net.items() if lib[c]['latch'])
    area_y = float(m.group(1)) if m else None
    problems = []
    bad = sorted(c for c in net if c in set(dont_use))
    if bad:
        problems.append('dont_use cells in the netlist: ' + ', '.join(bad))
    if n_latch:
        problems.append(f'{n_latch} latch cells in the netlist')
    if net != counts:
        problems.append('netlist cell counts differ from the Yosys statistics')
    if area_y is None or abs(area_y - tot) >= 0.5:
        problems.append(f'Yosys chip area {area_y} differs from the cell-area sum {tot:.3f}')
    open(os.path.join(work, 'sta.py'), 'w').write(STA_PY)
    corners = {}
    for corner, lib_file in (('tt', LIB), ('ss', LIB_SS)):
        code, out = run([orpy, 'sta.py', os.path.join(pdk, TLEF), os.path.join(pdk, MLEF), os.path.join(pdk, lib_file),
                         'netlist.v', str(period_ns)], work)
        open(os.path.join(work, f'sta_{corner}.log'), 'w').write(out)
        js = re.search(r'STA_JSON (.*)', out)
        if code != 0 or not js:
            return dict(id=cid, ok=False, problems=problems + [f'STA ({corner}) failed: ' + out[-600:]])
        sta = json.loads(js.group(1))
        crit = period_ns - sta['worst_slack_ns']
        ma = re.search(r'Design area\s+([0-9.]+)\s+u\^2', out)
        corners[corner] = dict(worst_slack_ns=sta['worst_slack_ns'], tns_ns=sta['tns_ns'], timing_met=sta['worst_slack_ns'] >= 0,
                               critical_path_ns=crit, f_max_mhz=1000.0 / crit, drv_violations=sta['drv_violations'],
                               sta_versions=sta['versions'], openroad_area_um2=float(ma.group(1)) if ma else None)
    tt, ss = corners['tt'], corners['ss']
    return dict(id=cid, ok=not problems, problems=problems, params=params, area_um2_yosys=area_y, area_um2_cells=tot,
                seq_area_um2=seq_area, comb_area_um2=tot - seq_area, n_flipflops=n_ff, n_latches=n_latch,
                n_cells=sum(net.values()), period_ns=period_ns, worst_slack_ns=tt['worst_slack_ns'], tns_ns=tt['tns_ns'],
                timing_met=tt['timing_met'], critical_path_ns=tt['critical_path_ns'], f_max_mhz=tt['f_max_mhz'],
                drv_violations=tt['drv_violations'], sta_versions=tt['sta_versions'], openroad_area_um2=tt['openroad_area_um2'],
                ss=dict((k, ss[k]) for k in ('worst_slack_ns', 'tns_ns', 'timing_met', 'critical_path_ns', 'f_max_mhz',
                                             'drv_violations')))


QUALIFIERS = ('sky130_fd_sc_hd; netlist mapped with the tt library; timing at the tt corner (25 C, 1.80 V; the timing '
              'statement) and the ss corner (100 C, 1.60 V; report only); pre-layout (no placement, routing or clock tree); '
              'ideal clock; no wire parasitics; area = sum of standard-cell areas (lower bound)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', required=True)
    ap.add_argument('--openroad_python', required=True)
    ap.add_argument('--pdk', required=True)
    ap.add_argument('--toy', action='store_true')
    ap.add_argument('--kid_confirmed', default=None, help='time of KID\'s confirmation of the E4 frozen plan (required except --toy)')
    a = ap.parse_args()
    if not a.toy and not a.kid_confirmed:
        sys.exit('E4 Part B synthesizes the real configurations only after KID has confirmed the frozen plan: give --kid_confirmed')
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h = canonical_sha256(cfg)
    B, R = cfg['part_b'], cfg['rule']
    print(f"e4_config.json SHA-256 (canonical) {h}" + (f" | KID confirmed the E4 frozen plan: {a.kid_confirmed}" if a.kid_confirmed else ''))
    files = {f: sha256(os.path.join(a.pdk, f)) for f in (LIB, TLEF, MLEF, LIB_SS)}
    ok_files = all(files[f] == B['pdk_sha256'][f] for f in files)
    print('PDK files: ' + ', '.join(f'{f} {v[:16]}...' for f, v in files.items()) + (' (as frozen)' if ok_files else ' -- DIFFER FROM THE FROZEN PLAN'))
    yv_full = run([a.yosys, '-V'], ROOT)[1].strip().splitlines()[-1]
    yv = yosys_version(yv_full)
    print(f'Yosys: {yv_full} -> {yv} (frozen: {B["tools"]["yosys"]})')
    print('Timing and area qualifiers:', QUALIFIERS)
    if a.toy:
        params = dict(N_G=2, C_MAX=16, P=2, W_S=4, I_G=3, F_G=4, W_A=12, W_T=12, M_LUT=8)
        work = os.path.join(HERE, 'work_toy')
        r = synth_one('toy', params, work, a.pdk, a.yosys, a.openroad_python, B['clock_period_ns'],
                      B['dont_use_cells'], (8, R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'], 12))
        lib = liberty_cells(open(os.path.join(a.pdk, LIB)).read())
        probe = netlist_cells('  sky130_fd_sc_hd__probe_p_8 u1 (.A(x), .X(y));\n  sky130_fd_sc_hd__dfxtp_1 r0 (.CLK(c), .D(d), .Q(q));\n')
        unit_ok = (lib['sky130_fd_sc_hd__dfxtp_1']['ff'] and lib['sky130_fd_sc_hd__dlxtp_1']['latch'] and
                   not lib['sky130_fd_sc_hd__and2_1']['ff'] and not lib['sky130_fd_sc_hd__and2_1']['latch'] and
                   probe == {'sky130_fd_sc_hd__probe_p_8': 1, 'sky130_fd_sc_hd__dfxtp_1': 1} and
                   'sky130_fd_sc_hd__probe_p_8' in B['dont_use_cells'] and
                   yosys_version('Yosys 0.69 (git sha1 9f75ca1f9, Release)') == '0.69 9f75ca1f9')
        print(f"checks of the validity helpers: {'PASS' if unit_ok else 'FAIL'} | liberty ff and latch groups (dfxtp_1 ff, "
              f"dlxtp_1 latch, and2_1 neither; {sum(v['ff'] for v in lib.values())} flip-flop cells and "
              f"{sum(v['latch'] for v in lib.values())} latch cells in the library); a dont_use cell in a netlist is found; "
              f"Yosys version string parsed")
        ok = bool(unit_ok and r.get('ok') and r['n_flipflops'] > 0 and not os.path.exists(os.path.join(work, 'cells.lib')))
        vers = r.get('sta_versions', {})
        print(f"TOY flow (not a result): {'PASS' if ok else 'FAIL'} | Yosys and STA (tt and ss corners) ran; no latch, no "
              f"dont_use cell; netlist cells = Yosys statistics; cell-area sum = Yosys chip area; flip-flops from the liberty "
              f"ff groups ({r.get('n_flipflops')}); design-rule violation counts tt {r.get('drv_violations')}, ss "
              f"{r.get('ss', {}).get('drv_violations')}; library copy deleted | "
              f"OpenSTA {vers.get('opensta')}, OpenROAD {vers.get('openroad_version')} ({vers.get('openroad_git_describe')}), "
              f"openroad wheel {vers.get('openroad_pip')}" + ('' if r.get('ok') else ' | ' + '; '.join(r.get('problems', []))))
        sys.exit(0 if ok else 1)
    problems = []
    pins = ep.mismatches(cfg)
    if pins or not ok_files:
        sys.exit('code, configuration or PDK files differ from the frozen plan: Part B does not run (' + ', '.join(pins) + ')')
    if yv != B['tools']['yosys']:
        problems.append(f'Yosys version {yv} differs from the frozen {B["tools"]["yosys"]}')
    dec = json.load(open(os.path.join(ROOT, 'results', 'E4_partA_decision.json'), encoding='utf-8'))
    if not dec.get('valid') or dec.get('config_sha256') != h:
        sys.exit('Part A decision missing, invalid or made with another configuration: Part B does not run')
    Fs = dec['A1']['F_star']
    out = dict(config_sha256=h, pdk_files=files, pdk_as_frozen=ok_files, yosys=yv_full, F_star=Fs, qualifiers=QUALIFIERS,
               runs=[])
    lut_args = (R['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'], cfg['rtl']['W_T'])
    for c in B['configs']:
        params = dict(c['params'], F_G=Fs)
        r = synth_one(c['id'], params, os.path.join(HERE, 'work', c['id']), a.pdk, a.yosys, a.openroad_python,
                      B['clock_period_ns'], B['dont_use_cells'], lut_args)
        r['role'] = c['role']
        out['runs'].append(r)
        problems += [f"{c['id']}: {x}" for x in r.get('problems', [])]
        v = r.get('sta_versions', {})
        for k in ('opensta', 'openroad_version', 'openroad_git_describe', 'openroad_pip'):
            if v and v.get(k) != B['tools'][k]:
                problems.append(f"{c['id']}: {k} {v.get(k)} differs from the frozen {B['tools'][k]}")
        print(f"{c['id']:4s} {c['role']:40s} " + (f"area {r['area_um2_yosys']:.1f} um2 (flip-flops {r['n_flipflops']}, sequential "
              f"{r['seq_area_um2']:.1f} um2) | tt: worst slack {r['worst_slack_ns']:.3f} ns at {B['clock_period_ns']} ns, critical "
              f"path {r['critical_path_ns']:.3f} ns (f_max {r['f_max_mhz']:.0f} MHz), violations {r['drv_violations']} | ss: "
              f"slack {r['ss']['worst_slack_ns']:.3f} ns, f_max {r['ss']['f_max_mhz']:.0f} MHz, violations {r['ss']['drv_violations']}"
              if 'ss' in r else 'FAILED: ' + '; '.join(r.get('problems', []))), flush=True)
    out['valid'] = not problems
    out['problems'] = problems
    json.dump(out, open(os.path.join(ROOT, 'results', 'E4_partB_results.json'), 'w', encoding='utf-8'), indent=1)
    lines = [f"E4 PART B (pre-layout) | e4_config.json SHA-256 {h} | F* = {Fs} | {QUALIFIERS}",
             'validity: ' + ('valid' if not problems else 'INVALID: ' + '; '.join(problems))]
    for r in out['runs']:
        if 'ss' in r:
            d_tt, d_ss = r['drv_violations'], r['ss']['drv_violations']
            lines.append(f"{r['id']} ({r['role']}): area {r['area_um2_yosys']:.1f} um2, sequential {r['seq_area_um2']:.1f} um2, "
                         f"{r['n_flipflops']} flip-flops, {r['n_cells']} cells | tt: slack {r['worst_slack_ns']:.3f} ns at "
                         f"{r['period_ns']} ns ({'met' if r['timing_met'] else 'NOT met'}), critical path {r['critical_path_ns']:.3f} ns, "
                         f"f_max {r['f_max_mhz']:.0f} MHz, max slew / capacitance / fanout violations {d_tt['max_slew']} / "
                         f"{d_tt['max_capacitance']} / {d_tt['max_fanout']} | ss (report only): slack {r['ss']['worst_slack_ns']:.3f} ns "
                         f"({'met' if r['ss']['timing_met'] else 'NOT met'}), critical path {r['ss']['critical_path_ns']:.3f} ns, f_max "
                         f"{r['ss']['f_max_mhz']:.0f} MHz, violations {d_ss['max_slew']} / {d_ss['max_capacitance']} / {d_ss['max_fanout']}")
    open(os.path.join(ROOT, 'results', 'E4_partB_results.txt'), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    print('written results/E4_partB_results.json and .txt')
    sys.exit(0 if not problems else 1)


if __name__ == '__main__':
    main()
