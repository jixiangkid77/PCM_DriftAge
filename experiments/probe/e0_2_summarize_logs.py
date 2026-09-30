"""E0.2 step 5: derive the key numbers quoted in the handover document directly from the probe logs.

Reads logs/e0_2_drift_age_probe.log (main embedding) and logs/e0_2_drift_age_probe_alt_embedding.log
(robustness check) and prints, per feature type and drift setting:
  - base-class accuracy drop of S0 (no compensation) relative to control H (all columns written at day 0)
  - capture rate (base queries classified into the newest session) for S0 and H
  - whether S1 (global GDC) is identical to S0 (rank invariance)
  - recovery of S2 (per-session recalibration) and S2c (per-column) relative to H
  - novel-class accuracy loss of S3 (calibrate once after the write) relative to S2
"""
import os, re

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = [('main embedding', 'e0_2_drift_age_probe.log'),
         ('alternative embedding', 'e0_2_drift_age_probe_alt_embedding.log')]
ROW = re.compile(r'^\s*(1 min|1 h|1 day|7 days) \| (S0|S1|S2c|S2|S3|H) .*?\|\s*([\d.]+)±([\d.]+) \|\s*([\d.]+)±([\d.]+) \|\s*([\d.]+)±([\d.]+) \|\s*([\d.]+)±([\d.]+)')
HEAD = re.compile(r'^=== (centered|raw ReLU).*mu_nu=([\d.]+), sd_nu=([\d.]+)')

def parse(path):
    blocks, cur = {}, None
    for line in open(path, encoding='utf-8'):
        h = HEAD.match(line)
        if h:
            cur = (h.group(1), float(h.group(2))); blocks[cur] = {}
            continue
        m = ROW.match(line)
        if m and cur:
            t, p = m.group(1), m.group(2)
            blocks[cur][(p, t)] = dict(base=float(m.group(3)), novel=float(m.group(5)),
                                       all=float(m.group(7)), capture=float(m.group(9)),
                                       raw=line.split('|', 2)[2].strip())
    return blocks

for label, fname in FILES:
    path = os.path.join(HERE, 'logs', fname)
    if not os.path.exists(path):
        print('missing', path); continue
    B = parse(path)
    print(f'\n##### {label} ({fname}) #####')
    for (feat, mu), rows in B.items():
        print(f'\n[{feat} features, mu_nu={mu}]')
        print(f"{'time':>7} | {'S0 base':>7} {'H base':>7} {'drop':>6} | {'cap S0':>6} {'cap H':>6} | {'S1==S0':>6} | "
              f"{'S2-H base':>9} {'S2-H all':>8} | {'S2c-H base':>10} | {'S3-S2 novel':>11} {'cap S3':>6}")
        for t in ('1 min', '1 h', '1 day', '7 days'):
            r = {p: rows[(p, t)] for p in ('S0', 'S1', 'S2', 'S2c', 'S3', 'H')}
            same = r['S1']['raw'] == r['S0']['raw']
            print(f"{t:>7} | {r['S0']['base']:7.1f} {r['H']['base']:7.1f} {r['S0']['base']-r['H']['base']:+6.1f} | "
                  f"{r['S0']['capture']:6.1f} {r['H']['capture']:6.1f} | {str(same):>6} | "
                  f"{r['S2']['base']-r['H']['base']:+9.1f} {r['S2']['all']-r['H']['all']:+8.1f} | "
                  f"{r['S2c']['base']-r['H']['base']:+10.1f} | {r['S3']['novel']-r['S2']['novel']:+11.1f} {r['S3']['capture']:6.1f}")
