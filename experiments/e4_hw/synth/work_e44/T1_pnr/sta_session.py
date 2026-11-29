
import openroadpy as o, sys, json
tlef, mlef, lib, net, period, spef, async_pins = sys.argv[1:8]
ASYNC = async_pins.split(",")
tech = o.Tech(); d = o.Design(tech)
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
