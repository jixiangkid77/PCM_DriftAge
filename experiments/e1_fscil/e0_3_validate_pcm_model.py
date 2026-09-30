"""E0.3: validate the NumPy device model (pcm_model.py) against aihwkit 1.1.0.

Needs aihwkit 1.1.0 with torch 2.10.0 (Linux/WSL2/Colab; aihwkit has no Windows wheels).
  A  formula check: the SAME standard-normal draws are fed to aihwkit and to NumPy
     (aihwkit's randn_like is temporarily replaced), for PCMLikeNoiseModel and HermesNoiseModel
     (1 and 2 devices); programming noise, drift exponents, drift + read noise at 6 times.
  B  distribution check with each library's own random generator (mean and std of the drifted
     conductance at 5 target levels, 1 h and 56 days after programming).
  C  array-level check: aihwkit AnalogLinear (ideal periphery, PCMLikeNoiseModel, global drift
     compensation) vs NumPy, all columns programmed together, synthetic 100-class prototype task.
  D  staggered programming inside aihwkit itself: one aihwkit tile per write session, each drifted
     from its own write time, vs the NumPy engine with the same per-session mapping.
Pass criteria (fixed before running): A max |diff| < 1e-4 uS (conductance) and < 1e-6 (nu);
B |z| < 4 and std ratio within 2 %; C, D |accuracy difference| < 1 percentage point.
"""
import sys, warnings
import numpy as np
import torch
import aihwkit
import aihwkit.inference.noise.pcm as pcm_mod
import aihwkit.inference.noise.hermes as hermes_mod
from aihwkit.inference.noise.pcm import PCMLikeNoiseModel
from aihwkit.inference.noise.hermes import HermesNoiseModel
import pcm_model as pm
import fscil_sim as fs

# aihwkit 1.1.0 hermes.py indexes with a list-wrapped mask; torch warns but the result is unchanged (part A checks it)
warnings.filterwarnings('ignore', message='Using a non-tuple sequence for multidimensional indexing')

print(f'aihwkit {aihwkit.__version__} | torch {torch.__version__} | numpy {np.__version__} | python {sys.version.split()[0]}')
VERDICT = {}
DAY = 86400.0
T_LIST = [0.0, 60.0, 3600.0, DAY, 7 * DAY, 56 * DAY]

# ------------------------------------------------------------------ A: same draws, formula level
class FeedZ:
    """replaces randn_like inside the aihwkit noise modules with pre-drawn standard normals."""
    def __init__(self):
        self.queue = []
    def __call__(self, like):
        z = self.queue.pop(0)
        assert tuple(z.shape) == tuple(like.shape)
        return z.to(like.dtype)

feed = FeedZ()
orig = (pcm_mod.randn_like, hermes_mod.randn_like)
pcm_mod.randn_like = hermes_mod.randn_like = feed
print('\n=== A  formula check (identical random draws) ===')
configs = [('PCMLike (default, g_max 25 uS)', PCMLikeNoiseModel(), pm.PCMLikeModel()),
           ('Hermes, 2 devices (default)', HermesNoiseModel(num_devices=2), pm.HermesModel(num_devices=2)),
           ('Hermes, 1 device', HermesNoiseModel(num_devices=1), pm.HermesModel(num_devices=1))]
gen = torch.Generator().manual_seed(0)
worst_g, worst_nu = 0.0, 0.0
for name, ma, mn in configs:
    gmax = mn.g_max
    g_t = torch.cat([torch.linspace(0, gmax, 4001), torch.rand(20000, generator=gen) * gmax,
                     torch.zeros(2000)]).float()
    z1, z2 = torch.randn(g_t.shape, generator=gen), torch.randn(g_t.shape, generator=gen)
    feed.queue = [z1]; g_prog_a = ma.apply_programming_noise_to_conductance(g_t.clone())
    feed.queue = [z2]; nu_a = ma.generate_drift_coefficients(g_t.clone())
    gt64 = g_t.double().numpy()
    g_prog_n = mn.program(gt64, z1.double().numpy())
    nu_n = mn.drift_coefficients(gt64, z2.double().numpy())
    d_prog = np.abs(g_prog_a.double().numpy() - g_prog_n).max()
    d_nu = np.abs(nu_a.double().numpy() - nu_n).max()
    row = [f'{name:<32} | prog max|diff| {d_prog:.2e} uS | nu max|diff| {d_nu:.2e}']
    d_fin_max = 0.0
    for t in T_LIST:
        z3 = torch.randn(g_t.shape, generator=gen)
        feed.queue = [z3]
        g_fin_a = ma.apply_drift_noise_to_conductance(g_prog_a.clone(), nu_a.clone(), t)
        g_fin_n = mn.drift_and_read(g_prog_a.double().numpy(), nu_a.double().numpy(), t, z3.double().numpy())
        d_fin_max = max(d_fin_max, np.abs(g_fin_a.double().numpy() - g_fin_n).max())
    row.append(f'drift+read max|diff| over {len(T_LIST)} times {d_fin_max:.2e} uS')
    print(' | '.join(row))
    worst_g, worst_nu = max(worst_g, d_prog, d_fin_max), max(worst_nu, d_nu)
pcm_mod.randn_like, hermes_mod.randn_like = orig
VERDICT['A'] = worst_g < 1e-4 and worst_nu < 1e-6
print(f'A verdict: {"PASS" if VERDICT["A"] else "FAIL"} (worst conductance diff {worst_g:.2e} uS, worst nu diff {worst_nu:.2e}; '
      f'differences are float32 rounding in aihwkit)')

# ------------------------------------------------------------------ B: own random generators
print('\n=== B  distribution check (own random generators, 200,000 devices per level) ===')
torch.manual_seed(1)
rng = np.random.default_rng(1)
ma, mn = PCMLikeNoiseModel(), pm.PCMLikeModel()
okB = True
print(f'{"g_target/g_max":>14} | {"t":>8} | {"mean aihwkit":>12} | {"mean numpy":>11} | {"z":>6} | {"std ratio":>9}')
for lvl in (0.0, 0.05, 0.2, 0.5, 1.0):
    n = 200000
    g_t = torch.full((n,), lvl * 25.0)
    g_p = ma.apply_programming_noise_to_conductance(g_t.clone()); nu = ma.generate_drift_coefficients(g_t.clone())
    gtn = np.full(n, lvl * 25.0)
    g_pn = mn.program(gtn, rng.standard_normal(n)); nun = mn.drift_coefficients(gtn, rng.standard_normal(n))
    for t, tn in ((3600.0, '1 h'), (56 * DAY, '56 d')):
        a = ma.apply_drift_noise_to_conductance(g_p.clone(), nu.clone(), t).double().numpy()
        b = mn.drift_and_read(g_pn, nun, t, rng.standard_normal(n))
        z = (a.mean() - b.mean()) / np.sqrt(a.var() / n + b.var() / n)
        ratio = a.std() / b.std()
        okB &= abs(z) < 4 and abs(ratio - 1) < 0.02
        print(f'{lvl:>14.2f} | {tn:>8} | {a.mean():>12.4f} | {b.mean():>11.4f} | {z:>6.2f} | {ratio:>9.4f}')
VERDICT['B'] = okB
print(f'B verdict: {"PASS" if okB else "FAIL"}')

# ------------------------------------------------------------------ synthetic task for C and D
def synthetic_task(seed=12345, d=64, n_base=60, n_sess=8, way=5, base_shots=50, shots=5, n_query=30, noise=2.2):
    r = np.random.default_rng(seed)
    C = n_base + n_sess * way
    centers = r.standard_normal((C, d))
    def sample(c, n):
        x = centers[c] + noise * r.standard_normal((n, d))
        return x / np.linalg.norm(x, axis=1, keepdims=True)
    P, Q, L = [], [], []
    for c in range(C):
        p = sample(c, base_shots if c < n_base else shots).mean(0)
        P.append(p / np.linalg.norm(p))
        Q.append(sample(c, n_query)); L += [c] * n_query
    sess = np.array([0] * n_base + [k for k in range(1, n_sess + 1) for _ in range(way)])
    return dict(P=np.array(P), sess=sess, Q=np.vstack(Q), L=np.array(L))

task = synthetic_task()
acc_fp = ((task['Q'] @ task['P'].T).argmax(1) == task['L']).mean()
_ok = (task['Q'] @ task['P'].T).argmax(1) == task['L']; _b = task['sess'][task['L']] == 0
print(f'\nsynthetic task: 100 classes (60 base + 8 x 5), d = 64, 30 queries per class; software accuracy '
      f'{acc_fp*100:.1f} % (base {_ok[_b].mean()*100:.1f} %, novel {_ok[~_b].mean()*100:.1f} %)')

from aihwkit.nn import AnalogLinear
from aihwkit.simulator.configs import InferenceRPUConfig
from aihwkit.inference import GlobalDriftCompensation

def rpu(compensate=True):
    c = InferenceRPUConfig()
    c.forward.is_perfect = True
    c.noise_model = PCMLikeNoiseModel(g_max=25.0)
    c.drift_compensation = GlobalDriftCompensation() if compensate else None
    return c

def analog_layer(W, compensate=True):
    layer = AnalogLinear(W.shape[1], W.shape[0], bias=False, rpu_config=rpu(compensate))
    layer.set_weights(torch.tensor(W, dtype=torch.float32))
    return layer.eval()

N_SEEDS = 20
DTS = [60.0, 3600.0, DAY, 7 * DAY - 1]
DT_NAMES = ['1 min', '1 h', '1 day', '7 days']
WRITE_TIMES = [7 * DAY * k for k in range(9)]
Qt = torch.tensor(task['Q'], dtype=torch.float32)

# ------------------------------------------------------------------ C: all columns written together
print('\n=== C  array level, all 100 columns programmed together (H), 20 seeds each ===')
layer = analog_layer(task['P'])
acc_a = np.zeros((N_SEEDS, len(T_LIST)))
for s in range(N_SEEDS):
    torch.manual_seed(1000 + s)
    layer.program_analog_weights()
    for j, t in enumerate(T_LIST):
        layer.drift_analog_weights(t)
        with torch.no_grad():
            acc_a[s, j] = (layer(Qt).argmax(1).numpy() == task['L']).mean()
acc_n = np.zeros((N_SEEDS, len(T_LIST)))
for s in range(N_SEEDS):
    C, d = task['P'].shape
    arr = pm.DifferentialArray(pm.PCMLikeModel(), C, d, np.abs(task['P']).max(),
                               fs.rng_for(s, 1).standard_normal((2, C, d)), fs.rng_for(s, 2).standard_normal((2, C, d)))
    arr.program_columns(np.arange(C), task['P'])
    for j, t in enumerate(T_LIST):
        W = arr.weights_at(np.arange(C), np.full(C, t), fs.rng_for(s, 3, 0, j).standard_normal((2, C, d)))
        acc_n[s, j] = ((task['Q'] @ W.T).argmax(1) == task['L']).mean()
okC = True
print(f'{"time after programming":>22} | {"aihwkit acc %":>14} | {"numpy acc %":>12} | {"diff (pp)":>14}')
for j, t in enumerate(T_LIST):
    a, b = acc_a[:, j] * 100, acc_n[:, j] * 100
    diff, se = a.mean() - b.mean(), np.sqrt(a.var(ddof=1) / N_SEEDS + b.var(ddof=1) / N_SEEDS)
    okC &= abs(diff) < 1.0
    print(f'{t:>20.0f} s | {a.mean():>8.2f}±{a.std(ddof=1):4.2f} | {b.mean():>6.2f}±{b.std(ddof=1):4.2f} | {diff:>+6.2f} (SE {se:.2f})')
VERDICT['C'] = okC
print(f'C verdict: {"PASS" if okC else "FAIL"}')

# ------------------------------------------------------------------ D: staggered writes inside aihwkit
print('\n=== D  staggered programming inside aihwkit: one tile per session, each drifted from its own write time ===')
sess = task['sess']
tiles = {comp: [analog_layer(task['P'][sess == g], comp) for g in range(9)] for comp in (False, True)}
base_q = sess[task['L']] == 0
res_a = {key: np.zeros((N_SEEDS, len(DTS))) for key in ('S0_base', 'S0_capture', 'S2_base', 'S2_capture', 'H_base', 'H_capture')}
for s in range(N_SEEDS):
    torch.manual_seed(2000 + s)
    for comp in (False, True):
        for tl in tiles[comp]:
            tl.program_analog_weights()
    for j, dt in enumerate(DTS):
        t_eval = WRITE_TIMES[-1] + dt
        for comp, pol in ((False, 'S0'), (True, 'S2'), (False, 'H')):
            outs = []
            for g, tl in enumerate(tiles[comp]):
                t_inf = t_eval - (WRITE_TIMES[g] if pol != 'H' else 0.0)
                tl.drift_analog_weights(t_inf)
                with torch.no_grad():
                    outs.append(tl(Qt))
            pred = torch.cat(outs, 1).argmax(1).numpy()
            res_a[pol + '_base'][s, j] = (pred == task['L'])[base_q].mean()
            res_a[pol + '_capture'][s, j] = (sess[pred] == 8)[base_q].mean()
res_n = fs.simulate(lambda seed: task, pm.PCMLikeModel(), list(range(N_SEEDS)), WRITE_TIMES, DTS,
                    keep_margins=False, log=lambda *a: None, w_ref_mode='per_session')
okD = True
print(f'{"after newest write":>18} | {"quantity":<24} | {"aihwkit %":>12} | {"numpy %":>12} | {"diff (pp)":>9}')
for pol in ('S0', 'S2', 'H'):
    pi = fs.POLICIES.index(pol)
    for m, key in (('acc_base', 'base'), ('capture', 'capture')):
        for j, name in enumerate(DT_NAMES):
            a = res_a[f'{pol}_{key}'][:, j] * 100
            b = res_n[m][:, pi, 8, j] * 100
            diff = a.mean() - b.mean()
            okD &= abs(diff) < 1.0
            print(f'{name:>18} | {pol + " " + ("base-class accuracy" if key == "base" else "base -> newest 5"):<24} | '
                  f'{a.mean():>6.2f}±{a.std(ddof=1):4.2f} | {b.mean():>6.2f}±{b.std(ddof=1):4.2f} | {diff:>+9.2f}')
VERDICT['D'] = okD
print(f'D verdict: {"PASS" if okD else "FAIL"}  (aihwkit tiles apply one global drift compensation per tile, '
      f'i.e. per session = S2; without compensation = S0; H = every tile drifted from day 0)')
print('\nE0.3 overall:', 'PASS' if all(VERDICT.values()) else 'FAIL', {k: bool(v) for k, v in VERDICT.items()})
