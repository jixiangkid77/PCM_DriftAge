"""E4.3 capacity check (not a result): the E4.2 capacity netlist (N copies of the E4.1 toy netlist, e42_capacity.replicate)
goes through the E4.3 flow (run_config of run_pnr_e43.py) at one level of the ladder only, by default the lowest one
(20 %/0.30, the largest core), in synth/work_e43_capacity/. It measures the time and the peak memory of the layout and
timing sessions and checks that the placement log states the level's target density. No real configuration (B1-B6) is
placed or routed. The limits used here are larger than the frozen ones, so that the check measures instead of stopping.
With --period_ns 3.73 every copy needs setup repair (see e42_capacity.py).

    python run_step.py --tag x13_u20 synth/e43_capacity.py --copies 13 --period_ns 3.73 --util 20 --density 0.30 --yosys <yowasp-yosys> --openroad_python <venv python> --pdk <pdk>
"""
import argparse
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import run_pnr_e43 as P          # noqa: E402
from e42_capacity import replicate          # noqa: E402
import run_synth as rs           # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--copies', type=int, default=13)
    ap.add_argument('--period_ns', type=float, default=10.0, help='clock period; below 10 ns the copies need setup repair')
    ap.add_argument('--util', type=int, default=None, help='utilization %% of the level (default: the lowest level of the plan)')
    ap.add_argument('--density', type=float, default=None, help='target density of the level (default: the lowest level of the plan)')
    ap.add_argument('--yosys', required=True)
    ap.add_argument('--openroad_python', required=True)
    ap.add_argument('--pdk', required=True)
    a = ap.parse_args()
    cfg43 = json.load(open(os.path.join(ROOT, 'e43_config.json'), encoding='utf-8'))
    cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    low = cfg43['flow']['pnr']['ladder'][-1]
    level = (a.util if a.util is not None else low['utilization_percent'], a.density if a.density is not None else low['target_density'])
    print(f'e43_config.json SHA-256 (canonical) {rs.canonical_sha256(cfg43)}; capacity check, not a result; level {level[0]} %/{level[1]:.2f} '
          f'(the lowest level of the plan: {low})')
    base = os.path.join(HERE, 'work_e43_capacity')
    if os.path.isdir(base):
        shutil.rmtree(base)
    os.makedirs(base)
    src = os.path.join(HERE, 'work_e41_toy', 'toy_10ns', 'netlist.v')
    net = os.path.join(base, f'toy_x{a.copies}.v')
    open(net, 'w').write(replicate(open(src).read(), a.copies))
    lib = rs.liberty_cells(open(os.path.join(a.pdk, rs.LIB)).read())
    cells = rs.netlist_cells(open(net).read())
    print(f'synthetic netlist: {a.copies} copies of the toy netlist, {sum(cells.values())} instances, '
          f'{sum(lib[c]["area"] * k for c, k in cells.items()):.0f} um2, {sum(k for c, k in cells.items() if lib[c]["ff"])} flip-flops',
          flush=True)
    F = dict(cfg43['flow'], clock_period_ns=a.period_ns, timeouts_s=dict(pnr=86400, sta=14400, equivalence=28800))
    print(f'clock period {a.period_ns} ns (the plan: {cfg43["flow"]["clock_period_ns"]} ns)', flush=True)
    t = time.time()
    r = P.run_config(f'x{a.copies}_u{level[0]}', net, os.path.join(base, f'x{a.copies}_u{level[0]}'), a.pdk, a.yosys, a.openroad_python, F,
                     cfg4['part_b']['dont_use_cells'], cfg41['flow']['wire_rc']['commands'], cfg43['toy_selftest']['params']['N_G'],
                     ladder=[level])
    wall = time.time() - t
    st = [(s['tag'], s['seconds']) for s in r.get('stages', [])]
    print('attempts (utilization, target density, logged density, raised by routability, accepted, failure, s, peak MB):',
          [(x['utilization_percent'], x['target_density'], x['target_density_logged'], x['target_density_routability_max'],
            x['accepted'], x['failure'], x['seconds'], x['peak_rss_mb']) for x in r['attempts']])
    print('layout session, cumulative s at the end of each stage:', st)
    print(f"session seconds: {r.get('session_seconds')} | peak memory MB per session: {r.get('peak_rss_mb')} | total s: {wall:.0f}")
    print(f"valid {r['impl_valid']}, tool failure {r['tool_failure']}, problems {r['problems'][:5]}")
    print(P.fmt_run(r))
    json.dump(dict(copies=a.copies, period_ns=a.period_ns, level=level, instances=sum(cells.values()), wall_s=round(wall, 1),
                   attempts=r['attempts'], session_seconds=r.get('session_seconds'), peak_rss_mb=r.get('peak_rss_mb'), stages_s=st,
                   impl_valid=r['impl_valid'], tool_failure=r['tool_failure'], problems=r['problems']),
              open(os.path.join(base, 'capacity.json'), 'w'), indent=1)
    print('capacity check (not a result): done')


if __name__ == '__main__':
    main()
