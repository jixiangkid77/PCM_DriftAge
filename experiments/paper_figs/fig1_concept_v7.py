"""Fig. 1 (v7: subscript p upright, as in the text; otherwise identical to fig1_concept_v6.py) (v6: panel (c) label of S2r without "(rule)"; otherwise identical to fig1_concept.py) (concept, schematic; no data): why session-by-session programming turns common-mode drift into a class-order bias,
and the three calibration schedules compared in this study. Illustrative curves G(t) = (1 + (t - t_p)/T0)^(-NU) with an
exaggerated NU so that the differences are visible; no axis carries numbers. Output: figures/fig1_concept.pdf and a preview."""
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from figstyle import TXT_W, INK, INK2, MUTED, GRID, POLICY, sublabels, save

NU, T0 = 0.12, 0.2               # exaggerated for the sketch
TP = [1.0, 8.0, 64.0]            # programming instants of sessions 1-3 (arbitrary units, logarithmic axis)
TE = 110.0                       # an evaluation instant shortly after the latest session
T_LO, T_HI = 0.5, 1000.0
SES = [dict(color=INK, ls='-', lw=1.3), dict(color=INK2, ls=(0, (5, 1.5)), lw=1.3), dict(color=MUTED, ls=(0, (1.5, 1.2)), lw=1.5)]
SCOL = [INK, INK2, MUTED]


def g(t, tp):
    t = np.asarray(t, dtype=float)
    out = np.full(t.shape, np.nan)
    m = t >= tp
    out[m] = (1 + (t[m] - tp) / T0) ** (-NU)
    return out


def main():
    fig = plt.figure(figsize=(TXT_W, 2.5))
    a1 = fig.add_axes([0.045, 0.29, 0.29, 0.66])
    a2 = fig.add_axes([0.405, 0.29, 0.17, 0.66])
    a3 = fig.add_axes([0.625, 0.29, 0.37, 0.66])
    t = np.logspace(np.log10(T_LO), np.log10(T_HI), 900)

    # (a) conductance after programming, session by session; the values read at the evaluation instant t
    for s in range(3):
        a1.plot(t, g(t, TP[s]), **SES[s], zorder=3)
        a1.plot([TE], g([TE], TP[s]), ls='none', marker='o', ms=3.8, mfc=SCOL[s], mec=SCOL[s], zorder=4)
    a1.axvline(TE, color=INK2, lw=0.7, ls=(0, (2, 2)), zorder=2)
    a1.set_xscale('log')
    a1.set_xlim(T_LO, T_HI)
    a1.set_ylim(0.30, 1.04)
    a1.minorticks_off()
    a1.set_xticks(TP + [TE], [f'$t_{{\\mathrm{{p}},{s + 1}}}$' for s in range(3)] + ['$t$'])
    a1.set_yticks([])
    a1.set_xlabel('Time (logarithmic)')
    a1.set_ylabel('Read conductance')
    a1.legend(handles=[Line2D([], [], **SES[s], label=f'session {s + 1}') for s in range(3)],
              loc='lower left', handlelength=2.0, borderaxespad=0.1)

    # (b) scores of one base-class query at t: its true class (session 1) and the closest class of session 3
    r3 = g([TE], TP[2])[0] / g([TE], TP[0])[0]          # the gain ratio of the sketch (session 3 over session 1)
    true_s, rival = 1.0, 0.93                            # scores with equal drift (illustrative)
    x = np.array([0.0, 1.0])
    a2.bar(x - 0.17, [true_s, true_s], width=0.3, color=SCOL[0], edgecolor=INK, lw=0.5)
    a2.bar(x + 0.17, [rival, rival * r3], width=0.3, color='white', edgecolor=SCOL[2], lw=1.0, hatch='////')
    a2.set_xticks(x, ['all at\n$t_{\\mathrm{p},1}$', 'session\nby session'])
    a2.tick_params(axis='x', length=0)
    a2.set_yticks([])
    a2.set_xlim(-0.55, 1.55)
    a2.set_ylim(0, 1.72)
    a2.set_ylabel('Score of one base-class query')
    a2.legend(handles=[Patch(facecolor=SCOL[0], edgecolor=INK, lw=0.5, label='true class (session 1)'),
                       Patch(facecolor='white', edgecolor=SCOL[2], lw=1.0, hatch='////', label='class of session 3')],
              loc='upper left', borderaxespad=0.1, handlelength=1.2)

    # (c) which gains are measured when: three sessions (rows) per schedule
    blocks = [('S1', 'S1: one global gain'), ('S3', 'S3: at programming events'), ('S2', 'S2r: per session, logarithmic clock')]
    for b, (key, lab) in enumerate(blocks):
        c = POLICY[key]['color']
        y0 = 8.4 - 4.2 * b
        lanes = [y0 - 0.9 * s for s in range(3)]
        a3.text(T_LO * 1.1, y0 + 0.75, lab, ha='left', va='bottom', color=INK)
        for s in range(3):
            a3.plot([TP[s], T_HI], [lanes[s]] * 2, color=GRID, lw=2.2, solid_capstyle='butt', zorder=1)
        if key == 'S1':
            for tc in (2.5, 20.0, TE, 500.0):
                live = [s for s in range(3) if TP[s] <= tc]
                a3.plot([tc, tc], [lanes[live[-1]] - 0.3, lanes[0] + 0.3], color=c, lw=2.0, solid_capstyle='butt', zorder=3)
        elif key == 'S3':
            for k, tp in enumerate(TP):
                for s in range(k + 1):
                    a3.plot([tp * 1.12], [lanes[s]], ls='none', marker='^', ms=4.2, mfc=c, mec=c, zorder=3)
        else:
            for s, tp in enumerate(TP):
                ks = tp + 0.4 * 2.6 ** np.arange(0, 12)
                ks = ks[ks < T_HI]
                a3.plot(ks, [lanes[s]] * len(ks), ls='none', marker='o', ms=3.0, mfc=c, mec=c, zorder=3)
    a3.set_xscale('log')
    a3.set_xlim(T_LO, T_HI)
    a3.set_ylim(-2.3, 9.9)
    a3.minorticks_off()
    a3.set_xticks(TP, [f'$t_{{\\mathrm{{p}},{s + 1}}}$' for s in range(3)])
    a3.set_yticks([])
    a3.spines['left'].set_visible(False)
    a3.set_xlabel('Time (logarithmic); one row per session')
    sublabels(fig, [a1, a2, a3], ['(a) Drift after programming', '(b) Scores at time $t$', '(c) Calibration schedules'])
    return save(fig, 'fig1_concept_v7')


if __name__ == '__main__':
    print(main())
