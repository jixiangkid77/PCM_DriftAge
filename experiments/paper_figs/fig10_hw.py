"""Fig. 10: the recalibration unit (block diagram of rtl/swr_unit.v) and its cost for B1-B6: cell area and tt f_max before
layout (E4.1) and after detailed routing and extraction (E4.3). Numbers only from results/E41_results.json and
results/E43_results.json (path overridable with E43_JSON for a code test). Output: figures/fig10_hardware.pdf and a preview."""
import json
import os

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.legend_handler import HandlerTuple
from matplotlib.patches import FancyBboxPatch, Patch

from figstyle import TXT_W, INK, INK2, MUTED, GRID, BLUE, ORANGE, sublabels, save

HERE = os.path.dirname(os.path.abspath(__file__))
E4 = os.path.join(os.environ.get('R', os.path.dirname(HERE)), 'e4_hw')
E43 = os.environ.get('E43_JSON', f'{E4}/results/E43_results.json')
CFG = json.load(open(f'{E4}/e4_config.json'))['part_b']['configs']
TICK = {c['id']: c['id'] for c in CFG}


def box(ax, x, y, w, h, text, fc='white', ec=INK2, lw=0.8, fs=7.2, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.0,rounding_size=0.012', fc=fc, ec=ec, lw=lw))
    ax.text(x + w / 2, y + h / 2, text, ha='center', va='center', fontsize=fs, fontweight='bold' if bold else 'normal', linespacing=1.15)


def arrow(ax, p, q, text=None, dx=0.0, dy=0.0, ha='center', va='bottom', color=INK2):
    ax.annotate('', xy=q, xytext=p, arrowprops=dict(arrowstyle='-|>', lw=0.8, color=color, shrinkA=0, shrinkB=0, mutation_scale=7))
    if text:
        ax.text((p[0] + q[0]) / 2 + dx, (p[1] + q[1]) / 2 + dy, text, ha=ha, va=va, fontsize=6.8, color=INK2)


def diagram(ax):
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.axis('off')
    ax.add_patch(FancyBboxPatch((0.22, 0.03), 0.77, 0.90, boxstyle='round,pad=0.0,rounding_size=0.02', fc='none', ec=MUTED, lw=0.7, ls=(0, (3, 2))))
    ax.text(0.605, 0.945, 'one gain per session', ha='center', va='bottom', fontsize=7.2, color=INK2)
    box(ax, 0.27, 0.63, 0.34, 0.24, 'session slots:\n$t_p$, $m$, first column,\nreference, gain')
    box(ax, 0.67, 0.67, 0.28, 0.16, 'clock table\n$T_m$ = 60 s × 1.2$^m$')
    box(ax, 0.27, 0.36, 0.34, 0.17, 'scheduler: due if\n$t - t_p \\geq T_m$')
    box(ax, 0.67, 0.36, 0.28, 0.17, 'gain =\nref / Σ|read|')
    box(ax, 0.27, 0.08, 0.68, 0.17, '$P$ lanes: score × gain\nof the column\'s session', fc='#f4f3ef')
    ax.text(0.11, 0.75, 'programming\nevents', ha='center', va='center', fontsize=7.0)
    ax.text(0.11, 0.445, 'time $t$', ha='center', va='center', fontsize=7.0)
    ax.text(0.11, 0.165, 'column\nscores', ha='center', va='center', fontsize=7.0)
    arrow(ax, (0.18, 0.75), (0.27, 0.75))
    arrow(ax, (0.18, 0.445), (0.27, 0.445))
    arrow(ax, (0.18, 0.165), (0.27, 0.165))
    arrow(ax, (0.67, 0.75), (0.61, 0.75))
    arrow(ax, (0.44, 0.63), (0.44, 0.53))
    arrow(ax, (0.61, 0.445), (0.67, 0.445))
    ax.annotate('', xy=(0.61, 0.66), xytext=(0.81, 0.53), arrowprops=dict(arrowstyle='-|>', lw=0.8, color=INK2,
                connectionstyle='angle,angleA=90,angleB=0', mutation_scale=7))
    arrow(ax, (0.44, 0.36), (0.44, 0.25))


def data(fig, a_area, a_f):
    e41 = {r['id']: r for r in json.load(open(f'{E4}/results/E41_results.json'))['runs']}
    d = json.load(open(E43))
    r43 = {r['id']: r for r in d['runs']}
    ids = [c['id'] for c in CFG]
    x = np.arange(len(ids))
    ok = [bool(r43.get(i, {}).get('impl_valid')) for i in ids]
    pre = [e41[i]['area_um2'] / 1e3 for i in ids]
    post = [r43[i]['cell_area_um2'] / 1e3 if ok[k] else np.nan for k, i in enumerate(ids)]
    a_area.bar(x - 0.19, pre, width=0.36, color=GRID, edgecolor=INK2, lw=0.6)
    a_area.bar(x + 0.19, post, width=0.36, color=BLUE, edgecolor=BLUE, lw=0.6)
    for k in range(len(ids)):
        if not ok[k]:
            a_area.plot([x[k] + 0.19], [4], ls='none', marker='x', ms=4.5, mew=1.1, color=BLUE, clip_on=False, zorder=4)
    a_area.set_xticks(x, ids)
    a_area.tick_params(axis='x', length=0)
    a_area.set_ylabel('Cell area (10$^3$ µm$^2$)')
    a_area.set_ylim(0, max(v for v in pre + post if np.isfinite(v)) * 1.08)
    a_area.grid(axis='y')
    fpre = [e41[i]['f_max_mhz'] for i in ids]
    fpost = [r43[i]['tt']['f_max_mhz'] if ok[k] else np.nan for k, i in enumerate(ids)]
    drv = [ok[k] and any(r43[i]['tt']['drv_violations'].values()) for k, i in enumerate(ids)]
    a_f.axhline(100, color=INK2, lw=0.8, ls=(0, (2, 2)), zorder=1)
    a_f.plot(x - 0.12, fpre, ls='none', marker='o', ms=4.2, mfc='white', mec=INK2, mew=0.9, zorder=3)
    lo = min(v for v in fpre + fpost if np.isfinite(v))
    for k in range(len(ids)):
        if ok[k]:
            a_f.plot([x[k] + 0.12], [fpost[k]], ls='none', marker='o', ms=4.2, mfc='white' if drv[k] else BLUE, mec=BLUE, mew=1.0, zorder=3)
        else:
            a_f.plot([x[k] + 0.12], [lo - 6], ls='none', marker='x', ms=4.5, mew=1.1, color=BLUE, zorder=3)
    a_f.set_xticks(x, ids)
    a_f.tick_params(axis='x', length=0)
    a_f.set_ylabel('tt $f_{max}$ (MHz)')
    hi = max(v for v in fpre + fpost if np.isfinite(v))
    a_f.set_ylim(10 * np.floor((lo - 10) / 10), 10 * np.ceil((hi + 4) / 10))
    a_f.grid(axis='y')
    hs = [(Patch(fc=GRID, ec=INK2, lw=0.6), Line2D([], [], ls='none', marker='o', ms=4.2, mfc='white', mec=INK2)),
          (Patch(fc=BLUE, ec=BLUE), Line2D([], [], ls='none', marker='o', ms=4.2, mfc=BLUE, mec=BLUE)),
          Line2D([], [], ls='none', marker='o', ms=4.2, mfc='white', mec=BLUE)]
    labs = ['pre-layout', 'post-layout', 'post-layout, slew or capacitance violations']
    if not all(ok):
        hs.append(Line2D([], [], ls='none', marker='x', ms=4.5, mew=1.1, color=BLUE))
        labs.append('not routed')
    fig.legend(hs, labs, handler_map={tuple: HandlerTuple(ndivide=None, pad=0.6)}, loc='upper left', bbox_to_anchor=(0.455, 1.0),
               ncol=2, handlelength=2.2, columnspacing=1.0, borderaxespad=0.1)


def main():
    fig = plt.figure(figsize=(TXT_W, 2.6))
    a0 = fig.add_axes([0.0, 0.16, 0.40, 0.82])
    a1 = fig.add_axes([0.47, 0.20, 0.225, 0.62])
    a2 = fig.add_axes([0.765, 0.20, 0.225, 0.62])
    diagram(a0)
    data(fig, a1, a2)
    sublabels(fig, [a0, a1, a2], ['(a) Unit', '(b) Cell area', '(c) Maximum clock frequency, tt'])
    return save(fig, 'fig10_hardware')


if __name__ == '__main__':
    print(main())
