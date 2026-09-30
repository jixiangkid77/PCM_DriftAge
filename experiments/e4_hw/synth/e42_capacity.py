"""E4.2 capacity check (not a result): a synthetic netlist made of N copies of the E4.1 toy netlist goes through the E4.2 flow
(run_config of run_pnr_e42.py) in synth/work_e42_capacity/, to measure the time and the peak memory of the layout and timing
sessions for a design of the size of B2 and B6 (E4.1: 15977 and 15101 instances; B1, B3-B5 are smaller). The equivalence run
checks in effect only copy 0, because the outputs of the other copies are internal and opt_clean removes their logic; the
equivalence limit therefore rests on the E4.1 equivalence times of the real netlists (flow.timeouts_rule). Copy 0 is the toy netlist unchanged; copies 1..N-1 have renamed
instances and nets, share the input ports, and leave their outputs as internal wires. No real configuration (B1-B6) is
placed or routed. The limits used here are larger than the frozen ones, so that the check measures instead of stopping.
With --period_ns 3.73 the netlist-stage slack of every copy is about -1 ns (the toy netlist has 5.271 ns at 10 ns), so the
setup repairs work as they will on the setup-critical configurations (E4.1: B6 at -1.168 ns, B1-B4 within 0.14 ns).

    python run_step.py --tag x13 synth/e42_capacity.py --copies 13 --period_ns 3.73 --yosys <yowasp-yosys> --openroad_python <venv python> --pdk <pdk>
"""
import argparse
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import run_pnr_e42 as P          # noqa: E402
import run_synth as rs           # noqa: E402


def replicate(txt, n):
    """the toy netlist with n - 1 renamed copies of its instances and nets added (inputs shared, outputs internal)"""
    decl = re.findall(r'^\s*(input|output|wire)\s+(\[[^\]]*\]\s*)?(\\\S+\s|\w+)\s*;', txt, re.M)
    inputs = {x.strip() for k, _, x in decl if k == 'input'}
    others = {x.strip(): (w or '') for k, w, x in decl if k != 'input'}
    insts = re.findall(r'^\s*(sky130_fd_sc_hd__\w+)\s+(\S+)\s*\((.*?)\);', txt, re.M | re.S)

    def ren(expr, k):
        e = expr.strip()
        m = re.match(r'\\(\S+)(\s*\[\d+\])?$', e) if e.startswith('\\') else re.match(r'([A-Za-z_]\w*)(\[\d+\])?$', e)
        base, idx = m.group(1), (m.group(2) or '').strip()
        if e.startswith('\\'):
            assert '\\' + base in others, e
            return f'\\c{k}_{base} {idx}'
        if base in inputs:
            return e
        assert base in others, e
        return f'c{k}_{base}{idx}'
    extra = []
    for k in range(1, n):
        extra += [f' wire {w}' + (f'\\c{k}_{x[1:]} ;' if x.startswith('\\') else f'c{k}_{x};') for x, w in others.items()]
        for cell, inst, body in insts:
            conns = re.sub(r'\.(\w+)\(\s*(.*?)\s*\)', lambda m: f'.{m.group(1)}({ren(m.group(2), k)})', body, flags=re.S)
            extra.append(f' {cell} {inst}c{k} ({conns});')
    return txt.replace('endmodule', '\n'.join(extra) + '\nendmodule', 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--copies', type=int, default=13)
    ap.add_argument('--period_ns', type=float, default=10.0, help='clock period; below 10 ns the copies need setup repair')
    ap.add_argument('--yosys', required=True)
    ap.add_argument('--openroad_python', required=True)
    ap.add_argument('--pdk', required=True)
    a = ap.parse_args()
    cfg42 = json.load(open(os.path.join(ROOT, 'e42_config.json'), encoding='utf-8'))
    cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    print(f'e42_config.json SHA-256 (canonical) {rs.canonical_sha256(cfg42)}; capacity check, not a result')
    base = os.path.join(HERE, 'work_e42_capacity')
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
    F = dict(cfg42['flow'], clock_period_ns=a.period_ns, timeouts_s=dict(pnr=86400, sta=14400, equivalence=28800))
    print(f'clock period {a.period_ns} ns (the plan: {cfg42["flow"]["clock_period_ns"]} ns)', flush=True)
    t = time.time()
    r = P.run_config(f'x{a.copies}', net, os.path.join(base, f'x{a.copies}'), a.pdk, a.yosys, a.openroad_python, F,
                     cfg4['part_b']['dont_use_cells'], cfg41['flow']['wire_rc']['commands'], cfg42['toy_selftest']['params']['N_G'])
    wall = time.time() - t
    st = [(s['tag'], s['seconds']) for s in r.get('stages', [])]
    print('attempts (utilization, accepted, failure, s, peak MB):',
          [(x['utilization_percent'], x['accepted'], x['failure'], x['seconds'], x['peak_rss_mb']) for x in r['attempts']])
    print('layout session, cumulative s at the end of each stage:', st)
    print(f"peak memory MB per session: {r.get('peak_rss_mb')} | equivalence s: {(r.get('equivalence') or {}).get('seconds')} | "
          f"total s: {wall:.0f}")
    print(f"valid {r['impl_valid']}, tool failure {r['tool_failure']}, problems {r['problems'][:5]}")
    print(P.fmt_run(r))
    json.dump(dict(copies=a.copies, period_ns=a.period_ns, instances=sum(cells.values()), wall_s=round(wall, 1), attempts=r['attempts'],
                   peak_rss_mb=r.get('peak_rss_mb'), stages_s=st, equivalence_s=(r.get('equivalence') or {}).get('seconds'),
                   impl_valid=r['impl_valid'], tool_failure=r['tool_failure'], problems=r['problems']),
              open(os.path.join(base, 'capacity.json'), 'w'), indent=1)
    print('capacity check (not a result): done')


if __name__ == '__main__':
    main()
