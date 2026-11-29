"""Check of e83_irdrop.py against aihwkit 1.2.0 (a check, not an experiment). (2b) both devices of every pair nonzero, even and odd columns, the loop and the closed form against _matmul_irdrop. (1) Thevenin reduction: my per-step
currents against AnalogMVMIRDropT._thev_equiv (Python path) for random inputs and two arbitrary conductances per
weight. (2) The whole read: my scores against AnalogMVMIRDropT._matmul_irdrop with a single-pair converter (one device
of every pair at 0, as that converter maps), for several sizes, wire resistances and time grids. (3) How much the
time grid matters (64 points, the default, against 32 and 16), and how large the IR drop is, on random arrays.
Needs aihwkit and torch."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..')))
import numpy as np
import torch
import aihwkit
from aihwkit.simulator.tiles.analog_mvm_irdrop_t import AnalogMVMIRDropT as T
from aihwkit.simulator.parameters.io import IOParametersIRDropT
from aihwkit.inference.converter.conductance import SinglePairConductanceConverter
import e83_irdrop as ir

print('aihwkit', aihwkit.__version__)
torch.set_default_dtype(torch.float64)
rng = np.random.default_rng(3)
ok_all = True


def prep(B, n):
    x = np.clip(rng.standard_normal((B, n)) * 0.4, -1, 1)
    return np.round(x * 63) / 63                                     # the 7-bit input grid of inp_res = 1/126


# (1) Thevenin reduction, two conductances per weight
for n, C, segs, rs in ((64, 6, 8, 0.15), (512, 6, 8, 0.6), (100, 4, 4, 0.15)):
    phys = 512
    x = prep(5, n)
    gp, gm = rng.uniform(0, 25, (n, C)), rng.uniform(0, 3, (n, C))
    pad1 = (phys - n) // 2
    xt = np.pad(x, ((0, 0), (pad1, phys - n - pad1)))
    gp_pad, gm_pad = (np.pad(g, ((pad1, phys - n - pad1), (0, 0))) for g in (gp, gm))
    vth, rth = T._thev_equiv(torch.tensor(xt), [torch.tensor(gp_pad), torch.tensor(gm_pad)], time_steps=64, t_max=1.0, segments=segs, r_s=rs,
                             phys_input_size=phys, use_extension=False)
    i_a = ((vth - 0.4005) / rth).numpy()                              # [B, C, T]
    i_a = np.concatenate([i_a[..., :1], i_a], -1)
    I_a = np.trapz(i_a, axis=-1) if hasattr(np, 'trapz') else np.trapezoid(i_a, axis=-1)
    I_o = ir.column_currents(x, np.ascontiguousarray(gp), np.ascontiguousarray(gm), rs, segments=segs, phys_rows=phys, time_steps=64, adc_quantization=False)
    # aihwkit's _thev_equiv treats all columns as seen from one end; my even columns are that case
    d = np.max(np.abs(I_o[:, 0::2] - I_a[:, 0::2]) / np.maximum(np.abs(I_a[:, 0::2]), 1e-9))
    ok = d < 1e-9
    ok_all &= bool(ok)
    print(f'(1) Thevenin, rows {n}, segments {segs}, r_s {rs}: largest relative difference {d:.1e} -> {"EQUAL" if ok else "DIFFERENT"}')

# (2) the whole read with a single-pair converter
for n, C, rs, scale_t in ((64, 10, 0.15, 1.0), (512, 10, 0.15, 1.0), (64, 10, 0.6, 0.5)):
    x = prep(8, n)
    W = np.clip(rng.standard_normal((C, n)) * 0.3, -1, 1)
    io = IOParametersIRDropT()
    io.ir_drop, io.ir_drop_rs = 1.0, rs
    conv = SinglePairConductanceConverter(g_max=25.0)
    steps = ir.time_grid(io.inp_res, scale_t)
    y_a = T._matmul_irdrop(torch.tensor(W.T), torch.tensor(x), True, io, ir_drop=1.0, t_max=1.0, time_steps=steps,
                           phys_input_size=512, g_converter=conv).numpy()
    sr = 25.0 / np.abs(W).max()
    y_o = ir.scores(x, np.clip(W * sr, 0, 25), np.clip(-W * sr, 0, 25), sr, rs, steps, inp_res=io.inp_res)
    d = np.max(np.abs(y_o - y_a)) / np.abs(y_a).max()
    ok = d < 1e-9
    ok_all &= bool(ok)
    print(f'(2) whole read, rows {n}, r_s {rs}, time steps {steps}: largest difference / largest score {d:.1e} -> {"EQUAL" if ok else "DIFFERENT"}')

# (2b) both devices of a pair nonzero, even and odd columns, end to end (a converter that hands aihwkit my conductances)
class GivenConductances:
    def __init__(self, gp, gm, sr):
        self.gp, self.gm, self.sr = gp, gm, sr

    def convert_to_conductances(self, w):
        n = self.gp.shape[0]
        pad1 = (w.shape[0] - n) // 2
        pad = lambda g: torch.tensor(np.pad(g, ((pad1, w.shape[0] - n - pad1), (0, 0))))
        return [pad(self.gp), pad(self.gm)], {'scale_ratio': self.sr}


for n, C, rs in ((64, 12, 0.15), (512, 10, 0.6), (100, 8, 0.15)):
    x = prep(6, n)
    gp, gm = rng.uniform(0, 25, (n, C)), rng.uniform(0, 3, (n, C))
    io = IOParametersIRDropT()
    io.ir_drop_rs = rs
    y_a = T._matmul_irdrop(torch.tensor((gp - gm) / 10.0), torch.tensor(x), True, io, ir_drop=1.0, t_max=1.0, time_steps=64, phys_input_size=512,
                           g_converter=GivenConductances(gp, gm, 10.0)).numpy()
    for name, f in (('loop', ir.column_currents), ('closed form', ir.column_currents_linear)):
        y_o = f(x, gp, gm, rs, time_steps=64) / 10.0 / 0.2 / 63.0
        d = np.max(np.abs(y_o - y_a)) / np.abs(y_a).max()
        ok = d < 1e-9
        ok_all &= bool(ok)
        print(f'(2b) both devices nonzero, even and odd columns, rows {n}, r_s {rs}, {name}: largest difference / largest score {d:.1e} -> {"EQUAL" if ok else "DIFFERENT"}')

# (3) size of the effect and of the time grid on random arrays with the shape of the class vectors
for n in (64, 512):
    x = prep(200, n)
    W = np.clip(np.abs(rng.standard_normal((100, n))) * 0.15 * rng.choice([-1, 1], (100, n)), -1, 1)
    sr = 25.0 / np.abs(W).max()
    gp, gm = np.clip(W * sr, 0, 25), np.clip(-W * sr, 0, 25)
    ideal = x @ W.T
    base = ir.scores(x, gp, gm, sr, 0.0, 64)
    for rs in (0.15, 0.6):
        for st in (64, 32, 16):
            y = ir.scores(x, gp, gm, sr, rs, st)
            y0 = ir.scores(x, gp, gm, sr, 0.0, st)
            print(f'(3) rows {n}, r_s {rs}, {st} time steps: IR effect (with - without wire) rms {np.sqrt(np.mean((y - y0) ** 2)) / np.sqrt(np.mean(ideal ** 2)) * 100:.3f} % of the rms score; '
                  f'without wire against x @ w: rms {np.sqrt(np.mean((y0 - ideal) ** 2)) / np.sqrt(np.mean(ideal ** 2)) * 100:.3f} %; '
                  f'grid against 64 steps (with wire): rms {np.sqrt(np.mean((y - ir.scores(x, gp, gm, sr, rs, 64)) ** 2)) / np.sqrt(np.mean(ideal ** 2)) * 100:.3f} %')
print('\nport equal to aihwkit' if ok_all else '\nport differs from aihwkit')
