"""E4.4 cycle-accurate reference models of rtl/swr_unit_t.v (temperature rule) and rtl/swr_cnd.v (CNd normalizer).

Every register of the RTL that is visible at an output or holds the state of the rule is modelled one clock cycle at a
time with the same next-state equations; the arithmetic is that of the E4 golden model (sim/swr_golden.py: divide_gain,
apply_gain, lut_thresholds) and of math.isqrt. One cycle n: the inputs of cycle n are applied (after the falling edge),
the outputs are those of the registers during cycle n and the combinational sched_idle; at the rising edge the state
becomes f(state, inputs).
  Div       rtl/swr_div.v   (busy for W_A + F + 1 cycles, done pulse, result divide_gain of the sampled operands)
  Isqrt     rtl/swr_isqrt.v (busy for W_R cycles, done pulse, result floor(sqrt) of the sampled radicand)
  UnitT     rtl/swr_unit_t.v
  CndT      rtl/swr_cnd.v (with rtl/swr_cnd_lane.v)
  ArrayEnv  the array controller of tb/tb_swr_unit_t.v (calibration streams; identical code in the testbench)
  NrmEnv    the array controller of tb/tb_swr_cnd.v (normalization streams; identical code in the testbench)
  trace_*   the log lines that the testbenches write (cycle, outputs, state), only when a value changed.
The stimulus uses only fake data (hash-generated samples and scores); nothing here reads real features.
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import swr_golden as sg      # noqa: E402   E4 golden model, unchanged (pinned by e4_config.json)
import gen_swr_rlut as grl   # noqa: E402

S_SCAN, S_CAL, S_DIV, S_ABORT, S_SEL = 0, 1, 2, 3, 4
N_IDLE, N_REQ, N_ACC, N_SQ, N_SQW, N_DIVW = 0, 1, 2, 3, 4, 5


def clog2(x):
    return max(0, (x - 1).bit_length())


def mask(w):
    return (1 << w) - 1


class Div:
    """rtl/swr_div.v at the cycle level."""

    def __init__(self, W_A, F, W_G):
        self.W_N, self.F, self.W_G = W_A + F + 1, F, W_G
        self.busy = self.done = self.q = self.cnt = self.num = self.den = 0

    def clock(self, start, num, den):
        busy, done, q, cnt, a, b = self.busy, 0, self.q, self.cnt, self.num, self.den
        if start and not self.busy:
            a, b, cnt, busy = num, den, self.W_N, 1
        elif self.busy:
            cnt = self.cnt - 1
            if self.cnt == 1:
                busy, done, q = 0, 1, sg.divide_gain(self.num, self.den, self.F, self.W_G)
        self.busy, self.done, self.q, self.cnt, self.num, self.den = busy, done, q, cnt, a, b


class Isqrt:
    """rtl/swr_isqrt.v at the cycle level."""

    def __init__(self, W_R):
        self.W_R = W_R
        self.busy = self.done = self.root = self.cnt = self.rad = 0

    def clock(self, start, rad):
        busy, done, root, cnt, r = self.busy, 0, self.root, self.cnt, self.rad
        if start and not self.busy:
            r, cnt, busy = rad & mask(2 * self.W_R), self.W_R, 1
        elif self.busy:
            cnt = self.cnt - 1
            if self.cnt == 1:
                busy, done, root = 0, 1, math.isqrt(self.rad)
        self.busy, self.done, self.root, self.cnt, self.rad = busy, done, root, cnt, r


def unit_params(p):
    """Derived widths of rtl/swr_unit_t.v; p holds N_G, C_MAX, P, W_S, I_G, F_G, W_A, W_T, M_LUT, W_F and the restart
    table (d0, r, horizon_s); M_R, W_K, W_R follow from the table (sim/gen_swr_rlut.py)."""
    q = dict(p)
    R = grl.table(p['d0'], p['r'], p['horizon_s'], p['W_F'])
    q.update(grl.widths(R))
    q['RTAB'] = R
    q['GW'] = clog2(p['N_G']) if p['N_G'] > 1 else 1
    q['CW'] = clog2(p['C_MAX'])
    q['W_M'] = (p['M_LUT']).bit_length()
    q['W_G'] = p['I_G'] + p['F_G']
    q['W_O'] = p['W_S'] + p['I_G']
    q['W_TT'] = p['W_T'] + p['W_F']
    q['T'] = sg.lut_thresholds(p['M_LUT'], 60, 6, 5)
    return q


class UnitT:
    """rtl/swr_unit_t.v at the cycle level. Inputs of a cycle: dict with now_s, now_f, prog_valid, prog_group,
    prog_first_col, trig, rd_req, cal_valid, cal_samples (list, signed), cal_last, inf_valid, inf_col0, inf_scores (list).
    rd_req (evaluation request) sets the pending flag of a joint read as trig does and leaves the restart clock unchanged."""

    def __init__(self, p):
        self.p = p = unit_params(p)
        n = p['N_G']
        self.ONE = 1 << p['F_G']
        self.valid, self.tp, self.m, self.bnd = [0] * n, [0] * n, [0] * n, [0] * n
        self.ref, self.gain, self.rf = [0] * n, [self.ONE] * n, [0] * n
        self.state = S_SCAN
        self.ptr = self.clean = self.now_q = self.acc = self.div_start = self.flush_cal = self.ev_pend = 0
        self.rs_on = self.rs_k = self.rs_org = 0
        self.rd_start = self.cal_req = self.cal_group = self.cal_is_ref = 0
        self.out_valid = self.out_col0 = 0
        self.out_scores = [0] * p['P']
        self.div = Div(p['W_A'], p['F_G'], p['W_G'])

    def comb(self, x):
        p, g = self.p, self.ptr
        age = (x['now_s'] - self.tp[g]) & mask(p['W_T'])
        due = bool(self.valid[g] and self.m[g] < p['M_LUT'] and age >= (p['T'][self.m[g]] if self.m[g] < p['M_LUT'] else mask(p['W_T'])))
        now_t = (x['now_s'] << p['W_F']) | x['now_f']
        rs_el = (now_t - self.rs_org) & mask(p['W_TT'])
        rs_due = bool(self.rs_on and self.rs_k < p['M_R'] and rs_el >= p['RTAB'][self.rs_k])
        found = (due and not x['prog_valid']) or rs_due
        sel_read = bool(self.valid[self.cal_group] and self.m[self.cal_group] != 0)
        last_grp = self.cal_group == p['N_G'] - 1
        idle = bool(self.state == S_SCAN and self.clean == p['N_G'] and x['now_s'] == self.now_q and not x['prog_valid']
                    and not self.ev_pend and not rs_due and not x['trig'] and not x['rd_req'])
        beat = sum(abs(s) for s in x['cal_samples'])
        acc_nx = (self.acc + beat) & mask(p['W_A'])
        return dict(due=due, now_t=now_t, rs_due=rs_due, found=found, sel_read=sel_read, last_grp=last_grp,
                    sched_idle=idle, acc_nx=acc_nx)

    def lanes(self, x):
        p, out = self.p, []
        for l, s in enumerate(x['inf_scores']):
            col = (x['inf_col0'] + l) & mask(p['CW'])
            grp = 0
            for j in range(p['N_G']):
                if self.valid[j] and self.bnd[j] <= col:
                    grp = j
            out.append(sg.apply_gain(s, self.gain[grp], p['F_G']))
        return out

    def _next_group(self, nx, c):
        if c['last_grp']:
            nx['state'] = S_SCAN
        else:
            nx['cal_group'] = self.cal_group + 1
            nx['state'] = S_SEL

    def clock(self, x):
        p, c = self.p, self.comb(x)
        lists = ('valid', 'tp', 'm', 'bnd', 'ref', 'gain', 'rf')
        nx = {k: list(getattr(self, k)) for k in lists}
        for k in ('state', 'ptr', 'clean', 'now_q', 'acc', 'div_start', 'flush_cal', 'ev_pend', 'rs_on', 'rs_k', 'rs_org',
                  'rd_start', 'cal_req', 'cal_group', 'cal_is_ref', 'out_valid', 'out_col0'):
            nx[k] = getattr(self, k)
        nx['out_scores'] = list(self.out_scores)
        nx['div_start'] = 0
        nx['rd_start'] = 0
        nx['now_q'] = x['now_s']
        if x['prog_valid']:
            g = x['prog_group']
            nx['valid'][g], nx['tp'][g], nx['m'][g], nx['bnd'][g] = 1, x['now_s'], 0, x['prog_first_col']
            nx['ref'][g], nx['gain'][g], nx['rf'][g] = 0, self.ONE, 0
        st, g = self.state, self.cal_group
        if st == S_SCAN:
            nx['ptr'] = 0 if self.ptr == p['N_G'] - 1 else self.ptr + 1
            if c['due'] and not x['prog_valid']:
                nx['m'][self.ptr] = (self.m[self.ptr] + 1) & mask(p['W_M'])
            if c['rs_due']:
                nx['rs_k'] = (self.rs_k + 1) & mask(p['W_K'])
            if c['found']:
                nx['ev_pend'], nx['clean'] = 1, 0
            elif self.ev_pend and self.clean == p['N_G'] and x['now_s'] == self.now_q and not x['prog_valid']:
                nx['ev_pend'], nx['rd_start'], nx['cal_group'], nx['clean'], nx['state'] = 0, 1, 0, 0, S_SEL
            else:
                nx['clean'] = 0 if (x['now_s'] != self.now_q or x['prog_valid']) else (
                    self.clean if self.clean == p['N_G'] else self.clean + 1)
        elif st == S_SEL:
            if not x['prog_valid']:
                if c['sel_read']:
                    nx['cal_req'], nx['cal_is_ref'], nx['acc'], nx['state'] = 1, 0 if self.rf[g] else 1, 0, S_CAL
                elif c['last_grp']:
                    nx['state'] = S_SCAN
                else:
                    nx['cal_group'] = g + 1
        elif st == S_CAL:
            if x['prog_valid'] and x['prog_group'] == g:
                nx['cal_req'], nx['state'] = 0, S_ABORT
                nx['flush_cal'] = 0 if (x['cal_valid'] and x['cal_last']) else 1
            elif x['cal_valid']:
                nx['acc'] = c['acc_nx']
                if x['cal_last']:
                    nx['cal_req'] = 0
                    if self.cal_is_ref:
                        nx['ref'][g], nx['gain'][g], nx['rf'][g] = c['acc_nx'], self.ONE, 1
                        self._next_group(nx, c)
                    else:
                        nx['div_start'], nx['state'] = 1, S_DIV
        elif st == S_DIV:
            if x['prog_valid'] and x['prog_group'] == g:
                nx['flush_cal'], nx['state'] = 0, S_ABORT
            elif self.div.done:
                nx['gain'][g] = self.div.q
                self._next_group(nx, c)
        elif st == S_ABORT:
            if self.flush_cal and x['cal_valid'] and x['cal_last']:
                nx['flush_cal'] = 0
            if not self.flush_cal and not self.div.busy and not self.div_start:
                self._next_group(nx, c)
        else:
            nx['state'] = S_SCAN
        if x['trig']:
            nx['rs_on'], nx['rs_org'], nx['rs_k'], nx['ev_pend'] = 1, c['now_t'], 0, 1
        if x['rd_req']:
            nx['ev_pend'] = 1
        self.div.clock(self.div_start, self.ref[g], self.acc)
        nx['out_valid'] = 1 if x['inf_valid'] else 0
        if x['inf_valid']:
            nx['out_col0'], nx['out_scores'] = x['inf_col0'], self.lanes(x)
        for k, v in nx.items():
            setattr(self, k, v)

    # ------------------------------------------------------------ log lines (identical to tb/tb_swr_unit_t.v)
    def trace(self, x):
        """the log items of the current cycle: ('O', outputs), ('S', control state), ('G<j>', state of group j)."""
        c = self.comb(x)
        items = [('O', (self.rd_start, self.cal_req, self.cal_group, self.cal_is_ref, int(c['sched_idle']), self.out_valid,
                        self.out_col0, *self.out_scores)),
                 ('S', (self.state, self.ev_pend, self.rs_on, self.rs_k, self.rs_org, self.acc, self.flush_cal))]
        items.append(('G*', tuple(zip(range(self.p['N_G']), self.valid, self.tp, self.m, self.bnd, self.ref, self.gain, self.rf))))
        return items


def h32(a, b, c, d):
    return sg.h32(a & sg.MASK32, b & sg.MASK32, c & sg.MASK32, d & sg.MASK32)


def mix32(a, b, c, d):
    """h32(a, b, c, d) + h32(d + 7, c + 3, b, a) mod 2^32: the lanes of one beat are not XOR-related as with h32 alone
    (identical function mix32 in tb/tb_swr_unit_t.v and tb/tb_swr_cnd.v)"""
    return (h32(a, b, c, d) + h32(d + 7, c + 3, b, a)) & sg.MASK32


class ArrayEnv:
    """The array controller of tb/tb_swr_unit_t.v: answers every rising edge of cal_req (seen at a falling edge) with one
    complete stream of 1..8 beats after 0..2 idle cycles, with 0..2 idle cycles between beats; it waits for cal_req to
    be low before it accepts the next request. Sample of lane l in beat b of request number s of group g: 0 for every
    lane if (7 g + s) mod 11 == 5 (zero read-outs), else the low W_S bits of mix32(g, s, b, l), signed. Between beats the
    lanes carry the junk value mix32(cycle, 77, 88, l) (cal_valid low), so that a read-out of invalid beats is caught."""

    def __init__(self, P, W_S):
        self.P, self.W_S = P, W_S
        self.st = self.seq = self.ag = self.nb = self.bt = self.wt = 0

    def sample(self, g, s, b, l):
        if (g * 7 + s) % 11 == 5:
            return 0
        return sg.to_signed(mix32(g, s, b, l), self.W_S)

    def step(self, n, req, grp):
        valid, last = 0, 0
        smp = [sg.to_signed(mix32(n, 77, 88, l), self.W_S) for l in range(self.P)]
        if self.st == 0 and req:
            self.seq += 1
            self.ag, self.st, self.bt = grp, 1, 0
            self.nb = 1 + h32(grp, self.seq, 999, 0) % 8
            self.wt = h32(grp, self.seq, 31, 0) % 3
        if self.st == 1:
            if self.wt > 0:
                self.wt -= 1
            else:
                valid = 1
                smp = [self.sample(self.ag, self.seq, self.bt, l) for l in range(self.P)]
                last = 1 if self.bt == self.nb - 1 else 0
                if last:
                    self.st = 2
                else:
                    self.bt += 1
                    self.wt = h32(self.ag, self.seq, self.bt, 4242) % 3
        elif self.st == 2:
            if not req:
                self.st = 0
        return valid, last, smp


def cnd_params(p):
    """Derived widths of rtl/swr_cnd.v; p holds C_F, P, W_S, I_G, F_G, W_A, X_N."""
    q = dict(p)
    q['CW'] = clog2(p['C_F']) if p['C_F'] > 1 else 1
    q['LW'] = clog2(p['P']) if p['P'] > 1 else 1
    q['W_G'] = p['I_G'] + p['F_G']
    q['W_O'] = p['W_S'] + p['I_G']
    q['W_RT'] = (p['W_A'] + 2 * p['X_N']) // 2
    assert p['W_A'] % 2 == 0 and p['P'] <= p['C_F'] and p['W_A'] >= 2 * p['W_S']
    return q


def cnd_factor(acc, k, X_N, F, W_G):
    """f = round(K 2^F / floor(sqrt(acc 2^(2 X_N)))), saturated (all ones for a zero root): the arithmetic of swr_cnd.v."""
    return sg.divide_gain(k, math.isqrt(acc << (2 * X_N)), F, W_G)


class CndT:
    """rtl/swr_cnd.v at the cycle level. Inputs of a cycle: dict with nrm_start, nrm_ncols, nrm_k, cal_valid, cal_samples
    (list, signed), cal_last, inf_valid, inf_col0, inf_scores (list)."""

    def __init__(self, p):
        self.p = p = cnd_params(p)
        self.ONE = 1 << p['F_G']
        self.nst = N_IDLE
        self.ncols = self.kq = self.col = self.li = self.sq_start = self.div_start = 0
        self.factor = [self.ONE] * p['C_F']
        self.nrm_busy = self.nrm_req = self.nrm_col0 = 0
        self.acc = [0] * p['P']
        self.out_valid = self.out_col0 = 0
        self.out_scores = [0] * p['P']
        self.sq = Isqrt(p['W_RT'])
        self.div = Div(p['W_A'], p['F_G'], p['W_G'])

    def fac(self, col):
        return self.factor[col] if col < self.p['C_F'] else 0

    def clock(self, x):
        p = self.p
        nx = dict(nst=self.nst, ncols=self.ncols, kq=self.kq, col=self.col, li=self.li, sq_start=0, div_start=0,
                  factor=list(self.factor), nrm_busy=self.nrm_busy, nrm_req=self.nrm_req, nrm_col0=self.nrm_col0,
                  acc=list(self.acc), out_valid=self.out_valid, out_col0=self.out_col0, out_scores=list(self.out_scores))
        lclr = self.nst == N_REQ and self.col < self.ncols
        len_ = self.nst == N_ACC and x['cal_valid']
        for l in range(p['P']):
            if lclr:
                nx['acc'][l] = 0
            elif len_:
                nx['acc'][l] = (self.acc[l] + x['cal_samples'][l] * x['cal_samples'][l]) & mask(p['W_A'])
        st = self.nst
        if st == N_IDLE:
            if x['nrm_start']:
                nx.update(ncols=min(x['nrm_ncols'], p['C_F']), kq=x['nrm_k'], col=0, nrm_busy=1, nst=N_REQ)
        elif st == N_REQ:
            if self.col < self.ncols:
                nx.update(nrm_req=1, nrm_col0=self.col, nst=N_ACC)
            else:
                nx.update(nrm_busy=0, nst=N_IDLE)
        elif st == N_ACC:
            if x['cal_valid'] and x['cal_last']:
                nx.update(nrm_req=0, li=0, nst=N_SQ)
        elif st == N_SQ:
            nx.update(sq_start=1, nst=N_SQW)
        elif st == N_SQW:
            if self.sq.done:
                nx.update(div_start=1, nst=N_DIVW)
        elif st == N_DIVW:
            if self.div.done:
                cl = self.col + self.li
                nx['factor'][cl] = self.div.q
                if self.li == p['P'] - 1 or cl + 1 >= self.ncols:
                    nx.update(col=(self.col + p['P']) & mask(p['CW'] + 1), nst=N_REQ)
                else:
                    nx.update(li=self.li + 1, nst=N_SQ)
        else:
            nx['nst'] = N_IDLE
        self.sq.clock(self.sq_start, self.acc[self.li] << (2 * p['X_N']))
        self.div.clock(self.div_start, self.kq, self.sq.root)
        nx['out_valid'] = 1 if x['inf_valid'] else 0
        if x['inf_valid']:
            nx['out_col0'] = x['inf_col0']
            nx['out_scores'] = [sg.apply_gain(s, self.fac(x['inf_col0'] + l), p['F_G']) for l, s in enumerate(x['inf_scores'])]
        for k, v in nx.items():
            setattr(self, k, v)

    def trace(self, x):
        items = [('O', (self.nrm_busy, self.nrm_req, self.nrm_col0, self.out_valid, self.out_col0, *self.out_scores)),
                 ('S', (self.nst, self.ncols, self.kq, self.col, self.li)),
                 ('A', tuple(self.acc))]
        items.append(('F*', tuple(self.factor)))
        return items


class NrmEnv:
    """The array controller of tb/tb_swr_cnd.v: answers every rising edge of nrm_req (seen at a falling edge) with one
    stream of d beats (d set by the stimulus) after 0..2 idle cycles, with 0..2 idle cycles between beats; it waits for
    nrm_req to be low before it accepts the next request. Sample of column c in beat b of request s: 0 if c >= ncols
    (set by the stimulus) or (c + s) mod 13 == 7 (a zero column), -2^(W_S-1) if (3 c + b) mod 17 == 0, else the low W_S
    bits of mix32(c, s, b, 5), signed. Between beats the lanes carry mix32(cycle, 77, 88, l) (cal_valid low)."""

    def __init__(self, P, W_S):
        self.P, self.W_S = P, W_S
        self.st = self.seq = self.c0 = self.bt = self.wt = 0
        self.d, self.ncols = 1, 0

    def sample(self, c, s, b):
        if c >= self.ncols or (c + s) % 13 == 7:
            return 0
        if (3 * c + b) % 17 == 0:
            return -(1 << (self.W_S - 1))
        return sg.to_signed(mix32(c, s, b, 5), self.W_S)

    def step(self, n, req, col0):
        valid, last = 0, 0
        smp = [sg.to_signed(mix32(n, 77, 88, l), self.W_S) for l in range(self.P)]
        if self.st == 0 and req:
            self.seq += 1
            self.c0, self.st, self.bt = col0, 1, 0
            self.wt = h32(col0, self.seq, 31, 0) % 3
        if self.st == 1:
            if self.wt > 0:
                self.wt -= 1
            else:
                valid = 1
                smp = [self.sample(self.c0 + l, self.seq, self.bt) for l in range(self.P)]
                last = 1 if self.bt == self.d - 1 else 0
                if last:
                    self.st = 2
                else:
                    self.bt += 1
                    self.wt = h32(self.c0, self.seq, self.bt, 4242) % 3
        elif self.st == 2:
            if not req:
                self.st = 0
        return valid, last, smp


def changed_lines(n, items, prev):
    """log lines '<cycle> <tag> <values>' for the items whose values changed since prev (updated in place). A tag ending
    in '*' holds a sequence (one entry per group or column): a line for every entry that changed, in index order, with
    the index first ('G' entries already start with it)."""
    out = []
    for tag, val in items:
        old = prev.get(tag)
        if old == val:
            continue
        prev[tag] = val
        if tag.endswith('*'):
            for i, v in enumerate(val):
                if old is None or old[i] != v:
                    out.append(f"{n} {tag[0]} " + (' '.join(str(x) for x in v) if isinstance(v, tuple) else f'{i} {v}'))
        else:
            out.append(f"{n} {tag[0]} " + ' '.join(str(v) for v in val))
    return out
