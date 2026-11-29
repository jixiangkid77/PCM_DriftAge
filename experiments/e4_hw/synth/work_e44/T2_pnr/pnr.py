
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
