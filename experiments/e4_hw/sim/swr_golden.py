"""E4 bit-exact golden model of the session-wise recalibration unit (rtl/swr_*.v).

Integer arithmetic only; every function mirrors one RTL block:
  lut_thresholds  rtl/swr_lut.v   calibration ages T_m = round(60 s * r^m), r = num/den (exact integers)
  divide_gain     rtl/swr_div.v   gain = round(ref * 2^F / now), saturated to W_G bits (W_G = I_G + F)
  apply_gain      rtl/swr_lane.v  out = floor((score * gain + 2^(F-1)) / 2^F), signed W_S + I_G bits
  group_of        rtl/swr_unit.v  highest valid group whose first column <= c
  Unit            rtl/swr_unit.v  programming events, log-clock schedule, reference read, calibrations
  make_stimulus   events and expected logs for tb/tb_swr_unit.v and tb/tb_swr_abort.v. A programming event during a
                  calibration of the same group (abort) leaves the state of "programmed at this time step": the
                  aborted calibration writes nothing back.
The test stimulus uses only fake data (hash-generated samples and scores); nothing here reads real features.
"""
from fractions import Fraction

MASK32 = 0xFFFFFFFF


def lut_thresholds(n_entries, delay_s=60, r_num=6, r_den=5):
    """T_m = round(delay_s * (r_num / r_den)^m) for m = 0..n_entries-1 (round half up, exact rationals)."""
    out = []
    for m in range(n_entries):
        x = Fraction(delay_s) * Fraction(r_num, r_den) ** m
        out.append(int(x + Fraction(1, 2)))            # floor(x + 1/2)
    return out


def divide_gain(ref, now, F, W_G):
    """round(ref * 2^F / now) with the RTL's method: q2 = floor(ref * 2^(F+1) / now), q = (q2 + 1) >> 1, saturated."""
    qmax = (1 << W_G) - 1
    if now == 0:
        return qmax
    q2 = (ref << (F + 1)) // now
    if q2 >= (1 << (W_G + 1)):
        return qmax
    return min((q2 + 1) >> 1, qmax)


def apply_gain(score, gain, F):
    """score: signed int (W_S bits), gain: unsigned (W_G bits) -> floor((score * gain + 2^(F-1)) / 2^F)."""
    return (score * gain + (1 << (F - 1))) >> F


def to_signed(v, w):
    v &= (1 << w) - 1
    return v - (1 << w) if v >> (w - 1) else v


def xs32(x):
    x ^= (x << 13) & MASK32
    x ^= x >> 17
    x ^= (x << 5) & MASK32
    return x & MASK32


def h32(a, b, c, d):
    """hash of four non-negative ints; identical to function h32 in tb/tb_swr_unit.v (32-bit wrap-around)."""
    x = ((a * 73856093) & MASK32) ^ ((b * 19349663) & MASK32) ^ ((c * 83492791) & MASK32) ^ ((d * 2654435761) & MASK32)
    return xs32(xs32(x ^ 0x9E3779B9))


def cal_beats(g, m):
    """fake calibration read: number of beats (1..8) of a calibration of group g with clock index m."""
    return 1 + h32(g, m, 999, 0) % 8


def cal_sample(g, m, beat, lane, W_S):
    """fake read-out sample (signed W_S bits); some calibrations read all zeros (edge case: zero divisor / zero reference)."""
    if (g * 7 + m) % 11 == 5:
        return 0
    return to_signed(h32(g, m, beat, lane), W_S)


def inf_score(req, lane, W_S):
    return to_signed(h32(req, lane, 12345, 777), W_S)


class Unit:
    """Behaviour of rtl/swr_unit.v at the granularity the testbench observes (one time step = one value of now_s)."""

    def __init__(self, p):
        self.p = p
        self.T = lut_thresholds(p['M_LUT'], p['CAL_DELAY'], p['R_NUM'], p['R_DEN'])
        n = p['N_G']
        self.valid = [0] * n
        self.tp = [0] * n
        self.m = [0] * n
        self.bnd = [0] * n
        self.ref = [0] * n
        self.gain = [1 << p['F_G']] * n
        self.now = 0

    def program(self, g, first_col):
        self.valid[g], self.tp[g], self.m[g], self.bnd[g] = 1, self.now, 0, first_col
        self.gain[g] = 1 << self.p['F_G']
        self.ref[g] = 0

    def is_due(self, g):
        p = self.p
        return bool(self.valid[g] and self.m[g] < p['M_LUT'] and
                    ((self.now - self.tp[g]) & ((1 << p['W_T']) - 1)) >= self.T[self.m[g]])

    def calibrate_all(self):
        """every calibration that becomes due at the current time; returns log lines (order-free within a time step)."""
        p, lines = self.p, []
        W_T, W_A, F, W_G = p['W_T'], p['W_A'], p['F_G'], p['I_G'] + p['F_G']
        for g in range(p['N_G']):
            while self.valid[g] and self.m[g] < p['M_LUT'] and ((self.now - self.tp[g]) & ((1 << W_T) - 1)) >= self.T[self.m[g]]:
                m = self.m[g]
                acc = 0
                for beat in range(cal_beats(g, m)):
                    for lane in range(p['P']):
                        acc += abs(cal_sample(g, m, beat, lane, p['W_S']))
                acc &= (1 << W_A) - 1
                if m == 0:
                    self.ref[g] = acc
                    self.gain[g] = 1 << F
                    is_ref = 1
                else:
                    self.gain[g] = divide_gain(self.ref[g], acc, F, W_G)
                    is_ref = 0
                lines.append(f'C {self.now} {g} {m} {is_ref} {acc} {self.gain[g]}')
                self.m[g] = m + 1
        return lines

    def group_of(self, c):
        grp = 0
        for j in range(self.p['N_G']):
            if self.valid[j] and self.bnd[j] <= c:
                grp = j
        return grp

    def infer(self, col0, scores):
        F = self.p['F_G']
        return [apply_gain(s, self.gain[self.group_of(col0 + i)], F) for i, s in enumerate(scores)]


ABORT_PHASES = ('pre', 'mid', 'last', 'div0', 'divmid', 'divdone')


def phase_code(phase, nb):
    """phase code k of tb/tb_swr_abort.v for a calibration of nb beats: 0 before the first beat, 1..nb together with that
    beat (nb: the beat with cal_last), 100 + j in cycle j + 1 of the division, 199 in the cycle the divider reports done."""
    return {'pre': 0, 'mid': max(1, nb // 2), 'last': nb, 'div0': 100, 'divmid': 117, 'divdone': 199}[phase]


def make_stimulus(p, prog_events, steps, inf_per_step, req_base=1000, abort_events=None):
    """Events for the unit tests (fake data).
    prog_events: {time step: [(group, first column), ...]}; steps: increasing values of now_s (seconds).
    abort_events: {time step: (group, first column, target group, phase)}: program the group during the first calibration
    of the target group that is due at this step, at the given phase (ABORT_PHASES); group == target group is an abort.
    The target must be due, phases in the division need a read after the reference, and another group must not be due.
    After every step the testbench waits until the scheduler is idle, then issues inf_per_step inference requests.
    Returns (event lines, expected log lines with calibration lines sorted within a step, expected aborts
    [(time, group, clock index, phase code)])."""
    u = Unit(p)
    ev, exp, aborts = [], [], []
    abort_events = abort_events or {}
    req = req_base
    for t in steps:
        u.now = t
        if t in abort_events:
            g, fc, tg, phase = abort_events[t]
            assert u.is_due(tg), f'abort target group {tg} is not due at {t}'
            tm = u.m[tg]
            k = phase_code(phase, cal_beats(tg, tm))
            assert k < 100 or tm >= 1, f'phase {phase} needs a read after the reference (group {tg}, t = {t})'
            assert g == tg or not u.is_due(g), f'group {g} is due at {t}'
            ev.append(f'A {g} {fc} {tg} {tm} {k}')
            if g == tg:
                aborts.append((t, g, tm, k))
            u.program(g, fc)
        ev.append(f'T {t}')
        for (g, fc) in prog_events.get(t, []):
            u.program(g, fc)
            ev.append(f'P {g} {fc}')
        ev.append('W')
        exp.append('W')
        exp.extend(sorted(u.calibrate_all()))
        for _ in range(inf_per_step):
            req += 1
            col0 = h32(req, 5, 6, 7) % (p['C_MAX'] - p['P'] + 1)
            sc = [inf_score(req, lane, p['W_S']) for lane in range(p['P'])]
            ev.append('I ' + ' '.join(str(x) for x in [col0] + sc))
            exp.append('O ' + ' '.join(str(x) for x in [col0] + u.infer(col0, sc)))
    ev.append('E')
    return ev, exp, aborts
