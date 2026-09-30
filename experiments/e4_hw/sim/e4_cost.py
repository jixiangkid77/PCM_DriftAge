"""E4 Part C (analytic): calibration reads and state of the rule and of the alternatives, from e4_config.json part_c,
F* of Part A (results/E4_partA_decision.json) and Part B (results/E4_partB_results.json). Runs only if both are valid
and were made with this configuration, and the code and configuration pins are as frozen. Writes results/E4_partC_cost.txt and .json.
--selftest: formulas and the refusal of invalid inputs on synthetic inputs (no result files are read).

[A]  area of the unit: B1 (one lane: one column output per cycle) plus (B2 - B1) / (lanes of B2 - 1) per additional
     lane, pre-layout, sky130 tt corner; with the calibration reads of C1. [A] is the cost of the log-clock rule;
     per-evaluation recalibration (the CIFAR-100 comparison of the abstract) would reuse the same datapath with an
     external trigger (not implemented); its reads are C2.
C1 reads of the rule until 7 days after the last write (clock p = 0, hardware table): per session and in total; each
   read = d per-weight array reads (primary read-out) or 1 array read (one-read read-out, Part A3).
C2 per-evaluation recalibration: d array reads before every evaluation.
C3 per-column calibration (S2c): state bits as implemented (W_A-bit references, W_G-bit gains) and minimal (reference
   ceil(log2(d * 2^(W_S-1) + 1)) bits per column, time ceil(log2(T_85 + 1)) bits); register area = bits x (B1
   sequential area / B1 flip-flops): flip-flops only, a lower bound (no multiplexers, no control).
C4 per-column normalization at read time (CNd): d array reads before every evaluation; C x W_G factor bits (+ register
   area, lower bound as C3).
State of the rule for each dataset (N_S sessions; the RTL has N_G = 16 group slots): as implemented and minimal (group
reference ceil(log2(n_max * d * 2^(W_S-1) + 1)) bits, n_max = the largest session).
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import swr_golden as sg   # noqa: E402

DAY = 86400


def bits_for(x):
    """bits of an unsigned register that holds 0..x."""
    return max(1, math.ceil(math.log2(x + 1)))


def reads_per_session(write_days, table, horizon_s=604799):
    t_end = write_days[-1] * DAY + horizon_s
    return [sum(1 for t in table if t <= t_end - w * DAY) for w in write_days]


def cost(cfg, F, seq_area, n_ff):
    R, rt = cfg['rule'], cfg['rtl']
    table = sg.lut_thresholds(R['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'])
    W_G = rt['I_G'] + F
    W_M = bits_for(R['clock_entries'])
    CW = math.ceil(math.log2(rt['C_MAX']))
    W_T_min = bits_for(table[-1])
    a_ff = seq_area / n_ff if n_ff else float('nan')
    out = {}
    for ds, v in cfg['part_c']['datasets'].items():
        rps = reads_per_session(v['write_days'], table)
        n_max = max(v['n_base'], v['way'])
        ref_col = bits_for(v['d'] * 2 ** (rt['W_S'] - 1))
        ref_grp = bits_for(n_max * v['d'] * 2 ** (rt['W_S'] - 1))
        rule_impl = v['N_S'] * (1 + rt['W_T'] + W_M + CW + rt['W_A'] + W_G)
        rule_min = v['N_S'] * (1 + W_T_min + W_M + CW + ref_grp + W_G)
        s2c_impl = v['C'] * (rt['W_A'] + W_G) + v['N_S'] * (1 + rt['W_T'] + W_M + CW)
        s2c_min = v['C'] * (ref_col + W_G) + v['N_S'] * (1 + W_T_min + W_M + CW)
        cnd_bits = v['C'] * W_G
        out[ds] = dict(reads_per_session=rps, reads_total=sum(rps), array_reads_per_weight=sum(rps) * v['d'],
                       array_reads_one_read=sum(rps), per_eval_array_reads=v['d'],
                       widths=dict(W_G=W_G, W_M=W_M, CW=CW, W_T=rt['W_T'], W_T_min=W_T_min, W_A=rt['W_A'],
                                   ref_min_per_column=ref_col, ref_min_per_group=ref_grp, n_max=n_max),
                       rule_state_bits_implemented=rule_impl, rule_state_bits_minimal=rule_min,
                       s2c_state_bits_implemented=s2c_impl, s2c_state_bits_minimal=s2c_min,
                       s2c_register_area_um2_implemented=s2c_impl * a_ff, s2c_register_area_um2_minimal=s2c_min * a_ff,
                       cnd_factor_bits=cnd_bits, cnd_register_area_um2=cnd_bits * a_ff, cnd_array_reads_per_eval=v['d'])
    return out, a_ff


def area_A(pb):
    b1 = next(r for r in pb['runs'] if r['id'] == 'B1')
    b2 = next(r for r in pb['runs'] if r['id'] == 'B2')
    lanes = b2['params']['P'] - b1['params']['P']
    return b1['area_um2_yosys'], (b2['area_um2_yosys'] - b1['area_um2_yosys']) / lanes


def check_inputs(cfg_sha, dec, pb):
    problems = []
    if not dec.get('valid') or dec.get('config_sha256') != cfg_sha:
        problems.append('Part A decision invalid or made with another configuration')
    if not pb.get('valid') or pb.get('config_sha256') != cfg_sha:
        problems.append('Part B results invalid or made with another configuration')
    return problems


def main():
    sys.path.insert(0, HERE)
    import e4_pins as ep
    cfg = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    h = ep.canonical_sha256(cfg)
    if '--selftest' in sys.argv:
        out, a_ff = cost(cfg, 12, 1000.0, 50)
        c, m, cb, im = out['cifar100'], out['mini_imagenet'], out['cub200'], out['imagenet']
        T = sg.lut_thresholds(86, 60, 6, 5)
        pb = dict(valid=True, config_sha256=h, runs=[dict(id='B1', params=dict(P=1), area_um2_yosys=1000.0),
                                                      dict(id='B2', params=dict(P=8), area_um2_yosys=1700.0)])
        ok = (c['reads_per_session'][0] == 63 and a_ff == 20.0
              and c['s2c_state_bits_implemented'] == 100 * (32 + 15) + 9 * (1 + 29 + 7 + 10)
              and c['widths']['ref_min_per_column'] == 14 and m['widths']['ref_min_per_column'] == 17
              and c['widths']['ref_min_per_group'] == 19 and m['widths']['ref_min_per_group'] == 22
              and cb['widths']['ref_min_per_group'] == 23 and im['widths']['ref_min_per_group'] == 26
              and c['widths']['W_T_min'] == 29
              and cb['reads_per_session'][0] == len([t for t in T if t <= 70 * DAY + 604799])
              and area_A(pb) == (1000.0, 100.0)
              and check_inputs(h, dict(valid=False, config_sha256=h), pb) != []
              and check_inputs(h, dict(valid=True, config_sha256='0' * 64), pb) != []
              and check_inputs(h, dict(valid=True, config_sha256=h), dict(pb, valid=False)) != []
              and check_inputs(h, dict(valid=True, config_sha256=h), pb) == [])
        print('E4 Part C self-test (synthetic inputs):', 'PASS' if ok else 'FAIL', '| CIFAR-100 reads per session:',
              c['reads_per_session'], '| minimal reference widths per column (CIFAR-100, miniImageNet):',
              c['widths']['ref_min_per_column'], m['widths']['ref_min_per_column'], '| per group (CIFAR-100, miniImageNet, '
              'CUB-200, ImageNet):', c['widths']['ref_min_per_group'], m['widths']['ref_min_per_group'],
              cb['widths']['ref_min_per_group'], im['widths']['ref_min_per_group'],
              '| lane cost and refusal of invalid inputs checked')
        sys.exit(0 if ok else 1)
    dec = json.load(open(os.path.join(ROOT, 'results', 'E4_partA_decision.json'), encoding='utf-8'))
    pb = json.load(open(os.path.join(ROOT, 'results', 'E4_partB_results.json'), encoding='utf-8'))
    problems = check_inputs(h, dec, pb)
    if ep.mismatches(cfg):
        problems.append('code or configuration differs from the frozen plan: ' + ', '.join(ep.mismatches(cfg)))
    if problems:
        sys.exit('Part C does not run: ' + '; '.join(problems))
    b1 = next(r for r in pb['runs'] if r['id'] == 'B1')
    out, a_ff = cost(cfg, dec['A1']['F_star'], b1['seq_area_um2'], b1['n_flipflops'])
    a1, a_lane = area_A(pb)
    lines = [f"E4 PART C (analytic) | e4_config.json SHA-256 {h} | F* = {dec['A1']['F_star']}",
             f"[A] area: {a1:.0f} um2 for one lane (one column output per cycle) + {a_lane:.0f} um2 per additional lane "
             f"(B2), pre-layout, sky130 tt 25 C 1.80 V; the cost of the log-clock rule (per-evaluation recalibration "
             f"would reuse the datapath with an external trigger, not implemented; its reads are C2)",
             f"B1: {b1['n_flipflops']} flip-flops, sequential area {b1['seq_area_um2']:.1f} um2 -> {a_ff:.2f} um2 per "
             f"register bit (flip-flops only: a lower bound for the state of the alternatives)"]
    for ds, v in out.items():
        w = v['widths']
        lines.append(f"{ds}: C1 reads per session until 7 days after the last write {v['reads_per_session']} (total "
                     f"{v['reads_total']}); array reads {v['array_reads_per_weight']} per-weight / {v['array_reads_one_read']} "
                     f"one-read | C2 {v['per_eval_array_reads']} array reads per evaluation | state bits (implemented / "
                     f"minimal): rule {v['rule_state_bits_implemented']} / {v['rule_state_bits_minimal']}, per-column "
                     f"{v['s2c_state_bits_implemented']} / {v['s2c_state_bits_minimal']} (~{v['s2c_register_area_um2_implemented']:.0f}"
                     f" / {v['s2c_register_area_um2_minimal']:.0f} um2), CNd factors {v['cnd_factor_bits']} "
                     f"(~{v['cnd_register_area_um2']:.0f} um2) + {v['cnd_array_reads_per_eval']} array reads per evaluation | "
                     f"minimal reference widths: {w['ref_min_per_column']} bits per column, {w['ref_min_per_group']} bits per "
                     f"group (largest session {w['n_max']}), implemented {w['W_A']}")
    txt = '\n'.join(lines) + '\n'
    print(txt)
    open(os.path.join(ROOT, 'results', 'E4_partC_cost.txt'), 'w', encoding='utf-8').write(txt)
    json.dump(dict(config_sha256=h, area_one_lane_um2=a1, area_per_additional_lane_um2=a_lane, per_register_bit_um2=a_ff,
                   datasets=out), open(os.path.join(ROOT, 'results', 'E4_partC_cost.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
