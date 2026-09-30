"""Figures E2-A to E2-E from one E2 result (called by e2_simulation.py; can also be run alone:
    python e2_figures.py results/e2_cifar100_CL2N_PCMLike.npz)
  E2-A  age effect (staggered - simultaneous) per granularity vs time after the 9th write, both read models
  E2-B  base, novel and all-class accuracy per granularity at the decision point (staggered and simultaneous)
  E2-C  log clocks: staggered with the clock minus Hs vs number of calibrations of the base group (all phases)
  E2-D  reallocation: accuracy difference per true session at the decision point (S1 - H and S2 - Hs)
  E2-E  R2: simulated gain ratios of every session vs the single-exponent law and the semi-analytic curve
"""
import json
import os
import sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

import e2_sim as es

LEVEL_COL = {'global': '#d62728', 'newest': '#ff7f0e', 'session': '#2ca02c', 'block5': '#17becf', 'column': '#1f77b4'}
T90 = 1.8331129326536335
T95 = 2.2621571627409915


def _paired(d, t=T90):
    d = np.asarray(d, dtype=float)
    m, se = d.mean(0), d.std(0, ddof=1) / np.sqrt(d.shape[0])
    return m, m - t * se, m + t * se


def fig_A(res, meta, cfg, path):
    names, dts, K = meta['policies'], np.array(meta['dts']), len(meta['write_days']) - 1
    margin = cfg['rules']['equivalence_margin_pp']
    panels = (('acc_base', 'base-class accuracy'), ('acc_novel', 'novel accuracy'), ('capture', 'base -> newest 5'),
              ('to_younger', 'older -> younger sessions'))
    fig, axes = plt.subplots(1, 4, figsize=(16, 4.2))
    for ax, (metric, lab) in zip(axes, panels):
        ax.axhspan(-margin, margin, color='0.9', zorder=0)
        for level, ps, ph in es.LADDER:
            for ri, rm in enumerate(es.READ_MODELS):
                d = (res[metric][:, ri, names.index(ps), K] - res[metric][:, ri, names.index(ph), K]) * 100
                m, lo, hi = _paired(d)
                ax.plot(dts, m, color=LEVEL_COL[level], ls='-' if rm == 'IND' else '--', marker='o' if rm == 'IND' else None,
                        ms=3, lw=1.3, label=f'{level} ({ps} - {ph})' if rm == 'IND' else None)
                if rm == 'IND':
                    ax.fill_between(dts, lo, hi, color=LEVEL_COL[level], alpha=0.15, lw=0)
        ax.axhline(0, color='k', lw=0.6)
        ax.set_xscale('log'); ax.set_xticks(dts); ax.set_xticklabels(meta['dt_names'], fontsize=7)
        ax.set_xlabel('time after the 9th write'); ax.set_ylabel(f'staggered - simultaneous, {lab} (pp)', fontsize=8)
    axes[0].legend(fontsize=6, title='solid: IND (90 % CI), dashed: SAME', title_fontsize=6)
    fig.suptitle(f"E2-A  age effect per calibration granularity (grey band: +/-{margin} pp)  |  {meta['title']}", fontsize=10)
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)


def fig_B(res, meta, path):
    names, K = meta['policies'], len(meta['write_days']) - 1
    j = meta['decision_point'][1]
    levels = [lv for lv, _, _ in es.LADDER]
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8))
    x = np.arange(len(levels))
    for ax, metric, lab in zip(axes, ('acc_base', 'acc_novel', 'acc_all'), ('base', 'novel', 'all classes')):
        for (ri, rm), (col, pos) in zip([(0, 'IND'), (0, 'IND'), (1, 'SAME'), (1, 'SAME')],
                                        [('S', -0.3), ('H', -0.1), ('S', 0.1), ('H', 0.3)]):
            pols = [ps if col == 'S' else ph for _, ps, ph in es.LADDER]
            v = np.array([res[metric][:, ri, names.index(p), K, j] * 100 for p in pols])
            m, se = v.mean(1), v.std(1, ddof=1) / np.sqrt(v.shape[1])
            ax.bar(x + pos, m, width=0.2, yerr=se, capsize=2, color='#d62728' if col == 'S' else '#1f77b4',
                   alpha=1.0 if rm == 'IND' else 0.45, label=f"{'staggered' if col == 'S' else 'simultaneous'}, {rm}")
        ax.set_xticks(x); ax.set_xticklabels(levels, fontsize=8); ax.set_ylabel(f'{lab} accuracy (%)')
        lo = min(p.get_height() for p in ax.patches)
        ax.set_ylim(max(0, lo - 5), None)
    axes[0].legend(fontsize=7)
    fig.suptitle(f"E2-B  accuracy per granularity, {meta['dt_names'][j]} after the 9th write  |  {meta['title']}", fontsize=10)
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)


def fig_C(res, meta, cfg, path):
    names, K = meta['policies'], len(meta['write_days']) - 1
    margin = cfg['rules']['equivalence_margin_pp']
    ratios, phases = meta['ratios'], meta['phases']
    n_cal = [max(meta['counts'][es.clock_name(r, p)][0] for p in phases) for r in ratios]
    ri = es.READ_MODELS.index('IND')
    fig, axes = plt.subplots(1, 4, figsize=(16, 3.9))
    cmap = plt.get_cmap('viridis')
    ref = names.index('Hs')
    for ax, metric, lab in zip(axes, ('acc_base', 'acc_novel', 'capture', 'to_younger'),
                               ('base acc', 'novel acc', 'base -> newest', 'older -> younger')):
        ax.axhspan(-margin, margin, color='0.9', zorder=0)
        for j, dn in enumerate(meta['dt_names']):
            col = cmap(j / max(1, len(meta['dt_names']) - 1))
            per_phase = np.array([[np.mean((res[metric][:, ri, names.index(es.clock_name(r, p)), K, j] - res[metric][:, ri, ref, K, j]) * 100)
                                   for r in ratios] for p in phases])
            ax.plot(n_cal, per_phase[0], marker='o', ms=3, lw=1.1, color=col, label=dn)
            ax.fill_between(n_cal, per_phase.min(0), per_phase.max(0), color=col, alpha=0.12, lw=0)
            s3 = np.mean((res[metric][:, ri, names.index('S3'), K, j] - res[metric][:, ri, ref, K, j]) * 100)
            ax.plot([meta['counts']['S3'][0]], [s3], marker='x', color=col)
        ax.axhline(0, color='k', lw=0.6); ax.set_xscale('log')
        ax.set_xlabel('calibrations of the base group in 63 days (x = S3)', fontsize=8)
        ax.set_ylabel(f'{lab}: log clock - Hs (pp)', fontsize=8)
    axes[0].legend(fontsize=6, title='time after 9th write (band: 4 phases)', title_fontsize=6)
    fig.suptitle(f"E2-C  log-clock recalibration vs the simultaneous control Hs (IND)  |  {meta['title']}", fontsize=10)
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)


def fig_D(res, meta, path):
    names, K = meta['policies'], len(meta['write_days']) - 1
    j = meta['decision_point'][1]
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    x = np.arange(K + 1)
    for (a, b, ri, col, pos) in (('S1', 'H', 1, '#d62728', -0.18), ('S2', 'Hs', 0, '#2ca02c', 0.18)):
        d = (res['acc_sess'][:, ri, names.index(a), K, j, :K + 1] - res['acc_sess'][:, ri, names.index(b), K, j, :K + 1]) * 100
        m, lo, hi = _paired(d, t=T95)
        ax.bar(x + pos, m, width=0.34, color=col, yerr=[m - lo, hi - m], capsize=2, label=f'{a} - {b} (95 % CI)')
    ax.axhline(0, color='k', lw=0.6)
    ax.set_xticks(x); ax.set_xticklabels(['base'] + [str(s) for s in range(1, K + 1)])
    ax.set_xlabel('true session of the query'); ax.set_ylabel('accuracy difference (pp)')
    ax.legend(fontsize=8)
    ax.set_title(f"E2-D  reallocation, {meta['dt_names'][j]} after the 9th write  |  {meta['title']}", fontsize=9)
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)


def fig_E(res, meta, D, path):
    r2 = D['R2']
    dts = np.array(meta['dts']); wt = [w * es.DAY for w in meta['write_days']]
    K = len(wt) - 1
    t0 = meta['t0']
    sim = np.array(r2['b_sim']); semi = (np.array(r2['semi_minus_sim_rel']) + 1) * sim
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    cmap = plt.get_cmap('plasma')
    for k in range(1, K + 1):
        xr = (wt[k] + dts - wt[0] + t0) / (dts + t0)
        ax.plot(xr, sim[k - 1], 'o', ms=3, color=cmap((k - 1) / K), label=f'session {k}' if k in (1, K) else None)
        if k == K:
            ax.plot(xr, semi[k - 1], 's', ms=4, mfc='none', color='k', label='semi-analytic (E1-C), session 8')
    xmax = (wt[K] + dts[0] - wt[0] + t0) / (dts[0] + t0)
    xx = np.logspace(0, np.log10(xmax), 100)
    ax.plot(xx, xx ** r2['mu_eff'], 'k-', lw=1, label=f"law ((a0+t0)/(ak+t0))^mu, mu = {r2['mu_eff']:.4f}")
    ax.set_xscale('log'); ax.set_yscale('log')
    ax.set_xlabel('(age of base + t0) / (age of session + t0)'); ax.set_ylabel('gain ratio session / base')
    ax.legend(fontsize=7)
    head = f"R2 {r2['verdict']}" if meta.get('verdicts_allowed') else 'R2 (no verdict: run not valid)'
    ax.set_title(f"E2-E  {head}, max |law/sim - 1| {r2['max_abs_resid'] * 100:.2f} %, {r2['n_device_seeds']} device seeds  |  "
                 f"{meta['title']}", fontsize=8)
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)


def make_all(res, meta, D, cfg, base):
    paths = [base + '_E2-A_age_effect.png', base + '_E2-B_granularity.png', base + '_E2-C_schedule.png',
             base + '_E2-D_reallocation.png', base + '_E2-E_gain_law.png']
    fig_A(res, meta, cfg, paths[0]); fig_B(res, meta, paths[1]); fig_C(res, meta, cfg, paths[2])
    fig_D(res, meta, paths[3]); fig_E(res, meta, D, paths[4])
    return paths


if __name__ == '__main__':
    z = np.load(sys.argv[1], allow_pickle=False)
    meta = json.loads(str(z['meta_json'])); D = json.loads(str(z['decisions_json']))
    res = {k: z[k] for k in z.files if k not in ('meta_json', 'decisions_json')}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e2_config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    print('\n'.join(make_all(res, meta, D, cfg, sys.argv[1][:-4])))
