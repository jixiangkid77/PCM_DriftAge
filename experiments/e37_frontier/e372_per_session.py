"""Report from the saved E3.7.2 arrays (no simulation): S2 with the table of the plan minus S1, session by session.

The statements of E3.7.2 use three summaries (base, mean of the novel sessions before the newest, newest). This
report shows what they average over. It was written after the run, at the request of the review of the results,
and adds no statement.

Usage:  python run_step.py e372_per_session.py
Output: results/E372_per_session.txt and .json
"""
import json
import os
import numpy as np

import e371_sim as s371             # first: it sets up the import paths
import e2_rules as er
import e3_simulation as e3sim
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
E9_DIR = os.path.normpath(os.path.join(HERE, '..', 'e9_sampling'))
if E9_DIR not in sys.path:
    sys.path.insert(0, E9_DIR)
import e9_sim as e9s                # noqa: E402

say = e3sim.say


def main():
    cfg3 = e3sim.load_json(os.path.join(s371.s37.E3_DIR, 'e3_config.json'))
    out, text = {}, ['E3.7.2 per-session report: S2 with a table of the plan minus S1 (pp), mean [95 % interval]; sessions 1 ... newest',
                     'part A: standard split, interval over the 10 devices; part E: 50 random episodes x 10 devices, two-way interval', '']
    for part, feats in (('A', ('cifar100_cec', 'mini_imagenet_cec', 'cifar100_cfscil')), ('E', ('cifar100_cec', 'mini_imagenet_cec'))):
        for f in feats:
            z = np.load(os.path.join(HERE, 'results', f'e372_{part}_{f}_runs.npz'))
            m = json.loads(str(z['meta_json']))
            if part == 'A':
                stat = lambda y: {k: float(er.paired(y, cfg3)[k]) for k in ('mean', 'lo95', 'hi95')}
            else:
                stat = lambda y: {k: float(e9s.two_way(y)[k]) for k in ('mean', 'lo95', 'hi95')}
            for v in ('standard_table', 'formula_table'):
                d = (z[v].astype(np.float64) - z['S1'].astype(np.float64)) * 100.0            # [..., offset, session]
                K = d.shape[-1] - 1
                rows = []
                for j, name in enumerate(m['dt_names']):
                    st = [stat(d[..., j, k]) for k in range(1, K + 1)]
                    grad_s1 = (z['S1'][..., j, K - 1].astype(np.float64) - z['S1'][..., j, 1]) * 100.0
                    grad_tb = (z[v][..., j, K - 1].astype(np.float64) - z[v][..., j, 1]) * 100.0
                    rows.append(dict(offset=name, sessions=st, second_newest_minus_first=dict(S1=stat(grad_s1), table=stat(grad_tb), difference=stat(grad_tb - grad_s1))))
                out[f'{part}_{f}_{v}'] = dict(config_sha256=m['config_sha256'], by_offset=rows)
                text.append(f'[{part}] {f}, {v.split("_")[0]} table')
                for r in rows:
                    g = r['second_newest_minus_first']
                    text.append(f"  {r['offset']:7s} " + '; '.join(f"{x['mean']:+.2f}" for x in r['sessions'])
                                + f" | second newest [{r['sessions'][-2]['lo95']:+.2f}, {r['sessions'][-2]['hi95']:+.2f}], first [{r['sessions'][0]['lo95']:+.2f}, {r['sessions'][0]['hi95']:+.2f}]"
                                + f" | accuracy of the second-newest session minus that of the first: S1 {g['S1']['mean']:+.2f}, table {g['table']['mean']:+.2f}")
                text.append('')
    with open(os.path.join(HERE, 'results', 'E372_per_session.json'), 'w', encoding='utf-8') as f:
        json.dump(e3sim.jsonable(out), f, indent=1, ensure_ascii=False)
    txt = '\n'.join(text)
    with open(os.path.join(HERE, 'results', 'E372_per_session.txt'), 'w', encoding='utf-8') as f:
        f.write(txt + '\n')
    say(txt)


if __name__ == '__main__':
    main()
