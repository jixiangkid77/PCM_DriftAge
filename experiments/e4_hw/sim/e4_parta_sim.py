"""E4 Part A engine (NumPy only): the session-wise recalibration rule as the hardware of rtl/ computes it, on the same
devices and random draws as E2 (IND read model), next to the floating-point policies of E2.

It re-uses the E2 engine (../../e2_comp/e2_sim.py, unchanged) for programming, random streams, groupings and the
floating-point log clock, and adds these hardware variants:
  HWe_F<F>        per-evaluation recalibration; gain = round(ref / now * 2^F) / 2^F, saturated at (2^(I_G+F) - 1) / 2^F
                  (the divider of rtl/swr_div.v on ideal read-outs); same reads as the E2 policy S2 -> only the gain
                  arithmetic differs.
  HWHs_F<F>       the simultaneous control Hs of E2 with the same gain arithmetic (same reads as Hs); the control of
                  the hardware labels in A2b, so that both sides of every hardware comparison use the same arithmetic.
  HWl_F<F>_p<p>   log clock of the hardware: the read at 60 s is the reference and the gain is exactly 1 until the next
                  read; later reads at the integer ages round(60 s * r^(m + p)) (rtl/swr_lut.v for p = 0); every read
                  uses the random draw of the E2 read with the same clock key (E2 policy S2r<r>_p<p>).
  HWl_Finf_p<p>   as HWl without gain rounding (report only: separates the clock of the hardware from the rounding).
  HW1_F<F>_p<p>   as HWl, but the read-out of a group is sum(G+ + G-) of its devices (one read with all inputs on,
                  both devices of every pair; includes the devices programmed to zero) instead of mean |G+ - G-|
                  (per-weight reads). Secondary, report only.
Read-out for S2, HWe, HWHs and HWl: mean |w| over the group's weights (E2 calibration.readout; per-weight reads).
Ideal peripherals, as in every simulation of the paper: scores are not quantized.
"""
import os
import sys
import numpy as np
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
E2_DIR = os.path.normpath(os.path.join(HERE, '..', '..', 'e2_comp'))
if E2_DIR not in sys.path:
    sys.path.insert(0, E2_DIR)
import e2_sim as es                      # noqa: E402  E2 engine (unchanged)
fs = es.fs                               # E1 engine (random streams, group factor)

CAL_DELAY = es.CAL_DELAY
METRICS = list(es.METRICS)               # acc_base, acc_novel, acc_all, capture, old_to_new, to_younger


def quantize(g, F, I_G):
    """gain of the divider: floor(g * 2^F + 1/2), saturated to I_G + F bits, as a real number."""
    q = np.floor(np.asarray(g, dtype=float) * (1 << F) + 0.5)
    return np.minimum(q, float((1 << (I_G + F)) - 1)) / (1 << F)


def hw_instants(age_max, r_num, r_den, p, entries):
    """calibration ages of the hardware for clock phase p: the reference read at 60 s, then round(60 s * r^(m + p)) for
    m = 1, 2, ... (p = 0; exact rationals, identical to rtl/swr_lut.v) or m = 0, 1, ... (p > 0), at most `entries` reads.
    Returns [(age, e2_key)]: e2_key is the E2 clock key whose random draw the read uses (E2 key m + 1 <-> nominal age
    60 s * r^(m + p)); None marks the reference read (E2 IND reference draw)."""
    out = [(CAL_DELAY, None)]
    m = 1 if p == 0 else 0
    while len(out) < entries:
        if p == 0:
            age = int(Fraction(int(CAL_DELAY)) * Fraction(r_num, r_den) ** m + Fraction(1, 2))
        else:
            age = int(np.floor(CAL_DELAY * (r_num / r_den) ** (m + p) + 0.5))
        if age > age_max:
            break
        out.append((float(age), m + 1))
        m += 1
    return out


def latest_hw(age, inst):
    """index into inst of the latest read at or before `age` (inst sorted by age)."""
    k = 0
    for i, (a, _) in enumerate(inst):
        if a <= age + 1e-9:
            k = i
        else:
            break
    return k


def simulate(task_for_seed, model, seeds, write_times, dts, F_list, I_G, phases, ratio, ratio_index, r_num, r_den,
             entries, log=print):
    K = len(write_times) - 1
    t_end = write_times[-1] + dts[-1]
    POL = ['S2', 'Hs'] + [es.clock_name(ratio, p) for p in phases] + [f'HWe_F{F}' for F in F_list]
    POL += [f'HWHs_F{F}' for F in F_list]
    POL += [f'HWl_F{F}_p{p:g}' for F in F_list for p in phases] + [f'HW1_F{F}_p{p:g}' for F in F_list for p in phases]
    POL += [f'HWl_Finf_p{p:g}' for p in phases]
    nS, nP, nJ = len(seeds), len(POL), len(dts)
    res = {m: np.full((nS, nP, K + 1, nJ), np.nan) for m in METRICS}
    res['n_hw_reads'] = np.zeros((len(phases), K + 1), dtype=np.int64)   # reads per session group until t_end
    inst = {p: hw_instants(t_end, r_num, r_den, p, entries) for p in phases}
    for qi, p in enumerate(phases):
        for jj in range(K + 1):
            res['n_hw_reads'][qi, jj] = sum(1 for a, _ in inst[p] if a <= t_end - write_times[jj] + 1e-9)
    for si, seed in enumerate(seeds):
        task = task_for_seed(seed)
        fs.check_task(task)
        P, sess, Q, L = task['P'], task['sess'], task['Q'], task['L']
        C, d = P.shape
        arr, _ = es.program(model, task, seed)
        t_write = np.asarray(write_times, dtype=float)[sess]
        z_ref = fs.rng_for(seed, es.STREAM_REF).standard_normal((2, C, d))
        REF = np.abs(arr.weights_at(np.arange(C), np.full(C, CAL_DELAY), z_ref)).mean(1)          # E2 IND reference
        g_ref = arr.model.drift_and_read(arr.g_prog, arr.nu, np.full(C, CAL_DELAY)[None, :, None], z_ref)
        REF1 = g_ref.sum(axis=(0, 2))                                                             # sum(G+ + G-) at 60 s
        log_cache, hw_cache, hw1_cache = {}, {}, {}
        qsess = sess[L]
        for k in range(K + 1):
            cols = np.where(sess <= k)[0]
            Ck = len(cols)
            qm = qsess <= k
            Qk, Lk, qs = Q[qm], L[qm], qsess[qm]
            base_q, novel_q, old_q = qs == 0, (qs >= 1), qs < k
            sc = sess[cols]
            new_cols = sc == k
            sess_idx = [np.where(sc == jj)[0] for jj in range(k + 1)]
            nb = sc > 0
            for j, dt in enumerate(dts):
                t_eval = write_times[k] + dt
                z = fs.rng_for(seed, es.STREAM_READ, k, j).standard_normal((2, Ck, d))
                W_S = arr.weights_at(cols, t_eval - t_write[cols], z)
                W_H = arr.weights_at(cols, np.full(Ck, t_eval - write_times[0]), z)
                Y_S = Qk @ W_S.T
                Y_H = Y_S.copy()
                if nb.any():
                    Y_H[:, nb] = Qk @ W_H[nb].T
                zc = fs.rng_for(seed, es.STREAM_CALREAD, k, j).standard_normal((2, Ck, d))
                absc_S = np.abs(arr.weights_at(cols, t_eval - t_write[cols], zc)).mean(1)
                absc_H = absc_S.copy()
                if nb.any():
                    absc_H[nb] = np.abs(arr.weights_at(cols[nb], np.full(int(nb.sum()), t_eval - write_times[0]),
                                                       zc[:, nb])).mean(1)
                ref = REF[cols]
                g_S2 = fs._group_factor(ref, absc_S, sc, k + 1)                   # per group (E2 'S2', IND)
                g_Hs = fs._group_factor(ref, absc_H, sc, k + 1)                   # E2 'Hs', IND
                gains = {'S2': (Y_S, g_S2[sc]), 'Hs': (Y_H, g_Hs[sc])}
                for F in F_list:
                    gains[f'HWe_F{F}'] = (Y_S, quantize(g_S2, F, I_G)[sc])
                    gains[f'HWHs_F{F}'] = (Y_H, quantize(g_Hs, F, I_G)[sc])
                for qi, ph in enumerate(phases):
                    a_log = np.empty(Ck)
                    g_hw = np.empty(k + 1)                                        # ratio before quantization
                    g_hw1 = np.empty(k + 1)
                    unit = np.zeros(k + 1, dtype=bool)                            # gain exactly 1 (reference instant)
                    for jj in range(k + 1):
                        cj = cols[sess_idx[jj]]
                        age = t_eval - write_times[jj]
                        key_m, age_cal = es.clock_index(age, ratio, ph)           # E2 float clock
                        key = (qi, jj, key_m)
                        if key not in log_cache:
                            zl = fs.rng_for(seed, es.STREAM_LOG0 + 10 * ratio_index + qi, jj, key_m).standard_normal((2, len(cj), d))
                            log_cache[key] = (zl, np.abs(arr.weights_at(cj, np.full(len(cj), age_cal), zl)).mean(1))
                        a_log[sess_idx[jj]] = log_cache[key][1]
                        hi = latest_hw(age, inst[ph])
                        hage, hkey = inst[ph][hi]
                        if hkey is None:
                            unit[jj] = True
                            g_hw[jj] = g_hw1[jj] = 1.0
                            continue
                        hk = (qi, jj, hkey)
                        if hk not in hw_cache:                            # same draw as the E2 read with this key
                            zl = fs.rng_for(seed, es.STREAM_LOG0 + 10 * ratio_index + qi, jj, hkey).standard_normal((2, len(cj), d))
                            hw_cache[hk] = np.abs(arr.weights_at(cj, np.full(len(cj), hage), zl)).mean(1)
                            gnow = arr.model.drift_and_read(arr.g_prog[:, cj], arr.nu[:, cj],
                                                            np.full(len(cj), hage)[None, :, None], zl)
                            hw1_cache[hk] = gnow.sum(axis=(0, 2))
                        g_hw[jj] = REF[cj].sum() / hw_cache[hk].sum()
                        g_hw1[jj] = REF1[cj].sum() / hw1_cache[hk].sum()
                    g_log = fs._group_factor(ref, a_log, sc, k + 1)
                    gains[es.clock_name(ratio, ph)] = (Y_S, g_log[sc])
                    for F in F_list:
                        gq = np.where(unit, 1.0, quantize(g_hw, F, I_G))
                        gq1 = np.where(unit, 1.0, quantize(g_hw1, F, I_G))
                        gains[f'HWl_F{F}_p{ph:g}'] = (Y_S, gq[sc])
                        gains[f'HW1_F{F}_p{ph:g}'] = (Y_S, gq1[sc])
                    gains[f'HWl_Finf_p{ph:g}'] = (Y_S, np.where(unit, 1.0, g_hw)[sc])
                for pi, name in enumerate(POL):
                    Y, g = gains[name]
                    pr = (Y * g).argmax(1)
                    ok = pr == Lk
                    sp = sc[pr]
                    res['acc_base'][si, pi, k, j] = ok[base_q].mean()
                    res['acc_all'][si, pi, k, j] = ok.mean()
                    if k >= 1:
                        res['acc_novel'][si, pi, k, j] = ok[novel_q].mean()
                        into_new = new_cols[pr]
                        res['capture'][si, pi, k, j] = into_new[base_q].mean()
                        res['old_to_new'][si, pi, k, j] = into_new[old_q].mean()
                        res['to_younger'][si, pi, k, j] = (sp > qs)[old_q].mean()
        log(f'  seed {seed}: done')
    return res, POL, inst
