"""Fig. 10 of the revised manuscript: the unit of the rule (block diagram of rtl/swr_unit_t.v of E4.4: joint reads, trigger
input, read request, restarted clock) and the cost of the unit of the first version (B1, B2), of the unit of the rule (T1-T5)
and of the CNd normalizer (N1, N2): cell area and tt f_max before layout (E4.1, E4.4) and after detailed routing and
extraction (E4.3, E4.4). N3 (1,024 columns, 550,379.1 um2) is in Table 5 only. Numbers only from results/E41_results.json,
E43_results.json and the E4.4 records. Output: FIGDIR/fig10_hardware_v7.pdf (v7 of this script: exponent m and upright subscripts in the restart-clock label,
"typical corner" in place of "tt"; fig10_hw_e44.py and fig10_hw.py, the figure of the first version,
are left unchanged)."""
import json
import os

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.legend_handler import HandlerTuple
from matplotlib.patches import FancyBboxPatch, Patch

from figstyle import TXT_W, INK2, MUTED, GRID, BLUE, ORANGE, sublabels, save

HERE = os.path.dirname(os.path.abspath(__file__))
E4 = os.path.join(os.environ.get('R', os.path.dirname(HERE)), 'e4_hw')
IDS = ['B1', 'B2', 'T1', 'T2', 'T3', 'T4', 'T5', 'N1', 'N2']


def box(ax, x, y, w, h, text, fc='white', ec=INK2, lw=0.8, fs=6.6):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.0,rounding_size=0.012', fc=fc, ec=ec, lw=lw))
    ax.text(x + w / 2, y + h / 2, text, ha='center', va='center', fontsize=fs, linespacing=1.12)


def arrow(ax, p, q, color=INK2):
    ax.annotate('', xy=q, xytext=p, arrowprops=dict(arrowstyle='-|>', lw=0.8, color=color, shrinkA=0, shrinkB=0, mutation_scale=7))


def diagram(ax):
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.axis('off')
    ax.add_patch(FancyBboxPatch((0.25, 0.02), 0.74, 0.93, boxstyle='round,pad=0.0,rounding_size=0.02', fc='none', ec=MUTED, lw=0.7,
                                ls=(0, (3, 2))))
    box(ax, 0.29, 0.73, 0.33, 0.18, 'session slots: $t_{\\mathrm{p}}$, $m$,\nfirst column,\nreference, gain')
    box(ax, 0.66, 0.79, 0.30, 0.12, 'session clock\n60 s × 1.2$^m$')
    box(ax, 0.66, 0.60, 0.30, 0.13, 'restart clock\n$\\tau_{\\mathrm{rs}}$ × $r_{\\mathrm{rs}}^{m}$', ec=ORANGE)
    box(ax, 0.29, 0.40, 0.33, 0.25, 'scheduler: joint read\nwhen a clock is due,\non a trigger or\na read request', ec=ORANGE)
    box(ax, 0.66, 0.33, 0.30, 0.18, 'per session:\ngain = ref / Σ|read|\n(all sessions)', ec=ORANGE)
    box(ax, 0.29, 0.06, 0.67, 0.15, '$P$ lanes: score × gain\nof the column\'s session', fc='#f4f3ef')
    left = [(0.82, 'programming\nevents'), (0.585, 'time $t$'), (0.50, 'trigger'), (0.43, 'read request'),
            (0.30, 'row reads'), (0.135, 'column\nscores')]
    for y, t in left:
        ax.text(0.125, y, t, ha='center', va='center', fontsize=6.4, color=ORANGE if t in ('trigger', 'read request', 'row reads') else 'black')
    arrow(ax, (0.215, 0.82), (0.29, 0.82))
    for y in (0.585, 0.50, 0.43):
        arrow(ax, (0.215, y), (0.29, y))
    ax.annotate('', xy=(0.66, 0.36), xytext=(0.215, 0.30), arrowprops=dict(arrowstyle='-|>', lw=0.8, color=ORANGE, shrinkA=0, shrinkB=0,
                mutation_scale=7, connectionstyle='angle,angleA=0,angleB=90'))
    arrow(ax, (0.215, 0.135), (0.29, 0.135))
    arrow(ax, (0.66, 0.85), (0.62, 0.85))
    arrow(ax, (0.66, 0.665), (0.62, 0.60))
    arrow(ax, (0.455, 0.73), (0.455, 0.65))
    arrow(ax, (0.62, 0.47), (0.66, 0.44))
    ax.plot([0.96, 0.978, 0.978, 0.50], [0.42, 0.42, 0.935, 0.935], color=INK2, lw=0.8, solid_joinstyle='miter')
    arrow(ax, (0.50, 0.935), (0.50, 0.91))
    arrow(ax, (0.81, 0.33), (0.81, 0.21))
    ax.text(0.625, 0.952, 'one gain per session; orange: added for the rule', ha='center', va='bottom', fontsize=6.4, color=INK2)


def records():
    e41 = {r['id']: r for r in json.load(open(f'{E4}/results/E41_results.json'))['runs']}
    e43 = {r['id']: r for r in json.load(open(f'{E4}/results/E43_results.json'))['runs']}
    pre = json.load(open(f'{E4}/results/E44_pre_T1+T2+T3+T4+T5+N1+N2.json'))
    assert pre['valid']
    e44 = {r['id']: r for r in pre['runs']}
    post = {}
    for i in ('T1', 'T2', 'N1', 'N2'):
        d = json.load(open(f'{E4}/results/E44_post_{i}.json'))
        if d['global_valid'] and d['runs'][0]['impl_valid']:
            post[i] = d['runs'][0]
    assert sorted(post) == ['N1', 'T1', 'T2']
    PRE = {i: (e41[i] if i.startswith('B') else e44[i]) for i in IDS}
    POST = {i: (e43[i] if i.startswith('B') else post.get(i)) for i in IDS}
    return PRE, POST


def data(fig, a_area, a_f):
    PRE, POST = records()
    x = np.arange(len(IDS)) + np.array([0, 0, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0, 1.0])
    ok = [POST[i] is not None for i in IDS]
    pre = [PRE[i]['area_um2'] / 1e3 for i in IDS]
    post = [POST[i]['cell_area_um2'] / 1e3 if ok[k] else np.nan for k, i in enumerate(IDS)]
    a_area.bar(x - 0.19, pre, width=0.36, color=GRID, edgecolor=INK2, lw=0.6)
    a_area.bar(x + 0.19, post, width=0.36, color=BLUE, edgecolor=BLUE, lw=0.6)
    for k in range(len(IDS)):
        if not ok[k]:
            a_area.plot([x[k] + 0.19], [6], ls='none', marker='x', ms=4.0, mew=1.0, color=BLUE, clip_on=False, zorder=4)
    a_area.set_xticks(x, IDS)
    a_area.tick_params(axis='x', length=0, labelsize=6.4)
    a_area.set_ylabel('Cell area (10$^3$ µm$^2$)')
    a_area.set_ylim(0, max(v for v in pre + post if np.isfinite(v)) * 1.08)
    a_area.grid(axis='y')
    fpre = [PRE[i]['f_max_mhz'] for i in IDS]
    fpost = [POST[i]['tt']['f_max_mhz'] if ok[k] else np.nan for k, i in enumerate(IDS)]
    drv = [ok[k] and any(POST[i]['tt']['drv_violations'].values()) for k, i in enumerate(IDS)]
    a_f.axhline(100, color=INK2, lw=0.8, ls=(0, (2, 2)), zorder=1)
    a_f.plot(x - 0.12, fpre, ls='none', marker='o', ms=3.8, mfc='white', mec=INK2, mew=0.9, zorder=3)
    lo = min(v for v in fpre + fpost if np.isfinite(v))
    for k in range(len(IDS)):
        if ok[k]:
            a_f.plot([x[k] + 0.12], [fpost[k]], ls='none', marker='o', ms=3.8, mfc='white' if drv[k] else BLUE, mec=BLUE, mew=1.0, zorder=3)
        else:
            a_f.plot([x[k] + 0.12], [lo - 6], ls='none', marker='x', ms=4.0, mew=1.0, color=BLUE, zorder=3)
    a_f.set_xticks(x, IDS)
    a_f.tick_params(axis='x', length=0, labelsize=6.4)
    a_f.set_ylabel('$f_{\\mathrm{max}}$, typical corner (MHz)')
    hi = max(v for v in fpre + fpost if np.isfinite(v))
    a_f.set_ylim(10 * np.floor((lo - 10) / 10), 10 * np.ceil((hi + 4) / 10))
    a_f.grid(axis='y')
    hs = [(Patch(fc=GRID, ec=INK2, lw=0.6), Line2D([], [], ls='none', marker='o', ms=3.8, mfc='white', mec=INK2)),
          (Patch(fc=BLUE, ec=BLUE), Line2D([], [], ls='none', marker='o', ms=3.8, mfc=BLUE, mec=BLUE)),
          Line2D([], [], ls='none', marker='o', ms=3.8, mfc='white', mec=BLUE),
          Line2D([], [], ls='none', marker='x', ms=4.0, mew=1.0, color=BLUE)]
    labs = ['pre-layout', 'post-layout', 'post-layout, slew or capacitance violations', 'no post-layout record']
    fig.legend(hs, labs, handler_map={tuple: HandlerTuple(ndivide=None, pad=0.6)}, loc='upper left', bbox_to_anchor=(0.455, 1.0),
               ncol=2, handlelength=2.2, columnspacing=1.0, borderaxespad=0.1)


def main():
    fig = plt.figure(figsize=(TXT_W, 2.75))
    a0 = fig.add_axes([0.0, 0.15, 0.42, 0.84])
    a1 = fig.add_axes([0.485, 0.20, 0.235, 0.60])
    a2 = fig.add_axes([0.775, 0.20, 0.215, 0.60])
    diagram(a0)
    data(fig, a1, a2)
    sublabels(fig, [a0, a1, a2], ['(a) Unit of the rule', '(b) Cell area', '(c) Maximum clock frequency'])
    return save(fig, 'fig10_hardware_v7')


if __name__ == '__main__':
    print(main())
