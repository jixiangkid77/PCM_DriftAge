"""E4.3: post-layout area, timing and power of the E4.1 recalibration unit (B1-B6), the E4.2 flow with one change: the
placement target density of every ladder level follows its core utilization (50 %/0.60, 40 %/0.50, 30 %/0.40, 20 %/0.30).
E4.2 (results/E42_results.json, pinned) placed every level at density 0.60, and five of six configurations did not route;
E4.3 does not replace E4.2 (both are reported). KID 2026-09-30 18:29: "B". E4, E4.1 and E4.2 files are not changed.
Frozen plan: e43_config.json (canonical SHA-256 printed and, for real runs, required as --config_sha).

Usage (from the folder e4_hw):
    python run_step.py --tag toy synth/run_pnr_e43.py --toy --yosys <yowasp-yosys> --openroad_python <python with openroadpy> --pdk <dir>
        code self-test on the TOY netlist of the E4.1 self-test and on constructed cases (not a result)
    python run_step.py --tag e43 synth/run_pnr_e43.py --yosys ... --openroad_python ... --pdk <dir> --config_sha <sha> --kid_confirmed "<time>"
<dir> holds the four files of e4_config.json part_b.pdk_sha256 (checked); the OpenRCX rules file is pdk_extra/rcx_patterns.rules
(SHA-256 checked).

Per configuration (work folder synth/work_e43/<id>/), input synth/work_e41/<id>/netlist.v (E4.1, pinned): the E4.2 flow
(layout session with detailed routing and OpenRCX extraction, tt SPEF round trip, ss, equivalence, register counts) at the
first level of the ladder that completes without a named routability failure; the target density of the level is checked
in the placement log. Outputs: results/E43_results.json and .txt; the reporting rule of e43_config.json is applied here.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import run_synth as rs        # noqa: E402   E4 Part B helpers, unchanged (pinned by e4_config.json)
import run_synth_e41 as r41   # noqa: E402   E4.1 helpers, unchanged (pinned by e41_config.json)
import e4_pins as ep          # noqa: E402

SCENARIOS = r41.SCENARIOS
RULES = os.path.join(ROOT, 'pdk_extra', 'rcx_patterns.rules')
OUT_JSON = os.path.join(ROOT, 'results', 'E43_results.json')   # a v2 plan writes to E43_v2_* and work_e43_v2 (never over v1)
OUT_TXT = os.path.join(ROOT, 'results', 'E43_results.txt')
WORK = os.path.join(HERE, 'work_e43')
E42_JSON = os.path.join(ROOT, 'results', 'E42_results.json')
COVERAGE_NS = 1e-4     # the path classes must reproduce the worst setup and hold slack of all paths within 0.1 ps
CAP_FF_PER_UM = (0.02, 1.0)   # plausible extracted wire capacitance per routed micrometre (the toy: about 0.14 fF/um)

TCL_HELPERS = r'''
def T(cmd):
    """one Tcl command inside catch: openroadpy returns error text instead of raising, so errors are caught here"""
    r = E("if {[catch {" + cmd + "} e42msg]} {return \"E42_TCL_ERROR: $e42msg\"} else {return $e42msg}")
    if str(r).startswith("E42_TCL_ERROR"):
        print("E42_TCL_ERROR in [" + cmd + "]: " + str(r), flush=True)
        sys.exit(3)
    return r
def constraints(period):
    for c in [f"create_clock -name clk -period {period} [get_ports clk]",
              "set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports clk]]",
              "set_output_delay 0 -clock clk [all_outputs]"]:
        T(c)
    n_clk, n_ports = int(T("llength [all_clocks]")), int(T("llength [get_ports -quiet {clk rst_n}]"))
    if n_clk != 1 or n_ports != 2 or abs(float(T("get_property [get_clocks clk] period")) - float(period)) > 1e-6:
        print(f"E42_SETUP_ERROR clocks {n_clk}, ports clk/rst_n {n_ports}", flush=True)
        sys.exit(4)
SPECS = {"reg2reg": "-from [all_registers -clock_pins] -to $e42d",
         "in2reg": "-from [delete_from_list [all_inputs] [get_ports clk]] -to $e42d",
         "reg2out": "-from [all_registers -clock_pins] -to [all_outputs]",
         "in2out": "-from [delete_from_list [all_inputs] [get_ports clk]] -to [all_outputs]",
         "async": "-to $e42a"}
def classes():
    """worst setup (max) and hold (min) slack per path class in ns; None if the class has no path. The register data
    pins are split into the asynchronous set/reset pins of the liberty (class async: recovery and removal checks, from
    any start point) and the other data pins (reg2reg, in2reg). find_timing_paths returns one path per path group, so
    the minimum over the returned paths is taken. No Tcl return inside T (a return inside catch reads as an error)."""
    n = T("set e42d {}; set e42a {}; foreach e42p [all_registers -data_pins] {if {[lsearch -exact {" + " ".join(ASYNC) +
          "} [get_property $e42p lib_pin_name]] >= 0} {lappend e42a $e42p} else {lappend e42d $e42p}}; "
          "list [llength $e42d] [llength $e42a]").split()
    out = {}
    for k, s in SPECS.items():
        for mm in ("max", "min"):
            if (k == "async" and n[1] == "0") or (k in ("reg2reg", "in2reg") and n[0] == "0"):
                out[f"{k}_{mm}"] = None
                continue
            r = T("set e42s {}; foreach e42p [find_timing_paths " + s + f" -path_delay {mm} -group_path_count 1 -sort_by_slack] "
                  "{lappend e42s [get_property $e42p slack]}; set e42s")
            v = [float(x) for x in r.split()]
            out[f"{k}_{mm}"] = min(v) if v else None
    return out
def timing():
    return dict(worst_setup_slack_ns=float(T("sta::worst_slack_cmd max")) * 1e9,
                tns_ns=float(T("sta::total_negative_slack_cmd max")) * 1e9,
                worst_hold_slack_ns=float(T("sta::worst_slack_cmd min")) * 1e9,
                drv_violations={k: int(T(f"sta::{k}_violation_count")) for k in ("max_slew", "max_capacitance", "max_fanout")},
                classes=classes())
def regs():
    return dict(all=int(T("llength [all_registers]")), rise=int(T("llength [all_registers -rise_clock clk]")),
                fall=int(T("llength [all_registers -fall_clock clk]")))
def versions():
    try:
        from importlib.metadata import version
        pip_ver = version("openroad")
    except Exception:
        pip_ver = "unknown"
    return dict(opensta=T("sta::version"), openroad_version=T("ord::openroad_version"),
                openroad_git_describe=T("ord::openroad_git_describe"), openroad_pip=pip_ver)
'''

PNR_PY = r'''
import openroadpy as o, sys, json, time
tlef, mlef, lib, net_in, period, du_file, rc_file, par_file, scan_file, rules = sys.argv[1:11]
P = json.load(open(par_file))
ASYNC = P["async_pins"]
t0 = time.time()
tech = o.Tech()
tech.readLef(tlef); tech.readLef(mlef); tech.readLiberty(lib)
d = o.Design(tech)
d.readVerilog(net_in); d.link("swr_unit")
E = d.evalTclString
''' + TCL_HELPERS + r'''
def step(msg):
    print("E42_STEP " + msg, flush=True)
def api(msg, fn):
    """a Python API call of openroadpy: an exception is printed with its OpenROAD message and stops the session"""
    step(msg)
    try:
        return fn()
    except Exception as e:
        print(f"E42_API_ERROR in [{msg}]: {e}", flush=True)
        sys.exit(5)
constraints(period)
for line in open(rc_file).read().splitlines():
    if line.strip():
        T(line)
T("set_dont_use {" + " ".join(open(du_file).read().split()) + "}")
def state(tag, full=False):
    s = dict(tag=tag, cell_area_um2=float(T("rsz::design_area")) * 1e12, n_instances=int(T("llength [get_cells *]")),
             seconds=round(time.time() - t0, 1))
    s.update(timing() if full else dict(worst_setup_slack_ns=float(T("sta::worst_slack_cmd max")) * 1e9,
                                        worst_hold_slack_ns=float(T("sta::worst_slack_cmd min")) * 1e9))
    return s
out = dict(params=P, stages=[state("netlist", full=True)])
def inst_names():
    return {i.getName() for i in d.getBlock().getInsts()}
origin, known = {}, inst_names()
def mark(tag):
    """record the step that created each new instance (bookkeeping only; the flow is not changed)"""
    global known
    now = inst_names()
    for nm in now - known:
        origin[nm] = tag
    known = now
db = tech.getDB(); tl = db.getTech()
fp = d.getFloorplan(); site = fp.findSite(P["site"]); mg = d.micronToDBU(P["core_margin_um"])
api("floorplan", lambda: fp.initFloorplan(float(P["utilization_percent"]), float(P["aspect_ratio"]), mg, mg, mg, mg, site))
api("tracks", lambda: fp.makeTracks())
tapm = db.findMaster(P["tap_master"])
if tapm is None:
    print(f"E42_SETUP_ERROR tap cell {P['tap_master']} not in the LEF", flush=True)
    sys.exit(4)
opts = o.Options(); opts.dist = d.micronToDBU(P["tap_distance_um"]); opts.tapcell_master = tapm
api("tap cells", lambda: d.getTapcell().run(opts))
mark("tap_cells")
out["stages"].append(state("floorplan"))
rep = d.getReplace()
def gpl_skip_io():
    rep.setTargetDensity(float(P["target_density"])); rep.setSkipIoMode(True)
    rep.setRoutabilityDrivenMode(False); rep.setTimingDrivenMode(False)
    rep.doInitialPlace(int(P["threads"])); rep.doNesterovPlace(int(P["threads"]))
api("placement without I/O", gpl_skip_io)
io = d.getIOPlacer()
def pins():
    io.addHorLayer(tl.findLayer(P["io_horizontal_layer"])); io.addVerLayer(tl.findLayer(P["io_vertical_layer"]))
    io.runHungarianMatching()
api("I/O pins", pins)
def gpl():
    rep.reset(); rep.setTargetDensity(float(P["target_density"])); rep.setSkipIoMode(False)
    rep.setRoutabilityDrivenMode(True); rep.setTimingDrivenMode(True)
    rep.doInitialPlace(int(P["threads"])); rep.doNesterovPlace(int(P["threads"]))
api("global placement (timing- and routability-driven)", gpl)
T("estimate_parasitics -placement")
out["stages"].append(state("global_placement"))
T("repair_design"); mark("repair_design")
out["stages"].append(state("repair_design"))
dp = d.getOpendp()
api("detailed placement", lambda: dp.detailedPlacement(0, 0)); T("check_placement")
out["stages"].append(state("detailed_placement"))
cts = d.getTritonCts()
def run_cts():
    cts.setBufferList(" ".join(P["cts_buffers"])); cts.setRootBuffer(P["cts_root_buffer"]); cts.runTritonCts()
api("clock tree synthesis", run_cts); mark("clock_tree")
T("set_propagated_clock [all_clocks]"); T("estimate_parasitics -placement"); T("repair_clock_nets"); mark("repair_clock_nets")
api("detailed placement after clock tree", lambda: dp.detailedPlacement(0, 0)); T("check_placement")
out["regs_after_cts"] = regs()
out["stages"].append(state("clock_tree"))
T("repair_timing -setup"); mark("repair_setup")
T(f"repair_timing -hold -hold_margin {P['hold_margin_ns']}"); mark("repair_hold")
api("detailed placement after repair", lambda: dp.detailedPlacement(0, 0)); T("check_placement"); T("estimate_parasitics -placement")
out["stages"].append(state("repair_after_clock_tree"))
grt = d.getGlobalRouter(); lv = lambda n: tl.findLayer(n).getRoutingLevel()
def route():
    grt.setMinRoutingLayer(lv(P["signal_layers"][0])); grt.setMaxRoutingLayer(lv(P["signal_layers"][1]))
    grt.setMinLayerForClock(lv(P["clock_layers"][0])); grt.setMaxLayerForClock(lv(P["clock_layers"][1]))
    grt.setAdjustment(float(P["routing_adjustment"])); grt.setCongestionIterations(int(P["congestion_iterations"]))
    grt.setAllowCongestion(False); grt.setVerbose(True)
    grt.globalRoute(True)
api("global routing", route)
T("estimate_parasitics -global_routing")
out["stages"].append(state("global_route"))
T("repair_design"); mark("route_repair_design")
T("repair_timing -setup"); mark("route_repair_setup")
T(f"repair_timing -hold -hold_margin {P['hold_margin_ns']}"); mark("route_repair_hold")
api("detailed placement after routing repair", lambda: dp.detailedPlacement(0, 0)); T("check_placement")
grt.clear()
api("global routing after repair", route)
T("estimate_parasitics -global_routing")
out["stages"].append(state("global_route_after_repair", full=True))
step("detailed routing")
T(f"set_thread_count {int(P['route_threads'])}")
T("detailed_route -verbose 1"); mark("detailed_route")
print("E42_DRT_DONE", flush=True)
step("extraction")
T("define_process_corner -ext_model_index 0 X")
T(f"extract_parasitics -ext_model_file {rules}")
T("write_spef design.spef")
T("read_spef design.spef")
out["stages"].append(state("extracted", full=True))
out["regs_final"] = regs()
mark("extraction")
out["origin"] = {nm: tg for nm, tg in origin.items() if nm in known and tg != "tap_cells"}
step("reports")
blk = d.getBlock()
insts = list(blk.getInsts())
dbu = float(blk.getDbUnitsPerMicron())
out["n_tap_cells"] = sum(1 for i in insts if i.getMaster().getName() == P["tap_master"])
out["tap_area_um2"] = out["n_tap_cells"] * tapm.getWidth() * tapm.getHeight() / dbu / dbu
core = [float(x) for x in T("ord::get_core_area").split()]
die = [float(x) for x in T("ord::get_die_area").split()]
out["core_area_um2"] = (core[2] - core[0]) * (core[3] - core[1])
out["die_area_um2"] = (die[2] - die[0]) * (die[3] - die[1])
out["core_um"], out["die_um"] = core, die
print("E42_REPORT_BEGIN", flush=True)
T("report_checks -path_delay max -format full -digits 3")
T("report_checks -path_delay min -format full -digits 3")
T("report_check_types -max_slew -max_capacitance -max_fanout -violators")
T("report_clock_latency -digits 3")
T("report_design_area")
print("E42_REPORT_END", flush=True)
scan = [x.split() for x in open(scan_file).read().splitlines() if x.strip()]
res = {}
for name in ("active", "clock_only", "idle_scan"):          # this order: the pin activities of idle_scan are set last
    T(f"set_power_activity -input -activity {'0.1' if name == 'active' else '0'} -duty 0.5")
    T("set_power_activity -input_ports [get_ports rst_n] -activity 0 -duty 1")
    if name == "idle_scan":
        for inst, pin, act in scan:
            if int(T("llength [get_pins -quiet {" + inst + "/" + pin + "}]")) != 1:
                print(f"E42_SETUP_ERROR scan pin {inst}/{pin} not found", flush=True)
                sys.exit(4)
            T("set_power_activity -pins [get_pins {" + inst + "/" + pin + "}] -activity " + act + " -duty 0.5")
    res[name] = [float(x) for x in T("sta::design_power [sta::cmd_corner]").split()]
    print("SCENARIO " + name, flush=True)
    T("report_power -digits 6")
out["power_raw"] = res
T("write_verilog -remove_cells {" + P["tap_master"] + "} netlist_pnr.v")
api("write DEF", lambda: d.writeDef("design.def"))
out["versions"] = versions()
out["seconds"] = round(time.time() - t0, 1)
print("PNR_JSON " + json.dumps(out), flush=True)
'''

STA_PY = r'''
import openroadpy as o, sys, json
tlef, mlef, lib, net, period, spef, async_pins = sys.argv[1:8]
ASYNC = async_pins.split(",")
tech = o.Tech(); d = o.Design(tech)
E = d.evalTclString
''' + TCL_HELPERS + r'''
for c in [f"read_lef {tlef}", f"read_lef {mlef}", f"read_liberty {lib}", f"read_verilog {net}", "link_design swr_unit"]:
    T(c)
constraints(period)
if spef != "NONE":
    T("set_propagated_clock [all_clocks]")
    T(f"read_spef {spef}")
out = timing()
out["regs"] = regs()
out["versions"] = versions()
print("STA_JSON " + json.dumps(out), flush=True)
T("report_checks -path_delay max -format full -digits 3")
'''

REGS_PY = r'''
import openroadpy as o, sys, json
tlef, mlef, lib, net, period = sys.argv[1:6]
tech = o.Tech(); d = o.Design(tech)
E = d.evalTclString
''' + TCL_HELPERS + r'''
for c in [f"read_lef {tlef}", f"read_lef {mlef}", f"read_liberty {lib}", f"read_verilog {net}", "link_design swr_unit"]:
    T(c)
constraints(period)
print("REGS_JSON " + json.dumps(regs()), flush=True)
'''

LADDER_CODES = {'GPL-0301': 'utilization', 'GPL-0302': 'utilization', 'DPL-0036': 'legalization', 'GRT-0116': 'congestion',
                'GRT-0232': 'congestion'}   # GRT-0232: congestion in the incremental global route of a repair


def cell_bodies(lib_text):
    """(cell name, text of its cell group) for every cell group of a liberty file (brace matching)"""
    for m in re.finditer(r'\bcell\s*\(\s*"?([A-Za-z0-9_]+)"?\s*\)\s*\{', lib_text):
        depth, end = 1, None
        for b in re.finditer(r'[{}]', lib_text[m.end():]):
            depth += 1 if b.group(0) == '{' else -1
            if depth == 0:
                end = m.end() + b.start()
                break
        yield m.group(1), lib_text[m.end():end]


def pin_groups(body):
    """(pin name, attributes before the first nested group) of the pin groups of a cell (pg_pin groups excluded)"""
    return re.findall(r'\bpin\s*\(\s*"?(\w+)"?\s*\)\s*\{([^{}]*)', body)


def clock_pin_caps(lib_text):
    """flip-flop cell -> capacitance (pF) of its clock pin (the pin group with clock : "true")"""
    out = {}
    for name, body in cell_bodies(lib_text):
        if not re.search(r'\bff\s*\(', body):
            continue
        for pin, attrs in pin_groups(body):
            if re.search(r'clock\s*:\s*"?true', attrs):
                c = re.search(r'\bcapacitance\s*:\s*([0-9.]+)', attrs)
                if c:
                    out[name] = float(c.group(1))
    return out


def buffer_cells(lib_text):
    """cells with one input and one output pin whose function is the input (buffers, clock buffers, delay cells)"""
    out = set()
    for name, body in cell_bodies(lib_text):
        pins = pin_groups(body)
        ins = [p for p, a in pins if re.search(r'direction\s*:\s*"?input', a)]
        outs = [a for p, a in pins if re.search(r'direction\s*:\s*"?output', a)]
        if len(ins) == 1 and len(outs) == 1:
            f = re.search(r'\bfunction\s*:\s*"([^"]*)"', outs[0])
            if f and re.sub(r'[()\s]', '', f.group(1)) == ins[0]:
                out.add(name)
    return out


def async_pins(lib_text):
    """pin names in the clear and preset expressions of the ff groups (asynchronous reset and set pins)"""
    out = set()
    for _, body in cell_bodies(lib_text):
        for ff in re.finditer(r'\bff\s*\([^)]*\)\s*\{([^{}]*)\}', body):
            for e in re.findall(r'\b(?:clear|preset)\s*:\s*"([^"]*)"', ff.group(1)):
                out |= set(re.findall(r'[A-Za-z_]\w*', e))
    return out


def run_log(cmd, cwd, timeout, log_path):
    """run a session with its output written straight into log_path, so that a killed session keeps its partial log;
    returns (exit code, or None after a timeout; the log text; peak resident memory of the session in MB)"""
    killed = []
    with open(log_path, 'w') as f:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)

        def kill():
            try:
                os.killpg(p.pid, signal.SIGKILL)
                killed.append(True)
            except ProcessLookupError:
                pass
        timer = threading.Timer(timeout, kill)
        timer.start()
        try:
            _, status, ru = os.wait4(p.pid, 0)
        finally:
            timer.cancel()
        p.returncode = os.waitstatus_to_exitcode(status)
    text = open(log_path, errors='replace').read()
    timed_out = bool(killed) and p.returncode == -signal.SIGKILL
    return (None if timed_out else p.returncode), text, round(ru.ru_maxrss / 1024.0, 1)


def spef_check(path):
    """every *D_NET total equals the sum of the capacitances listed in its *CAP section (ground and coupling; 0.1 %),
    every net with two or more connections has a *RES section, and every *D_NET section is parsed;
    returns (number of nets, problems, sum of the *D_NET totals in pF)"""
    text = open(path).read()
    probs, n, tot = [], 0, 0.0
    for m in re.finditer(r'^\*D_NET (\S+) (\S+)\n(.*?)^\*END', text, re.M | re.S):
        n += 1
        name, total, body = m.group(1), float(m.group(2)), m.group(3)
        tot += total
        conn = re.search(r'^\*CONN\n(.*?)(?=^\*CAP|^\*RES|\Z)', body, re.M | re.S)
        n_conn = len(re.findall(r'^\*[IP] ', conn.group(1), re.M)) if conn else 0
        cap = re.search(r'^\*CAP\n(.*?)(?=^\*RES|\Z)', body, re.M | re.S)
        s = sum(float(x.split()[-1]) for x in cap.group(1).splitlines() if x.strip()) if cap else 0.0
        if abs(s - total) > 1e-3 * abs(total) + 1e-9:
            probs.append(f'{name}: total {total} pF, listed {s:.6g} pF')
        if n_conn >= 2 and not re.search(r'^\*RES', body, re.M):
            probs.append(f'{name}: {n_conn} connections and no *RES section')
    if n != len(re.findall(r'^\*D_NET ', text, re.M)):
        probs.append(f'{n} *D_NET sections parsed of {len(re.findall(r"^[*]D_NET ", text, re.M))}')
    return n, probs, tot


def coverage(t):
    """(|minimum of the class setup values - worst setup slack|, the same for hold) in ns; None if no class value"""
    c = t['classes']
    mx = [v for k, v in c.items() if k.endswith('_max') and v is not None]
    mn = [v for k, v in c.items() if k.endswith('_min') and v is not None]
    return (abs(min(mx) - t['worst_setup_slack_ns']) if mx else None, abs(min(mn) - t['worst_hold_slack_ns']) if mn else None)


def coverage_ok(t):
    s, h = coverage(t)
    return s is not None and h is not None and s <= COVERAGE_NS and h <= COVERAGE_NS


def equiv_tool_failure(eq):
    """an equivalence run that timed out, crashed or left no parsable status is a tool failure; a parsed status with
    unproven cells is a result"""
    return bool(eq['exit_code'] is None or eq['n_unproven'] is None or eq['n_equiv'] is None
                or (eq['exit_code'] != 0 and eq['n_unproven'] == 0))


def file_sha(path, drop=None):
    """SHA-256 of a text file; lines starting with drop (the *DATE line of a SPEF) are left out"""
    lines = open(path, errors='replace').read().splitlines()
    return hashlib.sha256('\n'.join(x for x in lines if not (drop and x.startswith(drop))).encode()).hexdigest()


def classify_failure(code, log):
    """(kind, detail): a named routability failure moves down the ladder; everything else is a tool failure"""
    codes = re.findall(r'\[ERROR ([A-Z]+-\d+)\]', log)
    for c in codes:
        if c in LADDER_CODES:
            return LADDER_CODES[c], c
    if code is None:
        return 'tool', 'timeout'
    return 'tool', (codes[0] if codes else (re.findall(r'E42_\w+_ERROR[^\n]*', log) or [f'exit {code}'])[0][:200])


def drt_violations(log):
    v = re.findall(r'Number of violations = (\d+)', log)
    return int(v[-1]) if v else None


def ports(netlist_text, kind):
    return set(re.findall(rf'^\s*{kind}\s+(?:\[[^\]]*\]\s*)?(\w+)\s*;', netlist_text, re.M))


STEP_GROUP = {'clock_tree': 'cts_buffer', 'repair_clock_nets': 'clock_net_buffer', 'repair_hold': 'hold_buffer',
              'route_repair_hold': 'hold_buffer', 'repair_design': 'repair', 'repair_setup': 'repair',
              'route_repair_design': 'repair', 'route_repair_setup': 'repair'}


def instance_groups(pnr_text, e41_text, lib, in_ports, bufs, origin):
    """new instances of the post-layout netlist (not in the E4.1 netlist), grouped by the flow step that created them
    (recorded in the layout session): clock tree (buffers; dummy loads named clkload*), clock-net repair, hold repair,
    other repairs (repair_buffer or repair_other by cell function), 'unrecorded' if no step was recorded; the hold
    buffers on input-port nets (driven by an input port, or by another such hold buffer); the E4.1 buffers removed; the
    E4.1 instances other than buffers that are missing"""
    old = {i: c for c, i, _ in r41.instances(e41_text)}
    groups, hold = {}, {}
    for cell, inst, body in r41.instances(pnr_text):
        if inst in old:
            continue
        g = STEP_GROUP.get(origin.get(inst), 'unrecorded')
        if g == 'cts_buffer' and inst.startswith('clkload'):
            g = 'cts_dummy_load'
        elif g == 'repair':
            g = 'repair_buffer' if cell in bufs else 'repair_other'
        x = groups.setdefault(g, dict(n=0, area_um2=0.0))
        x['n'] += 1
        x['area_um2'] += lib[cell]['area']
        if g == 'hold_buffer':
            a = re.search(r'\.A\(\s*\\?([^\s)]+)\s*\)', body)
            y = re.search(r'\.X\(\s*\\?([^\s)]+)\s*\)', body)
            hold[inst] = (a.group(1) if a else None, y.group(1) if y else None)
    on_in = {i for i, (a, _) in hold.items() if a is not None and re.sub(r'\[\d+\]$', '', a) in in_ports}
    while True:
        outs = {hold[i][1] for i in on_in}
        more = {i for i, (a, _) in hold.items() if a is not None and a in outs} - on_in
        if not more:
            break
        on_in |= more
    now = {i: c for c, i, _ in r41.instances(pnr_text)}
    missing = set(old) - set(now)
    removed = sorted(i for i in missing if old[i] in bufs)
    rz = [i for i in old if i in now and now[i] != old[i]]
    resized = dict(n=len(rz), area_change_um2=sum(lib[now[i]]['area'] - lib[old[i]]['area'] for i in rz))
    return (groups, len(on_in), dict(n=len(removed), area_um2=sum(lib[old[i]]['area'] for i in removed)),
            sorted(i for i in missing if old[i] not in bufs), resized)


def pnr_attempt(work, pdk, orpy, period_ns, dont_use, rc_lines, params, scan, timeout, log_path):
    """one layout session; returns (result or None, failure or None, log text, peak memory in MB)"""
    for f in ('netlist_pnr.v', 'design.spef', 'design.def'):
        if os.path.exists(os.path.join(work, f)):
            os.remove(os.path.join(work, f))
    open(os.path.join(work, 'pnr.py'), 'w').write(PNR_PY)
    open(os.path.join(work, 'dont_use.txt'), 'w').write('\n'.join(dont_use) + '\n')
    open(os.path.join(work, 'wire_rc.tcl'), 'w').write('\n'.join(rc_lines) + '\n')
    open(os.path.join(work, 'params.json'), 'w').write(json.dumps(params, indent=1))
    open(os.path.join(work, 'scan.txt'), 'w').write(''.join(f'{i} {p} {a!r}\n' for i, p, a in scan))
    code, out, rss = run_log([orpy, 'pnr.py', os.path.join(pdk, rs.TLEF), os.path.join(pdk, rs.MLEF), os.path.join(pdk, rs.LIB),
                              'netlist_e41.v', str(period_ns), 'dont_use.txt', 'wire_rc.tcl', 'params.json', 'scan.txt', RULES],
                             work, timeout, log_path)
    js = re.search(r'PNR_JSON (.*)', out)
    errs = re.findall(r'\[ERROR [^\]]*\][^\n]*', out) + re.findall(r'E42_\w+_ERROR[^\n]*', out)
    if code != 0 or not js or errs:
        kind, detail = classify_failure(code, out)
        return None, dict(kind=kind, detail=detail, exit=code), out, rss
    res = json.loads(js.group(1))
    nv = drt_violations(out)
    res['drt_violations'] = nv
    wl = re.findall(r'Total wire length = ([\d.]+) um', out)
    res['detailed_wirelength_um'] = float(wl[-1]) if wl else None
    gw = re.findall(r'Total wirelength: ([\d.]+) um', out)
    res['global_route_wirelength_um'] = float(gw[-1]) if len(gw) == 2 else None
    lat = re.search(r'E42_REPORT_BEGIN(.*)E42_REPORT_END', out, re.S)
    ls = re.findall(r'^\s*([\d.]+)\s+([\d.]+)\s+latency\s*$', lat.group(1), re.M) if lat else []
    sk = re.findall(r'^\s*([\d.]+)\s+skew\s*$', lat.group(1), re.M) if lat else []
    res['clock_latency_ns'] = [float(ls[0][0]), float(ls[0][1])] if ls else None
    res['clock_skew_ns'] = float(sk[0]) if sk else None
    if nv is None or nv > 0:
        return None, dict(kind='routing_violations' if nv else 'tool', detail=f'detailed routing violations {nv}', exit=code), out, rss
    missing = [f for f in ('netlist_pnr.v', 'design.spef', 'design.def') if not os.path.exists(os.path.join(work, f))]
    if missing or res['detailed_wirelength_um'] is None or res['global_route_wirelength_um'] is None:
        return None, dict(kind='tool', detail=f'missing outputs {missing} or unparsable wire lengths', exit=code), out, rss
    return res, None, out, rss


def sta_session(work, pdk, orpy, lib_file, period_ns, spef, tag, timeout, apins):
    """a timing session from netlist_pnr.v (and the SPEF); returns (record or None, problems, warnings, peak memory in MB).
    Any failure (exit status, timeout, error message, no STA_JSON) is a tool failure"""
    open(os.path.join(work, 'sta_session.py'), 'w').write(STA_PY)
    code, out, rss = run_log([orpy, 'sta_session.py', os.path.join(pdk, rs.TLEF), os.path.join(pdk, rs.MLEF),
                              os.path.join(pdk, lib_file), 'netlist_pnr.v', str(period_ns), spef, ','.join(apins)],
                             work, timeout, os.path.join(work, f'sta_{tag}.log'))
    errs, warns = r41.log_messages(out)
    errs += re.findall(r'E42_\w+_ERROR[^\n]*', out)
    js = re.search(r'STA_JSON (.*)', out)
    if code != 0 or not js or errs:
        return None, [f"tool failure: {tag} session {'timed out' if code is None else f'exit {code}'}, errors {errs[:3]}: " + out[-300:]], warns, rss
    return json.loads(js.group(1)), [], warns, rss


def corner(t, period_ns):
    """timing numbers of one corner with the plan's definitions"""
    c = t['classes']
    ws, hold = t['worst_setup_slack_ns'], t['worst_hold_slack_ns']
    r2r, r2r_h = c.get('reg2reg_max'), c.get('reg2reg_min')
    drv_ok = not any(t['drv_violations'].values())
    return dict(worst_setup_slack_ns=ws, tns_ns=t['tns_ns'], worst_hold_slack_ns=hold, drv_violations=t['drv_violations'],
                classes=c, critical_path_ns=period_ns - ws, f_max_mhz=1000.0 / (period_ns - ws) if period_ns - ws > 0 else None,
                reg2reg_f_max_mhz=1000.0 / (period_ns - r2r) if r2r is not None and period_ns - r2r > 0 else None,
                setup_met=bool(ws >= 0 and drv_ok), hold_met=bool(hold >= 0), drv_ok=drv_ok,
                reg2reg_met=bool(r2r is not None and r2r >= 0 and r2r_h is not None and r2r_h >= 0 and drv_ok))


def density_problem(kind, logged, dens):
    """None if the placement log of an attempt agrees with the target density of its level (GPL-0023), else the problem.
    Every logged value must equal the level's density (within 5e-5); a session that passed both global placements (accepted,
    or failed later: legalization, congestion, routing violations) must have logged it exactly twice. kind: the failure kind
    of the attempt (None if accepted); a tool failure is not checked (it stops the ladder anyway)."""
    if kind == 'tool':
        return None
    if any(abs(v - dens) > 5e-5 for v in logged):
        return f'placement target density in the log {logged} differs from the level {dens} (GPL-0023)'
    if kind in (None, 'legalization', 'congestion', 'routing_violations') and len(logged) != 2:
        return f'placement target density logged {len(logged)} times, 2 expected (both global placements; GPL-0023)'
    return None


def run_config(cid, net_e41, work, pdk, yosys, orpy, F, dont_use, rc_lines, n_g, e41_run=None, ladder=None, session=None):
    """The E4.3 flow for one configuration (the E4.2 flow; each ladder level sets its own target density). net_e41: the E4.1
    netlist (input and gold of the equivalence check). e41_run: the E4.1 record of this configuration (consistency checks),
    None in the toy self-test. ladder: [(utilization %, target density), ...] (default: the plan's levels)."""
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work)
    shutil.copy(net_e41, os.path.join(work, 'netlist_e41.v'))
    e41_text = open(net_e41).read()
    lib_text = open(os.path.join(pdk, rs.LIB)).read()
    lib = rs.liberty_cells(lib_text)
    scan = r41.scan_pins(e41_text, lib, n_g)
    r = dict(id=cid, impl_valid=False, power_valid=False, tool_failure=False, problems=[], power_problems=[], attempts=[])
    if scan is None:
        r['problems'].append('scan pointer ptr not found as one flip-flop per bit (idle_scan scenario)')
        return r
    P0 = F['pnr']
    apins = sorted(async_pins(lib_text))
    res = None
    levels = ladder or [(L['utilization_percent'], L['target_density']) for L in P0['ladder']]
    for util, dens in levels:
        params = dict(P0['session'], **(session or {}))
        params['utilization_percent'] = util
        params['target_density'] = dens
        params['async_pins'] = apins
        t = time.time()
        res_u, fail, log, rss = pnr_attempt(work, pdk, orpy, F['clock_period_ns'], dont_use, rc_lines, params, scan,
                                            F['timeouts_s']['pnr'], os.path.join(work, f'pnr_u{util}.log'))
        _, warns = r41.log_messages(log)
        logged = [float(x) for x in re.findall(r'GPL-0023\] Placement target density:\s+([\d.]+)', log)]
        dprob = density_problem(fail['kind'] if fail else None, logged, dens)
        if dprob:     # the flow did not apply the planned density: an error of the code, a tool failure (validity.tool_failure)
            fail = dict(kind='tool', detail=dprob, exit=(fail or {}).get('exit'), before=fail)
        # routability-driven placement: densities it set (GPL-0063) and the value it ended with (the last GPL-0063, or the
        # value restored by a revert, GPL-0057); report only
        raised = [float(x) for x in re.findall(r'GPL-0063\] New Target Density:\s+([\d.]+)', log)]
        seq = re.findall(r'GPL-00(?:63\] New Target Density|57\] Target density at minimum routing congestion):\s+([\d.]+)', log)
        r['attempts'].append(dict(utilization_percent=util, target_density=dens, target_density_logged=logged,
                                  target_density_routability_max=max(raised) if raised else None,
                                  target_density_routability_final=float(seq[-1]) if seq else None, accepted=fail is None,
                                  failure=fail, warnings=warns, seconds=round(time.time() - t, 1), peak_rss_mb=rss))
        if fail is None:
            res = res_u
            break
        if fail['kind'] == 'tool':
            r['tool_failure'] = True
            r['problems'].append(f"tool failure at {util} %: {fail['detail']} (the ladder stops; the v2 rule applies)")
            return r
    if res is None:
        r['problems'].append('no level of the ladder (utilization, target density) completed without a routability failure')
        return r
    fin = res['stages'][-1]
    gr = next(s for s in res['stages'] if s['tag'] == 'global_route_after_repair')
    att = r['attempts'][-1]
    net0 = res['stages'][0]
    pnr_text = open(os.path.join(work, 'netlist_pnr.v')).read()
    groups, hold_in, removed, missing, resized = instance_groups(pnr_text, e41_text, lib, ports(e41_text, 'input'),
                                                                 buffer_cells(lib_text), res['origin'])
    ff_e41 = sum(1 for c, _, _ in r41.instances(e41_text) if lib[c]['ff'])
    r.update(utilization_percent=res['params']['utilization_percent'], target_density=res['params']['target_density'],
             target_density_routability_max=att['target_density_routability_max'],
             target_density_routability_final=att['target_density_routability_final'],
             n_tap_cells=res['n_tap_cells'], tap_area_um2=res['tap_area_um2'],
             core_area_um2=res['core_area_um2'], die_area_um2=res['die_area_um2'], cell_area_um2=fin['cell_area_um2'],
             n_instances=fin['n_instances'], detailed_wirelength_um=res['detailed_wirelength_um'],
             global_route_wirelength_um=res['global_route_wirelength_um'], clock_latency_ns=res['clock_latency_ns'],
             clock_skew_ns=res['clock_skew_ns'], new_instances=groups, hold_buffers_on_input_nets=hold_in, removed_e41_buffers=removed,
             resized_e41_instances=resized,
             origin=res['origin'], versions={'pnr': res['versions']}, stages=res['stages'], pnr_seconds=res['seconds'],
             n_flipflops=ff_e41, async_pins=apins, peak_rss_mb={'pnr': r['attempts'][-1]['peak_rss_mb']})
    r['utilization_final'] = (fin['cell_area_um2'] + res['tap_area_um2']) / res['core_area_um2']
    r['tt'] = corner(fin, F['clock_period_ns'])
    r['tt_global_route_estimate'] = corner(gr, F['clock_period_ns'])
    r['class_coverage_ns'] = {s['tag']: coverage(s) for s in res['stages'] if 'classes' in s}
    for tag, t in ((s['tag'], s) for s in res['stages'] if 'classes' in s):
        if not coverage_ok(t):
            r['problems'].append(f'{tag}: the path classes do not reproduce the worst setup and hold slack (differences {coverage(t)} ns)')
    n_nets, sp, cap_pf = spef_check(os.path.join(work, 'design.spef'))
    r['spef_nets'], r['spef_wire_cap_pf'] = n_nets, cap_pf
    r['spef_cap_ff_per_um'] = 1000.0 * cap_pf / res['detailed_wirelength_um'] if res['detailed_wirelength_um'] else None
    if sp:
        r['problems'].append(f'design.spef is not self-consistent ({len(sp)} problems, first: {sp[:3]})')
    lo, hi = CAP_FF_PER_UM
    if r['spef_cap_ff_per_um'] is None or not lo <= r['spef_cap_ff_per_um'] <= hi:
        r['problems'].append(f"extracted wire capacitance {r['spef_cap_ff_per_um']} fF per routed um outside {lo}-{hi} (implausible extraction)")
    cells = rs.netlist_cells(pnr_text)
    if any(c not in lib for c in cells):
        r['problems'].append('cells not in the liberty: ' + ', '.join(c for c in cells if c not in lib))
    else:
        s = sum(lib[c]['area'] * n for c, n in cells.items())
        if abs(s - fin['cell_area_um2']) > 0.5:
            r['problems'].append(f'liberty area sum of netlist_pnr.v {s:.3f} differs from the design area {fin["cell_area_um2"]:.3f} um2')
        if any(lib[c]['latch'] for c in cells):
            r['problems'].append('latch cells in netlist_pnr.v')
    if any(c in dont_use for c in cells):
        r['problems'].append('dont_use cells in netlist_pnr.v')
    if all(c in lib for c in cells):
        a41 = sum(lib[c]['area'] * k for c, k in rs.netlist_cells(e41_text).items())
        acc = sum(g['area_um2'] for g in groups.values()) + resized['area_change_um2'] - removed['area_um2']
        r['area_accounting_um2'] = dict(e41=a41, e43=s, new=sum(g['area_um2'] for g in groups.values()),
                                        resized=resized['area_change_um2'], removed=removed['area_um2'])
        if abs((s - a41) - acc) > 0.5:
            r['problems'].append(f'area accounting: post-layout minus E4.1 {s - a41:.3f} um2, new + resized - removed {acc:.3f} um2')
    if missing:
        r['problems'].append(f'{len(missing)} E4.1 instances other than buffers missing from the post-layout netlist (first: {missing[:3]})')
    for tag, g in (('after clock tree synthesis', res['regs_after_cts']), ('final', res['regs_final'])):
        if not (g['all'] == g['rise'] == ff_e41 and g['fall'] == 0):
            r['problems'].append(f'clock network {tag}: registers {g}, E4.1 flip-flops {ff_e41} (all must be on the rising clk edge)')
    if e41_run is not None:
        if abs(net0['cell_area_um2'] - e41_run['area_um2']) > 0.5:
            r['problems'].append(f"netlist stage area {net0['cell_area_um2']:.3f} differs from E4.1 {e41_run['area_um2']:.3f} um2")
        if abs(net0['worst_setup_slack_ns'] - e41_run['worst_slack_ns']) > 1e-3:
            r['problems'].append(f"netlist stage slack {net0['worst_setup_slack_ns']:.4f} differs from E4.1 {e41_run['worst_slack_ns']:.4f} ns")
    if r['tt']['classes'].get('reg2reg_max') is None:
        r['problems'].append('tt: no register-to-register path')
    r['session_seconds'] = {'pnr': r['attempts'][-1]['seconds']}
    t0 = time.time()
    tt2, pr, tt2_warns, rss = sta_session(work, pdk, orpy, rs.LIB, F['clock_period_ns'], 'design.spef', 'tt_spef', F['timeouts_s']['sta'], apins)
    r['session_seconds']['tt_spef'] = round(time.time() - t0, 1)
    r['tt_spef_warnings'] = tt2_warns
    r['problems'] += pr
    r['tool_failure'] |= bool(pr)
    r['peak_rss_mb']['tt_spef'] = rss
    if tt2:
        r['versions']['tt_spef'] = tt2['versions']
        d_s = abs(tt2['worst_setup_slack_ns'] - fin['worst_setup_slack_ns'])
        d_h = abs(tt2['worst_hold_slack_ns'] - fin['worst_hold_slack_ns'])
        r['spef_round_trip_ps'] = dict(setup=d_s * 1e3, hold=d_h * 1e3)
        if d_s > 1e-3 or d_h > 1e-3:
            r['problems'].append(f'tt from the SPEF in a new session differs from the session by {d_s * 1e3:.2f} / {d_h * 1e3:.2f} ps (setup / hold)')
        if not coverage_ok(tt2):
            r['problems'].append(f'tt_spef: the path classes do not reproduce the worst setup and hold slack ({coverage(tt2)} ns)')
    t0 = time.time()
    ss, pr, ss_warns, rss = sta_session(work, pdk, orpy, rs.LIB_SS, F['clock_period_ns'], 'design.spef', 'ss', F['timeouts_s']['sta'], apins)
    r['session_seconds']['ss'] = round(time.time() - t0, 1)
    r['problems'] += pr
    r['tool_failure'] |= bool(pr)
    r['peak_rss_mb']['ss'] = rss
    r['ss_warnings'] = ss_warns
    r['ss'] = None
    if ss:
        r['versions']['ss'] = ss['versions']
        r['ss'] = corner(ss, F['clock_period_ns'])
        if ss['classes'].get('reg2reg_max') is None:
            r['problems'].append('ss: no register-to-register path')
        if not coverage_ok(ss):
            r['problems'].append(f'ss: the path classes do not reproduce the worst setup and hold slack ({coverage(ss)} ns)')
    eq = r41.equiv_check(work, pdk, yosys, 'netlist_e41.v', 'netlist_pnr.v', 'equiv.log', F['timeouts_s']['equivalence'])
    r['equivalence'] = eq
    r['session_seconds']['equivalence'] = eq['seconds']
    if equiv_tool_failure(eq):
        r['tool_failure'] = True
        r['problems'].append(f"tool failure: equivalence run exit {eq['exit_code']} (None = timeout) without a usable status: " + eq['note'][-200:])
    elif not eq['proven']:
        r['problems'].append('equivalence with the E4.1 netlist not proven: ' + eq['note'][-200:])
    pw, pp = {}, []
    for sc in SCENARIOS:
        pw[sc], p2 = r41.power_parse(res['power_raw'][sc], F['clock_period_ns'])
        pp += [f'{sc}: {x}' for x in p2]
    if not pp:
        tot = {sc: pw[sc]['groups_w']['total'] for sc in SCENARIOS}
        if tot['clock_only']['total'] > min(tot['idle_scan']['total'], tot['active']['total']) * 1.01:
            pp.append('clock_only power more than 1 % above idle_scan or active power')
        if abs(tot['active']['leakage'] - tot['clock_only']['leakage']) > 0.01 * tot['active']['leakage']:
            pp.append('leakage of active and clock_only differs by more than 1 %')
    caps = clock_pin_caps(lib_text)
    vdd = float(re.search(r'nom_voltage\s*:\s*([\d.]+)', lib_text).group(1))
    ffs = [c for c, _, _ in r41.instances(e41_text) if lib[c]['ff']]
    if any(c not in caps for c in ffs):
        pp.append('clock pin capacitance not found for a flip-flop cell')
    r['flipflop_clock_pin_energy_pj'] = sum(caps.get(c, 0.0) for c in ffs) * vdd * vdd   # pF x V^2 = pJ per clock cycle
    r['power'], r['power_problems'] = pw, pp
    r['impl_valid'] = not r['problems']
    r['power_valid'] = r['impl_valid'] and not pp
    return r


def compare(r, e41):
    """changes against the E4.1 run of the same configuration (report only)"""
    if not r.get('impl_valid'):
        return None
    c = dict(cell_area_ratio=r['cell_area_um2'] / e41['area_um2'], tt_f_max_e41_mhz=e41['f_max_mhz'],
             tt_f_max_e43_mhz=r['tt']['f_max_mhz'], tt_reg2reg_f_max_e43_mhz=r['tt']['reg2reg_f_max_mhz'],
             ss_f_max_e41_mhz=e41['ss']['f_max_mhz'], ss_f_max_e43_mhz=(r['ss'] or {}).get('f_max_mhz'))
    if r.get('power_valid') and e41.get('power'):
        ck = r['flipflop_clock_pin_energy_pj']
        c['energy_per_cycle_ratio'] = {sc: r['power'][sc]['energy_per_cycle_pj'] / e41['power'][sc]['energy_per_cycle_pj'] for sc in SCENARIOS}
        c['energy_per_cycle_ratio_same_accounting'] = {
            sc: (r['power'][sc]['energy_per_cycle_pj'] - ck) / e41['power'][sc]['energy_per_cycle_pj'] for sc in SCENARIOS}
        c['leakage_ratio'] = r['power']['active']['leakage_nw'] / e41['power']['active']['leakage_nw']
    return c


def reporting(cfg42, cfg4, runs, global_valid, e42=None):
    """The reporting rule of e43_config.json: sentences for the body (the abstract is not changed). e42: the E4.2 outcome
    (configurations valid and not valid with density 0.60 at every level), reported with E4.3 in every case."""
    by = {r['id']: r for r in runs}
    P = {c['id']: c['params']['P'] for c in cfg4['part_b']['configs']}
    b1, b2 = by.get('B1'), by.get('B2')
    out = dict(abstract='unchanged ([A] from E4.1, pre-layout)')
    if e42 is not None:
        out['e42'] = dict(e42, first_level_repeated={r['id']: (r.get('e42_first_level') or {}).get('same') for r in runs})
    if not (global_valid and all(x and x.get('impl_valid') for x in (b1, b2))):
        out.update(uses='E4.1 only', timing='E4.3 is not usable (B1 or B2 not implementation-valid, or the global checks failed): '
                   'the body keeps the E4.1 pre-layout statement and reports the E4.3 and E4.2 attempts')
        return out
    q = 'after detailed routing and parasitic extraction (sky130 tt; zero input and output delays at the clock port)'
    t1, t2 = b1['tt'], b2['tt']
    check = {'max': 'setup', 'min': 'hold'}
    check_async = {'max': 'recovery', 'min': 'removal'}

    def worst_check():
        """the most negative check over the path classes of B1 and B2: (slack, class, check, id)"""
        c = [(v, k.rsplit('_', 1)[0], (check_async if k.startswith('async') else check)[k.rsplit('_', 1)[1]], b['id'])
             for b, t in ((b1, t1), (b2, t2)) for k, v in t['classes'].items() if v is not None]
        return min(c)

    def mhz(x):
        return f'{x:.1f}' if x is not None else 'n/a'
    if all(t['setup_met'] and t['hold_met'] for t in (t1, t2)):
        out['timing'] = f'timing met at 100 MHz at the typical corner {q}'
    elif all(t['reg2reg_met'] for t in (t1, t2)):
        w = worst_check()
        out['timing'] = (f'register-to-register timing met at 100 MHz at the typical corner {q}; on all paths the worst check is '
                         f'the {w[2]} check of the {w[1]} class in {w[3]} ({w[0]:.3f} ns), which depends on the input and output delay convention')
    elif all(t['classes']['reg2reg_max'] is not None and t['classes']['reg2reg_max'] >= 0 for t in (t1, t2)):
        fails = []
        for b, t in ((b1, t1), (b2, t2)):
            if t['classes']['reg2reg_min'] is None or t['classes']['reg2reg_min'] < 0:
                fails.append(f"register-to-register hold is violated in {b['id']} (worst {t['classes']['reg2reg_min'] * 1e3:.1f} ps)"
                             if t['classes']['reg2reg_min'] is not None else f"{b['id']} has no register-to-register hold check")
            if not t['drv_ok']:
                dv = t['drv_violations']
                fails.append(f"{b['id']} has max slew, max capacitance or max fanout violations ({dv['max_slew']} max-slew, "
                             f"{dv['max_capacitance']} max-capacitance, {dv['max_fanout']} max-fanout)")
        w = worst_check()
        out['timing'] = (f'register-to-register setup met at 100 MHz at the typical corner {q}, but ' + '; '.join(fails) +
                         (f'; on all paths the worst check is the {w[2]} check of the {w[1]} class in {w[3]} ({w[0]:.3f} ns)' if w[0] < 0 else ''))
    else:
        out['timing'] = (f"not met at 100 MHz {q}: register-to-register f_max {mhz(t1['reg2reg_f_max_mhz'])} MHz (B1) and "
                         f"{mhz(t2['reg2reg_f_max_mhz'])} MHz (B2); all paths {mhz(t1['f_max_mhz'])} and {mhz(t2['f_max_mhz'])} MHz")
    dl = P['B2'] - P['B1']
    out['cell_area_one_lane_um2'] = b1['cell_area_um2']
    out['cell_area_per_additional_lane_um2'] = (b2['cell_area_um2'] - b1['cell_area_um2']) / dl
    out['utilization_used'] = {b1['id']: b1['utilization_percent'], b2['id']: b2['utilization_percent']}
    out['target_density_used'] = {b1['id']: b1['target_density'], b2['id']: b2['target_density']}
    out['core_area_note'] = ('core area is set by the chosen initial utilization and target density (by construction); cell area and final utilization '
                             'are the layout outcomes')
    out['met_after_layout'] = sorted(r['id'] for r in runs if r.get('impl_valid') and r['tt']['setup_met'] and r['tt']['hold_met'])
    out['reg2reg_met_after_layout'] = sorted(r['id'] for r in runs if r.get('impl_valid') and r['tt']['reg2reg_met'])
    out['f_max_mhz'] = {r['id']: dict(all_paths=r['tt']['f_max_mhz'], reg2reg=r['tt']['reg2reg_f_max_mhz'])
                        for r in runs if r.get('impl_valid')}
    out['not_valid'] = sorted(r['id'] for r in runs if not r.get('impl_valid'))
    out['not_valid_class'] = {r['id']: failure_class(r) for r in runs if not r.get('impl_valid')}
    e5 = {}
    for b in (b1, b2):
        c = b.get('compare') or {}
        if 'energy_per_cycle_ratio' in c:
            e5[b['id']] = dict(M1_idle_scan=c['energy_per_cycle_ratio']['idle_scan'], M2_leakage=c.get('leakage_ratio'),
                               calibration={sc: c['energy_per_cycle_ratio'][sc] for sc in SCENARIOS},
                               same_accounting=c.get('energy_per_cycle_ratio_same_accounting'))
    out['e5_ratios_post_layout_to_e41'] = e5
    out['e5_note'] = 'E5 is not rerun; its thresholds were computed from the E4.1 (pre-layout) energies'
    return out


def failure_class(r):
    """the failure class of an invalid configuration for the body: ladder kind, tool failure, or the first problem"""
    if r.get('tool_failure'):
        p = [x for x in r.get('problems') or [] if x.startswith(('tool failure', 'exception'))] or r.get('problems') or ['?']
        return 'tool failure: ' + p[0][:160]
    att = r.get('attempts') or []
    if att and all(x.get('failure') for x in att):
        return 'no level of the ladder completed: ' + ', '.join(f"{x['utilization_percent']} %/{x['target_density']:.2f} {x['failure']['kind']}"
                                                               for x in att)
    return (r.get('problems') or ['?'])[0][:160]


def fmt_ladder(r):
    """the attempts of the ladder: utilization %/target density and the outcome"""
    return '; '.join(f"{x['utilization_percent']} %/{x['target_density']:.2f} " +
                     ('accepted' if x['accepted'] else f"{x['failure']['kind']} ({x['failure'].get('detail')})")
                     for x in r.get('attempts') or []) or 'no attempt'


def fmt_run(r):
    if not r.get('impl_valid'):
        return (f"{r['id']}: NOT VALID{' (tool failure)' if r.get('tool_failure') else ''}: {r['problems'][:3]} | "
                f"ladder: {fmt_ladder(r)}")
    tt, ss = r['tt'], r['ss'] or {}
    ng = ', '.join(f"{k} {v['n']} ({v['area_um2']:.0f} um2)" for k, v in sorted(r['new_instances'].items()))
    lat = r['clock_latency_ns'] or [float('nan')] * 2
    rm, rf = r.get('target_density_routability_max'), r.get('target_density_routability_final')
    s = (f"{r['id']}: utilization {r['utilization_percent']} % at target density {r['target_density']:.2f}"
         f"{f' (routability-driven placement set up to {rm:.4f}, ended at {rf:.4f})' if rm is not None and rf is not None else ''} "
         f"(final utilization {100 * r['utilization_final']:.1f} %), cells {r['cell_area_um2']:.1f} um2 "
         f"+ {r['n_tap_cells']} tap cells {r['tap_area_um2']:.1f} um2, core {r['core_area_um2']:.0f} um2; new: {ng}; hold buffers on input nets "
         f"{r['hold_buffers_on_input_nets']}; E4.1 buffers removed {r['removed_e41_buffers']['n']} ({r['removed_e41_buffers']['area_um2']:.0f} um2); "
         f"routed wire {r['detailed_wirelength_um']:.0f} um; clock latency {lat[0]:.3f}-{lat[1]:.3f} ns, skew {r['clock_skew_ns'] if r['clock_skew_ns'] is not None else float('nan'):.3f} ns; "
         f"layout {r['pnr_seconds']:.0f} s, peak memory {r['peak_rss_mb']['pnr']:.0f} MB | tt: setup {tt['worst_setup_slack_ns']:.3f} ns "
         f"(reg2reg {tt['classes']['reg2reg_max']:.3f}), hold {tt['worst_hold_slack_ns']:.3f} ns, f_max {tt['f_max_mhz']:.1f} MHz "
         f"(reg2reg {tt['reg2reg_f_max_mhz']:.1f}), violations {tt['drv_violations']} ({'met' if tt['setup_met'] and tt['hold_met'] else 'NOT met'})"
         f" | ss: f_max {ss.get('f_max_mhz') or float('nan'):.1f} MHz | equivalence {'proven' if r['equivalence']['proven'] else 'NOT proven'}")
    s += f' | ladder: {fmt_ladder(r)}'
    if r.get('power_valid'):
        s += ' | energy per cycle (pJ) ' + ', '.join(f"{sc} {r['power'][sc]['energy_per_cycle_pj']:.2f}" for sc in SCENARIOS)
    c = r.get('compare')
    if c:
        s += f" | vs E4.1: cells x{c['cell_area_ratio']:.3f}, tt f_max {c['tt_f_max_e41_mhz']:.1f} -> {c['tt_f_max_e43_mhz']:.1f} MHz"
        if 'energy_per_cycle_ratio' in c:
            s += ', energy per cycle x ' + ', '.join(f'{sc} {v:.2f}' for sc, v in c['energy_per_cycle_ratio'].items())
    return s


def toy(a, cfg4, cfg41, cfg42, yv, binaries, e41):
    """Code self-test on the toy netlist of the E4.1 self-test and constructed cases (not a result)."""
    B, F, T = cfg4['part_b'], cfg42['flow'], cfg42['toy_selftest']
    rc = cfg41['flow']['wire_rc']['commands']
    src = os.path.join(HERE, 'work_e41_toy', 'toy_10ns', 'netlist.v')
    base = os.path.join(HERE, 'work_e43_toy')
    if os.path.isdir(base):
        shutil.rmtree(base)
    os.makedirs(base)
    ng, du = T['params']['N_G'], B['dont_use_cells']
    lib_text = open(os.path.join(a.pdk, rs.LIB)).read()
    lib, bufs = rs.liberty_cells(lib_text), buffer_cells(lib_text)
    print(f"toy netlist {src} (E4.1 code self-test output, not a result), SHA-256 (LF) {ep.sha256_lf(src)}")
    print(f"liberty: {len(bufs)} buffer cells; asynchronous set/reset pins {sorted(async_pins(lib_text))}", flush=True)

    def run(tag, net=src, FF=None, **kw):
        return run_config(tag, net, os.path.join(base, tag), a.pdk, a.yosys, a.openroad_python, FF or F, du, rc, ng, **kw)
    # the E4.1 record of the toy netlist (E4.1 self-test outputs): liberty-area sum and the tt slack of its STA session,
    # so that test (1) also runs the netlist-stage consistency check of the real runs
    js41 = json.loads(re.search(r'STA_JSON (.*)', open(os.path.join(os.path.dirname(src), 'sta_tt.log')).read()).group(1))
    e41_toy = dict(area_um2=sum(lib[c]['area'] * n for c, n in rs.netlist_cells(open(src).read()).items()),
                   worst_slack_ns=js41['worst_slack_ns'])
    r1 = run('toy', e41_run=e41_toy)
    L0 = F['pnr']['ladder'][0]
    d1 = (r1['attempts'] or [{}])[-1].get('target_density_logged')
    t1 = bool(r1['impl_valid'] and r1['power_valid'] and r1['spef_round_trip_ps']['setup'] <= 1 and r1['spef_round_trip_ps']['hold'] <= 1
              and 'unrecorded' not in r1['new_instances'] and r1['utilization_percent'] == L0['utilization_percent']
              and d1 == [float(L0['target_density'])] * 2)
    n0 = r1['stages'][0] if r1.get('stages') else {}
    print(f"(1) full flow at 10 ns at the first ladder level {L0['utilization_percent']} %/{L0['target_density']:.2f} (placement log: target "
          f"density {d1}; netlist stage = E4.1 toy record; path classes reproduce the worst slacks; detailed routing; extraction; "
          f"SPEF self-consistent, round trip <= 1 ps; equivalence; clock network; every new instance with the step that created it): {t1} | "
          f"netlist stage: area {n0.get('cell_area_um2', float('nan')):.3f} um2, slack {n0.get('worst_setup_slack_ns', float('nan')):.6f} ns "
          f"(E4.1 toy: {e41_toy['area_um2']:.3f} um2, {e41_toy['worst_slack_ns']:.6f} ns) | tt classes after extraction "
          f"{(r1.get('tt') or {}).get('classes')} | {fmt_run(r1)}", flush=True)
    r2 = run('toy_again')
    keys = ('utilization_percent', 'target_density', 'target_density_routability_max', 'cell_area_um2', 'n_instances', 'core_area_um2', 'detailed_wirelength_um', 'new_instances', 'tt', 'ss',
            'tt_global_route_estimate', 'removed_e41_buffers', 'hold_buffers_on_input_nets', 'origin', 'spef_round_trip_ps', 'spef_nets')

    def shas(tag):
        return [file_sha(os.path.join(base, tag, f), '*DATE' if f.endswith('.spef') else None)
                for f in ('netlist_pnr.v', 'design.def', 'design.spef')]
    t2 = bool(r1['impl_valid'] and r2['impl_valid'] and all(r1.get(k) == r2.get(k) for k in keys) and all(
        r1['power'][sc]['groups_w'] == r2['power'][sc]['groups_w'] for sc in SCENARIOS) and shas('toy') == shas('toy_again'))
    print(f"(2) the same run again gives identical numbers (tt, ss, global-route estimate, groups, power) and identical netlist, DEF and "
          f"SPEF (SPEF without its *DATE line): {t2}", flush=True)
    r3 = run('toy_tight', FF=dict(F, clock_period_ns=T['tight_period_ns']))
    t3 = bool(r3['impl_valid'] and r3['tt']['worst_setup_slack_ns'] < 0 and not r3['tt']['setup_met'] and
              abs(r3['tt']['critical_path_ns'] - (T['tight_period_ns'] - r3['tt']['worst_setup_slack_ns'])) < 1e-9)
    # constructed: one E4.1 buffer and one E4.1 gate cut out of the toy netlist; only the gate may count as missing
    e41_text = open(src).read()
    ins = r41.instances(e41_text)
    b0 = next(i for c, i, _ in ins if c in bufs)
    g0 = next(i for c, i, _ in ins if c not in bufs and not lib[c]['ff'])
    parts, pos = [], 0
    for m in re.finditer(r'^\s*(sky130_fd_sc_hd__\w+)\s+(\S+)\s*\((.*?)\);', e41_text, re.M | re.S):
        if m.group(2) in (b0, g0):
            parts.append(e41_text[pos:m.start()])
            pos = m.end()
    _, _, rm, miss, _ = instance_groups(''.join(parts) + e41_text[pos:], e41_text, lib, set(), bufs, {})
    t3b = bool(rm['n'] == 1 and miss == [g0])
    s3 = (f"setup {r3['tt']['worst_setup_slack_ns']:.3f} ns, E4.1 buffers removed by the repair {r3['removed_e41_buffers']['n']}"
          if r3['impl_valid'] else f"NOT VALID: {r3['problems'][:2]}")
    print(f"(3) tight clock {T['tight_period_ns']} ns: negative setup slack reported, not met, critical path = period - slack: {t3} "
          f"({s3}); constructed removal of one buffer and one gate: only the gate is flagged: {t3b}", flush=True)
    t3 = t3 and t3b
    mut = os.path.join(base, 'toy_mutant.v')
    txt = open(src).read()
    m = re.search(r'sky130_fd_sc_hd__nand2_1(\s+\S+\s*\()', txt)
    open(mut, 'w').write(txt[:m.start()] + 'sky130_fd_sc_hd__nor2_1' + txt[m.start() + len('sky130_fd_sc_hd__nand2_1'):])
    r4 = run('toy_mutant', net=mut)
    shutil.copy(src, os.path.join(base, 'toy_mutant', 'netlist_e41_orig.v'))
    eq4 = r41.equiv_check(os.path.join(base, 'toy_mutant'), a.pdk, a.yosys, 'netlist_e41_orig.v', 'netlist_pnr.v', 'equiv_orig.log',
                          F['timeouts_s']['equivalence'])
    t4 = bool(r4['impl_valid'] and not eq4['proven'] and not equiv_tool_failure(eq4))
    print(f"(4) one gate changed (nand2 -> nor2): post-layout netlist NOT equivalent to the original toy netlist (a result, not a tool "
          f"failure): {t4}", flush=True)
    r5 = run('toy_ladder', ladder=T['ladder_test'])
    u2, d2 = T['ladder_test'][1]
    d5 = r5['attempts'][1]['target_density_logged'] if len(r5['attempts']) == 2 else None
    t5 = bool(r5['impl_valid'] and len(r5['attempts']) == 2 and r5['attempts'][0]['failure']['kind'] == 'utilization'
              and r5['utilization_percent'] == u2 and r5['target_density'] == d2 and d5 == [float(d2)] * 2)
    dcases = [((None, [0.5, 0.5], 0.5), True), ((None, [0.5, 0.50004], 0.5), True), (('utilization', [], 0.5), True),
              (('congestion', [0.5, 0.5], 0.5), True), (('tool', [0.7], 0.5), True), ((None, [0.5], 0.5), False),
              ((None, [], 0.5), False), ((None, [0.5, 0.5, 0.5], 0.5), False), (('congestion', [0.6, 0.6], 0.5), False),
              (('utilization', [0.6], 0.5), False), (('routing_violations', [0.5], 0.5), False), (('legalization', [0.5, 0.6], 0.5), False)]
    t5b = all((density_problem(*x) is None) == ok for x, ok in dcases)
    fl5 = fmt_ladder(r5)
    t5c = bool(fl5.startswith(f"{T['ladder_test'][0][0]} %/{T['ladder_test'][0][1]:.2f} utilization (GPL-030") and fl5.endswith(f'{u2} %/{d2:.2f} accepted'))
    print(f"(5) ladder {T['ladder_test']} (utilization %, target density): first rejected as a utilization failure, second used with its "
          f"own density (placement log: {d5}): {t5} ({r5['attempts'][0]['failure']}); {len(dcases)} constructed attempts (missing, "
          f"different, extra or single logged densities) classified as intended: {t5b}; ladder text '{fl5}': {t5c}", flush=True)
    t5 = t5 and t5b and t5c
    r6 = run('toy_congestion', ladder=[T['ladder_test'][1]], session=dict(routing_adjustment=T['congestion_adjustment']))
    t6 = bool(not r6['impl_valid'] and not r6['tool_failure'] and len(r6['attempts']) == 1 and
              r6['attempts'][0]['failure']['kind'] == 'congestion')
    k1 = classify_failure(5, '[ERROR GRT-0232] Routing congestion too high. Check the congestion heatmap in the GUI.')
    k2 = classify_failure(-6, 'repair\n[ERROR GRT-0232] Routing congestion too high. Check the congestion heatmap in the GUI.\n')
    t6b = k1 == k2 == ('congestion', 'GRT-0232')
    fc6 = failure_class(r6)
    t6b = t6b and fc6 == f"no level of the ladder completed: {T['ladder_test'][1][0]} %/{T['ladder_test'][1][1]:.2f} congestion"
    print(f"(6) forced congestion (routing adjustment {T['congestion_adjustment']}): classified as congestion, not a tool failure: {t6} "
          f"({r6['attempts'][0]['failure']}); constructed logs with the incremental-route error GRT-0232 (exit 5 and -6): congestion, and "
          f"the failure class '{fc6}': {t6b}",
          flush=True)
    t6 = t6 and t6b
    r7 = run('toy_crash', ladder=T['crash_ladder'], session=dict(tap_master='sky130_fd_sc_hd__no_such_cell'))
    t7a = bool(not r7['impl_valid'] and r7['tool_failure'] and len(r7['attempts']) == 1)
    # stubs for the openroad python: one runs the layout session and hangs in the timing sessions, one only hangs
    stub_dir = os.path.join(base, 'stubs')
    os.makedirs(stub_dir)
    stub_sta, stub_hang = os.path.join(stub_dir, 'python_slow_sta.sh'), os.path.join(stub_dir, 'python_hang.sh')
    open(stub_sta, 'w').write('#!/bin/sh\nif [ "$1" = "sta_session.py" ]; then echo "stub: a timing session that does not finish"; '
                              f'sleep 60; exit 0; fi\nexec "{a.openroad_python}" "$@"\n')
    open(stub_hang, 'w').write('#!/bin/sh\necho "stub: partial output of a session that does not finish"\nsleep 60\n')
    for x in (stub_sta, stub_hang):
        os.chmod(x, 0o755)
    r7b = run_config('toy_sta_timeout', src, os.path.join(base, 'toy_sta_timeout'), a.pdk, a.yosys, stub_sta,
                     dict(F, timeouts_s=dict(F['timeouts_s'], sta=T['short_timeout_s'])), du, rc, ng)
    t7b = bool(not r7b['impl_valid'] and r7b['tool_failure'] and any('tt_spef session timed out' in x for x in r7b['problems'])
               and any('ss session timed out' in x for x in r7b['problems']))
    w7 = os.path.join(base, 'toy_pnr_timeout')
    os.makedirs(w7)
    shutil.copy(src, os.path.join(w7, 'netlist_e41.v'))
    _, f7, _, _ = pnr_attempt(w7, a.pdk, stub_hang, F['clock_period_ns'], du, rc, dict(F['pnr']['session'], utilization_percent=L0[
                              'utilization_percent'], target_density=L0['target_density'], async_pins=[]), [], T['short_timeout_s'],
                              os.path.join(w7, 'pnr_u50.log'))
    t7b = t7b and bool(f7 and f7['kind'] == 'tool' and f7['detail'] == 'timeout' and
                       'stub: partial output' in open(os.path.join(w7, 'pnr_u50.log')).read())
    eq7 = r41.equiv_check(os.path.join(base, 'toy'), a.pdk, a.yosys, 'netlist_e41.v', 'netlist_pnr.v', 'equiv_timeout.log', T['short_timeout_s'])
    t7c = bool(equiv_tool_failure(eq7) and not equiv_tool_failure(r1['equivalence']) and not equiv_tool_failure(eq4))
    # a layout session whose log states another density and then a congestion error: converted to a tool failure, the ladder stops
    stub_dens = os.path.join(stub_dir, 'python_other_density.sh')
    open(stub_dens, 'w').write('#!/bin/sh\n' + 'echo "[INFO GPL-0023] Placement target density:       0.7000"\n' * 2 +
                               'echo "[ERROR GRT-0116] Global routing finished with congestion. Check the congestion regions in the DRC Viewer."\n'
                               'exit 5\n')
    os.chmod(stub_dens, 0o755)
    r7d = run_config('toy_other_density', src, os.path.join(base, 'toy_other_density'), a.pdk, a.yosys, stub_dens, F, du, rc, ng,
                     ladder=T['crash_ladder'])
    f7d = (r7d['attempts'] or [{}])[0].get('failure') or {}
    t7d = bool(not r7d['impl_valid'] and r7d['tool_failure'] and len(r7d['attempts']) == 1 and f7d.get('kind') == 'tool'
               and 'differs from the level' in f7d.get('detail', '') and (f7d.get('before') or {}).get('kind') == 'congestion')
    print(f"(7) tool failures: unknown tap cell -> tool failure, the ladder does not move down: {t7a} ({r7['attempts'][0]['failure']}); "
          f"timing sessions (stub that hangs) limited to {T['short_timeout_s']} s -> tool failure, and a layout session that hangs -> "
          f"timeout, a tool failure, with its partial log kept: {t7b}; equivalence limited to {T['short_timeout_s']} s -> "
          f"tool failure (exit {eq7['exit_code']}), while proven and unproven statuses are results: {t7c}; a layout log with another "
          f"density (stub) -> tool failure, the ladder stops: {t7d} ({f7d.get('detail')})", flush=True)
    t7 = t7a and t7b and t7c and t7d
    w8 = os.path.join(base, 'toy_clock_mutant')
    os.makedirs(w8)
    txt = open(os.path.join(base, 'toy', 'netlist_pnr.v')).read()
    mm = re.search(r'(sky130_fd_sc_hd__dfrtp_\d\s+(\S+)\s*\(.*?\.CLK\(\s*)([^\s)]+)(\s*\))', txt, re.S)
    body = txt[:mm.start(3)] + 'e42_inv_clk' + txt[mm.end(3):]
    body = body.replace('endmodule', f' wire e42_inv_clk;\n sky130_fd_sc_hd__clkinv_1 e42_mutant_inv (.A({mm.group(3)}), .Y(e42_inv_clk));\nendmodule', 1)
    open(os.path.join(w8, 'netlist_pnr.v'), 'w').write(body)
    open(os.path.join(w8, 'regs.py'), 'w').write(REGS_PY)
    code, out = r41.run_to([a.openroad_python, 'regs.py', os.path.join(a.pdk, rs.TLEF), os.path.join(a.pdk, rs.MLEF),
                            os.path.join(a.pdk, rs.LIB), 'netlist_pnr.v', str(F['clock_period_ns'])], w8, F['timeouts_s']['sta'])
    js = re.search(r'REGS_JSON (.*)', out)
    g = json.loads(js.group(1)) if js else None
    ff = sum(1 for c, _, _ in r41.instances(open(src).read()) if lib[c]['ff'])
    shutil.copy(src, os.path.join(w8, 'netlist_e41.v'))
    eq8 = r41.equiv_check(w8, a.pdk, a.yosys, 'netlist_e41.v', 'netlist_pnr.v', 'equiv.log', F['timeouts_s']['equivalence'])
    t8 = bool(g is not None and not (g['all'] == g['rise'] == ff and g['fall'] == 0))
    print(f"(8) clock mutant (flip-flop {mm.group(2)} clocked through an inverter): register counts {g} against {ff} flip-flops "
          f"catch it: {t8} (the Yosys equivalence check alone: proven = {eq8['proven']})", flush=True)

    def rec(cid, util=50, drv=0, **cls):
        """a constructed record: the class values given, the all-path slacks their minimum, the flags from corner()"""
        c = dict(reg2reg_max=0.5, reg2reg_min=0.05, in2reg_max=0.6, in2reg_min=0.06, reg2out_max=0.7, reg2out_min=0.07,
                 in2out_max=0.8, in2out_min=0.08, async_max=0.9, async_min=0.09)
        c.update(cls)
        t = dict(worst_setup_slack_ns=min(v for k, v in c.items() if k.endswith('_max')), tns_ns=0.0,
                 worst_hold_slack_ns=min(v for k, v in c.items() if k.endswith('_min')),
                 drv_violations=dict(max_slew=drv, max_capacitance=0, max_fanout=0), classes=c)
        x = json.loads(json.dumps(dict(r1, impl_valid=True)))
        x.update(id=cid, utilization_percent=util, tt=corner(t, 10.0))
        return x
    cfg4_toy = dict(part_b=dict(configs=[dict(id='B1', params=dict(P=1)), dict(id='B2', params=dict(P=8))]))
    cases = {
        'all met': ([rec('B1'), rec('B2')], ['timing met at 100 MHz at the typical corner after detailed routing']),
        'reg2reg met, input hold not': ([rec('B1', in2reg_min=-0.02), rec('B2', in2reg_min=-0.03)],
                                        ['register-to-register timing met', 'the hold check of the in2reg class in B2 (-0.030 ns)']),
        'recovery not met': ([rec('B1', async_max=-0.1), rec('B2')],
                             ['register-to-register timing met', 'the recovery check of the async class in B1 (-0.100 ns)']),
        'reg2reg hold violated': ([rec('B1', reg2reg_min=-0.005), rec('B2')],
                                  ['register-to-register setup met', 'register-to-register hold is violated in B1 (worst -5.0 ps)',
                                   'the hold check of the reg2reg class in B1 (-0.005 ns)']),
        'design rule violated': ([rec('B1'), rec('B2', drv=3)],
                                 ['register-to-register setup met', 'B2 has max slew, max capacitance or max fanout violations']),
        'setup not met': ([rec('B1', reg2reg_max=-0.2), rec('B2', reg2reg_max=-0.3)],
                          ['not met at 100 MHz', 'register-to-register f_max 98.0 MHz (B1) and 97.1 MHz (B2)']),
        'B1 invalid': ([dict(rec('B1'), impl_valid=False), rec('B2')], ['not usable']),
    }
    t9 = True
    for name, (runs, want) in cases.items():
        rp = reporting(cfg42, cfg4_toy, runs, True)
        hit = all(w in rp['timing'] for w in want)
        t9 &= hit
        print(f"    reporting rule, case '{name}': {'ok' if hit else 'WRONG'}: {rp['timing']}", flush=True)
    rp = reporting(cfg42, cfg4_toy, [rec('B1', 50), rec('B2', 40)], True)
    t9 &= rp['utilization_used'] == {'B1': 50, 'B2': 40} and 'core_area_per_additional_lane_um2' not in rp
    # the E4.2 summary of the pinned E4.2 results (the known outcome: B5 routed at 40 %, the others congested at 50, 40 and 30 %)
    e42s = e42_summary(json.load(open(E42_JSON, encoding='utf-8')), 0.6)
    want42 = ('E4.2 placed every ladder level at the ORFS default density 0.60: B5 routed at 40 %; B1, B2, B3, B4, B6 did not '
              '(congestion at every level); E4.3, decided by KID after this result, tied the density to the utilization; both are reported')
    rp = reporting(cfg42, cfg4_toy, [rec('B1'), rec('B2')], True, e42=e42s)
    s42 = (rp.get('e42') or {}).get('sentence', '')
    t9e = bool(s42 == want42 and 'timing met at 100 MHz' in rp['timing'] and rp['e42']['records']['B5']['utilization_percent'] == 40
               and rp['target_density_used'] == {'B1': r1['target_density'], 'B2': r1['target_density']})
    rp2 = reporting(cfg42, cfg4_toy, [dict(rec('B1'), impl_valid=False), rec('B2')], True, e42=e42s)
    t9e &= bool('E4.3 is not usable' in rp2['timing'] and 'E4.3 and E4.2 attempts' in rp2['timing'] and
                (rp2.get('e42') or {}).get('sentence') == want42)
    e42x = dict(implementation_valid={'B1': False, 'B2': False}, runs=[
        dict(id='B1', attempts=[dict(utilization_percent=50, failure=dict(kind='congestion')),
                                dict(utilization_percent=40, failure=dict(kind='legalization'))]),
        dict(id='B2', attempts=[], problems=['exception: constructed'])])
    sx = e42_summary(e42x, 0.6)['sentence']
    t9e &= bool('no configuration routed; B1, B2 did not (B1: 50 % congestion, 40 % legalization; B2: exception: constructed)' in sx)
    print(f"    E4.2 sentence from the pinned E4.2 results, with E4.3 valid and with B1 of E4.3 invalid, and from a constructed record: "
          f"{'ok' if t9e else 'WRONG'}: {s42} | {rp2['timing']} | {sx}", flush=True)
    t9 &= t9e
    print(f"(9) reporting rule on constructed records ({len(cases)} cases, flags derived from the slacks; utilizations reported, no "
          f"per-lane core area; the E4.2 sentence in both outcomes): {t9}", flush=True)
    txt = open(src).read()
    dn = re.search(r'sky130_fd_sc_hd__dfrtp_\d\s+\S+\s*\(.*?\.D\(\s*([^)]*?)\s*\)', txt, re.S).group(1)
    extra = ''.join(f' wire e42_sink_q{k};\n sky130_fd_sc_hd__dfrtp_1 e42_extra_ff{k} (.CLK(clk), .D({dn}), .RESET_B(rst_n), '
                    f'.Q(e42_sink_q{k}));\n' for k in range(T['extra_flipflops']))
    v10 = os.path.join(base, 'toy_sinks.v')
    open(v10, 'w').write(txt.replace('endmodule', extra + 'endmodule', 1))
    r10 = run('toy_sinks', net=v10)
    names10 = [i for _, i, _ in r41.instances(open(os.path.join(base, 'toy_sinks', 'netlist_pnr.v')).read())] if r10['impl_valid'] else []
    leaf = [i for i in names10 if i.startswith('clkbuf_leaf')]
    ck = [i for i in names10 if i.startswith('clkbuf_')]
    t10 = bool(r10['impl_valid'] and leaf and all(r10['origin'].get(i) == 'clock_tree' for i in ck))
    print(f"(10) clock tree with more than 200 sinks (toy + {T['extra_flipflops']} flip-flops = {r10.get('n_flipflops')} sinks): "
          f"{len(leaf)} leaf buffers; all {len(ck)} clkbuf_* instances recorded as clock-tree buffers: {t10} | "
          f"{fmt_run(r10) if r10['impl_valid'] else r10['problems'][:3]}", flush=True)
    g_ok = binary_checks(yv, binaries, e41, cfg4) + session_checks([r1], cfg4)
    g_b1 = binary_checks(yv, binaries.replace('.so:', '.so:0', 1), e41, cfg4)
    g_b2 = session_checks([dict(r1, versions={k: v for k, v in (r1.get('versions') or {}).items() if k != 'ss'})], cfg4)
    c11 = compare(r1, {x['id']: x for x in e41['runs']}['B1'])
    t11 = bool(not g_ok and g_b1 and g_b2 and c11 and set(c11.get('energy_per_cycle_ratio', {})) == set(SCENARIOS))
    print(f"(11) global checks: the E4.1 record and the toy sessions pass ({g_ok or 'no problem'}); a changed binary string and a missing "
          f"ss version record are caught ({len(g_b1)} and {len(g_b2)} problems); compare() runs on an E4.1 record (code path only): {t11}",
          flush=True)
    ok = all((t1, t2, t3, t4, t5, t6, t7, t8, t9, t10, t11))
    print('code self-test (toy, not a result): ' + ('PASS' if ok else 'FAIL'))
    return ok


def tool_binaries(orpy):
    """the SHA-256 of the openroadpy binaries and the yowasp-yosys pip version, composed exactly as E4.1 recorded them
    (run_synth_e41.py main: openroadpy_binaries)"""
    code, so = r41.run_to([orpy, '-c', 'import openroadpy, glob, os, hashlib; d = os.path.dirname(openroadpy.__file__); '
                           'print(" ".join(os.path.basename(f) + ":" + hashlib.sha256(open(f, "rb").read()).hexdigest() '
                           'for f in sorted(glob.glob(os.path.join(d, "*.so")))))'], ROOT, 600)
    code2, yp = r41.run_to([orpy, '-c', 'from importlib.metadata import version; print(version("yowasp-yosys"))'], ROOT, 600)
    return so.strip()[-400:] + ' | yowasp-yosys pip ' + (yp.strip()[-60:] if code2 == 0 else 'unknown')


def binary_checks(yv, binaries, e41, cfg4):
    """validity.global, part 1 (also a stop condition before the run): the Yosys version, the openroadpy binaries and
    the yowasp-yosys pip version equal the frozen ones and those recorded by E4.1"""
    T = cfg4['part_b']['tools']
    g = [] if yv == T['yosys'] else [f"Yosys version {yv} differs from the frozen {T['yosys']}"]
    if rs.yosys_version(e41.get('yosys') or '') != yv:
        g.append(f"Yosys version {yv} differs from the E4.1 record {e41.get('yosys')}")
    if binaries != e41.get('openroadpy_binaries'):
        g.append(f"openroadpy binaries and yowasp-yosys pip version [{binaries}] differ from those of E4.1 [{e41.get('openroadpy_binaries')}]")
    if not binaries.endswith(' | yowasp-yosys pip ' + T['yowasp_yosys_pip']):
        g.append(f"yowasp-yosys pip version in [{binaries}] differs from the frozen {T['yowasp_yosys_pip']}")
    return g


def session_checks(runs, cfg4):
    """validity.global, part 2: the tool versions reported by every session of every configuration"""
    T, g = cfg4['part_b']['tools'], []
    for r in runs:
        vs = r.get('versions', {})
        if r.get('impl_valid') and set(vs) != {'pnr', 'tt_spef', 'ss'}:
            g.append(f"{r['id']}: version records missing ({sorted(vs)})")
        for sess, v in vs.items():
            for k in ('opensta', 'openroad_version', 'openroad_git_describe', 'openroad_pip'):
                if v.get(k) != T[k]:
                    g.append(f"{r['id']} ({sess}): {k} {v.get(k)} differs from the frozen {T[k]}")
    if not any(r.get('versions') for r in runs):
        g.append('no session reported its tool versions')
    return g


def e42_summary(e42, density):
    """the E4.2 outcome for the reporting rule (results/E42_results.json, pinned; density: the E4.2 target density of every
    level): the configurations that routed, with the level and the main post-layout numbers, those that did not, with the
    failure of every attempt, and the sentence of reporting_rule.e42"""
    iv = e42['implementation_valid']
    runs = {r['id']: r for r in e42['runs']}
    s = dict(target_density=density, valid=sorted(k for k, v in iv.items() if v), not_valid=sorted(k for k, v in iv.items() if not v))
    s['failures'] = {k: [dict(utilization_percent=a['utilization_percent'], kind=a['failure']['kind'])
                         for a in runs[k].get('attempts') or [] if a.get('failure')] for k in s['not_valid']}
    s['records'] = {}
    for k in s['valid']:
        r, c = runs[k], runs[k].get('compare') or {}
        s['records'][k] = dict(utilization_percent=r['utilization_percent'], target_density=density, cell_area_ratio=c.get('cell_area_ratio'),
                               tt_f_max_mhz=r['tt']['f_max_mhz'], tt_reg2reg_f_max_mhz=r['tt']['reg2reg_f_max_mhz'],
                               tt_setup_met=r['tt']['setup_met'], tt_hold_met=r['tt']['hold_met'], drv_violations=r['tt']['drv_violations'],
                               ss_f_max_mhz=(r.get('ss') or {}).get('f_max_mhz'), energy_per_cycle_ratio=c.get('energy_per_cycle_ratio'))
    all_failed = all(runs[k].get('attempts') and all(a.get('failure') for a in runs[k]['attempts']) for k in s['not_valid'])
    kinds = {f['kind'] for k in s['not_valid'] for f in s['failures'][k]}
    if s['not_valid'] and all_failed and len(kinds) == 1:
        why = f'{kinds.pop()} at every level'
    else:
        why = '; '.join(f"{k}: " + (', '.join(f"{f['utilization_percent']} % {f['kind']}" for f in s['failures'][k]) if s['failures'][k]
                                    else (runs[k].get('problems') or ['not valid'])[0][:80]) for k in s['not_valid'])
    s['sentence'] = (f'E4.2 placed every ladder level at the ORFS default density {density:.2f}: ' +
                     ('; '.join(f"{k} routed at {s['records'][k]['utilization_percent']} %" for k in s['valid']) or 'no configuration routed') +
                     (f"; {', '.join(s['not_valid'])} did not ({why})" if s['not_valid'] else '') +
                     '; E4.3, decided by KID after this result, tied the density to the utilization; both are reported')
    return s


def first_level_repeat(r, r42, density42):
    """report only: whether the first ladder level of E4.3 (the E4.2 session at 50 %/0.60) repeated the first E4.2 attempt of
    the same configuration (level, outcome, failure with exit status, warning counts)"""
    a = (r.get('attempts') or [None])[0]
    b = ((r42 or {}).get('attempts') or [None])[0]
    if not a or not b:
        return None
    keys = ('utilization_percent', 'accepted', 'failure', 'warnings')
    return dict(same=bool(all(a.get(k) == b.get(k) for k in keys) and a['target_density'] == density42),
                e42={k: b.get(k) for k in keys[:3]}, e43={k: a.get(k) for k in keys[:3]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', required=True)
    ap.add_argument('--openroad_python', required=True)
    ap.add_argument('--pdk', required=True)
    ap.add_argument('--toy', action='store_true')
    ap.add_argument('--config_sha', default=None, help='canonical SHA-256 of the frozen e43_config.json (required except --toy)')
    ap.add_argument('--kid_confirmed', default=None, help="time of KID's confirmation of the E4.3 frozen plan (required except --toy)")
    a = ap.parse_args()
    if not a.toy and not a.kid_confirmed:
        sys.exit('E4.3 runs the real configurations only after KID has confirmed the E4.3 frozen plan: give --kid_confirmed')
    cfg42 = json.load(open(os.path.join(ROOT, 'e43_config.json'), encoding='utf-8'))      # the E4.3 plan (variable name kept)
    cfg_e42 = json.load(open(os.path.join(ROOT, 'e42_config.json'), encoding='utf-8'))
    cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h42, h41, h4 = rs.canonical_sha256(cfg42), rs.canonical_sha256(cfg41), rs.canonical_sha256(cfg4)
    h_e42 = rs.canonical_sha256(cfg_e42)
    print(f'e43_config.json SHA-256 (canonical) {h42} | e42_config.json {h_e42} | e41_config.json {h41} | e4_config.json {h4}' +
          (f' | KID confirmed the E4.3 frozen plan: {a.kid_confirmed}' if a.kid_confirmed else ''))
    B, F, D = cfg4['part_b'], cfg42['flow'], cfg42.get('depends_on', {})
    files = {f: rs.sha256(os.path.join(a.pdk, f)) for f in (rs.LIB, rs.TLEF, rs.MLEF, rs.LIB_SS)}
    ok_files = all(files[f] == B['pdk_sha256'][f] for f in files)
    rules_sha = rs.sha256(RULES) if os.path.exists(RULES) else None
    print('PDK files: ' + ', '.join(f'{f} {v[:16]}...' for f, v in files.items()) + (' (as frozen)' if ok_files else ' -- DIFFER FROM THE FROZEN PLAN'))
    print(f"OpenRCX rules {RULES}: SHA-256 {rules_sha} (frozen: {F['extraction']['rules_sha256']})")
    yv_lines = [x for x in rs.run([a.yosys, '-V'], ROOT)[1].splitlines() if x.startswith('Yosys ')]
    yv_full = yv_lines[-1] if yv_lines else 'unknown'   # yowasp prints "Preparing to run ..." before the version on first use
    yv = rs.yosys_version(yv_full) if yv_lines else 'unknown'
    binaries = tool_binaries(a.openroad_python)
    print(f'Yosys: {yv_full} -> {yv} (frozen: {B["tools"]["yosys"]}) | openroadpy binaries and yowasp-yosys pip: {binaries}')
    print('Qualifiers:', cfg42['qualifiers'])
    if not ok_files or rules_sha != F['extraction']['rules_sha256']:
        sys.exit('E4.3 does not run: PDK files or the OpenRCX rules file differ from the frozen plan')
    e41 = json.load(open(os.path.join(ROOT, 'results', 'E41_results.json'), encoding='utf-8'))
    if a.toy:
        sys.exit(0 if toy(a, cfg4, cfg41, cfg42, yv, binaries, e41) else 1)
    stop = []
    if a.config_sha != h42:
        stop.append(f'--config_sha {a.config_sha} is not the canonical SHA-256 of e43_config.json ({h42})')
    if os.path.realpath(os.path.join(ep.PROJ, 'e4_hw')) != os.path.realpath(ROOT):
        stop.append(f'the running tree {ROOT} is not the e4_hw folder of the project {ep.PROJ} (the pins would refer to other files)')
    try:
        mm4 = ep.mismatches(cfg4)
    except (OSError, ValueError) as e:
        mm4 = [f'unreadable ({e})']
    if mm4:
        stop.append('E4 pinned files changed or missing: ' + ', '.join(mm4))
    if h4 != D.get('e4_config_sha256'):
        stop.append('e4_config.json differs from the pinned one')
    if h41 != D.get('e41_config_sha256'):
        stop.append('e41_config.json differs from the pinned one')
    if h_e42 != D.get('e42_config_sha256'):
        stop.append('e42_config.json differs from the pinned one')
    pinned = dict(D.get('e41_outputs_sha256', {}), **D.get('e43_code_sha256_lf', {}), **D.get('e41_code_sha256_lf', {}),
                  **D.get('e42_outputs_sha256', {}), **D.get('e42_code_sha256_lf', {}))
    if not pinned:
        stop.append('no pins in e43_config.json (plan not frozen)')
    for f, v in pinned.items():
        path = os.path.join(ROOT, f[len('e4_hw/'):]) if f.startswith('e4_hw/') else os.path.join(ROOT, f)
        if not os.path.exists(path) or ep.sha256_lf(path) != v:
            stop.append(f'{f} differs from the pinned file')
    if ep.sha256_lf(os.path.abspath(__file__)) != D.get('e43_code_sha256_lf', {}).get('e4_hw/synth/run_pnr_e43.py'):
        stop.append(f'the running script {os.path.abspath(__file__)} differs from the pinned e4_hw/synth/run_pnr_e43.py')
    if not (e41.get('valid') and e41.get('config_sha256') == h41):
        stop.append('E4.1 results missing, invalid or made with another E4.1 plan')
    stop += binary_checks(yv, binaries, e41, cfg4)
    try:
        e42res = json.load(open(E42_JSON, encoding='utf-8'))
    except (OSError, ValueError) as e:
        e42res = {}
        stop.append(f'results/E42_results.json unreadable ({e})')
    if e42res and (e42res.get('config_sha256') != h_e42 or e42res.get('partial') is not False):
        stop.append('results/E42_results.json was not made with the pinned E4.2 plan or is partial')
    if os.path.exists(OUT_JSON) or os.path.isdir(WORK):
        stop.append(f'{os.path.relpath(OUT_JSON, ROOT)} or {os.path.relpath(WORK, ROOT)} exists already (nothing is overwritten; '
                    'a rerun under the v2 rule writes to versioned paths)')
    if stop:
        sys.exit('E4.3 does not run: ' + '; '.join(stop))
    e41runs = {r['id']: r for r in e41['runs']}
    e42runs = {r['id']: r for r in e42res['runs']}
    d42 = cfg_e42['flow']['pnr']['session']['target_density']
    rc = cfg41['flow']['wire_rc']['commands']
    out = dict(config_sha256=h42, e41_config_sha256=h41, e4_config_sha256=h4, e42_config_sha256=h_e42,
               e42_results_sha256_lf=ep.sha256_lf(E42_JSON), kid_confirmed=a.kid_confirmed, pdk_files=files,
               rules_sha256=rules_sha, yosys=yv_full, openroadpy_binaries=binaries, qualifiers=cfg42['qualifiers'], runs=[])
    for c in B['configs']:
        try:
            r = run_config(c['id'], os.path.join(HERE, 'work_e41', c['id'], 'netlist.v'), os.path.join(WORK, c['id']),
                           a.pdk, a.yosys, a.openroad_python, F, B['dont_use_cells'], rc, c['params']['N_G'], e41_run=e41runs[c['id']])
        except Exception:
            r = dict(id=c['id'], impl_valid=False, power_valid=False, tool_failure=True,
                     problems=['exception: ' + traceback.format_exc()[-800:]], power_problems=['not run'])
        r['role'] = c['role']
        try:
            r['e42_first_level'] = first_level_repeat(r, e42runs.get(c['id']), d42)
        except Exception:
            r['e42_first_level'] = None
        try:
            r['compare'] = compare(r, e41runs[c['id']])
        except Exception:
            r['compare'] = None
            r['tool_failure'] = True
            r['problems'].append('exception in compare: ' + traceback.format_exc()[-400:])
        out['runs'].append(r)
        out['partial'] = True
        json.dump(out, open(OUT_JSON, 'w', encoding='utf-8'), indent=1)     # after every configuration
        try:
            print(fmt_run(r), flush=True)
        except Exception:
            print(f"{c['id']}: record not printable: " + traceback.format_exc()[-300:], flush=True)
    out['partial'] = False
    try:
        gprob = binary_checks(yv, binaries, e41, cfg4) + session_checks(out['runs'], cfg4)
    except Exception:
        gprob = ['exception in the global checks: ' + traceback.format_exc()[-400:]]
    out['global_valid'] = not gprob
    out['global_problems'] = gprob
    out['implementation_valid'] = {r['id']: bool(r.get('impl_valid')) for r in out['runs']}
    out['power_valid'] = {r['id']: bool(r.get('power_valid')) for r in out['runs']}
    out['tool_failures'] = [r['id'] for r in out['runs'] if r.get('tool_failure')]
    out['valid'] = bool(out['global_valid'] and all(out['implementation_valid'].values()) and all(out['power_valid'].values()))
    try:
        out['reporting'] = reporting(cfg42, cfg4, out['runs'], out['global_valid'], e42=e42_summary(e42res, d42))
    except Exception:
        out['reporting'] = dict(abstract='unchanged ([A] from E4.1, pre-layout)', uses='E4.1 only',
                                timing='the reporting rule raised an exception: ' + traceback.format_exc()[-400:])
        out['valid'] = False
    json.dump(out, open(OUT_JSON, 'w', encoding='utf-8'), indent=1)
    Rp = out['reporting']
    lines = [f"E4.3 (post-layout: detailed routing and OpenRCX extraction; density follows the utilization) | e43_config.json SHA-256 {h42} | {cfg42['qualifiers']}",
             'global checks: ' + ('passed' if not gprob else 'FAILED: ' + '; '.join(gprob)),
             'implementation valid: ' + ', '.join(f'{k} {v}' for k, v in out['implementation_valid'].items()) +
             ' | power valid: ' + ', '.join(f'{k} {v}' for k, v in out['power_valid'].items()) +
             f" | tool failures: {out['tool_failures'] or 'none'}"]
    for r in out['runs']:
        try:
            lines.append(fmt_run(r) + f" | first level vs E4.2: {'same' if (r.get('e42_first_level') or {}).get('same') else 'DIFFERENT or n/a'}")
        except Exception:
            lines.append(f"{r['id']}: record not printable")
    lines.append(f"E4.2 (reported with E4.3): {(Rp.get('e42') or {}).get('sentence', 'not available')}")
    lines.append(f"reporting rule: abstract {Rp['abstract']}; body: {Rp['timing']}" +
                 (f"; cells {Rp['cell_area_one_lane_um2']:.1f} um2 for one lane plus {Rp['cell_area_per_additional_lane_um2']:.1f} um2 per "
                  f"additional lane after layout; met after layout: {Rp['met_after_layout']}; register-to-register met: "
                  f"{Rp['reg2reg_met_after_layout']}; not valid: {Rp['not_valid']}" if 'cell_area_one_lane_um2' in Rp else ''))
    open(OUT_TXT, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    print(f'written {os.path.relpath(OUT_JSON, ROOT)} and .txt')
    sys.exit(0 if out['valid'] else 1)


if __name__ == '__main__':
    main()
