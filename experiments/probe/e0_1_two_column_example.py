"""E0.1 (done 2026-09-25): two-column worked example (illustrative only).

cat template written at day 0, dog template written at day 56;
nu ~ N(0.05, 0.02^2), t0 = 20 s. Ideal similarities: cat image -> (cat 0.80, dog 0.60),
dog image -> (cat 0.60, dog 0.80). Score = ideal similarity x column gain.
"""
import math
t0, day = 20.0, 86400.0
mu, sd = 0.05, 0.02
def D(a):
    L = math.log(max(a, t0)/t0)
    return math.exp(-mu*L + (sd*L)**2/2)
cat_w, dog_w = 0.0, 56*day
stops = [(60,'1 min'),(600,'10 min'),(3600,'1 h'),(6*3600,'6 h'),(day,'1 day'),(3*day,'3 days'),(7*day,'7 days')]
def win(sc, sd_):  return 'cat' if sc > sd_ else 'dog'
print("tau(after dog write) | D_cat  D_dog  B=D_dog/D_cat | cat img: none / GDC | calib-once gains (cat,dog) ratio | cat img / dog img under calib-once")
for tau, name in stops:
    Dc, Dd = D(56*day + tau), D(tau)
    B = Dd/Dc
    # cat image: true sims cat 0.80, dog 0.60
    none = (0.80*Dc, 0.60*Dd)
    alpha = 2.0/(Dc+Dd)
    gdc = (none[0]*alpha, none[1]*alpha)
    gc, gd = Dc/D(56*day+60), Dd/D(60)          # recalibrated once at 60 s after the dog write
    cat_img = (0.80*gc, 0.60*gd); dog_img = (0.60*gc, 0.80*gd)
    print(f"{name:>8} | {Dc:.3f} {Dd:.3f} {B:.3f} | none {none[0]:.3f} vs {none[1]:.3f} -> {win(*none)}; "
          f"GDC(a={alpha:.3f}) {gdc[0]:.3f} vs {gdc[1]:.3f} -> {win(*gdc)} | "
          f"{gc:.3f},{gd:.3f} r={gd/gc:.3f} | cat img {cat_img[0]:.3f} vs {cat_img[1]:.3f} -> {win(*cat_img)}; "
          f"dog img cat {dog_img[0]:.3f} vs dog {dog_img[1]:.3f} -> {win(*dog_img)}")

# P1 world: both templates written at day 0, evaluated at day 56 + 1 h
a = 56*day + 3600
print(f"\nP1 world (both written day 0), day56+1h: D_cat=D_dog={D(a):.3f}, B=1.000")

# capture windows under no compensation / GDC (rank-identical): old image stolen while B(tau) > margin
def B(tau): return D(tau)/D(56*day+tau)
def crossing(m):
    lo, hi = 60.0, 7*day
    if B(hi) > m: return None
    for _ in range(200):
        mid = math.sqrt(lo*hi)
        if B(mid) > m: lo = mid
        else: hi = mid
    return hi
for sims in ((0.80,0.60),(0.70,0.60)):
    m = sims[0]/sims[1]
    c = crossing(m)
    print(f"cat image {sims}: margin {m:.3f} -> stolen until tau = {c:.0f} s = {c/3600:.2f} h = {c/day:.2f} days")

# calibrate-once: dog image (dog 0.80, cat 0.60) becomes misread as cat once gd/gc < 0.60/0.80
def r_once(tau): return (D(tau)/D(60)) / (D(56*day+tau)/D(56*day+60))
lo, hi = 60.0, 7*day
for _ in range(200):
    mid = math.sqrt(lo*hi)
    if r_once(mid) > 0.75: lo = mid
    else: hi = mid
print(f"calibrate-once: dog image (0.80 vs 0.60) misread as cat from tau = {hi:.0f} s = {hi/3600:.2f} h")
