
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
