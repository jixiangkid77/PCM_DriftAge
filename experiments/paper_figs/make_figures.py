"""Figures of PCM_DriftAge, drawn only from the finished result files (no simulation here).
Run: python make_figures.py [fig2 fig3 ...]. Outputs vector PDFs to FIGDIR (default: figures/ next to this script) and,
if PREVIEW is set, PNG previews there. R is the folder that holds e1_fscil/, e2_comp/, ... (default: the parent folder)."""
import json
import os
import sys

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, NullFormatter

from figstyle import (COL_W, TXT_W, INK, INK2, MUTED, GRID as GRIDC, POLICY, ORANGE, BLUE, AQUA, VIOLET, style, mean_se, sublabels, save)

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.environ.get('R', os.path.dirname(HERE))
def as_used(path):
    """Full path of a result file as it was used for the numbers and figures. E2 and the miniImageNet part of E3 were run
    on Windows (results/) and again on Linux (results_linux/); the Linux files are the ones used here, as in E4 and E5."""
    alt = path.replace('/results/', '/results_linux/', 1)
    return f'{R}/{alt}' if os.path.exists(f'{R}/{alt}') else f'{R}/{path}'

DS = ('cifar100', 'mini_imagenet')
DSNAME = {'cifar100': 'CIFAR-100', 'mini_imagenet': 'miniImageNet'}
RM = 0   # read model IND (primary); SAME is reported in the text


def load_e2(ds):
    z = np.load(as_used(f'e2_comp/results/e2_{ds}_CL2N_PCMLike.npz'), allow_pickle=True)
    m = json.loads(str(z['meta_json']))
    assert m['read_models'][RM] == 'IND' and m['dataset'] == ds and m['representation'] == 'CL2N'
    return z, m, {p: i for i, p in enumerate(m['policies'])}


def handle(key, label=None, **kw):
    s = style(key, **kw)
    return Line2D([], [], label=label or POLICY[key]['label'], **s)


# ---------------------------------------------------------------- Fig. 2: the bias returns at every session
def fig2():
    fig = plt.figure(figsize=(TXT_W, 2.1))
    gs = fig.add_gridspec(1, 2, left=0.072, right=0.985, bottom=0.25, top=0.86, wspace=0.2)
    axes = [fig.add_subplot(gs[0, i]) for i in range(2)]
    for ax, ds in zip(axes, DS):
        z, m, ix = load_e2(ds)
        days = np.array([wd + dt / 86400 for wd in m['write_days'] for dt in m['dts']])
        for key, pol, ref in (('S1', 'S1', 'H'), ('S2', 'S2', 'Hs')):
            d = (z['acc_base'][:, RM, ix[pol]] - z['acc_base'][:, RM, ix[ref]]).reshape(len(m['seeds']), -1) * 100
            mu, se = mean_se(d)
            ax.fill_between(days, mu - se, mu + se, color=POLICY[key]['color'], alpha=0.25, lw=0, zorder=2)
            ax.plot(days, mu, zorder=3, **style(key, marker=None))
        ax.axhline(0, color=INK2, lw=0.6, zorder=1)
        ax.set_xlim(0, 63)
        ax.set_xticks(range(0, 64, 7))
        ax.grid(axis='y')
        ax.set_xlabel('Time since the first session (days)')
        w, k = m['decision_point']
        dp = (z['acc_base'][:, RM, ix['S1'], w, k] - z['acc_base'][:, RM, ix['H'], w, k]) * 100
        x = m['write_days'][w] + m['dts'][k] / 86400
        ax.plot([x], [dp.mean()], marker='o', ms=5, mfc='white', mec=INK, mew=0.9, zorder=6)
        ax.annotate(f'{dp.mean():.2f} pp'.replace('-', '\u2212'), xy=(x, dp.mean()), xytext=(-6, 0),
                    textcoords='offset points', ha='right', va='center')
    axes[0].set_ylabel('Base-class accuracy change (pp)')
    fig.legend(handles=[handle('S1', 'S1: global gain, relative to H', marker=None),
                        handle('S2', 'S2: one gain per session, relative to Hs', marker=None)],
               loc='upper center', ncol=2, bbox_to_anchor=(0.53, 1.0))
    sublabels(fig, axes, [f'(a) {DSNAME[DS[0]]}', f'(b) {DSNAME[DS[1]]}'])
    return save(fig, 'fig2_sawtooth')


# ---------------------------------------------------------------- Fig. 3: where the accuracy goes
DIVERGING = LinearSegmentedColormap.from_list('div', ['#184f95', '#2a78d6', '#b7d3f6', '#f0efec', '#f5c4c3', '#e34948', '#9c2626'])


def fig3():
    fig = plt.figure(figsize=(TXT_W, 4.2))
    gs = fig.add_gridspec(2, 2, width_ratios=[2.0, 1.1], left=0.07, right=0.95, bottom=0.12, top=0.985,
                          wspace=0.22, hspace=0.62)
    br = [fig.add_subplot(gs[r, 0]) for r in range(2)]
    hm = [fig.add_subplot(gs[r, 1]) for r in range(2)]
    D, B = {}, {}
    for ds in DS:
        z, m, ix = load_e2(ds)
        D[ds] = (z['predmat_IND_S1'] - z['predmat_IND_H']) * 100          # seeds x true x predicted session
        w, k = m['decision_point']
        B[ds] = (z['acc_sess'][:, RM, ix['S1'], w, k, :] - z['acc_sess'][:, RM, ix['H'], w, k, :]) * 100
        assert np.isfinite(B[ds]).all() and D[ds].shape[1] == 9
        assert np.allclose(z['predmat_IND_S1'].sum(2), 1) and np.allclose(z['predmat_IND_H'].sum(2), 1)
    vmax = np.ceil(max(np.abs(D[ds].mean(0)).max() for ds in DS) / 10) * 10
    sess = np.arange(1, 10)
    minus = lambda t: t.replace('-', '\u2212')
    for ax, ds in zip(hm, DS):
        M = D[ds].mean(0)
        im = ax.imshow(M, cmap=DIVERGING, vmin=-vmax, vmax=vmax, origin='upper', aspect='equal')
        ax.set_xticks(range(9), sess)
        ax.set_yticks(range(9), sess)
        ax.set_xlabel('Predicted session')
        ax.set_ylabel('True session')
        ax.tick_params(length=0, pad=4)
        for sp in ax.spines.values():
            sp.set_visible(False)
        for (i, j), v in np.ndenumerate(M):
            if j in (0, 8) and abs(v) >= 10:          # label only the base and newest columns
                ax.text(j, i, minus(f'{v:+.0f}'), ha='center', va='center', fontsize=7,
                        color='white' if abs(v) > 0.55 * vmax else INK)
        cax = ax.inset_axes([1.05, 0.0, 0.055, 1.0])
        cb = fig.colorbar(im, cax=cax, ticks=[-vmax, -vmax / 2, 0, vmax / 2, vmax])
        cb.set_label('Change (pp)', labelpad=1)
        cb.outline.set_visible(False)
        cb.ax.tick_params(length=2, pad=1.5)
    for ax, ds in zip(br, DS):
        mu, se = mean_se(B[ds])
        ax.bar(sess, mu, width=0.6, color=ORANGE, zorder=3)
        ax.errorbar(sess, mu, yerr=se, fmt='none', ecolor=INK, elinewidth=0.7, capsize=1.5, zorder=4)
        ax.axhline(0, color=INK2, lw=0.6, zorder=2)
        ax.set_xticks(sess, ['1 (base)'] + [str(v) for v in sess[1:]])
        ax.set_xlim(0.4, 9.6)
        ax.grid(axis='y')
        ax.set_xlabel('Session', labelpad=1)
        ax.set_ylabel('Accuracy change (pp)')
        lo, hi = min(0, (mu - se).min()), (mu + se).max()
        pad = 0.06 * (hi - lo)
        ax.set_ylim(lo - 2.2 * pad, hi + 2.2 * pad)
        ax.text(9, mu[-1] + se[-1] + pad * 0.4, minus(f'{mu[-1]:+.2f}'), ha='center', va='bottom')      # two decimals, as the text
        ax.text(1, mu[0] - se[0] - pad * 0.4, minus(f'{mu[0]:+.2f}'), ha='center', va='top')
    sublabels(fig, [br[0], hm[0], br[1], hm[1]],
              [f'(a) {DSNAME[DS[0]]}: accuracy per session', f'(b) {DSNAME[DS[0]]}: share of queries',
               f'(c) {DSNAME[DS[1]]}: accuracy per session', f'(d) {DSNAME[DS[1]]}: share of queries'])
    return save(fig, 'fig3_redistribution')


# ---------------------------------------------------------------- Fig. 5: after the last session
def fig5():
    fig = plt.figure(figsize=(TXT_W, 3.95))
    gs = fig.add_gridspec(2, 3, left=0.075, right=0.975, bottom=0.115, top=0.905, wspace=0.34, hspace=0.45)
    axes = [[fig.add_subplot(gs[r, c]) for c in range(3)] for r in range(2)]
    series = (('S1', 'S1', 'H'), ('S3', 'S3', 'Hs'), ('S2', 'S2', 'Hs'), ('S2r', 'S2r1.2_p0', 'Hs'))
    names = ('base classes', 'all novel classes', 'newest session')
    for r, ds in enumerate(DS):
        z, m, ix = load_e2(ds)
        t = np.array(m['dts'])
        for c in range(3):
            ax = axes[r][c]
            for key, pol, ref in series:
                if c == 0:
                    d = z['acc_base'][:, RM, ix[pol], -1] - z['acc_base'][:, RM, ix[ref], -1]
                elif c == 1:
                    d = z['acc_novel'][:, RM, ix[pol], -1] - z['acc_novel'][:, RM, ix[ref], -1]
                else:
                    d = z['acc_sess'][:, RM, ix[pol], -1, :, -1] - z['acc_sess'][:, RM, ix[ref], -1, :, -1]
                mu, se = mean_se(d * 100)
                ax.fill_between(t, mu - se, mu + se, color=POLICY[key]['color'], alpha=0.22, lw=0, zorder=2)
                ax.plot(t, mu, zorder=3 if key != 'S2' else 4, **style(key))
            ax.axhline(0, color=INK2, lw=0.6, zorder=1)
            ax.set_xscale('log')
            ax.set_xlim(t[0] / 1.4, t[-1] * 1.4)
            ax.xaxis.set_major_locator(FixedLocator([60, 3600, 86400, 604800]))
            ax.set_xticklabels(['1 min', '1 h', '1 d', '7 d'])
            ax.xaxis.set_minor_locator(FixedLocator([600, 21600, 259200]))
            ax.xaxis.set_minor_formatter(NullFormatter())
            ax.grid(axis='y')
            if r == 1:
                ax.set_xlabel('Time since the ninth session')
            if c == 2:
                k = m['dts'].index(3600.0)
                v = ((z['acc_sess'][:, RM, ix['S2'], -1, k, -1] - z['acc_sess'][:, RM, ix['Hs'], -1, k, -1]) * 100).mean()
                # put the label in the larger free band next to S2 over the label's span (6 h to 3 d)
                span = [m['dts'].index(x) for x in (21600.0, 86400.0, 259200.0)]
                cur = {pk: ((z['acc_sess'][:, RM, ix[pk], -1, :, -1] - z['acc_sess'][:, RM, ix[rf], -1, :, -1]) * 100).mean(0)[span]
                       for pk, rf in (('S1', 'H'), ('S2', 'Hs'), ('S3', 'Hs'))}
                up, down = cur['S1'].min() - cur['S2'].max(), cur['S2'].min() - cur['S3'].max()
                ylab = (cur['S1'].min() + cur['S2'].max()) / 2 if up >= down else (cur['S2'].min() + cur['S3'].max()) / 2
                ax.annotate(f'{v:.2f} pp at 1 h'.replace('-', '\u2212'), xy=(3600, v), xytext=(3600 * 1.6, ylab),
                            textcoords='data', ha='left', va='center',
                            arrowprops=dict(arrowstyle='-', color=INK2, lw=0.6, shrinkA=1, shrinkB=2.5))
            if c == 0:
                ax.set_ylabel('Accuracy change (pp)')
    labs = [f'({chr(97 + 3 * r + c)}) {DSNAME[ds]}, {names[c]}' for r, ds in enumerate(DS) for c in range(3)]
    fig.legend(handles=[handle('S1', 'S1 vs. H'), handle('S3', 'S3 vs. Hs'), handle('S2', 'S2 vs. Hs'),
                        handle('S2r', 'S2r ($r$ = 1.2, $\\varphi$ = 0) vs. Hs')],
               loc='upper center', ncol=4, bbox_to_anchor=(0.53, 1.0))
    sublabels(fig, [a for row in axes for a in row], labs)
    return save(fig, 'fig5_compensation')




# ---------------------------------------------------------------- Fig. 4: approximate gain-ratio law
def load_dec(ds):
    f = 'E2_decision_cifar100.json' if ds == 'cifar100' else 'E2_replication_mini_imagenet.json'
    d = json.load(open(as_used(f'e2_comp/results/{f}')))
    return d.get('verdicts') or d.get('numbers')


def fig4():
    fig = plt.figure(figsize=(COL_W, 2.45))
    ax = fig.add_axes([0.155, 0.17, 0.815, 0.8])
    lo, hi = 1.0, 1.0
    for ds, mk in zip(DS, ('o', 'o')):
        R2 = load_dec(ds)['R2']
        sim = np.array(R2['b_sim'])
        law = sim * (1 + np.array(R2['resid']))          # resid = law / simulation - 1 (E2 decision file)
        assert sim.shape == (8, 7)
        lo, hi = min(lo, sim.min(), law.min()), max(hi, sim.max(), law.max())
        filled = ds == DS[0]
        ax.plot(law.ravel(), sim.ravel(), ls='none', marker=mk, ms=3.6, mec=INK2, mew=0.7, mfc=INK2 if filled else 'white',
                label=f"{DSNAME[ds]} (max {100 * R2['max_abs_resid']:.2f}%)", zorder=3)
    x = np.linspace(0.98, hi * 1.03, 50)
    ax.fill_between(x, x / 1.02, x / 0.98, color='#e1e0d9', lw=0, zorder=1, label='2% tolerance')
    ax.plot(x, x, color=INK2, lw=0.7, zorder=2)
    ax.set_xlim(1.0, hi * 1.03)
    ax.set_ylim(1.0, hi * 1.03)
    ax.set_xlabel('Gain ratio predicted by the law')
    ax.set_ylabel('Gain ratio in simulation')
    ax.grid(True)
    ax.legend(loc='lower right', handletextpad=0.3, borderaxespad=0.2)
    return save(fig, 'fig4_gain_law')


# ---------------------------------------------------------------- Fig. 6: granularity and clock
def worst_bound(tests):
    return max(max(abs(t['lo90']), abs(t['hi90'])) for t in tests)


def fig6():
    fig = plt.figure(figsize=(TXT_W, 2.35))
    gs = fig.add_gridspec(1, 2, width_ratios=[1, 1.15], left=0.07, right=0.985, bottom=0.3, top=0.9, wspace=0.22)
    ax1, ax2 = fig.add_subplot(gs[0, 0]), fig.add_subplot(gs[0, 1])
    names = {'global': 'global\n(S1)', 'newest': 'two groups\n(S2n)', 'session': 'session\n(S2)', 'block5': '5 columns\n(S2b)',
             'column': 'column\n(S2c)'}
    hs = []
    for i, ds in enumerate(DS):
        q = load_dec(ds)['IND']
        lv = q['Q2']['levels']
        xs = np.arange(len(lv)) + (i - 0.5) * 0.18
        ys = [worst_bound(L['age_tests']) for L in lv]
        cols = [ORANGE if L['level'] == 'global' else BLUE for L in lv]
        for x, y, c in zip(xs, ys, cols):
            ax1.plot([x], [y], ls='none', marker='o', ms=4.2, mec=c, mew=1.0, mfc=c if i == 0 else 'white', zorder=3)
        rows = q['Q3']['rows']
        cal = [r['calibrations_per_session'][0] for r in rows]
        wb = [worst_bound(r['tests']) for r in rows]
        h, = ax2.plot(cal, wb, color=BLUE, ls=(0, (4, 2)), marker='o', ms=4.2, mec=BLUE, mew=1.0, mfc=BLUE if i == 0 else 'white',
                      label=DSNAME[ds], zorder=3)
        hs.append(h)
        s2 = next(L for L in lv if L['level'] == 'session')
        ax2.plot([128], [worst_bound(s2['age_tests'])], ls='none', marker='o', ms=4.2, mec=BLUE, mew=1.0,
                 mfc=BLUE if i == 0 else 'white', zorder=3)
        if i == 0:
            for r, x, y in zip(rows, cal, wb):
                ax2.annotate(f"r = {r['ratio']:g}" if r['ratio'] == 1.2 else f"{r['ratio']:g}", xy=(x, y), xytext=(0, 5),
                             textcoords='offset points', ha='center', va='bottom', fontsize=7.5)
        assert [L['level'] for L in lv] == list(names)
    from matplotlib.ticker import FixedLocator as FL, FuncFormatter
    for ax in (ax1, ax2):
        ax.set_yscale('log')
        ax.axhline(1.0, color=INK, lw=0.8, ls=(0, (1.5, 1.5)), zorder=2)
        ax.yaxis.set_major_locator(FL([0.3, 1, 3, 10, 30]))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f'{v:g}'))
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.grid(axis='y', which='major')
    ax1.set_xticks(range(len(names)), list(names.values()))
    ax1.set_xlim(-0.5, len(names) - 0.5)
    ax1.set_ylabel('Largest 90% bound (pp)')
    ax1.set_ylim(0.3, 40)
    ax1.text(-0.42, 0.93, 'equivalence margin (1 pp)', ha='left', va='top', fontsize=7.5)
    ax2.set_xscale('log')
    ax2.set_xlim(3.3, 180)
    ax2.set_ylim(0.3, 20)
    ax2.set_xticks([4, 8, 16, 32, 64, 128], ['4', '8', '16', '32', '64', 'S2'])
    ax2.axvline(90, color=GRIDC, lw=0.6, zorder=1)
    ax2.xaxis.set_minor_formatter(NullFormatter())
    ax2.set_xlabel('Calibrations per session over 63 days')
    fig.legend(handles=[Line2D([], [], ls='none', marker='o', ms=4.2, mec=INK2, mfc=INK2, label=DSNAME[DS[0]]),
                        Line2D([], [], ls='none', marker='o', ms=4.2, mec=INK2, mfc='white', label=DSNAME[DS[1]])],
               loc='upper center', ncol=2, bbox_to_anchor=(0.5, 1.0))
    sublabels(fig, [ax1, ax2], ['(a) Granularity of the gain', '(b) Clock ratio r of the logarithmic clock'])
    return save(fig, 'fig6_granularity_clock')


# ---------------------------------------------------------------- Fig. 7: where the residual comes from
def fig7():
    labels = {'1': 'device model as is', '2': 'mean exponent constant', '3': 'no device-to-device spread',
              '4': 'one exponent for all devices', '5': 'no read noise', '6': 'one exponent, no read noise'}
    fig = plt.figure(figsize=(COL_W, 2.45))
    ax = fig.add_axes([0.45, 0.19, 0.52, 0.66])
    ys = np.arange(len(labels))[::-1]
    hi = 0.0
    for ds in DS:
        d = json.load(open(as_used(f'e3_sens/results/E3_decision_{ds}.json')))
        for Mv in d['results']['M']:
            assert [Mv['variants'][k]['label'].startswith(('device model as is', 'mean drift exponent independent', 'mean drift exponent as is',
                    'one exponent for all devices', 'device model as is, no read noise', 'one exponent for all devices, no read'))
                    for k in labels] and sorted(Mv['r_max']) == sorted(labels)
            v = np.array([Mv['r_max'][k] for k in labels])
            hi = max(hi, v.max())
            main = Mv['representation'] == 'CL2N' and Mv['device_model'] == 'PCMLike'
            if main:
                ax.plot(v, ys + (0.12 if ds == DS[0] else -0.12), ls='none', marker='o', ms=4.4, mec=BLUE, mew=1.0,
                        mfc=BLUE if ds == DS[0] else 'white', zorder=4)
            else:
                ax.plot(v, ys + (0.12 if ds == DS[0] else -0.12), ls='none', marker='o', ms=2.6, mec=MUTED, mew=0.6,
                        mfc=MUTED if ds == DS[0] else 'white', zorder=3)
    ax.set_yticks(ys, list(labels.values()))
    ax.set_ylim(-0.6, len(labels) - 0.4)
    ax.set_xlim(-0.1, np.ceil(hi * 2) / 2 + 0.1)
    ax.grid(axis='x')
    ax.tick_params(axis='y', length=0)
    ax.set_xlabel('Residual: S2 minus Hs, largest (pp)')
    fig.legend(handles=[Line2D([], [], ls='none', marker='o', ms=4.4, mec=BLUE, mfc=BLUE, label='CIFAR-100'),
                        Line2D([], [], ls='none', marker='o', ms=4.4, mec=BLUE, mfc='white', label='miniImageNet'),
                        Line2D([], [], ls='none', marker='o', ms=2.6, mec=MUTED, mfc=MUTED, label='other settings')],
               loc='upper center', ncol=3, bbox_to_anchor=(0.5, 1.0), handletextpad=0.2, columnspacing=0.8)
    return save(fig, 'fig7_residual_source')


# ---------------------------------------------------------------- Fig. 8: measured (closed loop) versus open loop
def fig8():
    fig = plt.figure(figsize=(COL_W, 2.6))
    ax = fig.add_axes([0.16, 0.18, 0.8, 0.6])
    src = {'cifar100': ('E3_decision_cifar100.json', 'O'), 'mini_imagenet': ('E32_decision_mini_imagenet.json', 'O')}
    for ds in DS:
        f, part = src[ds]
        d = json.load(open(as_used(f'e3_sens/results/{f}')))
        O = sorted(d['results'][part], key=lambda o: o['drift_scale'])
        x = [o['drift_scale'] for o in O]
        y_ol = [o['OL2_S2']['r_max'] for o in O]
        # the dotted curve: OL2t - S2 over the same 28 tests (Q1 form, IND) as the solid one, from the saved arrays
        arr = np.load(as_used({'cifar100': 'e3_sens/results/e3_cifar100_S.npz', 'mini_imagenet': 'e3_sens/results/e32_mini_imagenet_O.npz'}[ds]))
        pol = ['S0', 'S1', 'S2', 'S2c', 'S3', 'H', 'Hs', 'Hc', 'F', 'OL1', 'OL2', 'OL2t']   # policy axis of E3 parts S and O
        if 'meta_json' in arr.files:
            assert json.loads(str(arr['meta_json']))['policies'] == pol
        pre = {0.5: 'd0.5', 0.8: 'd0.8', 1.0: 'ref', 1.25: 'd1.25', 2.0: 'd2'}
        y_t = [max(float(np.abs((arr[f"{pre[o['drift_scale']]}_{m}"][:, RM, pol.index('OL2t')] - arr[f"{pre[o['drift_scale']]}_{m}"][:, RM, pol.index('S2')]).mean(0)).max()) * 100
                   for m in ('acc_base', 'acc_novel', 'capture', 'to_younger')) for o in O]
        assert abs(y_t[x.index(1.0)] - y_ol[x.index(1.0)]) < 1e-9, 'with the true scale equal to the nominal one, OL2t = OL2'
        filled = ds == DS[0]
        ax.plot(x, y_ol, color=INK2, ls='-', marker='D', ms=3.6, mec=INK2, mfc=INK2 if filled else 'white', zorder=3)
        ax.plot(x, y_t, color=INK2, ls=(0, (1.2, 1.2)), marker='D', ms=3.0, mec=INK2, mfc=INK2 if filled else 'white', zorder=3)
    ax.axhline(0, color=BLUE, lw=1.4, zorder=2)
    ax.set_xscale('log')
    ax.set_xticks([0.5, 0.8, 1.0, 1.25, 2.0], ['0.5', '0.8', '1', '1.25', '2'])
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_xlabel('True drift exponent / modeled drift exponent')
    ax.set_ylabel('Largest mean deviation from S2 (pp)')
    ax.grid(axis='y')
    fig.legend(handles=[Line2D([], [], color=INK2, ls='-', marker='D', ms=3.6, label='open loop, nominal drift scale'),
                        Line2D([], [], color=INK2, ls=(0, (1.2, 1.2)), marker='D', ms=3.0, label='open loop, true drift scale'),
                        Line2D([], [], color=BLUE, lw=1.4, label='S2, measured gains (0)'),
                        Line2D([], [], ls='none', marker='D', ms=3.6, mec=INK2, mfc=INK2, label='CIFAR-100'),
                        Line2D([], [], ls='none', marker='D', ms=3.6, mec=INK2, mfc='white', label='miniImageNet')],
               loc='upper center', ncol=2, bbox_to_anchor=(0.54, 1.0), columnspacing=0.8)
    return save(fig, 'fig8_open_loop')


# ---------------------------------------------------------------- Fig. 9: robustness (TEEN, CUB-200, ImageNet stress)
def robustness_rows():
    """[(row label, [(primary?, g0 {mean, se}, removal fraction, S3 - S2 novel 7 d {mean, se}) per setting])] from the E3.2 and
    E3.4 decision files (plain class vectors and the two TEEN variants; four settings each)"""
    out = []
    for ds in DS:
        d = json.load(open(as_used(f'e3_sens/results/E32_decision_{ds}.json')))
        for v, lab in (('plain', DSNAME[ds]), ('teen_code', '+ TEEN (code)'), ('teen_paper', '+ TEEN (paper)')):
            pts = []
            for t in d['results']['T']:
                x = t['variants'][v]
                if v == 'plain':
                    q = x['plain']
                    pts.append((t['role'] == 'primary', q['g0'], q['removal'], q['S3_minus_S2_novel_7d']))
                else:
                    T = x['T']
                    assert T['T1']['outcome'] == 'PERSISTS' and T['T3']['outcome'] == 'REVERSES'
                    pts.append((t['role'] == 'primary', T['T1']['g0'], T['T2']['removal'], T['T3']))
            assert sum(p[0] for p in pts) == 1 and len(pts) == 4
            out.append((lab, pts))
    for ds, lab in (('cub200', 'CUB-200†'), ('imagenet', 'ImageNet‡')):
        d = json.load(open(as_used(f'e3_sens/results/E34_decision_{ds}.json')))
        pts = []
        for rec in d['results']['records']:
            Rr = rec['point']['R']
            assert Rr['R1']['outcome'] == 'PRESENT' and Rr['R3']['outcome'] == 'REVERSES'
            pts.append((rec['role'] == 'primary', Rr['R1']['g0'], Rr['R2']['removal'], Rr['R3']))
        assert sum(p[0] for p in pts) == 1 and len(pts) == 4
        out.append((lab, pts))
    return out


def fig9():
    rows = robustness_rows()
    ys = np.array([9, 8, 7, 5.5, 4.5, 3.5, 2.0, 0.8])
    assert len(ys) == len(rows)
    fig = plt.figure(figsize=(TXT_W, 2.55))
    gs = fig.add_gridspec(1, 3, left=0.135, right=0.985, bottom=0.25, top=0.87, wspace=0.14)
    axes = [fig.add_subplot(gs[0, i]) for i in range(3)]
    thr = {0: 2.0, 1: 90.0}                                    # G0 effect present (>= 2 pp) and removal >= 90 % (frozen plans)
    for i, ax in enumerate(axes):
        for y, (lab, pts) in zip(ys, rows):
            for prim, g0, rem, s3 in sorted(pts, key=lambda p: p[0]):
                v, e = ((g0['mean'], g0['se']), (100 * rem, None), (s3['mean'], s3['se']))[i]
                if prim:
                    if e is not None:
                        ax.errorbar([v], [y], xerr=[e], fmt='none', ecolor=BLUE, elinewidth=0.8, capsize=1.5, zorder=4)
                    ax.plot([v], [y], ls='none', marker='o', ms=4.4, mec=BLUE, mfc=BLUE, zorder=5)
                else:
                    ax.plot([v], [y], ls='none', marker='o', ms=2.6, mec=MUTED, mfc=MUTED, mew=0.5, zorder=3)
        if i in thr:
            ax.axvline(thr[i], color=INK, lw=0.8, ls=(0, (1.5, 1.5)), zorder=2)
        ax.set_ylim(0.2, 9.6)
        ax.set_yticks(ys, [r[0] for r in rows] if i == 0 else [''] * len(rows))
        ax.tick_params(axis='y', length=0)
        ax.grid(axis='x')
    from matplotlib.ticker import FixedLocator as FL, FuncFormatter
    a0, a1, a2 = axes
    a0.set_xscale('log')
    a0.set_xlim(1.8, 90)
    a0.xaxis.set_major_locator(FL([2, 5, 10, 20, 50]))
    a0.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f'{v:g}'))
    a0.xaxis.set_minor_formatter(NullFormatter())
    a0.set_xlabel('H − S1 base accuracy at 1 h (pp)')
    a1.set_xlim(78, 100.5)
    a1.set_xticks([80, 85, 90, 95, 100])
    a1.set_xlabel('Bias removed by S2 (%)')
    a2.axvline(0, color=INK2, lw=0.6, zorder=1)
    a2.set_xlim(-9, 0.6)
    a2.set_xticks([-8, -6, -4, -2, 0], ['−8', '−6', '−4', '−2', '0'])
    a2.set_xlabel('S3 − S2 novel accuracy at 7 d (pp)')
    fig.legend(handles=[Line2D([], [], ls='none', marker='o', ms=4.4, mec=BLUE, mfc=BLUE, label='primary setting, mean ± SE'),
                        Line2D([], [], ls='none', marker='o', ms=2.6, mec=MUTED, mfc=MUTED, label='other three settings'),
                        Line2D([], [], color=INK, lw=0.8, ls=(0, (1.5, 1.5)), label='threshold of the pre-specified rule')],
               loc='upper center', ncol=3, bbox_to_anchor=(0.56, 1.0))
    sublabels(fig, axes, ['(a) Recency bias', '(b) Removal by S2', '(c) Reversal by S3'])
    return save(fig, 'fig9_robustness')


# ---------------------------------------------------------------- Fig. 11: cost of full reprogramming
E5DS = ('cifar100', 'mini_imagenet', 'cub200', 'imagenet')
E5NAME = {'cifar100': 'CIFAR-100', 'mini_imagenet': 'miniImageNet', 'cub200': 'CUB-200', 'imagenet': 'ImageNet'}


def fig11():
    d = json.load(open(as_used('e5_cost/results/E5_results.json')))
    assert d['valid']
    fig = plt.figure(figsize=(COL_W, 3.75))
    a1 = fig.add_axes([0.16, 0.63, 0.8, 0.3])
    a2 = fig.add_axes([0.16, 0.13, 0.8, 0.33])
    g = d['growth']
    n = [x['sessions'] for x in g]
    rr = [x['ratio'] for x in g]
    a1.plot(n, rr, color=VIOLET, lw=1.2, zorder=3)
    for ds in E5DS:
        W = d['datasets'][ds]['W']
        k = len(W['sizes'])
        mk = dict(marker='D', ms=4.0, mec=VIOLET, mew=0.9, mfc=VIOLET if ds != 'cub200' else 'white')
        a1.plot([k], [W['ratio']], ls='none', zorder=4, **mk)
    W9 = d['datasets']['cifar100']['W']
    a1.annotate(f"{W9['ratio']:g}× after {len(W9['sizes'])} sessions", xy=(len(W9['sizes']), W9['ratio']), xytext=(-8, 7),
                textcoords='offset points', ha='right', va='bottom')
    a1.legend(handles=[Line2D([], [], ls='none', marker='D', ms=4.0, mec=VIOLET, mfc=VIOLET, label='CIFAR-100, miniImageNet, ImageNet'),
                       Line2D([], [], ls='none', marker='D', ms=4.0, mec=VIOLET, mfc='white', label='CUB-200')],
              loc='lower right', handletextpad=0.3, borderaxespad=0.1)
    a1.set_xlim(0.5, 16.5)
    a1.set_xticks([1, 4, 8, 12, 16])
    a1.set_ylim(0, 12.5)
    a1.set_xlabel('Sessions')
    a1.set_ylabel('Weight programmings,\nF / session-wise rule')
    a1.grid(axis='y')
    qmin = d['weight_programming']['q_min_C']
    xs = np.arange(len(E5DS))
    for j, (M, filled) in enumerate((('M2', True), ('M3', False))):
        ys = [d['datasets'][ds]['E']['break_even'][M]['S_nv']['4phase_2ops']['E_star_w_j'] for ds in E5DS]
        assert all(y > 0 for y in ys)
        a2.plot(xs + (j - 0.5) * 0.16, ys, ls='none', marker='o', ms=4.4, mec=INK, mew=0.9, mfc=INK if filled else 'white', zorder=4)
        for ds in E5DS:          # with the copy on chip, the rule uses less energy at any programming energy (E* <= 0)
            assert d['datasets'][ds]['E']['break_even'][M]['S_on']['4phase_2ops']['E_star_w_j'] <= 0
    a2.axhline(qmin * 100, color=INK2, lw=0.8, ls=(0, (1.5, 1.5)), zorder=2)
    a2.text(len(E5DS) - 0.55, qmin * 100 * 1.25, f'{qmin * 1e12:.0f} pC × 100 V', ha='right', va='bottom', fontsize=7.5)
    a2.set_yscale('log')
    a2.set_ylim(3e-9, 2e-5)
    a2.set_xlim(-0.5, len(E5DS) - 0.5)
    a2.set_xticks(xs, [E5NAME[ds] for ds in E5DS])
    a2.tick_params(axis='x', length=0)
    a2.set_ylabel('Break-even energy per\nweight programming (J)')
    a2.grid(axis='y', which='major')
    a2.legend(handles=[Line2D([], [], ls='none', marker='o', ms=4.4, mec=INK, mfc=INK, label='unit clock-gated when idle'),
                       Line2D([], [], ls='none', marker='o', ms=4.4, mec=INK, mfc='white', label='unit power-gated (lower bound)')],
              loc='upper right', handletextpad=0.3, borderaxespad=0.1)
    sublabels(fig, [a1, a2], ['(a) Growth of the programming count', '(b) Energy break-even, copy of F not counted'])
    return save(fig, 'fig11_cost')


if __name__ == '__main__':
    todo = sys.argv[1:] or ['fig2', 'fig3', 'fig4', 'fig5', 'fig6', 'fig7', 'fig8', 'fig9', 'fig11']
    for f in todo:
        print(globals()[f]())
