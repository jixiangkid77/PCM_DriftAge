"""Follow-up to E8 (a check, not an experiment): I compare the two device models of pcm_model.py with aihwkit 1.2.0
(PCMLikeNoiseModel and HermesNoiseModel, default parameters, num_devices 2 for Hermes) function by function. I give
both implementations the same standard-normal draws (aihwkit's torch.randn_like is replaced by a function that
returns my draws), so that programming, drift coefficients, drift and read noise must agree value by value.
Needs aihwkit and torch; nothing else in the experiments does."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'e1_fscil')))
import numpy as np
import torch
import aihwkit
import aihwkit.inference.noise.pcm as apcm
import aihwkit.inference.noise.hermes as aher
import pcm_model as pm

print('aihwkit', aihwkit.__version__, '| torch', torch.__version__)
rng = np.random.default_rng(7)
queue = []


def fake_randn_like(t):
    z = queue.pop(0)
    assert tuple(z.shape) == tuple(t.shape)
    return torch.tensor(z, dtype=t.dtype)


apcm.randn_like = fake_randn_like
aher.randn_like = fake_randn_like
n = 200000
ok_all = True
for name, ours, theirs in (('PCMLike', pm.PCMLikeModel(), apcm.PCMLikeNoiseModel()), ('Hermes', pm.HermesModel(), aher.HermesNoiseModel())):
    g_max = ours.g_max
    print(f'\n{name}: g_max ours {g_max} / aihwkit {theirs.g_max}, t_0 {ours.t_0} / {theirs.t_0}, t_read {ours.t_read} / {theirs.t_read}, '
          f'prog_coeff equal {list(ours.prog_coeff) == list(theirs.prog_coeff)}, reference g_max {ours.prog_coeff_g_max_reference} / {theirs.prog_coeff_g_max_reference}')
    # targets over the whole range, with exact zeros (the reset device of a differential pair)
    g_t = np.concatenate([np.zeros(n // 10), rng.uniform(0, 1, n - n // 10) ** 2 * g_max])
    z1, z2, z3 = (rng.standard_normal(n) for _ in range(3))
    gt_t = torch.tensor(g_t, dtype=torch.float64)
    queue[:] = [z1]
    gp_a = theirs.apply_programming_noise_to_conductance(gt_t).numpy()
    gp_o = ours.program(g_t, z1)
    queue[:] = [z2]
    nu_a = theirs.generate_drift_coefficients(gt_t).numpy()
    nu_o = ours.drift_coefficients(g_t, z2)
    rows = [('programming', gp_o, gp_a), ('drift coefficient', nu_o, nu_a)]
    for t_inf in (60.0, 3600.0, 7 * 86400.0, 63 * 86400.0):
        queue[:] = [z3]
        ga = theirs.apply_drift_noise_to_conductance(torch.tensor(gp_o), torch.tensor(nu_o), t_inf).numpy()
        go = ours.drift_and_read(gp_o, nu_o, t_inf, z3)
        rows.append((f'drift and read at {t_inf:g} s', go, ga))
    for lab, a, b in rows:
        d = np.max(np.abs(a - b) / np.maximum(np.abs(b), 1e-12))
        ok = bool(d < 1e-9)
        ok_all &= ok
        print(f'  {lab:28s} largest relative difference {d:.2e} -> {"EQUAL" if ok else "DIFFERENT"}')
print('\nall functions equal' if ok_all else '\nsome functions differ')
