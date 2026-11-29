"""Follow-up to E8 (exploratory, after the run): I compare e8_sim.score_path for converters A and B with aihwkit
tiles (aihwkit 1.2.0, CPU) on synthetic weights and inputs. Without output noise the two must agree value by value;
with noise I compare the spread over repeats and the mean of the repeats. Needs aihwkit; nothing else in E8 does."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..')))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens')))
E1 = os.path.normpath(os.path.join(HERE, '..', '..', 'e1_fscil', 'features'))
E3 = os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens'))
import numpy as np, torch
import e8_sim
import aihwkit
from aihwkit.nn import AnalogLinear
from aihwkit.simulator.configs import InferenceRPUConfig
from aihwkit.simulator.parameters.io import IOParameters
from aihwkit.simulator.parameters.enums import NoiseManagementType, BoundManagementType
print('aihwkit', aihwkit.__version__)
rng = np.random.default_rng(1)
d, C, n = 64, 100, 2000
W = np.clip(rng.standard_normal((C, d)) * 0.3, -1, 1).astype(np.float32)
Q = np.abs(rng.standard_normal((n, d))).astype(np.float32); Q /= np.linalg.norm(Q, axis=1, keepdims=True)

def tile(io):
    cfg = InferenceRPUConfig()
    cfg.forward = io
    cfg.mapping.digital_bias = False; cfg.mapping.weight_scaling_omega = 0.0; cfg.mapping.learn_out_scaling = False
    cfg.mapping.out_scaling_columnwise = False; cfg.mapping.max_input_size = 0; cfg.mapping.max_output_size = 0
    m = AnalogLinear(d, C, bias=False, rpu_config=cfg)
    m.set_weights(torch.tensor(W), None)
    m.eval()
    return m

def run(m, x, reps):
    with torch.no_grad():
        return np.stack([m(torch.tensor(x)).numpy() for _ in range(reps)])

for name, in_range in (('A', 1.0), ('B', 3 * Q.std())):
    c = e8_sim.CONV[name]
    for noise in (0.0, c['out_noise']):
        io = IOParameters()
        io.inp_res, io.out_res, io.out_noise, io.out_bound, io.inp_bound = 1 / c['in_steps'], 1 / c['out_steps'], noise, c['out_bound'], 1.0
        io.w_noise = 0.0; io.inp_noise = 0.0; io.ir_drop = 0.0
        io.bound_management = BoundManagementType.NONE
        if name == 'A':
            io.noise_management = NoiseManagementType.ABS_MAX; xin, back = Q, 1.0
        else:
            io.noise_management = NoiseManagementType.NONE; xin, back = Q / in_range, in_range   # fixed input range applied outside
        reps = 1 if noise == 0 else 40
        Y = run(tile(io), xin.astype(np.float32), reps) * back
        e8_sim.CONV['T'] = dict(c, out_noise=noise)
        mine = np.stack([e8_sim.score_path('T', Q, W, rng.standard_normal((n, C)), 1.0, in_range=in_range) for _ in range(reps)])
        if noise == 0:
            dif = np.abs(Y[0] - mine[0]); s = np.abs(Q).max(1, keepdims=True) if name == 'A' else in_range
            step = 2 * c['out_bound'] / c['out_steps'] * s
            print(name, 'no noise: max |diff|', dif.max(), '| share differing by more than 1e-5', (dif > 1e-5).mean(), '| share differing by one output step', (np.abs(dif - step) < 1e-5).mean())
        else:
            print(name, 'noise %.2f: sd over repeats aihwkit %.5f mine %.5f | mean of repeats: max |diff| %.5f, rms %.5f | top-1 agreement of the means %.4f' % (
                noise, Y.std(0).mean(), mine.std(0).mean(), np.abs(Y.mean(0) - mine.mean(0)).max(), np.sqrt(((Y.mean(0) - mine.mean(0)) ** 2).mean()), (Y.mean(0).argmax(1) == mine.mean(0).argmax(1)).mean()))
