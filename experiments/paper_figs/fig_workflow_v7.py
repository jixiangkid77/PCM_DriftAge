"""(v7: "90% CIs" and "95% CIs" without a space; otherwise identical to fig_workflow.py) Workflow figure of the revised manuscript (schematic; no data): the sequence that every simulation follows, from the
features to the pre-specified decisions. Added in the revision (Reviewer 2, comment 6). Run: python -B fig_workflow.py.
Output: FIGDIR/fig_workflow.pdf (default: figures/ next to this script), one column wide, every text 8 pt."""
import textwrap

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

from figstyle import COL_W, INK, INK2, GRID, save

# (stage, text) in the order of an evaluation; the wording follows Section V of the paper.
STAGES = [
    ('1  Features', 'CEC (and C-FSCIL) features, class-mean vectors; standard split or 50 random episodes'),
    ('2  Schedule', 'weekly sessions; staggered, simultaneous at day\u00a00 (control), or full reprogramming'),
    ('3  Models', 'PCM-like or Hermes device model, IND or SAME read; periphery, temperature where named'),
    ('4  Policies', 'baselines, the rule and its variants, comparators (CNd, F), simultaneous controls'),
    ('5  Metrics', 'accuracies (base, novel, older, newest, all) and misassignment rates, 1 min to 7 days'),
    ('6  Decisions', '28 tests against the control, 90% CIs inside \u00b11\u00a0pp, all must pass; '
                     '95% CIs for differences'),
]
WRAP = 46            # characters per line of the right-hand text at 8 pt
LINE = 8 * 1.22 / 72  # line height in inches
PAD = 0.04           # inner padding of a box, inches
GAP = 0.10           # vertical gap between boxes (holds the arrow), inches
LABEL_W = 0.80       # width of the stage label column, inches


def main():
    blocks = []
    for label, text in STAGES:
        lines = textwrap.wrap(text, WRAP)
        n = max(len(lines), label.count('\n') + 1)
        blocks.append((label, '\n'.join(lines), n * LINE + 2 * PAD))
    height = sum(b[2] for b in blocks) + GAP * (len(blocks) - 1) + 0.02
    fig = plt.figure(figsize=(COL_W, height))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, COL_W)
    ax.set_ylim(0, height)
    ax.axis('off')
    ax.set_xticks([])
    ax.set_yticks([])
    y = height - 0.01
    prev_bottom = None
    for label, text, h in blocks:
        top, bottom = y, y - h
        ax.add_patch(FancyBboxPatch((0.012, bottom), COL_W - 0.024, h, boxstyle='round,pad=0,rounding_size=0.03',
                                    fc='white', ec=INK2, lw=0.6))
        ax.add_patch(FancyBboxPatch((0.012, bottom), LABEL_W, h, boxstyle='round,pad=0,rounding_size=0.03',
                                    fc=GRID, ec=INK2, lw=0.6))
        ax.text(0.012 + PAD, top - PAD, label, ha='left', va='top', fontweight='bold', color=INK, linespacing=1.22)
        ax.text(0.012 + LABEL_W + PAD, top - PAD, text, ha='left', va='top', color=INK, linespacing=1.22)
        if prev_bottom is not None:
            ax.add_patch(FancyArrowPatch((0.012 + LABEL_W / 2, prev_bottom), (0.012 + LABEL_W / 2, top),
                                         arrowstyle='-|>', mutation_scale=6, lw=0.8, color=INK, shrinkA=0, shrinkB=0))
        prev_bottom = bottom
        y = bottom - GAP
    print(save(fig, 'fig_workflow_v7'))


if __name__ == '__main__':
    main()
