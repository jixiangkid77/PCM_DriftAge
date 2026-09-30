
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
