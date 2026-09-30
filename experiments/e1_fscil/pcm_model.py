"""Device-level NumPy re-implementation of the aihwkit 1.1.0 PCM statistical models.

Formulas and coefficients are copied from aihwkit 1.1.0 (checked line by line in E0.3):
  aihwkit/inference/noise/pcm.py     PCMLikeNoiseModel  (Nandakumar et al., ICECS 2019)
  aihwkit/inference/noise/hermes.py  HermesNoiseModel   (Le Gallo et al., Nature Electronics 2023)
  aihwkit/inference/converter/conductance.py  SinglePairConductanceConverter (differential pair)

What is deliberately different from running aihwkit itself (all documented in the E1 protocol):
  1. Every device keeps its own programmed conductance, drift exponent and write time, so the
     columns of one array that were written at different instants drift from their own write time.
     aihwkit applies a single t_inference to a whole tile.
  2. The weight-to-conductance scale is fixed at the first (base) write and never changes; weights of
     later columns are clipped to the same range. aihwkit rescales a tile whenever it is programmed.
  3. Both devices of a pair are tracked physically after programming. aihwkit converts the programmed
     weights back into one active device per pair before applying drift (E0.3 part C quantifies it).
All arrays are float64. Standard-normal draws are passed in explicitly so that paired scenarios
(staggered vs simultaneous programming) can share exactly the same device randomness.
"""
import numpy as np

ZERO_CLIP = 1e-7          # aihwkit.inference.converter.conductance._ZERO_CLIP


class PCMLikeModel:
    """aihwkit PCMLikeNoiseModel (defaults: g_max 25 uS, t_0 20 s, t_read 250 ns)."""

    name = 'PCMLikeNoiseModel'

    def __init__(self, g_max=25.0, t_read=250.0e-9, t_0=20.0, prog_noise_scale=1.0,
                 read_noise_scale=1.0, drift_scale=1.0):
        self.g_max = float(g_max)
        self.t_read = float(t_read)
        self.t_0 = float(t_0)
        self.prog_coeff = [0.26348, 1.9650, -1.1731]
        self.prog_coeff_g_max_reference = 25.0
        self.prog_noise_scale = float(prog_noise_scale)
        self.read_noise_scale = float(read_noise_scale)
        self.drift_scale = float(drift_scale)

    def describe(self):
        return (f'{self.name}(g_max={self.g_max}, t_0={self.t_0}, t_read={self.t_read}, '
                f'prog_noise_scale={self.prog_noise_scale}, read_noise_scale={self.read_noise_scale}, '
                f'drift_scale={self.drift_scale})')

    # --- programming -------------------------------------------------------------------------
    def prog_sigma(self, g_target):
        mat = 1.0
        sig = self.prog_coeff[0]
        for coeff in self.prog_coeff[1:]:
            mat = mat * (g_target / self.g_max)
            sig = sig + mat * coeff
        return sig * (self.g_max / self.prog_coeff_g_max_reference)

    def program(self, g_target, z):
        """apply_programming_noise_to_conductance with the standard-normal draw z."""
        return np.maximum(g_target + self.prog_noise_scale * self.prog_sigma(g_target) * z, 0.0)

    # --- drift exponent ----------------------------------------------------------------------
    def nu_params(self, g_target):
        g_rel = np.maximum(np.abs(g_target / self.g_max), ZERO_CLIP)
        mu = np.clip(-0.0155 * np.log(g_rel) + 0.0244, 0.049, 0.1)
        sig = np.clip(-0.0125 * np.log(g_rel) - 0.0059, 0.008, 0.045)
        return mu, sig

    def drift_coefficients(self, g_target, z):
        """generate_drift_coefficients with the standard-normal draw z (nu >= 0)."""
        mu, sig = self.nu_params(g_target)
        return np.abs(mu + sig * z) * self.drift_scale

    # --- drift + accumulated 1/f read noise ---------------------------------------------------
    def read_q(self, g_prog):
        return np.minimum(0.0088 / np.maximum((np.abs(g_prog) / self.g_max) ** 0.65, 1e-3), 0.2)

    def drift_and_read(self, g_prog, nu, t_inference, z):
        """apply_drift_noise_to_conductance; t_inference may be an array broadcastable to g_prog."""
        t = t_inference + self.t_0
        g_drift = np.where(t > self.t_0, g_prog * (t / self.t_0) ** (-nu), g_prog)
        sig_noise = self.read_q(g_prog) * np.sqrt(np.log((t + self.t_read) / (2 * self.t_read)))
        g_final = g_drift + np.abs(g_drift) * self.read_noise_scale * sig_noise * z
        return np.maximum(g_final, 0.0)

    def mean_drift_factor(self, g_target, t_inference, n_nodes=64):
        """E[((t+t0)/t0)^-nu] over the nu distribution of each device (Gauss-Hermite quadrature).
        Used only for the semi-analytic gain-ratio curve (figure E1-C)."""
        mu, sig = self.nu_params(g_target)
        x, w = np.polynomial.hermite_e.hermegauss(n_nodes)
        w = w / w.sum()
        la = np.log((np.asarray(t_inference) + self.t_0) / self.t_0)
        nu = np.abs(mu[..., None] + sig[..., None] * x) * self.drift_scale
        return (np.exp(-nu * la[..., None]) * w).sum(-1)


class HermesModel(PCMLikeModel):
    """aihwkit HermesNoiseModel (defaults: 2 devices per weight, g_max 20.7 uS, t_0 300 s, t_read 512 ns)."""

    name = 'HermesNoiseModel'

    def __init__(self, num_devices=2, g_max=None, t_read=512.0e-9, t_0=None, prog_noise_scale=1.0,
                 read_noise_scale=1.0, drift_scale=1.0):
        assert num_devices in (1, 2)
        self.num_devices = num_devices
        if t_0 is None:
            t_0 = 300.0 if num_devices == 2 else 200.0
        if g_max is None:
            g_max = 20.7 if num_devices == 2 else 10.35
        super().__init__(g_max=g_max, t_read=t_read, t_0=t_0, prog_noise_scale=prog_noise_scale,
                         read_noise_scale=read_noise_scale, drift_scale=drift_scale)
        if num_devices == 2:
            self.prog_coeff = [0.16603222, 4.71806468, -8.48101252, 4.68961419]
            self.prog_coeff_g_max_reference = 20.7
        else:
            self.prog_coeff = [0.15781817, 2.32443916, -2.16310839, 0.68841818]
            self.prog_coeff_g_max_reference = 10.35

    def describe(self):
        return super().describe().replace(self.name + '(', f'{self.name}(num_devices={self.num_devices}, ')

    def nu_params(self, g_target):
        g_rel = np.maximum(np.abs(g_target / self.g_max), ZERO_CLIP)
        with np.errstate(divide='ignore', invalid='ignore'):
            mu = np.where(g_rel < 0.0945, np.clip(-0.0387 * np.log(g_rel) - 0.0182, 0.0720, 0.13),
                          -0.0436 * g_rel ** 2 - 0.0126 * g_rel + 0.0736)
            if self.num_devices == 1:
                sig = np.where(g_rel < 0.3039, np.clip(-0.0120 * np.log(g_rel) - 0.0023, 0.0124, 0.04),
                               -0.0165 * g_rel ** 2 + 0.0116 * g_rel + 0.0104)
            else:
                sig = np.where(g_rel < 0.3055, np.clip(-0.0117 * np.log(g_rel) - 0.0057, 0.0091, 0.04),
                               -0.0118 * g_rel ** 2 + 0.0093 * g_rel + 0.0073)
        return mu, sig

    def read_q(self, g_prog):
        g_rel = np.abs(g_prog) / self.g_max          # not clipped in aihwkit (log(0) -> clamp to max)
        with np.errstate(divide='ignore', invalid='ignore'):
            if self.num_devices == 1:
                return np.where(g_rel < 0.1591, np.clip(-0.0078 * np.log(g_rel) + 0.0038, 0.0179, 0.04),
                                0.0664 * g_rel ** 3 - 0.1352 * g_rel ** 2 + 0.0768 * g_rel + 0.0088)
            return np.where(g_rel < 0.16, np.clip(-0.0117 * np.log(g_rel) - 0.0069, 0.015, 0.04),
                            0.0069 * g_rel ** 3 - 0.0280 * g_rel ** 2 + 0.0211 * g_rel + 0.0123)


class SimpleDriftModel(PCMLikeModel):
    """The illustrative model of the E0.2 probe (only used in E0.4 to link back to E0.2):
    g_max = 1, additive programming noise sig_p * g_max with the unused device left at 0,
    nu ~ N(mu, sd^2) clipped at 0 and independent of conductance, drift ((max(t, t_0))/t_0)^-nu, no read noise."""

    name = 'SimpleDrift(E0.2)'

    def __init__(self, mu=0.05, sd=0.02, sig_p=0.01, t_0=20.0):
        super().__init__(g_max=1.0, t_0=t_0)
        self.mu, self.sd, self.sig_p = mu, sd, sig_p

    def describe(self):
        return f'{self.name}(mu_nu={self.mu}, sd_nu={self.sd}, sig_p={self.sig_p}, t_0={self.t_0})'

    def program(self, g_target, z):
        g = np.clip(g_target + self.sig_p * self.g_max * z, 0.0, self.g_max)
        return np.where(g_target > 0, g, 0.0)

    def nu_params(self, g_target):
        return np.full(np.shape(g_target), self.mu), np.full(np.shape(g_target), self.sd)

    def drift_coefficients(self, g_target, z):
        return np.maximum(self.mu + self.sd * z, 0.0)

    def drift_and_read(self, g_prog, nu, t_inference, z):
        a = np.maximum(t_inference, self.t_0) / self.t_0
        return g_prog * a ** (-nu)


def make_model(name, **kw):
    if name == 'PCMLike':
        return PCMLikeModel(**kw)
    if name == 'Hermes':
        return HermesModel(**kw)
    if name == 'Simple':
        return SimpleDriftModel(**kw)
    raise ValueError(name)


class DifferentialArray:
    """One crossbar array (one tile): n_cols columns (one class each) x d rows.

    Weight w = (G+ - G-) / scale, with scale = g_max / w_ref fixed at the first write
    (SinglePairConductanceConverter mapping, g_min = 0). Devices are programmed column by column;
    each device keeps its programmed conductance and drift exponent; drift and read noise are
    evaluated from each column's own write time.
    w_ref: scalar (one scale for the whole array, the E1 setting) or one value per column
    (used only in E0.3 part D to mimic aihwkit's one-tile-per-session mapping).
    """

    def __init__(self, model, n_cols, d, w_ref, z_prog, z_nu):
        self.model = model
        self.n_cols, self.d = n_cols, d
        self.w_ref = np.broadcast_to(np.asarray(w_ref, dtype=float), (n_cols,)).copy()
        self.scale = (model.g_max / self.w_ref)[:, None]          # (n_cols, 1)
        assert z_prog.shape == (2, n_cols, d) and z_nu.shape == (2, n_cols, d)
        self.z_prog, self.z_nu = z_prog, z_nu
        self.g_target = np.zeros((2, n_cols, d))
        self.g_prog = np.full((2, n_cols, d), np.nan)
        self.nu = np.full((2, n_cols, d), np.nan)
        self.n_clipped = 0

    def targets(self, cols, W):
        sw = W * self.scale[cols]
        clipped = int((np.abs(sw) > self.model.g_max * (1 + 1e-9)).sum())   # tolerance: the base maximum maps to g_max
        return np.stack([np.clip(sw, 0.0, self.model.g_max), np.clip(-sw, 0.0, self.model.g_max)]), clipped

    def program_columns(self, cols, W_cols):
        cols = np.asarray(cols)
        g_t, clipped = self.targets(cols, W_cols)
        self.n_clipped += clipped
        self.g_target[:, cols] = g_t
        self.g_prog[:, cols] = self.model.program(g_t, self.z_prog[:, cols])
        self.nu[:, cols] = self.model.drift_coefficients(g_t, self.z_nu[:, cols])
        return clipped

    def programmed_weights(self, cols):
        g = self.g_prog[:, cols]
        return (g[0] - g[1]) / self.scale[cols]

    def weights_at(self, cols, t_inference_cols, z_read):
        """Effective weights of `cols` when column c has been drifting for t_inference_cols[c] seconds."""
        t = np.asarray(t_inference_cols, dtype=float)[None, :, None]
        g = self.model.drift_and_read(self.g_prog[:, cols], self.nu[:, cols], t, z_read)
        return (g[0] - g[1]) / self.scale[cols]
