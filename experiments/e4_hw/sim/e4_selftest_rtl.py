"""E4 code self-test of the RTL with FAKE data only (no real features, no real design configuration is synthesized).

Checks
 1. rtl/swr_lut.v equals what sim/gen_swr_lut.py generates from e4_config.json (log clock r = 6/5, 60 s, 86 entries),
    and swr_golden.lut_thresholds equals an independent decimal computation of round(60 s * 1.2^m), half up.
 2. The golden model against the exact rational specification (Python only): divide_gain = min(floor(ref * 2^F / now
    + 1/2), 2^(I_G+F) - 1) (all ones for now = 0); apply_gain = floor(score * gain / 2^F + 1/2), and every result fits
    in W_S + I_G signed bits.
 3. rtl/swr_div.v against swr_golden.divide_gain: random and edge vectors (zero divisor, overflow, rounding ties)
    for every candidate gain width of Part A.
 4. rtl/swr_lane.v against swr_golden.apply_gain: every score value x sampled gains (edges included), several widths.
 5. rtl/swr_unit.v against swr_golden.Unit (tb/tb_swr_unit.v): programming events for every group (n = N_G sessions),
    log-clock calibrations, reference reads, saturation, zero read-outs, long time jumps past the end of the clock
    table, 0..2 idle cycles before and between read-out beats, inference through P lanes; bit-exact logs.
 6. Programming during a calibration (tb/tb_swr_abort.v, self-checking): aborts before the first beat, in the middle
    of the stream, at the last beat, in the first cycle of the division, in its middle and in the cycle of its result;
    an abort of a reference read; another group programmed during a read and during a division; a second programming
    while the aborted stream is drained; aborts of the first of several back-to-back reads after a long stop. After
    every abort the group holds the new session (m = 0, ref = 0, gain = 1, new programming time and first column),
    the discarded division result is not written, and all later calibrations and outputs equal the golden model.
 7. The test of 6 has power: 7 deliberately broken copies of rtl/swr_unit.v (no abort during the read-out or during the
    division, no wait for the divider, no drain of the stream, abort on any programming, drain flag always set,
    division result before the abort) must each fail it.
 8. Synthesizability (Yosys, sky130 cell library) of a TOY configuration with a toy clock table
    (N_G = 2, C_MAX = 16, W_S = 4, F_G = 4, W_A = 12, W_T = 12, 8 entries): no latches, no errors. Its area is not a
    result and is not reported.
Tools: Icarus Verilog (iverilog/vvp) for 3-7; yowasp-yosys for 8 (path from --yosys). Exit status 1 on any failure.
"""
import argparse
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
from decimal import Decimal, getcontext, ROUND_HALF_UP
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import swr_golden as sg      # noqa: E402
import gen_swr_lut as gl     # noqa: E402

RTL = os.path.join(ROOT, 'rtl')
TB = os.path.join(ROOT, 'tb')
FAIL = []


def check(name, ok, detail=''):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f' | {detail}' if detail else ''), flush=True)
    if not ok:
        FAIL.append(name)


def run(cmd, cwd, timeout=900):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f'TIMEOUT after {timeout} s: {" ".join(cmd[:3])}'
    return r.returncode, r.stdout + r.stderr


def iverilog(top, files, params, cwd, plusargs):
    exe = os.path.join(cwd, top + '.vvp')
    cmd = ['iverilog', '-g2012', '-Wall', '-o', exe, '-s', top] + [f'-P{top}.{k}={v}' for k, v in params.items()] + files
    code, out = run(cmd, cwd)
    if code != 0:
        return code, out
    return run(['vvp', '-n', exe] + [f'+{k}={v}' for k, v in plusargs.items()], cwd)


def div_vectors(W_A, F, W_G, n=3000, seed=11):
    rng = random.Random(seed)
    top = (1 << W_A) - 1
    vec = [(0, 0), (1, 0), (top, 0), (0, 1), (top, 1), (1, 1), (top, top), (5, 10), (3, 2), (7, 7)]
    for k in range(1, 40):                                   # rounding ties and saturation boundaries
        d = rng.randint(1, 1 << 20)
        vec += [(d, d), (d * 3, d * 2), (d * ((1 << (W_G - F)) - 1), d), (d << (W_G - F), d)]
    for _ in range(n):
        d = rng.randint(1, top)
        ratio = rng.choice([rng.random() * 8, 0.5 + rng.random(), 1.0 + rng.random() * 3, rng.random() * 0.01])
        num = min(int(d * ratio), top)
        vec.append((num, d))
    return [(a, b, sg.divide_gain(a, b, F, W_G)) for a, b in vec]


def lane_vectors(W_S, I_G, F, n_gain=160, seed=12):
    rng = random.Random(seed)
    W_G = I_G + F
    gains = sorted(set([0, 1, (1 << F) - 1, 1 << F, (1 << F) + 1, (1 << W_G) - 1, (1 << (W_G - 1))] +
                       [rng.randint(0, (1 << W_G) - 1) for _ in range(n_gain)]))
    out = []
    for s in range(-(1 << (W_S - 1)), 1 << (W_S - 1)):
        for g in gains:
            out.append((s, g, sg.apply_gain(s, g, F)))
    return out


def spec_lut(n, delay, r_num, r_den):
    """independent computation of round(delay * (r_num / r_den)^m), half up, with 150-digit decimals (exact here)."""
    getcontext().prec = 150
    r = Decimal(r_num) / Decimal(r_den)
    return [int((Decimal(delay) * r ** m).quantize(Decimal(1), rounding=ROUND_HALF_UP)) for m in range(n)]


def spec_div(ref, now, F, W_G):
    qmax = (1 << W_G) - 1
    if now == 0:
        return qmax
    return min(math.floor(Fraction(ref << F, now) + Fraction(1, 2)), qmax)


def spec_lane(score, gain, F):
    return math.floor(Fraction(score * gain, 1 << F) + Fraction(1, 2))


def unit_scenario(p, n_prog, inf_per_step=3):
    """sessions programmed every 7 days (first columns: 60, then 5 per session); dense steps around every clock
    threshold of the first sessions; long jumps beyond the end of the clock table."""
    DAY = 86400
    firsts = [0] + [60 + 5 * (j - 1) for j in range(1, n_prog)]
    prog = {}
    for j in range(n_prog):
        prog.setdefault(j * 7 * DAY, []).append((j, firsts[j]))
    T = sg.lut_thresholds(p['M_LUT'], p['CAL_DELAY'], p['R_NUM'], p['R_DEN'])
    steps = set(prog)
    for j in range(n_prog):
        t0 = j * 7 * DAY
        for a in [0, 1, 59, 60, 61, 71, 72, 73] + [x + d for x in T[:12] for d in (-1, 0, 1)] + [3600, 86399, 86400]:
            steps.add(t0 + a)
    steps |= {3 * DAY * i for i in range(45)}
    lim = (1 << p['W_T']) - 1
    steps |= {x for x in (365 * DAY, 5 * 365 * DAY, T[-1] + 7 * DAY, T[-1] + 120 * DAY, 16 * 365 * DAY) if x <= lim}
    return sg.make_stimulus(p, prog, sorted(steps), inf_per_step, req_base=7000 + p['P'])


def abort_scenario(p, inf_per_step=2):
    """programming during calibrations (fake data).
    Group 0: six aborts of its first due entry, one per phase (the first of a reference read, the others of m = 2),
    each at the time the entry becomes due, then the new session's first reads. Then sessions every 7 days for all N_G
    groups (as in unit_scenario) with: group 2 programmed during a read and during a division of group 1; an abort of
    group 2 followed by a second programming of group 2 while the stream is drained; aborts at m = 5 in every third
    session (rotating phases); an abort of the last group's reference read; aborts of the first of several
    back-to-back reads after a long stop (group 7 at 365 days during the division; group 5 at 5 years before the first
    beat, so that the other groups' reads are due while the aborted stream is still being drained)."""
    DAY = 86400
    T = sg.lut_thresholds(p['M_LUT'], p['CAL_DELAY'], p['R_NUM'], p['R_DEN'])
    n = p['N_G']
    firsts = [0] + [60 + 5 * (j - 1) for j in range(1, n)]
    prog, aborts, steps = {0: [(0, 0)]}, {}, {0}
    tp = 0
    for mm, ph in [(0, 'mid'), (2, 'pre'), (2, 'last'), (2, 'div0'), (2, 'divmid'), (2, 'divdone')]:
        steps |= {tp + T[q] for q in range(mm)}
        t_ab = tp + T[mm]
        steps.add(t_ab)
        aborts[t_ab] = (0, 0, 0, ph)
        tp = t_ab
    steps |= {tp + T[q] for q in range(8)}
    for j in range(1, n):
        t0 = j * 7 * DAY
        prog.setdefault(t0, []).append((j, firsts[j]))
        for a in [0, 1, 59, 60, 61, 71, 72, 73] + [x + d for x in T[:12] for d in (-1, 0, 1)] + [3600, 86399, 86400]:
            steps.add(t0 + a)
        if j % 3 == 0 and j != n - 1:
            aborts[t0 + T[5]] = (j, firsts[j], j, sg.ABORT_PHASES[(j // 3 - 1) % len(sg.ABORT_PHASES)])
    if n >= 3:
        aborts[7 * DAY + T[2]] = (2, firsts[2], 1, 'mid')
        aborts[7 * DAY + T[3]] = (2, firsts[2], 1, 'div0')
        aborts[14 * DAY + T[5]] = (2, firsts[2], 2, 'mid')
        prog.setdefault(14 * DAY + T[5], []).append((2, firsts[2] + 1))
    if n >= 2:
        aborts[(n - 1) * 7 * DAY + T[0]] = (n - 1, firsts[n - 1], n - 1, 'last')
    lim = (1 << p['W_T']) - 1
    steps |= {3 * DAY * i for i in range(45)}
    steps |= {x for x in (365 * DAY, 5 * 365 * DAY, T[-1] + 7 * DAY, 16 * 365 * DAY) if x <= lim}
    if n >= 8 and 365 * DAY <= lim:
        aborts[365 * DAY] = (7, firsts[7], 7, 'divmid')
    if n >= 6 and 5 * 365 * DAY <= lim:
        aborts[5 * 365 * DAY] = (5, firsts[5], 5, 'pre')     # the other groups' reads are due while the stream drains
    return sg.make_stimulus(p, prog, sorted(steps), inf_per_step, req_base=9000 + p['P'], abort_events=aborts)


MUTANTS = [
    ('no abort during the read-out',
     "if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed while being read: abort", "if (1'b0) begin"),
    ('no abort during the division',
     "if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed during the division: abort", "if (1'b0) begin"),
    ('no wait for the divider', "if (!flush_cal && !div_busy && !div_start) state <= S_SCAN;", "if (!flush_cal) state <= S_SCAN;"),
    ('no drain of the stream', "if (!flush_cal && !div_busy && !div_start) state <= S_SCAN;",
     "if (!div_busy && !div_start) state <= S_SCAN;"),
    ('abort on any programming',
     "if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed while being read: abort", "if (prog_valid) begin"),
    ('drain flag always set', "flush_cal <= !(cal_valid && cal_last);", "flush_cal <= 1'b1;"),
    ('division result before the abort',
     "if (prog_valid && (prog_group == cal_group)) begin     // reprogrammed during the division: abort",
     "if (prog_valid && (prog_group == cal_group) && !div_done) begin"),
]


def abort_eval(p, rtl_files, tmp, tag, scenario=None):
    """runs tb/tb_swr_abort.v on the abort scenario; returns (all checks passed, detail)."""
    ev, exp, ab = scenario or abort_scenario(p)
    evf, logf = os.path.join(tmp, f'aev_{tag}.txt'), os.path.join(tmp, f'alog_{tag}.txt')
    open(evf, 'w').write('\n'.join(ev) + '\n')
    params = {k: p[k] for k in ('N_G', 'C_MAX', 'P', 'W_S', 'I_G', 'F_G', 'W_A', 'W_T', 'M_LUT')}
    code, out = iverilog('tb_swr_abort', [os.path.join(TB, 'tb_swr_abort.v')] + rtl_files, params, tmp,
                         dict(EV=evf, LOG=logf))
    got = open(logf).read().split('\n') if os.path.exists(logf) else []
    ok, eo, go, ec, gc = compare_logs(exp, got)
    X = [x.split() for x in got if x.startswith('X ')]
    got_ab = [tuple(int(v) for v in x[1:5]) for x in X]
    m = re.search(r'(\d+) events, (\d+) aborts, (\d+) self-check failures, (\d+) programs during S_ABORT, (\d+) timeouts', out)
    summ = tuple(int(v) for v in m.groups()) if m else None
    others = sum(1 for x in ev if x.startswith('A ') and x.split()[1] != x.split()[3])
    div_ab = [x for x in X if int(x[4]) >= 100]
    cal_ab = [x for x in X if int(x[4]) < 100]
    one = 1 << p['F_G']
    kinds = {('pre' if k == 0 else 'div0' if k == 100 else 'divmid' if k == 117 else 'divdone' if k == 199 else
              'last' if k == sg.cal_beats(g, mm) else 'mid') for (_, g, mm, k) in ab}
    good = (code == 0 and ok and summ is not None and got_ab == ab and summ[1] == len(ab) and summ[2] == 0 and
            summ[4] == 0 and summ[3] >= 1 and all(x[5] == '1' for x in X) and
            all(x[6] == '1' for x in div_ab) and all(x[6] == '0' for x in cal_ab) and
            any(int(x[7]) != one for x in div_ab) and any(mm == 0 for (_, _, mm, _) in ab) and
            kinds == set(sg.ABORT_PHASES) and others >= 2)
    detail = (f'{len(ab)} aborts ({len(cal_ab)} during the read-out, {len(div_ab)} during the division; phases '
              f'{sorted(kinds)}), all group states right after the abort as the new session: '
              f'{all(x[5] == "1" for x in X)}; discarded division results differing from 1: '
              f'{sum(1 for x in div_ab if int(x[7]) != one)}; {others} programmings of another group during a '
              f'calibration; programs during S_ABORT {summ[3] if summ else "?"}; timeouts {summ[4] if summ else "?"}; '
              f'later: {eo}/{go} outputs, {ec}/{gc} calibrations as the golden model' + ('' if code == 0 else ' ' + out[-300:]))
    return good, detail


def compare_logs(exp_lines, got_lines):
    exp_o = [x for x in exp_lines if x.startswith('O ')]
    got_o = [x for x in got_lines if x.startswith('O ')]
    exp_c = sorted(x for x in exp_lines if x.startswith('C '))
    got_c = sorted(x for x in got_lines if x.startswith('C '))
    return exp_o == got_o and exp_c == got_c, len(exp_o), len(got_o), len(exp_c), len(got_c)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', default='yowasp-yosys')
    ap.add_argument('--liberty', default=None, help='sky130_fd_sc_hd__tt_025C_1v80.lib for the toy synthesis check')
    a = ap.parse_args()
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    R = cfg['rtl']
    base = dict(N_G=R['N_G'], C_MAX=R['C_MAX'], P=1, W_S=R['W_S'], I_G=R['I_G'], F_G=R['F_G_candidates'][-1],
                W_A=R['W_A'], W_T=R['W_T'], M_LUT=cfg['rule']['clock_entries'], CAL_DELAY=cfg['rule']['delay_s'],
                R_NUM=cfg['rule']['clock_ratio_num'], R_DEN=cfg['rule']['clock_ratio_den'])
    print('E4 RTL self-test (fake data only)')
    import e4_pins as ep
    print(f'e4_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg)} | code and configuration pins: '
          + ('all as frozen' if not ep.mismatches(cfg) else 'differ: ' + ', '.join(ep.mismatches(cfg))))
    # 1. LUT
    text, T = gl.render(base['M_LUT'], base['CAL_DELAY'], base['R_NUM'], base['R_DEN'], base['W_T'])
    check('rtl/swr_lut.v generated from e4_config.json', open(os.path.join(RTL, 'swr_lut.v'), encoding='utf-8').read() == text,
          f'T_0..T_4 = {T[:5]}, last {T[-1]} s')
    TS = spec_lut(base['M_LUT'], base['CAL_DELAY'], base['R_NUM'], base['R_DEN'])
    check('clock table = independent decimal computation of round(60 s * 1.2^m), half up', T == TS,
          f'{len(TS)} entries')
    # 2. golden model = exact rational specification
    bad_d, n_d = 0, 0
    for F in R['F_G_candidates']:
        W_G = R['I_G'] + F
        for x, y, _ in div_vectors(R['W_A'], F, W_G):
            n_d += 1
            bad_d += sg.divide_gain(x, y, F, W_G) != spec_div(x, y, F, W_G)
    check('divide_gain = min(floor(ref * 2^F / now + 1/2), 2^(I_G+F) - 1), all candidate F', bad_d == 0,
          f'{n_d} vectors, {bad_d} differ')
    bad_l, n_l, fit = 0, 0, True
    for W_S in R['W_S_values']:
        W_O = W_S + R['I_G']
        for F in R['F_G_candidates']:
            for sc, gn, _ in lane_vectors(W_S, R['I_G'], F):
                n_l += 1
                v = spec_lane(sc, gn, F)
                bad_l += sg.apply_gain(sc, gn, F) != v
                fit &= -(1 << (W_O - 1)) <= v <= (1 << (W_O - 1)) - 1
    check('apply_gain = floor(score * gain / 2^F + 1/2); every result fits in W_S + I_G signed bits', bad_l == 0 and fit,
          f'{n_l} vectors, {bad_l} differ')
    with tempfile.TemporaryDirectory() as tmp:
        # 3. divider
        for F in R['F_G_candidates']:
            W_G = R['I_G'] + F
            vec = div_vectors(R['W_A'], F, W_G)
            vf = os.path.join(tmp, f'div_{F}.txt')
            open(vf, 'w').write('\n'.join(f'{x} {y} {z}' for x, y, z in vec) + '\n')
            code, out = iverilog('tb_swr_div', [os.path.join(TB, 'tb_swr_div.v'), os.path.join(RTL, 'swr_div.v')],
                                 dict(W_A=R['W_A'], F=F, W_G=W_G), tmp, dict(VEC=vf))
            m = re.search(r'(\d+) vectors, (\d+) mismatches', out)
            check(f'swr_div W_A={R["W_A"]} F={F}', code == 0 and m is not None and int(m.group(1)) == len(vec) and m.group(2) == '0',
                  (m.group(0) if m else out[-300:]))
        # 4. lane
        for W_S in R['W_S_values']:
            for F in R['F_G_candidates']:
                vec = lane_vectors(W_S, R['I_G'], F)
                vf = os.path.join(tmp, f'lane_{W_S}_{F}.txt')
                open(vf, 'w').write('\n'.join(f'{x} {y} {z}' for x, y, z in vec) + '\n')
                code, out = iverilog('tb_swr_lane', [os.path.join(TB, 'tb_swr_lane.v'), os.path.join(RTL, 'swr_lane.v')],
                                     dict(W_S=W_S, I_G=R['I_G'], F=F), tmp, dict(VEC=vf))
                m = re.search(r'(\d+) vectors, (\d+) mismatches', out)
                check(f'swr_lane W_S={W_S} F={F}', code == 0 and m is not None and int(m.group(1)) == len(vec) and m.group(2) == '0',
                      (m.group(0) if m else out[-300:]))
        # 5. unit
        cases = [dict(base, F_G=F) for F in R['F_G_candidates']]
        cases += [dict(base, P=4), dict(base, P=8, F_G=R['F_G_candidates'][0]), dict(base, N_G=1),
                  dict(base, W_S=R['W_S_values'][0]), dict(base, W_S=R['W_S_values'][-1]), dict(base, N_G=32)]
        rtl_files = [os.path.join(RTL, f) for f in ('swr_lut.v', 'swr_div.v', 'swr_lane.v', 'swr_unit.v')]
        for i, p in enumerate(cases):
            n_prog = p['N_G']
            ev, exp, _ = unit_scenario(p, n_prog)
            evf, logf = os.path.join(tmp, f'ev_{i}.txt'), os.path.join(tmp, f'log_{i}.txt')
            open(evf, 'w').write('\n'.join(ev) + '\n')
            params = {k: p[k] for k in ('N_G', 'C_MAX', 'P', 'W_S', 'I_G', 'F_G', 'W_A', 'W_T', 'M_LUT')}
            code, out = iverilog('tb_swr_unit', [os.path.join(TB, 'tb_swr_unit.v')] + rtl_files, params, tmp,
                                 dict(EV=evf, LOG=logf))
            got = open(logf).read().split('\n') if os.path.exists(logf) else []
            ok, eo, go, ec, gc = compare_logs(exp, got)
            n_sat = sum(1 for x in exp if x.startswith('C ') and x.split()[-1] == str((1 << (p['I_G'] + p['F_G'])) - 1))
            n_zero = sum(1 for x in exp if x.startswith('C ') and x.split()[5] == '0')
            n_last = max((int(x.split()[3]) for x in exp if x.startswith('C ')), default=-1)
            check(f"swr_unit N_G={p['N_G']} P={p['P']} W_S={p['W_S']} F_G={p['F_G']}", code == 0 and ok,
                  f'{eo}/{go} outputs, {ec}/{gc} calibrations (saturated {n_sat}, zero read-outs {n_zero}, '
                  f'highest clock index {n_last}) ' + ('' if code == 0 else out[-300:]))
        # 6. programming during a calibration
        acases = [dict(base), dict(base, P=4, F_G=R['F_G_candidates'][0]), dict(base, N_G=32, F_G=12)]
        for i, p in enumerate(acases):
            good, detail = abort_eval(p, rtl_files, tmp, str(i))
            check(f"swr_unit programming during calibration N_G={p['N_G']} P={p['P']} F_G={p['F_G']}", good, detail)
        # 7. mutants
        src = open(os.path.join(RTL, 'swr_unit.v'), encoding='utf-8').read()
        scen = abort_scenario(base)
        caught = []
        for k, (name, a_, b_) in enumerate(MUTANTS):
            d = os.path.join(tmp, f'mut{k}')
            os.makedirs(d)
            for f in ('swr_lut.v', 'swr_div.v', 'swr_lane.v'):
                open(os.path.join(d, f), 'w').write(open(os.path.join(RTL, f), encoding='utf-8').read())
            open(os.path.join(d, 'swr_unit.v'), 'w').write(src.replace(a_, b_))
            good, _ = abort_eval(base, [os.path.join(d, f) for f in ('swr_lut.v', 'swr_div.v', 'swr_lane.v', 'swr_unit.v')],
                                 d, f'm{k}', scen)
            caught.append((name, a_ in src, not good))
        check('the abort test fails on each of 7 deliberately broken copies of swr_unit.v',
              all(applies and c for _, applies, c in caught),
              '; '.join(f"{n}: {'caught' if c else 'NOT caught'}" + ('' if ap else ' (mutation not applicable)')
                        for n, ap, c in caught))
        # 8. toy synthesis
        lib = a.liberty
        if lib and os.path.exists(lib):
            toy = os.path.join(tmp, 'toy')
            os.makedirs(toy)
            ttext, _ = gl.render(8, 60, 6, 5, 12)
            open(os.path.join(toy, 'swr_lut.v'), 'w').write(ttext)
            for f in ('swr_div.v', 'swr_lane.v', 'swr_unit.v'):
                open(os.path.join(toy, f), 'w').write(open(os.path.join(RTL, f)).read())
            lib_local = os.path.join(toy, 'cells.lib')
            open(lib_local, 'w').write(open(lib).read())
            ys = '\n'.join(['read_verilog -sv swr_lut.v swr_div.v swr_lane.v swr_unit.v',
                            'chparam -set N_G 2 -set C_MAX 16 -set P 1 -set W_S 4 -set I_G 3 -set F_G 4 -set W_A 12 -set W_T 12 -set M_LUT 8 swr_unit',
                            'synth -top swr_unit -flatten', 'check -assert',
                            'select -assert-none t:$dlatch t:$_DLATCH_*',
                            'dfflibmap -liberty cells.lib', 'abc -liberty cells.lib', 'opt_clean',
                            'stat -liberty cells.lib'])
            open(os.path.join(toy, 'toy.ys'), 'w').write(ys + '\n')
            code, out = run([a.yosys, '-q', '-l', 'toy.log', 'toy.ys'], toy)
            log = open(os.path.join(toy, 'toy.log')).read() if os.path.exists(os.path.join(toy, 'toy.log')) else out
            check('toy configuration synthesizes with the sky130 cells (no latches, check -assert)',
                  code == 0 and 'Chip area' in log, '' if code == 0 else log[-400:])
        else:
            check('toy synthesis (liberty file given with --liberty)', False, 'liberty file not found')
    print(f"\nE4 RTL self-test: {'ALL PASSED' if not FAIL else str(len(FAIL)) + ' FAILED: ' + '; '.join(FAIL)}")
    sys.exit(1 if FAIL else 0)


if __name__ == '__main__':
    main()
