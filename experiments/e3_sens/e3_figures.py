"""E3 figures (matplotlib, Agg): A mechanism, B sensitivity, C open vs closed loop, D floor mapping.
Only reads the decision structure built by e3_simulation.py; figures are never part of a rule."""
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt   # noqa: E402
import numpy as np                # noqa: E402

VARIANT_SHORT = {'1': 'as is', '2': 'mu const', '3': 'spread 0', '4': 'one exp.', '5': 'no read n.'}


def _tests(block, metric):
    return [t for t in block['tests'] if t['metric'] == metric]


def fig_mechanism(D, base, allowed):
    S = D['M']
    fig, axes = plt.subplots(1, len(S), figsize=(3.2 * len(S), 3.4), squeeze=False)
    for ax, s in zip(axes[0], S):
        v = ['1', '2', '3', '4', '5']
        y = [s['r_max'][k] for k in v]
        ax.bar(range(5), y, color=['0.35', 'C0', 'C1', 'C2', 'C3'])
        r1 = s['r_max']['1']
        ax.axhline(r1 / 2, color='0.5', ls='--', lw=0.8)
        ax.axhline(r1 / 3, color='0.5', ls=':', lw=0.8)
        ax.set_xticks(range(5))
        ax.set_xticklabels([VARIANT_SHORT[k] for k in v], rotation=45, ha='right', fontsize=7)
        ax.set_title(f"{s['representation']} {s['device_model']}\n{s['role']}: {s['verdict'] if allowed else 'no verdict'}", fontsize=8)
        ax.set_ylabel('r_max of S2 - Hs (pp, IND)', fontsize=8)
    fig.suptitle('E3-A mechanism: residual of per-session recalibration by device-model variant (dashed 1/2, dotted 1/3 of as is)', fontsize=8)
    fig.tight_layout()
    path = base + '_E3-A_mechanism.png'
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def fig_sensitivity(D, base):
    P = D['S']
    x = np.arange(len(P))
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.6))
    a1.bar(x, [p['g0']['mean'] for p in P], yerr=[p['g0']['se'] for p in P], color='C0')
    a1.axhline(2.0, color='0.5', ls='--', lw=0.8)
    a1.set_ylabel('H - S1 base accuracy, 1 h after last write (pp)', fontsize=8)
    a2.bar(x - 0.2, [p['S2_Hs']['r_max'] for p in P], width=0.4, color='C3', label='r_max S2 - Hs (pp)')
    a2b = a2.twinx()
    a2b.plot(x + 0.2, [p['removal'] * 100 for p in P], 'ko', label='removal (%)')
    a2b.axhline(90, color='0.5', ls=':', lw=0.8)
    a2b.set_ylim(0, 105)
    a2.set_ylabel('r_max of S2 - Hs (pp, IND)', fontsize=8)
    a2b.set_ylabel('share of the bias removed by S2 (%)', fontsize=8)
    for ax in (a1, a2):
        ax.set_xticks(x)
        ax.set_xticklabels([p['id'] for p in P], fontsize=8)
    a1.set_title('G0-type effect (dashed: 2 pp)', fontsize=8)
    a2.set_title('residual of per-session recalibration and share removed (dotted: 90 %)', fontsize=8)
    fig.suptitle('E3-B sensitivity (CIFAR-100, CL2N, PCMLike; one factor changed at a time)', fontsize=9)
    fig.tight_layout()
    path = base + '_E3-B_sensitivity.png'
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def fig_open_loop(D, S_points, base):
    O = D['O']
    s = [p['drift_scale'] for p in O]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.6))
    a1.plot(s, [p['OL2_S2']['r_max'] for p in O], 'o-', label='OL2 (full nominal model) - S2')
    a1.plot(s, [p['OL1_S2']['r_max'] for p in O], 's-', label='OL1 (one nominal exponent) - S2')
    a1.axhline(1.0, color='0.5', ls='--', lw=0.8)
    a1.set_xscale('log')
    a1.minorticks_off()
    a1.set_xticks(s)
    a1.set_xticklabels([f'{v:g}' for v in s])
    a1.set_xlabel('true drift_scale (model assumes 1)', fontsize=8)
    a1.set_ylabel('r_max vs closed loop S2 (pp, IND)', fontsize=8)
    a1.legend(fontsize=7)
    byid = {p['id']: p for p in S_points}
    for pol, mk in (('S0', 'x'), ('S2', 'o'), ('OL1', 's'), ('OL2', '^'), ('OL2t', 'v'), ('Hs', 'd')):
        a2.plot(s, [byid[p['id']]['capture_1min'][pol] for p in O], mk + '-', label=pol)
    a2.set_xscale('log')
    a2.minorticks_off()
    a2.set_xticks(s)
    a2.set_xticklabels([f'{v:g}' for v in s])
    a2.set_xlabel('true drift_scale', fontsize=8)
    a2.set_ylabel('captured by newest session, 1 min (%)', fontsize=8)
    a2.legend(fontsize=7, ncol=2)
    fig.suptitle('E3-C open loop (model-based) vs closed loop (measured) under drift-parameter mismatch', fontsize=9)
    fig.tight_layout()
    path = base + '_E3-C_open_loop.png'
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def fig_floor(D, W, base, allowed):
    F = D['F']
    dn = W['dn']
    fig, axes = plt.subplots(1, 2 * len(F), figsize=(3.6 * 2 * len(F), 3.8), squeeze=False)
    for i, s in enumerate(F):
        a1, a2 = axes[0][2 * i], axes[0][2 * i + 1]
        for key, lab in (('S2_Hs_default', 'default mapping'), ('S2_Hs_floor', 'floor mapping')):
            a1.plot(range(len(dn)), [t['mean'] for t in _tests(s[key], 'capture')], 'o-', label=lab)
        a1.axhline(0, color='0.5', lw=0.8)
        a1.set_title(f"{s['representation']} {s['device_model']} ({s['role']})\ncapture, S2 - Hs (pp, IND)", fontsize=8)
        d = [t for t in s['F2_tests']['tests'] if t['metric'] == 'acc_all']
        a2.errorbar(range(len(dn)), [t['mean'] for t in d], yerr=[t['hi90'] - t['mean'] for t in d], fmt='o-')
        a2.axhline(1.0, color='0.5', ls='--', lw=0.8)
        a2.axhline(0, color='0.5', lw=0.8)
        a2.set_title(f"{s['verdict'] if allowed else 'no verdict'}\nall-class accuracy, S2 default - floor (pp)", fontsize=8)
        for ax in (a1, a2):
            ax.set_xticks(range(len(dn)))
            ax.set_xticklabels(dn, rotation=45, ha='right', fontsize=7)
        a1.legend(fontsize=7)
    fig.suptitle('E3-D floor mapping (both devices >= flat-exponent boundary, PCMLike); error bars: upper end of the 90 % CI, dashed: +1 pp', fontsize=9)
    fig.tight_layout()
    path = base + '_E3-D_floor.png'
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def make_all(D, cfg, W, base, allowed=True):
    paths = []
    if 'M' in D:
        paths.append(fig_mechanism(D, base, allowed))
    if 'S' in D:
        paths.append(fig_sensitivity(D, base))
    if 'O' in D and 'S' in D:
        paths.append(fig_open_loop(D, D['S'], base))
    if 'F' in D:
        paths.append(fig_floor(D, W, base, allowed))
    return paths
