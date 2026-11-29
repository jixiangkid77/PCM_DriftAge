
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
