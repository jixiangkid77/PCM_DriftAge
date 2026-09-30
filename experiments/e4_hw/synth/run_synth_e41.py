"""E4.1: buffering and gate sizing of the E4 recalibration unit, formal equivalence, timing and power. Same RTL, same
configurations B1-B6 with F_G = F* of E4 Part A, same timing analysis as E4 Part B. E4 files and E4 results are not
changed. Frozen plan: e41_config.json (its canonical SHA-256 is printed). KID 2026-09-29 23:36 asked for the timing
optimization (if necessary) and for the energy.

Usage (from the folder e4_hw):
    python run_step.py --tag toy synth/run_synth_e41.py --toy --yosys <yowasp-yosys> --openroad_python <python with openroadpy> --pdk <dir>
        code self-test on TOY configurations and constructed netlists (not a result)
    python run_step.py --tag e41 synth/run_synth_e41.py --yosys ... --openroad_python ... --pdk <dir> --kid_confirmed "<time>"
<dir> holds the four files of e4_config.json part_b.pdk_sha256 (checked).

Per configuration (work folder synth/work_e41/<id>/, emptied first):
 1 Yosys: the E4 Part B script with one change, abc -liberty cells.lib -constr abc.constr -D 10000: the same ABC mapping
   as E4, followed by ABC's buffering and gate sizing (buffer; upsize -D 10000; dnsize -D 10000) with the driving cell and
   load of OpenROAD-flow-scripts sky130hd -> netlist_abc.v. The script is compared with synth/work/<id>/synth.ys of E4:
   only the abc line and the output file name may differ.
 2 OpenROAD resizer, before placement and without wire parasitics: the E4 clock and delays, set_dont_use (the E4 list),
   the wire RC of OpenROAD-flow-scripts sky130hd (used only for the resizer's buffer wire-length limit), repair_design,
   repair_timing -setup (OpenROAD defaults) -> netlist.v. Before placement the resizer sizes gates, swaps pins, removes
   buffers and clones gates; it can hardly insert buffers (warning RSZ-0075, counted).
 3 formal equivalence of netlist_abc.v and netlist.v (Yosys: cell functions from the tt liberty; equiv_make,
   equiv_simple, equiv_induct; equiv_status -assert)
 4 static timing of netlist.v with the E4 script unchanged (run_synth.STA_PY), tt and ss corners
 5 power (report only): OpenSTA, tt library, the 10 ns clock, vectorless; three scenarios: "active" (assumed: every input
   except the clock toggles 0.1 times per cycle), "clock_only" (inputs constant, register outputs constant: lower bound),
   "idle_scan" (inputs constant; the scan pointer ptr counts every cycle as in the RTL: bit k toggles 2^-k times per
   cycle; every other flip-flop output held constant); rst_n inactive in all. Of netlist.v and of the E4 netlist
   synth/work/<id>/netlist.v.
Every OpenROAD command runs inside a Tcl catch; an error stops the step. The copy of the cell library in a work folder is
deleted after each Yosys run; libraries are never distributed.
Outputs: results/E41_results.json and .txt (also when a configuration fails); the [A] rule of e41_config.json is applied here.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import run_synth as rs        # noqa: E402   E4 Part B helpers, unchanged (pinned by e4_config.json)

gl, ep = rs.gl, rs.ep
GROUPS = ('total', 'sequential', 'combinational', 'clock', 'macro', 'pad')
PARTS = ('internal', 'switching', 'leakage', 'total')
SCENARIOS = ('active', 'clock_only', 'idle_scan')
REL = 1e-4        # OpenSTA sums the power of the instances in single precision
RSZ_EXPECTED_WARNINGS = ('EST-0027', 'RSZ-0075', 'RSZ-0062', 'RSZ-0020')

HEAD_PY = r'''
import openroadpy as o, sys, json
tech = o.Tech(); d = o.Design(tech); E = d.evalTclString
def T(cmd):
    """one Tcl command inside catch: openroadpy returns error text instead of raising, so errors are caught here"""
    r = E("if {[catch {" + cmd + "} e41msg]} {return \"E41_TCL_ERROR: $e41msg\"} else {return $e41msg}")
    if str(r).startswith("E41_TCL_ERROR"):
        print("E41_TCL_ERROR in [" + cmd + "]: " + str(r), flush=True)
        sys.exit(3)
    return r
def load(tlef, mlef, lib, net, period):
    for c in [f"read_lef {tlef}", f"read_lef {mlef}", f"read_liberty {lib}", f"read_verilog {net}", "link_design swr_unit",
              f"create_clock -name clk -period {period} [get_ports clk]",
              "set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports clk]]",
              "set_output_delay 0 -clock clk [all_outputs]"]:
        T(c)
    n_clk, n_ports = int(T("llength [all_clocks]")), int(T("llength [get_ports -quiet {clk rst_n}]"))
    per = float(T("get_property [get_clocks clk] period"))
    if n_clk != 1 or n_ports != 2 or abs(per - float(period)) > 1e-6:
        print(f"E41_SETUP_ERROR clocks {n_clk}, ports clk/rst_n {n_ports}, period {per}", flush=True)
        sys.exit(4)
'''

RSZ_PY = HEAD_PY + r'''
tlef, mlef, lib, net_in, period, net_out, du_file, rc_file = sys.argv[1:9]
load(tlef, mlef, lib, net_in, period)
def state():
    return dict(worst_slack_ns=float(T("sta::worst_slack_cmd max")) * 1e9,
                tns_ns=float(T("sta::total_negative_slack_cmd max")) * 1e9,
                drv_violations={k: int(T(f"sta::{k}_violation_count")) for k in ("max_slew", "max_capacitance", "max_fanout")},
                area_um2=float(T("rsz::design_area")) * 1e12)
out = dict(before=state())
T("set_dont_use {" + " ".join(open(du_file).read().split()) + "}")
for line in open(rc_file).read().splitlines():
    if line.strip():
        T(line)
T("repair_design -verbose")
out["after_repair_design"] = state()
T("repair_timing -setup -verbose")
out["after_repair_timing"] = state()
T(f"write_verilog {net_out}")
try:
    from importlib.metadata import version
    pip_ver = version("openroad")
except Exception:
    pip_ver = "unknown"
out["versions"] = dict(opensta=T("sta::version"), openroad_version=T("ord::openroad_version"),
                       openroad_git_describe=T("ord::openroad_git_describe"), openroad_pip=pip_ver)
print("RSZ_JSON " + json.dumps(out), flush=True)
'''

POWER_PY = HEAD_PY + r'''
tlef, mlef, lib, net, period, scan_file = sys.argv[1:7]
load(tlef, mlef, lib, net, period)
scan = [x.split() for x in open(scan_file).read().splitlines() if x.strip()]
res = {}
for name in ("active", "clock_only", "idle_scan"):          # this order: the pin activities of idle_scan are set last
    T(f"set_power_activity -input -activity {'0.1' if name == 'active' else '0'} -duty 0.5")
    T("set_power_activity -input_ports [get_ports rst_n] -activity 0 -duty 1")
    if name == "idle_scan":
        for inst, pin, act in scan:
            if int(T("llength [get_pins -quiet {" + inst + "/" + pin + "}]")) != 1:
                print(f"E41_SETUP_ERROR scan pin {inst}/{pin} not found", flush=True)
                sys.exit(4)
            T("set_power_activity -pins [get_pins {" + inst + "/" + pin + "}] -activity " + act + " -duty 0.5")
    res[name] = [float(x) for x in T("sta::design_power [sta::cmd_corner]").split()]
    print("SCENARIO " + name, flush=True)
    T("report_power -digits 6")
print("POWER_JSON " + json.dumps(res), flush=True)
'''

EQUIV_YS = '''read_liberty -ignore_miss_func cells.lib
read_verilog {gold}
rename swr_unit gold
read_verilog {gate}
rename swr_unit gate
hierarchy -check
flatten gold gate
rename -hide gold/w:*.* gate/w:*.*
opt_clean gold gate
async2sync
dffunmap
equiv_make gold gate equiv
hierarchy -top equiv
equiv_simple
equiv_induct
equiv_status -assert
'''


def run_to(cmd, cwd, timeout):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        return None, f'timeout after {timeout} s: ' + str(e.stdout or '')[-300:]


def log_messages(text):
    """(errors, warning counts by code) of an OpenROAD/OpenSTA log"""
    errs = re.findall(r'\[ERROR [^\]]*\][^\n]*', text) + re.findall(r'E41_(?:TCL|SETUP)_ERROR[^\n]*', text)
    warns = {}
    for code in re.findall(r'\[WARNING ([A-Z]+-\d+)\]', text):
        warns[code] = warns.get(code, 0) + 1
    return errs, warns


def yosys_script(params, dont_use, delay_ps, out_name):
    """The E4 Part B script (run_synth._synth_sta) with the abc line replaced (-constr and -D)."""
    du = ' '.join(f'-dont_use {c}' for c in dont_use)
    ch = ' '.join(f'-set {k} {v}' for k, v in params.items())
    return [f'read_verilog -sv {" ".join(rs.RTL_FILES)}', 'read_liberty -lib cells.lib', f'chparam {ch} swr_unit',
            'synth -top swr_unit -flatten',
            'check -assert', 'select -assert-none t:$dlatch t:$_DLATCH_*', 'opt_clean -purge',
            f'dfflibmap -liberty cells.lib {du}', f'abc -liberty cells.lib -constr abc.constr -D {delay_ps} {du}',
            'setundef -zero', 'hilomap -hicell sky130_fd_sc_hd__conb_1 HI -locell sky130_fd_sc_hd__conb_1 LO',
            'opt_clean', 'check -assert', 'stat -liberty cells.lib', f'write_verilog -noattr {out_name}']


def script_differences(e41_lines, e4_lines):
    """Lines that differ between the E4.1 and the E4 Yosys scripts, other than the abc line and the output name."""
    if len(e41_lines) != len(e4_lines):
        return [f'{len(e41_lines)} lines against {len(e4_lines)}']
    return [f'{x!r} / {y!r}' for x, y in zip(e41_lines, e4_lines)
            if x != y and not (x.startswith('abc ') and y.startswith('abc '))
            and not (x.startswith('write_verilog') and y.startswith('write_verilog'))]


def with_lib(pdk, work, fn):
    lib_copy = os.path.join(work, 'cells.lib')
    shutil.copy(os.path.join(pdk, rs.LIB), lib_copy)     # yowasp-yosys reads files below its cwd; deleted below
    try:
        return fn()
    finally:
        if os.path.exists(lib_copy):
            os.remove(lib_copy)


def equiv_check(work, pdk, yosys, gold, gate, log, timeout):
    open(os.path.join(work, 'equiv.ys'), 'w').write(EQUIV_YS.format(gold=gold, gate=gate))
    t = time.time()
    code, out = with_lib(pdk, work, lambda: run_to([yosys, '-q', '-l', log, 'equiv.ys'], work, timeout))
    text = open(os.path.join(work, log)).read() if os.path.exists(os.path.join(work, log)) else out
    m = re.search(r'Of those cells (\d+) are proven and (\d+) are unproven', text)
    n = re.search(r'Found (\d+) \$equiv cells in equiv', text)
    proven, unproven = (int(m.group(1)), int(m.group(2))) if m else (None, None)
    ok = code == 0 and m is not None and unproven == 0 and proven > 0 and n is not None and int(n.group(1)) == proven
    return dict(proven=ok, n_equiv=int(n.group(1)) if n else None, n_proven=proven, n_unproven=unproven,
                exit_code=code, seconds=round(time.time() - t, 1), note='' if ok else text[-400:])


def instances(netlist_text):
    return re.findall(r'^\s*(sky130_fd_sc_hd__\w+)\s+(\S+)\s*\((.*?)\);', netlist_text, re.M | re.S)


def scan_pins(netlist_text, lib, n_g):
    """(instance, output pin, activity) of every flip-flop output for the idle_scan scenario: the flip-flops of the scan
    pointer ptr get 2^-k for bit k (a counter that advances every cycle; exact for N_G a power of 2), every other
    flip-flop output 0 (constant while nothing is due). None if ptr is not found as one flip-flop per bit, or if an
    instance name is not a plain identifier."""
    gw = max(1, (n_g - 1).bit_length())
    found, others = {}, []
    for cell, inst, body in instances(netlist_text):
        if not lib[cell]['ff']:
            continue
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', inst):
            return None
        for pin, net in re.findall(r'\.(Q|Q_N)\(\s*([^)]*?)\s*\)', body):
            m = re.fullmatch(r'\\?ptr(?:\[(\d+)\])?', net)
            if m and pin == 'Q':
                found.setdefault(int(m.group(1) or 0), []).append((inst, pin))
            elif net:
                others.append((inst, pin, 0.0))
    ok = n_g == 1 << gw and sorted(found) == list(range(gw)) and all(len(v) == 1 for v in found.values())
    return [(found[k][0][0], found[k][0][1], 2.0 ** -k) for k in sorted(found)] + others if ok else None


def power_parse(vals, period_ns):
    """sta::design_power: 6 groups x (internal, switching, leakage, total) in W."""
    problems = []
    if len(vals) != 24:
        return None, [f'design_power returned {len(vals)} values, not 24']
    g = {grp: dict(zip(PARTS, vals[4 * i:4 * i + 4])) for i, grp in enumerate(GROUPS)}
    for grp, v in g.items():
        if min(v.values()) < 0:
            problems.append(f'negative power in {grp}')
        if abs(v['internal'] + v['switching'] + v['leakage'] - v['total']) > 1e-12 + REL * abs(v['total']):
            problems.append(f'{grp}: internal + switching + leakage != total')
    for p in PARTS:
        s = sum(g[grp][p] for grp in GROUPS[1:])
        if abs(s - g['total'][p]) > 1e-12 + REL * abs(g['total'][p]):
            problems.append(f'groups do not sum to the design {p} power')
    t = g['total']
    derived = dict(total_mw=t['total'] * 1e3, leakage_nw=t['leakage'] * 1e9,
                   energy_per_cycle_pj=(t['total'] - t['leakage']) * period_ns * 1e-9 * 1e12,
                   sequential_share=g['sequential']['total'] / t['total'] if t['total'] > 0 else None)
    return dict(groups_w=g, **derived), problems


def power_run(work, pdk, orpy, net, period_ns, log, scan, timeout):
    open(os.path.join(work, 'power.py'), 'w').write(POWER_PY)
    scan_file = log.replace('.log', '_scan.txt')
    open(os.path.join(work, scan_file), 'w').write(''.join(f'{i} {p} {a!r}\n' for i, p, a in scan))
    code, out = run_to([orpy, 'power.py', os.path.join(pdk, rs.TLEF), os.path.join(pdk, rs.MLEF),
                        os.path.join(pdk, rs.LIB), net, str(period_ns), scan_file], work, timeout)
    open(os.path.join(work, log), 'w').write(out)
    errs, warns = log_messages(out)
    js = re.search(r'POWER_JSON (.*)', out)
    if code != 0 or not js or errs or warns:
        return None, [f'power ({log}) failed or reported errors/warnings {errs[:3]} {warns}: ' + out[-300:]]
    raw = json.loads(js.group(1))
    res, problems = {}, []
    for sc in SCENARIOS:
        res[sc], pr = power_parse(raw[sc], period_ns)
        problems += [f'{sc}: {x}' for x in pr]
    if not problems:
        tot = {sc: res[sc]['groups_w']['total'] for sc in SCENARIOS}
        if tot['clock_only']['total'] > min(tot['idle_scan']['total'], tot['active']['total']) * 1.01:
            problems.append('clock_only power more than 1 % above idle_scan or active power')
        if abs(tot['active']['leakage'] - tot['clock_only']['leakage']) > 0.01 * tot['active']['leakage']:
            problems.append('leakage of active and clock_only differs by more than 1 %')
    res['scan_pins'] = [dict(instance=i, pin=p, activity=a) for i, p, a in scan if a > 0]
    res['n_flipflop_outputs_held_constant'] = sum(1 for _, _, a in scan if a == 0)
    return res, problems


def sta_run(work, pdk, orpy, period_ns, timeout):
    """The E4 Part B timing analysis (run_synth._synth_sta, STA part), unchanged, on work/netlist.v; its logs must hold no
    error and no warning (the E4 logs hold none)."""
    open(os.path.join(work, 'sta.py'), 'w').write(rs.STA_PY)
    corners = {}
    for corner, lib_file in (('tt', rs.LIB), ('ss', rs.LIB_SS)):
        code, out = run_to([orpy, 'sta.py', os.path.join(pdk, rs.TLEF), os.path.join(pdk, rs.MLEF),
                            os.path.join(pdk, lib_file), 'netlist.v', str(period_ns)], work, timeout)
        open(os.path.join(work, f'sta_{corner}.log'), 'w').write(out)
        errs, warns = log_messages(out)
        js = re.search(r'STA_JSON (.*)', out)
        if code != 0 or not js or errs or warns:
            return None, [f'STA ({corner}) failed or reported errors/warnings {errs[:3]} {warns}: ' + out[-300:]]
        sta = json.loads(js.group(1))
        crit = period_ns - sta['worst_slack_ns']
        if not (math.isfinite(crit) and crit > 0 and 'Path Group: clk' in out):
            return None, [f'STA ({corner}): no timed register-to-register path (critical path {crit}, "Path Group: clk" '
                          f"{'found' if 'Path Group: clk' in out else 'missing'})"]
        corners[corner] = dict(worst_slack_ns=sta['worst_slack_ns'], tns_ns=sta['tns_ns'],
                               timing_met=sta['worst_slack_ns'] >= 0, critical_path_ns=crit, f_max_mhz=1000.0 / crit,
                               drv_violations=sta['drv_violations'], sta_versions=sta['versions'])
    return corners, []


def met_strict(c):
    """timing met = worst slack >= 0 and no max-slew, max-capacitance or max-fanout violation (same corner)"""
    return bool(c['worst_slack_ns'] >= 0 and not any(c['drv_violations'].values()))


def run_config(cid, params, work, pdk, yosys, orpy, period_ns, dont_use, lut_args, flow, e4_script=None,
               e4_netlist=None):
    """Returns a record with impl_valid (steps 1-4) and power_valid (step 5) and their problems."""
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work)
    text, _ = gl.render(*lut_args)
    open(os.path.join(work, 'swr_lut.v'), 'w').write(text)
    for f in rs.RTL_FILES[1:]:
        shutil.copy(os.path.join(rs.RTL, f), work)
    T = flow['timeouts_s']
    problems, secs = [], {}
    fail = lambda extra: dict(id=cid, impl_valid=False, power_valid=False, problems=problems + extra,   # noqa: E731
                              power_problems=['not run'], params=params, period_ns=period_ns, seconds=secs)
    # 1 Yosys: E4 mapping + ABC buffering and sizing
    ys = yosys_script(params, dont_use, flow['abc_delay_ps'], 'netlist_abc.v')
    if e4_script is not None:
        diff = script_differences(ys, e4_script)
        if diff:
            problems.append('Yosys script differs from E4 beyond the abc line: ' + '; '.join(diff))
    open(os.path.join(work, 'synth.ys'), 'w').write('\n'.join(ys) + '\n')
    open(os.path.join(work, 'abc.constr'), 'w').write('\n'.join(flow['abc_constr']) + '\n')
    t = time.time()

    def _yosys():
        code, out = run_to([yosys, '-l', 'yosys.log', 'synth.ys'], work, T['yosys'])
        return code, out, rs.liberty_cells(open(os.path.join(work, 'cells.lib')).read())
    code, out, lib = with_lib(pdk, work, _yosys)
    secs['yosys'] = round(time.time() - t, 1)
    log = open(os.path.join(work, 'yosys.log')).read() if os.path.exists(os.path.join(work, 'yosys.log')) else out
    if code != 0:
        return fail(['yosys failed: ' + log[-600:]])
    stat = log[log.rfind('Printing statistics'):]
    m = re.search(r'Chip area for (?:module|top module) .*?:\s*([0-9.]+)', stat)
    counts = {c: int(n) for n, c in re.findall(r'^\s+(\d+)\s+(?:[0-9.E+]+\s+)?(sky130_fd_sc_hd__\S+)', stat, re.M)}
    abc_text = open(os.path.join(work, 'netlist_abc.v')).read()
    net_abc = rs.netlist_cells(abc_text)
    area_abc = sum(lib[c]['area'] * n for c, n in net_abc.items())
    area_y = float(m.group(1)) if m else None
    if net_abc != counts:
        problems.append('netlist_abc.v cell counts differ from the Yosys statistics')
    if area_y is None or abs(area_y - area_abc) >= 0.5:
        problems.append(f'Yosys chip area {area_y} differs from the cell-area sum {area_abc:.3f}')
    n_buf_abc = sum(n for c, n in net_abc.items() if re.match(r'sky130_fd_sc_hd__(clk)?buf_', c))
    # 2 resizer
    open(os.path.join(work, 'rsz.py'), 'w').write(RSZ_PY)
    open(os.path.join(work, 'dont_use.txt'), 'w').write('\n'.join(dont_use) + '\n')
    open(os.path.join(work, 'wire_rc.tcl'), 'w').write('\n'.join(flow['wire_rc']['commands']) + '\n')
    t = time.time()
    code, out = run_to([orpy, 'rsz.py', os.path.join(pdk, rs.TLEF), os.path.join(pdk, rs.MLEF), os.path.join(pdk, rs.LIB),
                        'netlist_abc.v', str(period_ns), 'netlist.v', 'dont_use.txt', 'wire_rc.tcl'], work, T['resizer'])
    secs['resizer'] = round(time.time() - t, 1)
    open(os.path.join(work, 'rsz.log'), 'w').write(out)
    errs, warns = log_messages(out)
    js = re.search(r'RSZ_JSON (.*)', out)
    if code != 0 or not js or errs or not os.path.exists(os.path.join(work, 'netlist.v')):
        return fail([f'resizer failed (exit {code}; errors {errs[:3]}): ' + out[-600:]])
    rsz = json.loads(js.group(1))
    rsz['messages'] = re.findall(r'\[INFO RSZ-\d+\] ([^\n]+)', out)
    rsz['warnings'] = warns
    rsz['unexpected_warnings'] = {k: v for k, v in warns.items() if k not in RSZ_EXPECTED_WARNINGS}
    # final netlist
    fin_text = open(os.path.join(work, 'netlist.v')).read()
    net = rs.netlist_cells(fin_text)
    unknown = sorted(c for c in net if c not in lib)
    if unknown:
        return fail(['cells not in the liberty: ' + ', '.join(unknown)])
    area = sum(lib[c]['area'] * n for c, n in net.items())
    seq_area = sum(lib[c]['area'] * n for c, n in net.items() if lib[c]['ff'] or lib[c]['latch'])
    n_ff = sum(n for c, n in net.items() if lib[c]['ff'])
    n_ff_abc = sum(n for c, n in net_abc.items() if lib[c]['ff'])
    for tag, cells in (('netlist_abc.v', net_abc), ('netlist.v', net)):
        bad = sorted(c for c in cells if c in set(dont_use))
        if bad:
            problems.append(f'dont_use cells in {tag}: ' + ', '.join(bad))
        n_latch = sum(n for c, n in cells.items() if lib[c]['latch'])
        if n_latch:
            problems.append(f'{n_latch} latch cells in {tag}')
    if abs(area - rsz['after_repair_timing']['area_um2']) >= 0.5:
        problems.append(f"cell-area sum {area:.3f} differs from the OpenROAD design area {rsz['after_repair_timing']['area_um2']:.3f}")
    # 3 formal equivalence
    eq = equiv_check(work, pdk, yosys, 'netlist_abc.v', 'netlist.v', 'equiv.log', T['equivalence'])
    secs['equivalence'] = eq['seconds']
    if not eq['proven']:
        problems.append('equivalence of netlist_abc.v and netlist.v not proven: ' + eq['note'][-300:])
    # 4 timing (E4 script)
    t = time.time()
    corners, pr = sta_run(work, pdk, orpy, period_ns, T['sta'])
    secs['sta'] = round(time.time() - t, 1)
    if pr:
        return fail(pr)
    tt, ss = corners['tt'], corners['ss']
    rec = dict(id=cid, impl_valid=not problems, problems=problems, params=params, period_ns=period_ns,
               abc=dict(area_um2_yosys=area_y, area_um2_cells=area_abc, n_cells=sum(net_abc.values()),
                        n_flipflops=n_ff_abc, n_buffers=n_buf_abc),
               resizer=rsz, area_um2=area, seq_area_um2=seq_area, comb_area_um2=area - seq_area, n_flipflops=n_ff,
               n_cells=sum(net.values()), equivalence=eq,
               worst_slack_ns=tt['worst_slack_ns'], tns_ns=tt['tns_ns'], timing_met=tt['timing_met'],
               timing_met_strict=met_strict(tt), critical_path_ns=tt['critical_path_ns'], f_max_mhz=tt['f_max_mhz'],
               drv_violations=tt['drv_violations'], sta_versions=tt['sta_versions'],
               ss=dict({k: ss[k] for k in ('worst_slack_ns', 'tns_ns', 'timing_met', 'critical_path_ns', 'f_max_mhz',
                                           'drv_violations')}, timing_met_strict=met_strict(ss)),
               seconds=secs)
    # 5 power, report only (does not affect impl_valid)
    t = time.time()
    pprob = []
    scan = scan_pins(fin_text, lib, params['N_G'])
    if scan is None:
        pprob.append('scan pointer flip-flops not found in netlist.v')
        pw = None
    else:
        pw, pr = power_run(work, pdk, orpy, 'netlist.v', period_ns, 'power_e41.log', scan, T['power'])
        pprob += [f'power of netlist.v: {x}' for x in pr]
    pw4 = None
    if e4_netlist is not None:
        e4_text = open(e4_netlist).read()
        scan4 = scan_pins(e4_text, lib, params['N_G'])
        if scan4 is None:
            pprob.append('scan pointer flip-flops not found in the E4 netlist')
        else:
            pw4, pr = power_run(work, pdk, orpy, e4_netlist, period_ns, 'power_e4.log', scan4, T['power'])
            pprob += [f'power of the E4 netlist: {x}' for x in pr]
    secs['power'] = round(time.time() - t, 1)
    rec.update(power=pw, power_e4_netlist=pw4, power_valid=not pprob, power_problems=pprob)
    return rec


def rule_A(cfg41, runs41, runs4, global_valid):
    """[A] rule of e41_config.json (rule_A): E4.1 areas only if the global checks passed and B1 and B2 are
    implementation-valid and meet 10 ns at tt with no max-slew, max-capacitance or max-fanout violation."""
    b41 = {r['id']: r for r in runs41}
    b4 = {r['id']: r for r in runs4}
    lanes = b4['B2']['params']['P'] - b4['B1']['params']['P']
    good = lambda i: bool(global_valid and b41.get(i, {}).get('impl_valid') and b41[i].get('timing_met_strict'))   # noqa: E731
    use41 = good('B1') and good('B2')
    if use41:
        X, Y = b41['B1']['area_um2'], (b41['B2']['area_um2'] - b41['B1']['area_um2']) / lanes
        timing = 'timing met at 100 MHz at the typical corner (tt, 25 C, 1.80 V), pre-layout'
    else:
        X, Y = b4['B1']['area_um2_yosys'], (b4['B2']['area_um2_yosys'] - b4['B1']['area_um2_yosys']) / lanes
        timing = f"f_max {b4['B1']['f_max_mhz']:.0f} MHz at the typical corner (tt, 25 C, 1.80 V), pre-layout (E4 B1)"
    all_met = bool(len(b41) == 6 and all(good(i) for i in b41))
    return dict(uses='E4.1' if use41 else 'E4', X_um2_one_lane=X, Y_um2_per_additional_lane=Y, timing=timing,
                all_six_met_tt_e41=all_met, met_tt_e41=sorted(i for i in b41 if good(i)), rule=cfg41['rule_A']['rule'])


def fmt_power(tag, pw, energy_only=False):
    a, c, i = pw['active'], pw['clock_only'], pw['idle_scan']
    if energy_only:
        return (f" | {tag} (tt, report only; energy per cycle): active {a['energy_per_cycle_pj']:.1f} pJ, clock only "
                f"{c['energy_per_cycle_pj']:.1f} pJ, idle scan {i['energy_per_cycle_pj']:.1f} pJ; leakage {a['leakage_nw']:.1f} nW")
    return (f" | {tag} (tt, report only): active {a['total_mw']:.3f} mW ({a['energy_per_cycle_pj']:.1f} pJ per cycle, sequential "
            f"{100 * a['sequential_share']:.0f} %), clock only {c['total_mw']:.3f} mW ({c['energy_per_cycle_pj']:.1f} pJ), idle scan "
            f"{i['total_mw']:.3f} mW ({i['energy_per_cycle_pj']:.1f} pJ); leakage {a['leakage_nw']:.1f} nW")


def fmt_run(r, e4r=None):
    if 'ss' not in r:
        return f"{r['id']}: FAILED: " + '; '.join(r.get('problems', []))
    d, s = r['drv_violations'], r['ss']['drv_violations']
    rz = r['resizer']
    line = (f"{r['id']}: " + ('' if r['impl_valid'] else 'IMPLEMENTATION INVALID; ') +
            f"area {r['area_um2']:.1f} um2" + (f" (E4 {e4r['area_um2_yosys']:.1f}, {100 * (r['area_um2'] / e4r['area_um2_yosys'] - 1):+.1f} %)" if e4r else '') +
            f", after abc {r['abc']['area_um2_cells']:.1f} um2 ({r['abc']['n_buffers']} buffers); sequential {r['seq_area_um2']:.1f} um2, "
            f"{r['n_flipflops']} flip-flops (after abc {r['abc']['n_flipflops']}), {r['n_cells']} cells | resizer: tt slack "
            f"{rz['before']['worst_slack_ns']:.3f} -> {rz['after_repair_design']['worst_slack_ns']:.3f} -> "
            f"{rz['after_repair_timing']['worst_slack_ns']:.3f} ns; warnings {rz['warnings']} | equivalence "
            f"{'proven' if r['equivalence']['proven'] else 'NOT proven'} ({r['equivalence']['n_proven']} of {r['equivalence']['n_equiv']}) | "
            f"tt: slack {r['worst_slack_ns']:.3f} ns at {r['period_ns']} ns ({'met' if r['timing_met_strict'] else 'NOT met'}), critical path "
            f"{r['critical_path_ns']:.3f} ns, f_max {r['f_max_mhz']:.0f} MHz, max slew / capacitance / fanout violations "
            f"{d['max_slew']} / {d['max_capacitance']} / {d['max_fanout']} | ss (report only): slack {r['ss']['worst_slack_ns']:.3f} ns "
            f"({'met' if r['ss']['timing_met_strict'] else 'NOT met'}), f_max {r['ss']['f_max_mhz']:.0f} MHz, violations "
            f"{s['max_slew']} / {s['max_capacitance']} / {s['max_fanout']}")
    if r.get('power'):
        line += fmt_power(f"power E4.1 netlist, {r['period_ns']} ns clock", r['power'])
    if r.get('power_e4_netlist'):
        line += fmt_power('power E4 netlist', r['power_e4_netlist'], energy_only=True)
    if not r.get('power_valid', True):
        line += ' | POWER NOT REPORTED: ' + '; '.join(r.get('power_problems', []))
    return line


FAKE_FANOUT = '''module swr_unit (clk, rst_n, d, y);
  input clk; input rst_n; input d; output [{n1}:0] y;
  wire q;
  sky130_fd_sc_hd__dfrtp_1 ff0 (.CLK(clk), .D(d), .RESET_B(rst_n), .Q(q));
{invs}
endmodule
'''


def toy(a, cfg4, cfg41):
    R, B, F = cfg4['rule'], cfg4['part_b'], cfg41['flow']
    ts = cfg41['toy_selftest']
    params = dict(ts['params'])
    lut_args = (ts['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'], params['W_T'])
    base = os.path.join(HERE, 'work_e41_toy')
    if os.path.isdir(base):
        shutil.rmtree(base)
    os.makedirs(base)
    res = {}
    # (1) static: the E4.1 Yosys scripts of B1-B6 against the E4 scripts (text only; nothing is synthesized)
    dec = json.load(open(os.path.join(ROOT, 'results', 'E4_partA_decision.json'), encoding='utf-8'))
    diffs = {c['id']: script_differences(yosys_script(dict(c['params'], F_G=dec['A1']['F_star']), B['dont_use_cells'],
                                                      F['abc_delay_ps'], 'netlist_abc.v'),
                                         open(os.path.join(HERE, 'work', c['id'], 'synth.ys')).read().splitlines())
             for c in B['configs']}
    res['script_B1_B6'] = all(v == [] for v in diffs.values()) and bool(
        script_differences(yosys_script({'A': 1}, ['x'], 10000, 'n.v'), yosys_script({'A': 2}, ['x'], 10000, 'n.v')))
    print(f"(1) E4.1 Yosys scripts of B1-B6 against E4 synth.ys, text only: differences {diffs}; a changed chparam line is "
          f"found: {'PASS' if res['script_B1_B6'] else 'FAIL'}", flush=True)
    # (2) toy at a tight clock: the resizer changes the netlist; equivalence proven on the changed netlist
    wt = os.path.join(base, 'toy_tight')
    rt = run_config('toy_tight', params, wt, a.pdk, a.yosys, a.openroad_python, ts['tight_period_ns'], B['dont_use_cells'],
                    lut_args, F)
    print(fmt_run(rt), flush=True)
    print('    resizer messages: ' + ' | '.join(rt.get('resizer', {}).get('messages', [])[-6:]), flush=True)
    res['tight'] = bool(rt.get('impl_valid') and rt.get('power_valid') and abs(rt['area_um2'] - rt['abc']['area_um2_cells']) > 0.5
                        and rt['equivalence']['proven'] and not os.path.exists(os.path.join(wt, 'cells.lib')))
    print(f"(2) toy at {ts['tight_period_ns']} ns: implementation and power valid; the resizer changed the netlist "
          f"({rt.get('abc', {}).get('area_um2_cells')} -> {rt.get('area_um2')} um2); equivalence proven on the changed netlist: "
          f"{'PASS' if res['tight'] else 'FAIL'}", flush=True)
    # (3) toy at 10 ns, with the tight toy's final netlist as the stand-in for the E4 netlist path
    w1 = os.path.join(base, 'toy_10ns')
    r1 = run_config('toy_10ns', params, w1, a.pdk, a.yosys, a.openroad_python, F['clock_period_ns'], B['dont_use_cells'],
                    lut_args, F, e4_netlist=os.path.join(wt, 'netlist.v'))
    print(fmt_run(r1), flush=True)
    p = r1.get('power') or {}
    res['toy10'] = bool(r1.get('impl_valid') and r1.get('power_valid') and r1.get('power_e4_netlist')
                        and p['idle_scan']['total_mw'] > p['clock_only']['total_mw'] and len(p['scan_pins']) == 1
                        and p['n_flipflop_outputs_held_constant'] == r1['n_flipflops'] - 1
                        and not os.path.exists(os.path.join(w1, 'cells.lib')))
    print(f"(3) toy at 10 ns: every step ran, implementation and power valid; both netlist paths; the scan pointer found "
          f"({p.get('scan_pins')}) and the other {p.get('n_flipflop_outputs_held_constant')} flip-flop outputs held constant "
          f"(flip-flops {r1.get('n_flipflops')}); idle_scan above clock_only: {'PASS' if res['toy10'] else 'FAIL'}", flush=True)
    # (4) negative tests of the equivalence check on the tight toy netlist
    src = open(os.path.join(wt, 'netlist.v')).read()
    muts = {}
    muts['nand2_1 -> nor2_1'] = re.sub(r'\bsky130_fd_sc_hd__nand2_1\b', 'sky130_fd_sc_hd__nor2_1', src, count=1)
    mo = re.search(r'\.(X|Y)\(sched_idle\)', src)
    muts['output sched_idle inverted'] = (src[:mo.start()] + f'.{mo.group(1)}(sched_idle_mut)' + src[mo.end():]).replace(
        'endmodule', ' wire sched_idle_mut;\n sky130_fd_sc_hd__inv_1 mut_inv (.A(sched_idle_mut), .Y(sched_idle));\nendmodule') if mo else src
    lib = rs.liberty_cells(open(os.path.join(a.pdk, rs.LIB)).read())
    ffs = [(c, i, b) for c, i, b in instances(src) if lib[c]['ff']]
    dd = [re.search(r'\.D\(([^)]*)\)', b) for c, i, b in ffs]
    j = next(k for k in range(1, len(ffs)) if dd[k] and dd[0] and dd[k].group(1).strip() != dd[0].group(1).strip())
    b0, bj = ffs[0][2], ffs[j][2]
    s2 = src.replace(b0, b0.replace(dd[0].group(0), '.D(' + dd[j].group(1) + ')'), 1)
    s2 = s2.replace(bj, bj.replace(dd[j].group(0), '.D(' + dd[0].group(1) + ')'), 1)
    muts['D inputs of two flip-flops swapped'] = s2
    res['negative'] = True
    for k, (name, mut) in enumerate(muts.items()):
        wn = os.path.join(base, f'toy_mutant{k}')
        os.makedirs(wn)
        shutil.copy(os.path.join(wt, 'netlist_abc.v'), wn)
        open(os.path.join(wn, 'netlist.v'), 'w').write(mut)
        e = equiv_check(wn, a.pdk, a.yosys, 'netlist_abc.v', 'netlist.v', 'equiv.log', F['timeouts_s']['equivalence'])
        det = mut != src and not e['proven'] and not os.path.exists(os.path.join(wn, 'cells.lib'))
        res['negative'] &= det
        print(f"(4) negative test [{name}]: equivalence {'not proven' if not e['proven'] else 'PROVEN'} "
              f"({e['n_unproven']} unproven, exit {e['exit_code']}) -> {'PASS' if det else 'FAIL'}", flush=True)
    # (5) constructed netlist: one dfrtp_1 drives many inverters -> repair_design must remove the max-slew violations
    wf = os.path.join(base, 'fanout')
    os.makedirs(wf)
    n = ts['fanout_loads']
    open(os.path.join(wf, 'netlist_abc.v'), 'w').write(FAKE_FANOUT.format(
        n1=n - 1, invs='\n'.join(f'  sky130_fd_sc_hd__inv_1 i{k} (.A(q), .Y(y[{k}]));' for k in range(n))))
    open(os.path.join(wf, 'rsz.py'), 'w').write(RSZ_PY)
    open(os.path.join(wf, 'dont_use.txt'), 'w').write('\n'.join(B['dont_use_cells']) + '\n')
    open(os.path.join(wf, 'wire_rc.tcl'), 'w').write('\n'.join(F['wire_rc']['commands']) + '\n')
    code, out = run_to([a.openroad_python, 'rsz.py', os.path.join(a.pdk, rs.TLEF), os.path.join(a.pdk, rs.MLEF),
                        os.path.join(a.pdk, rs.LIB), 'netlist_abc.v', str(F['clock_period_ns']), 'netlist.v', 'dont_use.txt',
                        'wire_rc.tcl'], wf, F['timeouts_s']['resizer'])
    open(os.path.join(wf, 'rsz.log'), 'w').write(out)
    js = re.search(r'RSZ_JSON (.*)', out)
    fz = json.loads(js.group(1)) if js else {}
    ffcell = re.search(r'(sky130_fd_sc_hd__\w+)\s+ff0\b', open(os.path.join(wf, 'netlist.v')).read()).group(1) if os.path.exists(os.path.join(wf, 'netlist.v')) else None
    e = equiv_check(wf, a.pdk, a.yosys, 'netlist_abc.v', 'netlist.v', 'equiv.log', F['timeouts_s']['equivalence']) if js else {'proven': False}
    b0v = fz.get('before', {}).get('drv_violations', {}).get('max_slew', 0)
    a0v = fz.get('after_repair_design', {}).get('drv_violations', {}).get('max_slew', -1)
    res['fanout'] = bool(code == 0 and js and b0v > 0 and a0v < b0v and e['proven'])
    print(f"(5) constructed netlist, dfrtp_1 driving {n} inverters: max-slew violations {b0v} -> {a0v} after repair_design; "
          f"flip-flop now {ffcell}; equivalence {'proven' if e['proven'] else 'NOT proven'}: {'PASS' if res['fanout'] else 'FAIL'}",
          flush=True)
    # (6) errors are caught: without the wire RC, repair_timing stops with an error; a netlist without the port clk
    wr = os.path.join(base, 'errors')
    os.makedirs(wr)
    shutil.copy(os.path.join(wt, 'netlist_abc.v'), wr)
    open(os.path.join(wr, 'rsz.py'), 'w').write(RSZ_PY)
    open(os.path.join(wr, 'dont_use.txt'), 'w').write('\n'.join(B['dont_use_cells']) + '\n')
    open(os.path.join(wr, 'no_rc.tcl'), 'w').write('\n')
    code1, out1 = run_to([a.openroad_python, 'rsz.py', os.path.join(a.pdk, rs.TLEF), os.path.join(a.pdk, rs.MLEF),
                          os.path.join(a.pdk, rs.LIB), 'netlist_abc.v', str(ts['tight_period_ns']), 'netlist.v', 'dont_use.txt',
                          'no_rc.tcl'], wr, F['timeouts_s']['resizer'])
    open(os.path.join(wr, 'no_rc.log'), 'w').write(out1)
    open(os.path.join(wr, 'noclk.v'), 'w').write(re.sub(r'\bclk\b', 'clkx', open(os.path.join(wt, 'netlist_abc.v')).read()))
    code2, out2 = run_to([a.openroad_python, 'rsz.py', os.path.join(a.pdk, rs.TLEF), os.path.join(a.pdk, rs.MLEF),
                          os.path.join(a.pdk, rs.LIB), 'noclk.v', str(F['clock_period_ns']), 'netlist2.v', 'dont_use.txt',
                          'no_rc.tcl'], wr, F['timeouts_s']['resizer'])
    open(os.path.join(wr, 'noclk.log'), 'w').write(out2)
    res['errors'] = bool(code1 not in (0, None) and 'RSZ_JSON' not in out1 and log_messages(out1)[0]
                         and code2 not in (0, None) and 'RSZ_JSON' not in out2)
    print(f"(6) errors caught: without the wire RC -> exit {code1}, {log_messages(out1)[0][:1]}; without the port clk -> exit "
          f"{code2}, {(log_messages(out2)[0] or [out2.strip().splitlines()[-1] if out2.strip() else ''])[:1]}: "
          f"{'PASS' if res['errors'] else 'FAIL'}", flush=True)
    # (7) the [A] rule on constructed records (not results)
    ids = ('B1', 'B2', 'B3', 'B4', 'B5', 'B6')
    f41 = [dict(id=i, area_um2=100.0 + 10 * k, impl_valid=True, timing_met_strict=True) for k, i in enumerate(ids)]
    f4 = [dict(id=i, area_um2_yosys=90.0 + 5 * k, f_max_mhz=51.0, params=dict(P=1 if i != 'B2' else 8)) for k, i in enumerate(ids)]
    a1 = rule_A(cfg41, f41, f4, True)
    f41[1]['timing_met_strict'] = False
    a2 = rule_A(cfg41, f41, f4, True)
    f41[1]['timing_met_strict'] = True
    f41[0]['impl_valid'] = False
    a3 = rule_A(cfg41, f41, f4, True)
    f41[0]['impl_valid'] = True
    f41[5]['impl_valid'] = False
    a4 = rule_A(cfg41, f41, f4, True)
    a5 = rule_A(cfg41, f41, f4, False)
    res['rule'] = (a1['uses'] == 'E4.1' and abs(a1['X_um2_one_lane'] - 100) < 1e-9 and abs(a1['Y_um2_per_additional_lane'] - 10 / 7) < 1e-9
                   and a1['all_six_met_tt_e41'] and a2['uses'] == 'E4' and abs(a2['X_um2_one_lane'] - 90) < 1e-9
                   and abs(a2['Y_um2_per_additional_lane'] - 5 / 7) < 1e-9 and a3['uses'] == 'E4'
                   and a4['uses'] == 'E4.1' and not a4['all_six_met_tt_e41'] and a5['uses'] == 'E4')
    print(f"(7) [A] rule on constructed records (E4.1 only if the global checks pass and B1, B2 are implementation-valid and "
          f"met without violations; one invalid B6 keeps [A] but blocks the all-configurations sentence): "
          f"{'PASS' if res['rule'] else 'FAIL'}", flush=True)
    res['libs_deleted'] = not any(f == 'cells.lib' for _, _, fs in os.walk(base) for f in fs)
    print(f"(8) no library copy left in the toy work folders: {'PASS' if res['libs_deleted'] else 'FAIL'}", flush=True)
    allok = all(res.values())
    v = r1.get('sta_versions', {})
    print(f"TOY E4.1 flow (not a result): {'PASS' if allok else 'FAIL'} {res} | OpenSTA {v.get('opensta')}, OpenROAD "
          f"{v.get('openroad_version')} ({v.get('openroad_git_describe')}), openroad wheel {v.get('openroad_pip')}", flush=True)
    return allok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', required=True)
    ap.add_argument('--openroad_python', required=True)
    ap.add_argument('--pdk', required=True)
    ap.add_argument('--toy', action='store_true')
    ap.add_argument('--kid_confirmed', default=None, help="time of KID's confirmation of the E4.1 frozen plan (required except --toy)")
    a = ap.parse_args()
    if not a.toy and not a.kid_confirmed:
        sys.exit('E4.1 runs the real configurations only after KID has confirmed the E4.1 frozen plan: give --kid_confirmed')
    cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h41, h4 = rs.canonical_sha256(cfg41), rs.canonical_sha256(cfg4)
    print(f'e41_config.json SHA-256 (canonical) {h41} | e4_config.json SHA-256 (canonical) {h4}' +
          (f' | KID confirmed the E4.1 frozen plan: {a.kid_confirmed}' if a.kid_confirmed else ''))
    B, F, D = cfg4['part_b'], cfg41['flow'], cfg41['depends_on']
    files = {f: rs.sha256(os.path.join(a.pdk, f)) for f in (rs.LIB, rs.TLEF, rs.MLEF, rs.LIB_SS)}
    ok_files = all(files[f] == B['pdk_sha256'][f] for f in files)
    print('PDK files: ' + ', '.join(f'{f} {v[:16]}...' for f, v in files.items()) + (' (as frozen)' if ok_files else ' -- DIFFER FROM THE FROZEN PLAN'))
    yv_full = rs.run([a.yosys, '-V'], ROOT)[1].strip().splitlines()[-1]
    yv = rs.yosys_version(yv_full)
    print(f'Yosys: {yv_full} -> {yv} (frozen: {B["tools"]["yosys"]})')
    code, so = run_to([a.openroad_python, '-c', 'import openroadpy, glob, os, hashlib; d = os.path.dirname(openroadpy.__file__); '
                       'print(" ".join(os.path.basename(f) + ":" + hashlib.sha256(open(f, "rb").read()).hexdigest() '
                       'for f in sorted(glob.glob(os.path.join(d, "*.so")))))'], ROOT, 600)
    code2, yp = run_to([a.openroad_python, '-c', 'from importlib.metadata import version; print(version("yowasp-yosys"))'], ROOT, 600)
    so = so.strip()[-400:] + ' | yowasp-yosys pip ' + (yp.strip()[-60:] if code2 == 0 else 'unknown')
    print('openroadpy binaries and yowasp-yosys pip version (report only):', so)
    print('Qualifiers:', cfg41['qualifiers'])
    if a.toy:
        sys.exit(0 if toy(a, cfg4, cfg41) else 1)
    stop = []
    if ep.mismatches(cfg4):
        stop.append('E4 pinned files changed: ' + ', '.join(ep.mismatches(cfg4)))
    if h4 != D['e4_config_sha256']:
        stop.append('e4_config.json differs from the pinned one')
    code41 = {f: ep.sha256_lf(os.path.join(ep.PROJ, f)) for f in D['e41_code_sha256_lf']}
    stop += [f'{f} differs from the frozen code' for f in code41 if code41[f] != D['e41_code_sha256_lf'][f]]
    outs4 = {f: ep.sha256_lf(os.path.join(ROOT, f)) for f in D['e4_outputs_sha256']}
    stop += [f'E4 output {f} differs from the pinned one' for f in outs4 if outs4[f] != D['e4_outputs_sha256'][f]]
    if not ok_files:
        stop.append('PDK files differ')
    if stop:
        sys.exit('E4.1 does not run: ' + '; '.join(stop))
    gprob = []
    if yv != B['tools']['yosys']:
        gprob.append(f'Yosys version {yv} differs from the frozen {B["tools"]["yosys"]}')
    dec = json.load(open(os.path.join(ROOT, 'results', 'E4_partA_decision.json'), encoding='utf-8'))
    e4b = json.load(open(os.path.join(ROOT, 'results', 'E4_partB_results.json'), encoding='utf-8'))
    if not (dec.get('valid') and dec.get('config_sha256') == h4 and e4b.get('valid') and e4b.get('config_sha256') == h4):
        sys.exit('E4 Part A decision or Part B results missing, invalid or made with another configuration: E4.1 does not run')
    Fs = dec['A1']['F_star']
    R = cfg4['rule']
    lut_args = (R['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'], cfg4['rtl']['W_T'])
    e4runs = {r['id']: r for r in e4b['runs']}
    out = dict(config_sha256=h41, e4_config_sha256=h4, kid_confirmed=a.kid_confirmed, pdk_files=files, yosys=yv_full,
               openroadpy_binaries=so.strip(), F_star=Fs, qualifiers=cfg41['qualifiers'], runs=[])
    for c in B['configs']:
        params = dict(c['params'], F_G=Fs)
        try:
            e4_script = open(os.path.join(HERE, 'work', c['id'], 'synth.ys')).read().splitlines()
            r = run_config(c['id'], params, os.path.join(HERE, 'work_e41', c['id']), a.pdk, a.yosys, a.openroad_python,
                           F['clock_period_ns'], B['dont_use_cells'], lut_args, F, e4_script=e4_script,
                           e4_netlist=os.path.join(HERE, 'work', c['id'], 'netlist.v'))
        except Exception:
            r = dict(id=c['id'], impl_valid=False, power_valid=False, problems=['exception: ' + traceback.format_exc()[-800:]],
                     power_problems=['not run'], params=params)
        r['role'] = c['role']
        for src, v in (('STA', r.get('sta_versions', {})), ('resizer', r.get('resizer', {}).get('versions', {}))):
            for k in ('opensta', 'openroad_version', 'openroad_git_describe', 'openroad_pip'):
                if v and v.get(k) != B['tools'][k]:
                    gprob.append(f"{c['id']}: {src} {k} {v.get(k)} differs from the frozen {B['tools'][k]}")
        out['runs'].append(r)
        print(fmt_run(r, e4runs[c['id']]), flush=True)
    out['global_valid'] = not gprob
    out['global_problems'] = gprob
    out['implementation_valid'] = {r['id']: bool(r.get('impl_valid')) for r in out['runs']}
    out['power_valid'] = {r['id']: bool(r.get('power_valid')) for r in out['runs']}
    out['valid'] = bool(out['global_valid'] and all(out['implementation_valid'].values()) and all(out['power_valid'].values()))
    out['A'] = rule_A(cfg41, out['runs'], e4b['runs'], out['global_valid'])
    json.dump(out, open(os.path.join(ROOT, 'results', 'E41_results.json'), 'w', encoding='utf-8'), indent=1)
    A = out['A']
    lines = [f"E4.1 (pre-layout) | e41_config.json SHA-256 {h41} | e4_config.json SHA-256 {h4} | F* = {Fs} | {cfg41['qualifiers']}",
             'global checks: ' + ('passed' if not gprob else 'FAILED: ' + '; '.join(gprob)),
             'implementation valid: ' + ', '.join(f'{k} {v}' for k, v in out['implementation_valid'].items()) +
             ' | power valid: ' + ', '.join(f'{k} {v}' for k, v in out['power_valid'].items())]
    lines += [fmt_run(r, e4runs[r['id']]) for r in out['runs']]
    lines.append(f"[A] (rule_A): uses {A['uses']}: {A['X_um2_one_lane']:.1f} um2 for one lane plus {A['Y_um2_per_additional_lane']:.1f} um2 "
                 f"per additional lane; {A['timing']}; configurations that meet 10 ns at tt without violations (E4.1): {A['met_tt_e41']}; "
                 f"all six: {A['all_six_met_tt_e41']}")
    open(os.path.join(ROOT, 'results', 'E41_results.txt'), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    print('written results/E41_results.json and .txt')
    sys.exit(0 if out['valid'] else 1)


if __name__ == '__main__':
    main()
