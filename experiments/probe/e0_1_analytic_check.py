"""E0.1 (done 2026-09-25): deterministic analytic check of programming-age heterogeneity.

No ML model is involved. Drift parameters are ILLUSTRATIVE (not paper data).
Mean drift factor of a column of age a:  D(a) = E[(a/t0)^-nu],  nu ~ N(mu, sd^2)
  => D(a) = exp(-mu*L + (sd*L)^2/2),  L = ln(a/t0),  t0 = 20 s.
Schedule: 60 base classes written at day 0, then 8 weekly sessions of 5 classes;
evaluation after the 9th write (day 56).

Policies (ratio = gain(newest session) / gain(base)):
  P0 none, P1 global GDC (one factor for all columns, rank-invariant),
  P2 per-epoch factor refreshed at evaluation time (mean only),
  P3 every epoch recalibrated once 60 s after the newest write, nothing afterwards.
(In the handover document these are called S0/S1/S2/S3.)
"""
import math
t0, day = 20.0, 86400.0
def D(a, mu, sd):
    """mean drift factor of a column of age a: E[(a/t0)^-nu], nu~N(mu,sd^2)"""
    L = math.log(max(a, t0)/t0)
    return math.exp(-mu*L + (sd*L)**2/2)

sched = [0.0] + [k*7*day for k in range(1, 9)]   # write times: base (60 cls) day 0, then 8 weekly sessions (5 cls each)
counts = [60] + [5]*8
t_new = sched[-1]
evals = ((60, '1 min'), (3600, '1 h'), (day, '1 day'), (7*day - 1, '7 days'))
cal = 60.0   # calibration measured 60 s after a write

for mu, sd in ((0.05, 0.02), (0.10, 0.03)):
    print(f"\n=== illustrative params mu_nu={mu}, sd_nu={sd} | ratio = gain(newest session)/gain(base) ===")
    print(f"{'after newest write':>18} | {'P0 none':>8} | {'P1 global GDC':>13} | {'P2 per-epoch, at eval':>21} | {'P3 recal-all-on-write only':>26}")
    for dt, name in evals:
        t = t_new + dt
        ages = [t - s for s in sched]
        g0 = [D(a, mu, sd) for a in ages]
        alpha = sum(counts) / sum(n*g for n, g in zip(counts, g0))
        g1 = [alpha*g for g in g0]                       # one factor for all columns
        g2 = [1.0 for _ in ages]                         # per-epoch factor refreshed at eval time (mean only)
        # P3: every epoch recalibrated once, 60 s after the newest write; nothing afterwards
        ages_at_cal = [t_new + cal - s for s in sched]
        g3 = [D(a, mu, sd)/D(ac, mu, sd) for a, ac in zip(ages, ages_at_cal)]
        r = lambda g: g[-1]/g[0]
        print(f"{name:>18} | {r(g0):8.3f} | {r(g1):13.3f} | {r(g2):21.3f} | {r(g3):26.3f}")
    # sawtooth: ratio 1 h after each session k under P1 (== P0 ratio, rank-invariant)
    saw = []
    for k in range(1, 9):
        t = k*7*day + 3600
        saw.append(D(3600, mu, sd)/D(t, mu, sd))
    print("  sawtooth, P1 ratio 1 h after session k=1..8:", " ".join(f"{x:.3f}" for x in saw))
    # recency law without the variance term: (a_old/a_new)^mu
    a_new, a_old = 3600.0, 56*day + 3600.0
    print(f"  power-law check at 1 h: (a_old/a_new)^mu = {(a_old/a_new)**mu:.3f} (mean-only law, variance term omitted)")

print("\n--- residual after perfect per-epoch MEAN compensation (per-cell log-dispersion sd*L) ---")
for mu, sd in ((0.05, 0.02), (0.10, 0.03)):
    a_new, a_base = 60.0, 56*day + 60.0
    Ln, Lb = math.log(a_new/t0), math.log(a_base/t0)
    print(f"  mu={mu}, sd={sd}: newest {sd*Ln:.3f}  base {sd*Lb:.3f}  ratio {Lb/Ln:.1f}x "
          f"(ratio = ln(a_base/t0)/ln(a_new/t0), independent of mu, sd)")

print("\n--- calibration count per epoch to keep mean gain error <= 2 % over 56 days (first cal at 60 s) ---")
eps = 0.02
for mu in (0.05, 0.10):
    rr = (1-eps)**(-1.0/mu)                 # allowed age growth factor between calibrations
    n_log = math.ceil(math.log((56*day)/cal)/math.log(rr))
    T_fix = cal*(rr-1)                      # fixed interval dictated by the youngest moment
    n_fix = math.ceil(56*day/T_fix)
    print(f"  mu={mu}: log-time growth factor r={rr:.3f} -> {n_log} calibrations; fixed interval {T_fix:.1f} s -> {n_fix} calibrations")
