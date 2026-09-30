"""Figures E1-A to E1-D from one E1.2 (or E0.4-style) result. Called by e1_2_g0_simulation.py;
can also be run alone:  python e1_2_figures.py results/e1_2_cifar100_CL2N_PCMLike.npz
  E1-A  base-class accuracy over the whole schedule (sawtooth): H, S1 (= S0), S2, S3
  E1-B  share of base-class queries predicted as the newest 5 classes vs time since the newest write
  E1-C  gain of the newest columns / gain of the base columns: simulation vs semi-analytic curve
  E1-D  score margin (true class minus best other class) at the decision point, H vs S1
"""
import os, sys, json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import fscil_sim as fs
import pcm_model as pm

DAY = fs.DAY
COL = {'H': '#1f77b4', 'S1': '#d62728', 'S2': '#2ca02c', 'S3': '#9467bd', 'F': '#7f7f7f'}
LAB = {'H': 'H: all columns written together (control)', 'S1': 'S1: global compensation (= S0)',
       'S2': 'S2: per-session compensation', 'S3': 'S3: calibrated once after each write'}


def _ms(a):
    a = np.asarray(a) * 100
    return np.nanmean(a, 0), np.nanstd(a, 0, ddof=1) / np.sqrt(a.shape[0])


def fig_A(res, meta, path):
    wd = np.array(meta['write_days']); dts = np.array(meta['dts'])
    fig, ax = plt.subplots(figsize=(9, 4.2))
    for pol in ('H', 'S1', 'S2', 'S3'):
        pi = fs.POLICIES.index(pol)
        m, s = _ms(res['acc_base'][:, pi])                 # (K+1, J)
        for k in range(len(wd)):
            x = wd[k] + dts / DAY
            ax.errorbar(x, m[k], yerr=s[k], color=COL[pol], lw=1.4, marker='o', ms=2.5, capsize=0,
                        label=LAB[pol] if k == 0 else None)
    for w in wd[1:]:
        ax.axvline(w, color='k', lw=0.5, ls=':')
    ax.set_xlabel('days since the base write (dotted lines: new classes written)')
    ax.set_ylabel('base-class accuracy (%)')
    ax.set_title(f"E1-A  {meta['title']}", fontsize=10)
    ax.legend(fontsize=8, loc='lower left')
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def fig_B(res, meta, path):
    dts = np.array(meta['dts']); K = len(meta['write_days']) - 1
    fig, ax = plt.subplots(figsize=(6, 4))
    for pol in ('S1', 'S3', 'H'):
        pi = fs.POLICIES.index(pol)
        m, s = _ms(res['capture'][:, pi, K])
        ax.errorbar(dts, m, yerr=s, color=COL[pol], marker='o', ms=3, lw=1.6, label=LAB[pol] + ' (last session)')
    pi = fs.POLICIES.index('S1')
    for k in range(1, K):
        m, _ = _ms(res['capture'][:, pi, k])
        ax.plot(dts, m, color=COL['S1'], lw=0.6, alpha=0.35, label='S1, sessions 1-7' if k == 1 else None)
    ax.set_xscale('log')
    ax.set_xticks(dts); ax.set_xticklabels(meta['dt_names'], fontsize=8)
    ax.set_xlabel('time since the newest write'); ax.set_ylabel('base-class queries predicted as newest 5 classes (%)')
    ax.set_title(f"E1-B  {meta['title']}", fontsize=10); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def fig_C(res, meta, task, model, path):
    dts = np.array(meta['dts']); K = len(meta['write_days']) - 1
    wt = [w * DAY for w in meta['write_days']]
    g = res['gain_group'][:, K]                              # (seeds, J, K+1)
    ratio = g[:, :, K] / g[:, :, 0]
    g3 = res['gain_group_s3'][:, K]
    ratio3 = g3[:, :, K] / g3[:, :, 0]
    fine = np.logspace(np.log10(dts[0]), np.log10(dts[-1]), 60)
    ana = fs.semi_analytic_gain_ratio(model, task['P'], task['sess'], wt, K, fine)
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(fine, ana, 'k-', lw=1.2, label='semi-analytic (no read noise)')
    ax.errorbar(dts, ratio.mean(0), yerr=ratio.std(0, ddof=1), fmt='o', color=COL['S1'], ms=4,
                label='simulation, uncompensated (S0/S1)')
    ax.errorbar(dts, ratio3.mean(0), yerr=ratio3.std(0, ddof=1), fmt='s', color=COL['S3'], ms=4,
                label='simulation, after one-shot calibration (S3)')
    ax.axhline(1.0, color='k', lw=0.6, ls=':')
    ax.set_xscale('log'); ax.set_xticks(dts); ax.set_xticklabels(meta['dt_names'], fontsize=8)
    ax.set_xlabel('time since the newest write (9th write, day 56)')
    ax.set_ylabel('gain of newest columns / gain of base columns')
    ax.set_title(f"E1-C  {meta['title']}", fontsize=10); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def fig_D(res, meta, path):
    if 'margin_S1' not in res:
        return
    lab = res['margin_labels']
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.8), sharey=False)
    for ax, (name, sel) in zip(axes, (('base-class queries', lab == 0), ('novel-class queries', lab > 0))):
        a, b = res['margin_H'][sel], res['margin_S1'][sel]
        lo, hi = np.percentile(np.concatenate([a, b]), [0.5, 99.5])
        bins = np.linspace(lo, hi, 70)
        ax.hist(a, bins=bins, color=COL['H'], alpha=0.55, density=True, label=f'H (wrong: {np.mean(a < 0) * 100:.1f} %)')
        ax.hist(b, bins=bins, color=COL['S1'], alpha=0.55, density=True, label=f'S1 (wrong: {np.mean(b < 0) * 100:.1f} %)')
        ax.axvline(0, color='k', lw=0.8)
        ax.set_title(name, fontsize=9); ax.set_xlabel('margin = true-class score - best other score'); ax.legend(fontsize=7)
    fig.suptitle(f"E1-D  {meta['title']}  ({meta['decision_name']})", fontsize=10)
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def make_all(res, meta, task, model, prefix):
    paths = {}
    for key, fn in (('A_sawtooth', fig_A), ('B_capture', fig_B), ('D_margins', fig_D)):
        paths[key] = f'{prefix}_E1-{key}.png'
        fn(res, meta, paths[key])
    paths['C_gain_ratio'] = f'{prefix}_E1-C_gain_ratio.png'
    fig_C(res, meta, task, model, paths['C_gain_ratio'])
    return paths


if __name__ == '__main__':
    import e1_2_g0_simulation as e12
    f = sys.argv[1]
    z = np.load(f, allow_pickle=False)
    res = {k: z[k] for k in z.files if k != 'meta_json'}
    meta = json.loads(str(z['meta_json']))
    feat = np.load(meta['features_path'])
    task = e12.build_task(feat, meta['representation'])
    model = e12.make_device_model(meta['device_model'], meta['device_params'])
    print(make_all(res, meta, task, model, f[:-4]))
