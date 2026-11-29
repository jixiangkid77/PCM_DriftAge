"""Self-tests of the E6 temperature model and engine (synthetic arrays only; no features needed).

  1  under T0 the thermal read equals the device model's read bit for bit (PCMLike and Hermes)
  2  at a constant temperature (relaxation, verify and read at T) the weights equal those under T0, for every E_a0 variant
  3  relaxation at T_A read at T_R: the apparent exponent is nu T_A / T_R (E_a0 = 0)
  4  both relaxation forms compose (pieces at one temperature equal one piece); 'kim' equals the closed form of Kim et
     al. 2011; 'lg2018' equals a numerical integration of Eq. (5) of Le Gallo et al. 2018 for a two-step history
  5  after a warm excursion and return the conductance stays below the isothermal one and its drift nearly stops
     until the effective time is caught up (Le Gallo and Sebastian 2020: resistance higher, stops increasing)
  6  a state-independent E_a0 scales every weight read at one temperature by one factor
  7  the reference read 60 s after a write equals the device model's reference whatever the write temperature
  8  the clock calibration times are those of e2_sim.clock_index; a trigger replaces the last clock calibration only
     if it is later
  9  daily histories: reproducible per seed, within T0 +- amp, constant over a day, a change only at a day start
"""
import sys
import numpy as np
import e6_sim as s6
import pcm_model as pm

ok_all = True


def check(name, cond, detail=''):
    global ok_all
    ok_all &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}{('  ' + detail) if detail else ''}")


rng = np.random.default_rng(0)
for mname, model in (('PCMLike', pm.PCMLikeModel()), ('Hermes', pm.HermesModel())):
    C, d = 12, 16
    W = rng.standard_normal((C, d)) * 0.3
    arr = pm.DifferentialArray(model, C, d, np.abs(W).max(), rng.standard_normal((2, C, d)), rng.standard_normal((2, C, d)))
    arr.program_columns(np.arange(C), W)
    tw = np.repeat(np.arange(4) * 7 * 86400.0, 3)
    t = tw.max() + 3600.0
    z = rng.standard_normal((2, C, d))
    H0 = s6.merged([])
    W0 = s6.weights(arr, np.zeros_like(arr.g_target), H0, tw, t, z)
    check(f'1 {mname}: T0 read = model read bit for bit', np.array_equal(W0, arr.weights_at(np.arange(C), t - tw, z)))
    worst = 0.0
    for T in (233.15, 320.0, 400.0):
        for spec in (('none',), ('flat', 0.21), ('ramp', 0.21, 0.08), ('ramp', 0.30, 0.04)):
            WT = s6.weights(arr, s6.ea0_of(model, arr.g_target, spec), s6.merged([(-1.0, T)]), tw, t, z)
            worst = max(worst, float(np.abs(WT - W0).max()))
    check(f'2 {mname}: constant temperature = T0', worst < 1e-12 * np.abs(W0).max(), f'largest difference {worst:.1e}')
    # 3 apparent exponent: one column, no read noise
    m2 = type(model)() if mname == 'PCMLike' else pm.HermesModel()
    m2.read_noise_scale = 0.0
    a2 = pm.DifferentialArray(m2, C, d, np.abs(W).max(), np.zeros((2, C, d)), np.zeros((2, C, d)))
    a2.program_columns(np.arange(C), W)
    TA, TR, age = 340.0, 300.0, 5e5
    Hs = s6.merged([(-1.0, TA), (age - 1e-3, TR)])
    W3 = s6.weights(a2, np.zeros_like(a2.g_target), Hs, np.zeros(C), age, np.zeros((2, C, d)))
    g3 = a2.g_prog * ((age + m2.t_0) / m2.t_0) ** (-a2.nu * TA / TR)
    expect = (g3[0] - g3[1]) / a2.scale
    rel = float(np.abs(W3 - expect).max() / np.abs(expect).max())
    check(f'3 {mname}: apparent exponent nu T_A / T_R', rel < 1e-6, f'largest relative difference {rel:.1e}')

# 4 relaxation forms
t0 = 20.0
for kind in ('lg2018', 'kim'):
    u1, _ = s6.relax([(-np.inf, s6.T0), (-1.0, 330.0), (500.0, 330.0)], 0.0, 5000.0, t0, kind)
    check(f'4 {kind}: pieces at one temperature compose', abs(u1 - 330.0 * np.log((5000.0 + t0) / t0)) < 1e-9 * u1)
nu, TA1, TA2, d1, d2 = 0.07, 300.0, 360.0, 1e4, 3e3
R1 = (d1 / t0 + 1.0) ** nu                         # Kim 2011 (read at T_A1 = T_R): R/R0 after d1 at T_A1
nuA2 = nu * TA2 / TA1                              # nu(T_A) proportional to T_A, read at T_R = T_A1
t_eff = t0 * R1 ** (1.0 / nuA2)
R2 = ((d2 + t_eff) / t0) ** nuA2
u2, _ = s6.relax(s6.merged([(-1.0, TA1), (d1, TA2)]), 0.0, d1 + d2, t0, 'kim')
check('4b kim: equals the closed form of Kim et al. 2011', abs(np.exp(nu * u2 / TA1) / R2 - 1) < 1e-10, f'{np.exp(nu * u2 / TA1):.6f} vs {R2:.6f}')
from scipy.integrate import solve_ivp
A = s6.LG_ES * s6.LG_RATE
Eb0 = s6.KB * TA1 * np.log(t0 / s6.tau_of('lg2018', TA1, t0))
f = lambda T: (lambda x, y: [A * np.exp(x) * np.exp(-y[0] / (s6.KB * T))])          # time as exp(x): dE_b/dx = t dE_b/dt
y1 = solve_ivp(f(TA1), [np.log(1e-6), np.log(d1)], [Eb0], rtol=1e-12, atol=1e-14).y[0, -1]   # from t = 1e-6 s: the front moves by < 1e-12 eV before
y2 = solve_ivp(lambda x, y: [A * np.exp(x) * np.exp(-y[0] / (s6.KB * TA2))], [np.log(d1), np.log(d1 + d2)], [y1], rtol=1e-12, atol=1e-14).y[0, -1]
u3, _ = s6.relax(s6.merged([(-1.0, TA1), (d1, TA2)]), 0.0, d1 + d2, t0, 'lg2018')
check('4c lg2018: equals the integration of Eq. (5) of Le Gallo et al. 2018', abs((y2 - Eb0) / s6.KB - u3) < 1e-6 * u3, f'{(y2 - Eb0) / s6.KB:.6f} vs {u3:.6f} K')

# 5 excursion and return: drift nearly stops
nu, t0 = 0.07, 20.0
a_on, tau = 3600.0, 86400.0
Hx = s6.merged([(a_on, 340.0), (a_on + tau, s6.T0)])
lnG = lambda Hh, t: -nu * s6.relax(Hh, 0.0, t, t0)[0] / s6.T0
t1, t2 = a_on + tau + 60.0, a_on + tau + 86400.0
iso = lambda t: -nu * np.log((t + t0) / t0)
below = lnG(Hx, t1) < iso(t1)
u_ret = s6.relax(Hx, 0.0, a_on + tau, t0)[0]
t_eff = t0 * np.exp(u_ret / s6.T0)                 # effective time at T0 at the return (Kim's rule)
drop = lnG(Hx, t1) - lnG(Hx, t2)
expect = nu * np.log((t_eff + (t2 - a_on - tau)) / (t_eff + (t1 - a_on - tau)))
check('5 after a warm excursion: lower conductance, slower drift, as the effective time predicts', below and drop < 0.5 * (iso(t1) - iso(t2)) and abs(drop - expect) < 1e-9,
      f'ln G drop over the day after return {drop:.3e} (effective time {t_eff / 86400:.2f} days, expected {expect:.3e}) vs isothermal {iso(t1) - iso(t2):.3e}')

# 6 a state-independent E_a0 scales every weight by one factor
model = pm.PCMLikeModel()
C, d = 10, 8
W = rng.standard_normal((C, d)) * 0.3
arr = pm.DifferentialArray(model, C, d, np.abs(W).max(), rng.standard_normal((2, C, d)), rng.standard_normal((2, C, d)))
arr.program_columns(np.arange(C), W)
tw = np.zeros(C)
z = rng.standard_normal((2, C, d))
Wa = s6.weights(arr, np.zeros_like(arr.g_target), s6.merged([]), tw, 1e5, z, read_dT=15.0)
Wb = s6.weights(arr, s6.ea0_of(model, arr.g_target, ('flat', 0.21)), s6.merged([]), tw, 1e5, z, read_dT=15.0)
ratio = Wb[np.abs(Wa) > 1e-6] / Wa[np.abs(Wa) > 1e-6]
check('6 flat E_a0: one factor', np.ptp(ratio) < 1e-12 * ratio.mean(), f'factor {ratio.mean():.4f}')

# 7 reference read at another write temperature
Hw = s6.merged([(-1.0, 320.0), (2000.0, s6.T0)])
Wr = s6.weights(arr, s6.ea0_of(model, arr.g_target, ('ramp', 0.30, 0.04)), Hw, np.full(C, 100.0), 160.0, z)
check('7 60-s reference at the write temperature = model reference', np.array_equal(Wr, arr.weights_at(np.arange(C), np.full(C, 60.0), z)))
try:
    s6.check_reference_window(s6.merged([(130.0, 310.0)]), [100.0])
    check('7b a change within 60 s of a write is refused', False)
except AssertionError:
    check('7b a change within 60 s of a write is refused', True)

# 8 clock times
import e2_sim as es
ages = [61.0, 1000.0, 86400.0, 30 * 86400.0]
same = all(es.clock_index(a, s6.CLOCK_R, p) == es.clock_index(a, 1.2, p) for a in ages for p in s6.CLOCK_PHASES)
check('8 clock of E2 with ratio 1.2', same and s6.CLOCK_R == 1.2)

# 9 daily histories
h1, h2 = s6.daily_history(260, 10.0, 64 * 86400.0), s6.daily_history(260, 10.0, 64 * 86400.0)
Ts = np.array([x for _, x in h1])
check('9 daily history reproducible, bounded, changes at 06:00, one draw scaled by the amplitude', h1 == h2 and np.all(np.abs(Ts - s6.T0) <= 10.0) and all((t - 6 * 3600.0) % 86400.0 == 0 for t, _ in h1)
      and np.allclose([x - s6.T0 for _, x in s6.daily_history(260, 5.0, 64 * 86400.0)], [(x - s6.T0) / 2 for _, x in h1], rtol=0, atol=1e-9)
      and s6.daily_history(261, 10.0, 64 * 86400.0) != h1)

# 10 calibration times of the clock modes
tws = [0.0, 7 * 86400.0, 14 * 86400.0]
te = 14 * 86400.0 + 5 * 3600.0
own = {tw: tw + es.clock_index(te - tw, 1.2, 0.0)[1] for tw in tws}
ct = s6.calibration_times('clock', 0, tws, te, [], None)
jt = s6.calibration_times('joint', 0, tws, te, [], None)
tc = 14 * 86400.0 + 3600.0
rt = s6.calibration_times('restart', 0, tws, te, [tc], None)
rexp = tc + es.clock_index(te - tc, 1.2, 0.0)[1]
tt = s6.calibration_times('clocktrig', 0, tws, te, [], tc)
check('10 clock modes: own events; joint = latest event of any session; restart = latest of own and the restarted clock; trigger only if later',
      all(ct[t][0] == own[t] for t in tws) and all(jt[t][0] == max(own.values()) for t in tws)
      and all(rt[t][0] == max(own[t], rexp) for t in tws) and all(tt[t][0] == max(own[t], tc) for t in tws)
      and ct[tws[0]][1][0] == 'own' and jt[tws[0]][1][0] == 'all')

jr = s6.calibration_times('jointrestart', 0, tws, te, [tc], None)
early = s6.calibration_times('restart', 0, tws, te, [tws[2] + 30.0], None)          # a change before the newest session's first calibration
late = s6.calibration_times('restart', 0, tws, tc + 30.0, [tc], None)                # evaluation 30 s after the change: read at the change
ownl = {tw: tw + es.clock_index(tc + 30.0 - tw, 1.2, 0.0)[1] for tw in tws}
check('10b jointrestart = latest of joint and restart; a change before a first calibration is skipped for that session; within 60 s of a change the read at the change',
      all(jr[t][0] == max(max(own.values()), rexp) for t in tws) and early[tws[2]][0] == own[tws[2]]
      and all(late[t][0] == max(ownl[t], tc) for t in tws))

print('\nall self-tests passed' if ok_all else '\nSOME SELF-TESTS FAILED')
sys.exit(0 if ok_all else 1)
