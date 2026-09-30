"""Shared figure style of PCM_DriftAge.
Widths are the \\columnwidth and \\textwidth of the two-column page, so figures are placed at 100 % scale and every text is 8 pt.
Colours: one fixed colour per policy in every figure (validated palette, all pairs pass the colour-vision checks);
line style and marker are a second channel for grayscale print. check_fit() rejects overlapping or clipped text."""
import os
import shutil
import subprocess

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

COL_W = 242.67355 / 72.27      # \columnwidth of the page, inches (3.36 in)
TXT_W = 505.12177 / 72.27      # \textwidth of the page, inches (6.99 in)
FIGDIR = os.environ.get('FIGDIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'figures'))
PREVIEW = os.environ.get('PREVIEW', '')     # folder for PNG previews; empty: no previews

INK, INK2, MUTED, GRID = '#0b0b0b', '#52514e', '#898781', '#e1e0d9'
BLUE, ORANGE, AQUA, VIOLET = '#2a78d6', '#eb6834', '#1baf7a', '#4a3aa7'
POLICY = {
    'S2':  dict(color=BLUE, ls='-', marker='o', mfc=BLUE, label='S2: session-wise recalibration'),
    'S2r': dict(color=BLUE, ls=(0, (4, 2)), marker='o', mfc='white', label='S2, logarithmic clock ($r$ = 1.2)'),
    'S1':  dict(color=ORANGE, ls='-', marker='s', mfc=ORANGE, label='S1: global gain'),
    'S3':  dict(color=AQUA, ls=(0, (1.2, 1.2)), marker='^', mfc=AQUA, label='S3: calibration at programming events'),
    'F':   dict(color=VIOLET, ls='-', marker='D', mfc=VIOLET, label='F: full reprogramming'),
    'H':   dict(color=INK2, ls='-', marker=None, mfc=INK2, label='H: simultaneous programming'),
    'Hs':  dict(color=MUTED, ls='-', marker=None, mfc=MUTED, label='Hs: H with session-wise recalibration'),
}

mpl.rcParams.update({
    'font.family': 'Liberation Sans', 'font.size': 8, 'axes.labelsize': 8, 'axes.titlesize': 8,
    'xtick.labelsize': 8, 'ytick.labelsize': 8, 'legend.fontsize': 8,
    'axes.linewidth': 0.6, 'axes.edgecolor': INK2, 'axes.labelcolor': INK, 'text.color': INK,
    'axes.spines.top': False, 'axes.spines.right': False, 'axes.axisbelow': True,
    'xtick.color': INK2, 'ytick.color': INK2, 'xtick.labelcolor': INK, 'ytick.labelcolor': INK,
    'xtick.major.width': 0.6, 'ytick.major.width': 0.6, 'xtick.minor.width': 0.4, 'ytick.minor.width': 0.4,
    'xtick.major.size': 2.5, 'ytick.major.size': 2.5, 'xtick.minor.size': 1.5, 'ytick.minor.size': 1.5,
    'xtick.major.pad': 2, 'ytick.major.pad': 2, 'axes.labelpad': 2,
    'grid.color': GRID, 'grid.linewidth': 0.5, 'grid.linestyle': '-',
    'lines.linewidth': 1.2, 'lines.markersize': 3.2, 'lines.markeredgewidth': 0.8,
    'legend.frameon': False, 'legend.handlelength': 2.4, 'legend.handletextpad': 0.5, 'legend.columnspacing': 1.2,
    'legend.borderaxespad': 0.2, 'legend.labelspacing': 0.3,
    'pdf.fonttype': 42, 'ps.fonttype': 42,
    'mathtext.fontset': 'custom', 'mathtext.rm': 'Liberation Sans', 'mathtext.it': 'Liberation Sans:italic',
    'mathtext.bf': 'Liberation Sans:bold', 'mathtext.sf': 'Liberation Sans', 'mathtext.cal': 'Liberation Sans',
    'mathtext.tt': 'Liberation Sans', 'mathtext.fallback': 'stix',
    'figure.dpi': 150, 'savefig.dpi': 600,
})
SERIF = 'Liberation Serif'      # Times New Roman metrics: the template asks for (a), (b), ... in 8 pt Times below each panel


def style(key, **kw):
    s = dict(POLICY[key])
    s.pop('label')
    s.update(kw)
    return s


def mean_se(d, axis=0):
    d = np.asarray(d, dtype=float)
    n = d.shape[axis]
    return d.mean(axis), d.std(axis, ddof=1) / np.sqrt(n)


def sublabels(fig, axes, texts, gap_pt=3):
    """Place (a), (b), ... centred below each panel, below its x-axis label (8 pt Times, template rule)."""
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    out = []
    for ax, t in zip(axes, texts):
        bb = ax.get_tightbbox(r).transformed(fig.transFigure.inverted())
        pos = ax.get_position()
        y = bb.y0 - gap_pt / 72 / fig.get_figheight()
        out.append(fig.text((pos.x0 + pos.x1) / 2, y, t, ha='center', va='top', fontfamily=SERIF, fontsize=8))
    return out


def _texts(fig, r):
    items = []
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for tick in axis._update_ticks():
                for lab in (tick.label1, tick.label2):
                    if lab.get_visible() and lab.get_text().strip():
                        items.append(lab)
            for lab in (axis.label, axis.get_offset_text()):
                if lab.get_visible() and lab.get_text().strip():
                    items.append(lab)
        items += [t for t in ax.texts if t.get_visible() and t.get_text().strip()]
        leg = ax.get_legend()
        if leg is not None:
            items += [t for t in leg.get_texts() if t.get_text().strip()]
    items += [t for t in fig.texts if t.get_visible() and t.get_text().strip()]
    for leg in fig.legends:
        items += [t for t in leg.get_texts() if t.get_text().strip()]
    return [(t, t.get_window_extent(r)) for t in items]


def check_fit(fig, tol=0.5):
    """Return a list of problems: text outside the figure, or two texts overlapping."""
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    boxes = _texts(fig, r)
    probs = []
    for t, b in boxes:
        if b.x0 < -tol or b.y0 < -tol or b.x1 > W + tol or b.y1 > H + tol:
            probs.append(f'outside: {t.get_text()!r}')
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            (t1, b1), (t2, b2) = boxes[i], boxes[j]
            w = min(b1.x1, b2.x1) - max(b1.x0, b2.x0)
            h = min(b1.y1, b2.y1) - max(b1.y0, b2.y0)
            if w > tol and h > tol:
                probs.append(f'overlap: {t1.get_text()!r} / {t2.get_text()!r}')
    return probs


def save(fig, stem):
    probs = check_fit(fig)
    assert not probs, probs
    os.makedirs(FIGDIR, exist_ok=True)
    pdf = f'{FIGDIR}/{stem}.pdf'
    fig.savefig(pdf)
    if PREVIEW:
        os.makedirs(PREVIEW, exist_ok=True)
        fig.savefig(f'{PREVIEW}/{stem}.png', dpi=250)
    w, h = fig.get_size_inches()
    plt.close(fig)
    if not shutil.which('pdffonts'):                  # poppler-utils; the font check is skipped without it
        return f'{stem}: {w:.2f} x {h:.2f} in (font embedding not checked: pdffonts not found)'
    fonts = subprocess.run(['pdffonts', pdf], capture_output=True, text=True).stdout.split('\n')[2:]
    fonts = [f for f in fonts if f.strip()]
    assert fonts and all(' yes ' in f for f in fonts), fonts
    return f'{stem}: {w:.2f} x {h:.2f} in, fonts embedded ({len(fonts)})'
