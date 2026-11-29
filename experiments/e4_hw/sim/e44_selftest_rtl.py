"""E4.4 code self-test of the RTL with FAKE data only (no real features; no real design configuration is synthesized).

Checks (exit status 1 on any failure; check 0 is a regression and stops everything else when it fails):
 0 regression: the E4 RTL self-test (sim/e4_selftest_rtl.py, pinned by e4_config.json) runs unchanged; its report, from
   its first line to "E4 RTL self-test: ALL PASSED", must equal the published logs/e4_selftest_rtl_selftest.log line for
   line (this also checks the E4 pins and that the simulator reproduces the published E4 tests).
 1 restart tables: rtl/swr_rlut.v equals what sim/gen_swr_rlut.py generates for the primary setting of the plan; the
   table of every setting equals an independent decimal computation of round(d0 r^k 2^W_F) (half up, 1000 digits), and
   its number of entries equals floor(ln(horizon / d0) / ln r) + 1 (60-digit decimals).
 2 rtl/swr_isqrt.v against math.isqrt (tb/tb_swr_isqrt.v): every radicand for small widths, edges and random values for
   the others, and the latency of W_R cycles; two broken copies must fail.
 3 CNd arithmetic of the model (swr_t_golden.cnd_factor) against the exact specification: floor(sqrt) from 200-digit
   decimals and round(K 2^F / n) from exact fractions, saturated; the relative error of the factor against
   (K / 2^X_N) / sqrt(acc) is reported.
 4 rtl/swr_unit_t.v against swr_t_golden.UnitT cycle for cycle (tb/tb_swr_unit_t.v): swr_t_golden.UnitT is a
   cycle-level model of the RTL (the same next-state equations), so this check is a consistency check of the RTL and
   its model, not a check of the rule (that is check 5). Closed-loop scenarios of the model with its array controller
   (ArrayEnv) give the event file and the expected log; the RTL log must be identical line for line (outputs every
   cycle, the control state and the state of every group whenever they change). The scenarios program every group,
   walk the session clock, walk every entry of the restart table after a trigger, re-arm the restart clock, send
   triggers and evaluation requests (rd_req) in every state of the scheduler (S_SCAN, S_SEL, S_CAL, S_DIV, S_ABORT; those
   in S_DIV and S_ABORT each in a joint read with no other request pending, the triggers in a read started by rd_req, so
   that their re-arm of the restart clock is seen; rd_req in S_ABORT also after an abort from S_CAL while the aborted
   stream is flushed), program the group being read in six
   phases (aborts) and other groups during a read, change now_s during a read and make long time jumps; directed
   events: a trigger while idle followed by a change of now_s in the cycle in which the read would start; a programming
   of another group, and of the same group, in the cycle in which the scan pointer finds the first due entry of a
   second; a programming while a joint read is pending; rd_req while idle. Counts are reported.
 5 rule check: in random scenarios without aborts and with time changes only while the unit is idle, the joint reads
   (the time steps at which rd_start pulses, the sessions read and which reads are references) equal an independent
   enumeration of the rule (e61_config.json, field rule 1-3) at clock phase 0 (session clock events tp + T_m in
   seconds, triggers, restart events trigger + R_k in ticks until the next trigger); the same scenario passes check 4.
 6 evaluation request (rd_req), directed: on the parameters of the plan's case (restart table d0 = 10 s, r = 11/10), a
   trigger at t0 and rd_req 9.9 s later: joint reads at t0, at t0 + 9.9 s and at t0 + R_k (10, 11, 12.1 ... s, the
   entries of the restart table) for every R_k up to the horizon of the case; the same with trig in place of rd_req:
   joint reads at t0, t1 = t0 + 9.9 s and t1 + R_k, none at t0 + R_k (re-armed). Both against these explicit lists
   (from the table, not from the model), and the RTL against the model cycle for cycle on both scenarios.
 7 mutants: each of the broken copies of rtl/swr_unit_t.v in MUTANTS_T fails check 4 on each of the plan's mutant
   cases (U1 and U3).
 8 rtl/swr_cnd.v against swr_t_golden.CndT cycle for cycle (tb/tb_swr_cnd.v), closed-loop scenarios with NrmEnv:
   normalizations with every column, part of the columns, more columns than C_F, no column, one row and 512 rows,
   K = 0 and the largest K, zero columns, the most negative sample, a start while busy, inference before, during and
   after normalizations and at columns >= C_F.
 9 mutants: each of the broken copies of rtl/swr_cnd.v and rtl/swr_cnd_lane.v in MUTANTS_N fails check 8.
10 toy synthesis of both tops with Yosys and the sky130 tt cell library (toy parameters of the plan): no latch,
   check -assert. Its area is not a result and is not reported.
The report also gives the SHA-256 of the E4.4 code (the canonical SHA-256 of the LF SHA-256 of every file of the plan's
field pinned_at_freeze.code), and after the freeze checks the E4.4 pins of the plan (depends_on).
Time limit: that of the job selftest_rtl of the plan (design.jobs), counted from the start of this script; the script
runs in a process group of its own, and when the limit is reached every other process of that group is stopped (the
running tool and the tools started by the E4 regression), and the last line reads "E4.4 RTL self-test: NOT COMPLETED
within <limit>" (exit status 1): the self-test has not passed.
Tools: Icarus Verilog (iverilog/vvp) for 0, 2, 4-9; yowasp-yosys for 0 and 10 (--yosys); the tt liberty for 0 and 10
(--liberty). Stimulus seeds: the code-test seeds of the plan (900-909). Run with PYTHONDONTWRITEBYTECODE=1.
"""
import argparse
import json
import math
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
from decimal import Decimal, getcontext, ROUND_HALF_UP, ROUND_FLOOR
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
import swr_golden as sg          # noqa: E402   E4, unchanged
import gen_swr_lut as gl         # noqa: E402   E4, unchanged
import e4_pins as ep             # noqa: E402   E4, unchanged
import e4_selftest_rtl as e4t    # noqa: E402   E4, unchanged (iverilog and run helpers)
import gen_swr_rlut as grl       # noqa: E402
import swr_t_golden as st        # noqa: E402

RTL = os.path.join(ROOT, 'rtl')
TB = os.path.join(ROOT, 'tb')
FAIL = []
DAY = 86400
T_START = time.time()


class TimeLimit(BaseException):
    """the time limit of the job selftest_rtl of the plan (design.jobs) was reached (a BaseException, so that no handler
    of the checks takes it)"""


def start_time_limit(limit_s):
    """the time limit of the job, counted from the start of this script: SIGALRM raises TimeLimit (subprocess.run kills
    the running tool on any exception; stop_group stops the tools that it started). This script becomes the leader of a
    process group of its own, which every tool it starts, and every tool those start, inherits"""
    def alarm(signum, frame):
        raise TimeLimit(limit_s)
    if os.getpgrp() != os.getpid():
        os.setpgid(0, 0)
    signal.signal(signal.SIGALRM, alarm)
    signal.setitimer(signal.ITIMER_REAL, max(limit_s - (time.time() - T_START), 1e-3))


def stop_group():
    """at the time limit: SIGKILL to every other process of the process group of this script (from /proc; also the
    processes whose parent has already been stopped, such as the iverilog, vvp and Yosys runs of the E4 regression), and
    reap the children of this script. Returns the number of processes stopped"""
    me, grp, n = os.getpid(), os.getpgrp(), 0
    if grp != me or not os.path.isdir('/proc'):
        return 0
    for d in os.listdir('/proc'):
        if d.isdigit() and int(d) != me:
            try:
                if int(open(f'/proc/{d}/stat').read().rsplit(')', 1)[1].split()[2]) == grp:
                    os.kill(int(d), signal.SIGKILL)
                    n += 1
            except (OSError, ValueError, IndexError):
                pass
    while True:
        try:
            if os.waitpid(-1, 0)[0] == 0:
                break
        except ChildProcessError:
            break
    return n


def check(name, ok, detail=''):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f' | {detail}' if detail else ''), flush=True)
    if not ok:
        FAIL.append(name)


# ---------------------------------------------------------------- 0 regression
def regression(yosys, liberty):
    pub = open(os.path.join(ROOT, 'logs', 'e4_selftest_rtl_selftest.log'), encoding='utf-8').read().splitlines()
    code, out = e4t.run([sys.executable, os.path.join(HERE, 'e4_selftest_rtl.py'), '--yosys', yosys, '--liberty', liberty],
                        ROOT, timeout=3600)

    def section(lines):
        i = next((k for k, x in enumerate(lines) if x.startswith('E4 RTL self-test (fake data only)')), None)
        j = next((k for k, x in enumerate(lines) if x.startswith('E4 RTL self-test: ')), None)
        return lines[i:j + 1] if i is not None and j is not None else None
    a, b = section(out.splitlines()), section(pub)
    same = code == 0 and a is not None and a == b and b[-1] == 'E4 RTL self-test: ALL PASSED'
    diff = '' if same else next((f'first difference: {x!r} / {y!r}' for x, y in zip(a or [], b or []) if x != y),
                                f'exit {code}, {len(a or [])} against {len(b or [])} lines')
    return same, len(b or []), diff


# ---------------------------------------------------------------- 1 restart tables
def spec_rtab(d0, r, horizon, w_f):
    getcontext().prec = 1000
    fd, fr = Fraction(d0), Fraction(r)
    D0 = Decimal(fd.numerator) / Decimal(fd.denominator)
    RR = Decimal(fr.numerator) / Decimal(fr.denominator)
    out, x = [], D0
    while x <= horizon:
        out.append(int((x * (2 ** w_f)).quantize(Decimal(1), rounding=ROUND_HALF_UP)))
        x *= RR
    getcontext().prec = 60
    n = int(((Decimal(horizon) / D0).ln() / RR.ln()).to_integral_value(rounding=ROUND_FLOOR)) + 1
    return out, n


# ---------------------------------------------------------------- 2 isqrt
def isqrt_vectors(w, seed):
    rng = random.Random(seed)
    top = (1 << (2 * w)) - 1
    if w <= 6:
        return [(x, math.isqrt(x)) for x in range(top + 1)]
    v = {0, 1, 2, 3, top, top - 1, 1 << (2 * w - 1), (1 << (2 * w - 1)) - 1}
    for _ in range(300):
        k = rng.randint(1, (1 << w) - 1)
        v |= {k * k, k * k - 1, k * k + 2 * k, min(k * k + 1, top)}
    v |= {rng.randint(0, top) for _ in range(1500)}
    return [(x, math.isqrt(x)) for x in sorted(v)]


def run_isqrt(w, vec, tmp, files, tag):
    vf = os.path.join(tmp, f'isq_{tag}_{w}.txt')
    open(vf, 'w').write(''.join(f'{x} {y}\n' for x, y in vec))
    code, out = e4t.iverilog('tb_swr_isqrt', [os.path.join(TB, 'tb_swr_isqrt.v')] + files, dict(W_R=w), tmp, dict(VEC=vf))
    m = re.search(r'(\d+) vectors, (\d+) mismatches, (\d+) wrong latencies', out)
    return code, m, out


MUTANTS_Q = [
    ('the comparison of the square root is strict', 'wire           ge     = (rem_sh >= trial);',
     'wire           ge     = (rem_sh > trial);'),
    ('the root is the partial root before the last step', 'root <= q_nx;', 'root <= q;'),
]


# ---------------------------------------------------------------- 4-7 the unit
def inf_event(p, req):
    col0 = sg.h32(req, 5, 6, 7) % (p['C_MAX'] - p['P'] + 1)
    return ('I', col0, [sg.inf_score(req, lane, p['W_S']) for lane in range(p['P'])])


class RunT:
    """closed-loop run of the model UnitT with ArrayEnv; records the event lines, the expected log and counts."""

    def __init__(self, p):
        self.u = st.UnitT(p)
        self.p = self.u.p
        self.env = st.ArrayEnv(self.p['P'], self.p['W_S'])
        self.n, self.s, self.f, self.req = 0, 0, 0, 0
        self.ev, self.log, self.prev, self.arms = [], [], {}, []
        self.cnt = dict(joint=0, joint_empty=0, reads=0, refs=0, divisions=0, aborts=0, saturated=0, zero=0, trig=0,
                        rearm=0, rd_req=0, rs_consumed=0, outputs=0, sched_idle_cycles=0)
        self.phases, self.fired, self.dropped, self.rd_times, self.reads = set(), [], [], [], []
        self.max_k, self.max_m, self._jr_reads = 0, 0, None

    def base_inputs(self):
        P = self.p['P']
        return dict(now_s=self.s, now_f=self.f, prog_valid=0, prog_group=0, prog_first_col=0, trig=0, rd_req=0,
                    inf_valid=0, inf_col0=0, inf_scores=[0] * P)

    def cycle(self, evs=(), probe=None):
        """one cycle with the events evs; probe: (tag, f(u, x, c)) recorded as fired if f holds on the state of this
        cycle and its complete inputs (c: the combinational values)"""
        u, n = self.u, self.n
        x = self.base_inputs()
        v, last, smp = self.env.step(n, u.cal_req, u.cal_group)
        x.update(cal_valid=v, cal_last=last, cal_samples=smp)
        evs, keep = list(evs), []
        for pred, e, tag in self.arms:
            if pred(u, x):
                evs += e
                self.fired.append(tag)
            else:
                keep.append((pred, e, tag))
        self.arms = keep
        for e in evs:
            tok = e[0]
            if tok == 'T':
                self.s, self.f = e[1], e[2]
                x['now_s'], x['now_f'] = e[1], e[2]
                self.ev.append(f'{n} T {e[1]} {e[2]}')
            elif tok == 'P':
                x.update(prog_valid=1, prog_group=e[1], prog_first_col=e[2])
                self.ev.append(f'{n} P {e[1]} {e[2]}')
            elif tok == 'R':
                x['trig'] = 1
                self.cnt['trig'] += 1
                self.cnt['rearm'] += 1 if u.rs_on else 0
                self.ev.append(f'{n} R')
            elif tok == 'Q':
                x['rd_req'] = 1
                self.cnt['rd_req'] += 1
                self.ev.append(f'{n} Q')
            elif tok == 'I':
                x.update(inf_valid=1, inf_col0=e[1], inf_scores=list(e[2]))
                self.ev.append(f'{n} I {e[1]} ' + ' '.join(str(s) for s in e[2]))
                self.cnt['outputs'] += 1
        self.log += st.changed_lines(n, u.trace(x), self.prev)
        c = u.comb(x)
        self.cnt['sched_idle_cycles'] += int(c['sched_idle'])
        if probe is not None and probe[1](u, x, c):
            self.fired.append(probe[0])
        # counts (from the model state of this cycle and its inputs)
        if u.rd_start:
            self.cnt['joint'] += 1
            self.rd_times.append((self.s, self.f))
            self._jr_reads = []
            self.reads.append(self._jr_reads)
        st0, g0 = u.state, u.cal_group
        if st0 == st.S_SEL and not x['prog_valid'] and c['sel_read']:
            self.cnt['reads'] += 1
            ref = 0 if u.rf[g0] else 1
            self.cnt['refs'] += ref
            if self._jr_reads is not None:
                self._jr_reads.append((g0, ref))
        if c['rs_due'] and st0 == st.S_SCAN:
            self.cnt['rs_consumed'] += 1
        if st0 == st.S_CAL and x['cal_valid'] and x['cal_last'] and not (x['prog_valid'] and x['prog_group'] == g0):
            if c['acc_nx'] == 0:
                self.cnt['zero'] += 1
        u.clock(x)
        if st0 in (st.S_CAL, st.S_DIV) and u.state == st.S_ABORT:
            self.cnt['aborts'] += 1
        if st0 == st.S_DIV and u.state != st.S_ABORT and u.state != st.S_DIV:
            self.cnt['divisions'] += 1
            if u.gain[g0] == (1 << self.p['W_G']) - 1:
                self.cnt['saturated'] += 1
        self.max_k = max(self.max_k, u.rs_k)
        self.max_m = max(self.max_m, max(u.m))
        self.n += 1

    def idle(self):
        return self.u.comb(dict(self.base_inputs(), cal_valid=0, cal_last=0, cal_samples=[0] * self.p['P']))['sched_idle']

    def settle(self, limit=2_000_000):
        k = 0
        while not (self.idle() and self.env.st != 1):
            self.cycle()
            k += 1
            assert k < limit, 'the model did not become idle'
        self.dropped += [tag for _, _, tag in self.arms]
        self.arms = []
        self.cycle()

    def step(self, t_ticks, acts=(), arms=(), inf=2, then=()):
        """a time step: now = t_ticks with the actions acts in its first cycle, the arms from its second cycle on, until
        the unit is idle; then the items of then, in order: ('cycle', events[, probe]) one cycle; ('wait_ptr', g) idle
        cycles until the scan pointer is g; ('arms', arms) arms from the next cycle on; and again until idle"""
        s, f = t_ticks >> self.p['W_F'], t_ticks & ((1 << self.p['W_F']) - 1)
        evs = [('T', s, f)]
        rest = []
        for a in acts:          # at most one programming per cycle
            if a[0] == 'P' and any(e[0] == 'P' for e in evs):
                rest.append(a)
            else:
                evs.append(a)
        self.cycle(evs)
        for a in rest:
            self.cycle([a])
        self.arms += list(arms)
        self.settle()
        for item in then:
            if item[0] == 'cycle':
                self.cycle(item[1], probe=item[2] if len(item) > 2 else None)
            elif item[0] == 'wait_ptr':
                k = 0
                while self.u.ptr != item[1]:
                    assert self.idle() and k <= self.p['N_G'], 'wait_ptr: the unit is not idle'
                    self.cycle()
                    k += 1
            elif item[0] == 'arms':
                self.arms += list(item[1])
        if then:
            self.settle()
        for _ in range(inf):
            self.req += 1
            self.cycle([inf_event(self.p, self.req)])
            self.cycle()

    def finish(self):
        self.cycle()
        self.ev.append(f'{self.n - 1} E')


def abort_arm(g, phase, ref=None, wn=41):
    """programming of group g while it is being read, at the given phase (ref: only a reference / non-reference read)."""
    def ok_ref(u):
        return ref is None or u.cal_is_ref == ref

    preds = {
        'pre': lambda u, x: u.state == st.S_CAL and u.cal_group == g and ok_ref(u) and not x['cal_valid'] and u.acc == 0,
        'mid': lambda u, x: u.state == st.S_CAL and u.cal_group == g and ok_ref(u) and x['cal_valid'] and not x['cal_last'] and u.acc > 0,
        'last': lambda u, x: u.state == st.S_CAL and u.cal_group == g and ok_ref(u) and x['cal_valid'] and x['cal_last'],
        'div0': lambda u, x: u.state == st.S_DIV and u.cal_group == g and u.div_start == 1,
        'divmid': lambda u, x: u.state == st.S_DIV and u.cal_group == g and u.div.cnt == wn // 2,
        'divdone': lambda u, x: u.state == st.S_DIV and u.cal_group == g and u.div.done == 1,
    }
    return preds[phase]


def scenario_full(p, seed, short=False):
    """a closed-loop run of the model (fake data); returns the RunT."""
    rng = random.Random(seed)
    rt = RunT(p)
    q = rt.p
    n, T, R, Fq = q['N_G'], q['T'], q['RTAB'], 1 << q['W_F']
    lim = (1 << q['W_T']) - 1
    period = min(7 * DAY, lim // (2 * n + 4))
    b = min(60, q['C_MAX'] // 2)
    stp = max(1, min(5, (q['C_MAX'] - b) // max(n, 1)))
    firsts = [0] + [b + stp * (j - 1) for j in range(1, n)]
    wn = q['W_A'] + q['F_G'] + 1
    plan = {}

    def add(t, *acts, arms=()):
        if 0 <= t <= (lim << q['W_F']):
            a = plan.setdefault(t, [[], []])
            a[0].extend(acts)
            a[1].extend(arms)
    ages = [0, 1, 59, 60, 61, 71, 72, 73] + [T[i] + d for i in range(min(12, len(T))) for d in (-1, 0, 1)] + [3600, 86399, 86400]

    def key(j, a):                                          # the step of session j at age a (s), fraction from a hash
        return (j * period + a) * Fq + (sg.h32(j, a, 5, 5) % Fq if a > 100 else 0)
    n_sess = n if not short else min(n, 6)
    for j in range(n_sess):
        add(key(j, 0), ('P', j, firsts[j]))
        for a in ages:
            if 0 < a < period:
                add(key(j, a))
    three = [3 * DAY * i * Fq + 3 for i in range(45 if not short else 10)]
    for t in three:
        add(t)
    for x in (365 * DAY, 5 * 365 * DAY, T[-1] + 7 * DAY, T[-1] + 120 * DAY, 16 * 365 * DAY):
        if x <= lim:
            add(x * Fq + 1)
    add(5, ('R',))                                         # a trigger before any session is calibrated
    # trigger A and every entry of the restart table
    tA = (period + 3600) * Fq + rng.randrange(Fq)
    add(tA, ('R',))
    for k, r_ in enumerate(R):
        for d in ((-1, 0, 1) if not short else (0,)):
            add(tA + r_ + d)
    add(tA + R[-1] + 3600 * Fq)
    # evaluation requests (rd_req) in every state of the scheduler, at steps of trigger A's restart clock (every one is
    # followed by a joint read; each request in a joint read of its own, so that no other pending read masks a lost one),
    # and 9.9 s after trigger A
    add(tA + R[1], arms=[(lambda u, x: u.state == st.S_CAL, [('Q',)], 'rd_req in S_CAL')])
    add(tA + R[2], arms=[(lambda u, x: u.state == st.S_SEL, [('Q',)], 'rd_req in S_SEL')])
    add(tA + R[3], arms=[(lambda u, x: u.rd_start == 1, [('Q',)], 'rd_req in the first cycle of a read')])
    add(tA + R[4], arms=[(lambda u, x: u.state == st.S_SCAN and u.ev_pend and u.clean == n and x['now_s'] == u.now_q,
                          [('Q',)], 'rd_req in the start cycle of a read')])
    add(tA + R[5], arms=[(lambda u, x: u.state == st.S_DIV and u.div.cnt == 10, [('Q',)], 'rd_req in S_DIV')])
    add(tA + (99 * Fq + 5) // 10, ('Q',))
    # trigger B, re-armed by C between two of its entries
    if n_sess > 4:
        tB = (4 * period + 7200) * Fq + rng.randrange(Fq)
        add(tB, ('R',))
        for k in range(min(25, len(R))):
            add(tB + R[k] - 1)
            add(tB + R[k])
        kc = min(12, len(R) - 2)
        tC = tB + (R[kc] + R[kc + 1]) // 2
        add(tC, ('R',))
        for k in range(min(30, len(R))):
            add(tC + R[k])
            add(tC + R[k] + 1)
    # triggers in every state of the scheduler (steps of session 2 with a joint read: ages 60, 72, 86, T_3, T_4; in S_DIV and
    # S_ABORT at the end of phase 3, each in a joint read of its own)
    if n_sess > 2:
        g1 = min(1, n - 1)
        add(key(2, 60), arms=[(lambda u, x: u.state == st.S_CAL and u.cal_group == g1, [('R',)], 'trig in S_CAL')])
        add(key(2, 72), arms=[(lambda u, x: u.state == st.S_SEL, [('R',)], 'trig in S_SEL')])
        add(key(2, 86), arms=[(lambda u, x: u.rd_start == 1, [('R',)], 'trig in the first cycle of a read'),
                              (lambda u, x: u.state == st.S_CAL and u.cal_group == 1 % n, [('R',)], 'second trig in the same read')])
        add(key(2, T[3]), arms=[(lambda u, x: u.state == st.S_SCAN and u.ev_pend and u.clean == n and x['now_s'] == u.now_q,
                                 [('R',)], 'trig in the start cycle of a read')])
        add(key(2, T[4]), arms=[(lambda u, x: u.state == st.S_CAL, [('R',), ('I', 3, [1] * q['P'])], 'trig with an inference during a read')])
        add(key(2, T[5]) + 1, ('R',), ('P', 2, firsts[2]))   # trigger and programming in the same cycle
    # aborts: the group being read is programmed. Reference reads (three phases) at the 60-s step of sessions 0, 1, 3
    # (session 2 carries the triggers). Non-reference reads at dedicated steps with a trigger (a trigger is always
    # followed by a joint read), one day apart, group k mod min(sessions, 4); at each such step the group aborted at
    # the previous step is read as its new reference (a further attempt at an abort before its first beat).
    for k, ph in enumerate(['pre', 'mid', 'last']):
        j = (0, 1, 3)[k] if n_sess > 3 else k
        if j < n_sess:
            add(key(j, 60), arms=[(abort_arm(j, ph, ref=1, wn=wn), [('P', j, firsts[j])], f'abort {ph} ref')])
    base = 30 * DAY if lim >= 120 * DAY else lim // 4
    ng = max(1, min(n_sess, 4))
    # phase 1: non-reference reads in six phases (and repeats of the phases that depend on the latency or the number of
    # beats), group k mod ng; a group is targeted again ng steps later, after its new reference read
    for k, ph in enumerate(['div0', 'divmid', 'divdone', 'pre', 'mid', 'last', 'pre', 'mid', 'pre', 'mid', 'last', 'mid']):
        g = k % ng
        add((base + k * DAY) * Fq + 5, ('R',), arms=[(abort_arm(g, ph, ref=0 if ph in ('pre', 'mid', 'last') else None, wn=wn),
                                                      [('P', g, firsts[g])], f'abort {ph}')])
    # phase 2: further aborts of a reference read before its first beat: group g programmed, read 61 s later
    for k in range(2 * ng):
        t = base + (14 + k) * DAY
        g = k % ng
        add(t * Fq + 5, ('R',), ('P', g, firsts[g]))
        add((t + 61) * Fq + 5, ('R',), arms=[(abort_arm(g, 'pre', ref=1, wn=wn), [('P', g, firsts[g])], 'abort pre ref')])
    # phase 3: programming of other groups during a read, of the selected group in S_SEL, a second programming during
    # S_ABORT, now_s changed during a read
    b2 = base + 24 * DAY
    gl_, ga, gs = n - 1, 1 % n, min(ng, n) - 1
    add(b2 * Fq + 5, ('R',), arms=[(lambda u, x: u.state == st.S_CAL and u.cal_group == 0 and n > 1, [('P', gl_, firsts[gl_])],
                                    'program a later group during a read')])
    add((b2 + DAY) * Fq + 5, ('R',), arms=[(lambda u, x: u.state == st.S_CAL and u.cal_group == gs and n > 1,
                                            [('P', 0, firsts[0])], 'program an earlier group during a read')])
    add((b2 + 2 * DAY) * Fq + 5, ('R',), arms=[(abort_arm(ga, 'mid', ref=0, wn=wn), [('P', ga, firsts[ga])], 'abort mid (then again in S_ABORT)'),
                                               (lambda u, x: u.state == st.S_ABORT, [('P', ga, firsts[ga])], 'program again during S_ABORT')])
    add((b2 + 3 * DAY) * Fq + 5, ('R',), arms=[(lambda u, x: u.state == st.S_SEL and u.cal_group == gs and u.valid[gs] and u.m[gs] != 0,
                                                [('P', gs, firsts[gs])], 'program the selected group in S_SEL')])
    add((b2 + 5 * DAY) * Fq + 5, ('R',), arms=[(lambda u, x: u.state == st.S_DIV and u.cal_group == 0,
                                                [('T', b2 + 5 * DAY + 1, 0)], 'now_s changed during a read')])
    # rd_req with a programming in the same cycle (and the read of the newly programmed group skipped)
    add((b2 + 6 * DAY) * Fq + 7, ('Q',), ('P', gs, firsts[gs]))
    add((b2 + 6 * DAY + 61) * Fq + 5)                       # the reference read of group gs
    # requests in S_ABORT and a trigger in S_DIV, each the only request pending in its joint read (the request of the step
    # was consumed when the read started): group 0 aborted at the start of its division, then rd_req in S_ABORT (and 61 s
    # later the reference read of group 0); the same with trig in S_ABORT; then a trig in S_DIV. The reads of the trig
    # steps start with rd_req, which does not re-arm the restart clock, so that the re-arm seen is that of the trigger in
    # S_ABORT or S_DIV
    for k, (start, tok, tag) in enumerate(((('R',), ('Q',), 'rd_req in S_ABORT'), (('Q',), ('R',), 'trig in S_ABORT'))):
        t = b2 + (7 + k) * DAY
        add(t * Fq + 5, start, arms=[(abort_arm(0, 'div0', wn=wn), [('P', 0, firsts[0])], 'abort div0'),
                                     (lambda u, x: u.state == st.S_ABORT, [tok], tag)])
        add((t + 61) * Fq + 5)
    add((b2 + 9 * DAY) * Fq + 5, ('Q',), arms=[(lambda u, x: u.state == st.S_DIV and u.div.cnt == 10, [('R',)], 'trig in S_DIV')])
    # rd_req in S_ABORT after an abort from S_CAL, while the aborted stream is flushed (the only request pending in its
    # joint read), and 61 s later the reference read of group 0
    t = b2 + 10 * DAY
    add(t * Fq + 5, ('Q',), arms=[(abort_arm(0, 'mid', ref=0, wn=wn), [('P', 0, firsts[0])], 'abort mid (then rd_req in S_ABORT)'),
                                  (lambda u, x: u.state == st.S_ABORT and u.flush_cal == 1, [('Q',)],
                                   'rd_req in S_ABORT while the stream is flushed')])
    add((t + 61) * Fq + 5)
    for t in sorted(plan):
        acts, arms = plan[t]
        assert t >= (rt.s << q['W_F']) + rt.f, 'the stimulus would move the time backwards'
        rt.step(t, acts=acts, arms=arms, inf=2 if not short else 1)
    directed_tail(rt, firsts)
    rt.finish()
    rt.cnt['joint_empty'] = sum(1 for r in rt.reads if not r)
    return rt


def directed_tail(rt, firsts):
    """directed events after the planned steps (the time can move freely; every clock entry of the plan has passed, the
    restart clock included): rd_req while idle; a session programmed, and 60 s later a programming in the cycle in which
    the scan pointer finds its 60-s entry, the first due entry of that second with no read pending: of another group
    (the entry stays due and is consumed at the next visit) and of the same group (the entry is withdrawn: no read); a
    trigger while idle, then a change of now_s in the cycle in which the joint read would start; trig and rd_req in the
    same cycle, then a programming while the joint read is pending"""
    q = rt.p
    n, Fq = q['N_G'], 1 << q['W_F']
    s = rt.s + 1000

    def idle_but(u, x, c):              # the unit would be idle in this cycle without the event under test
        return (u.state == st.S_SCAN and u.clean == n and not u.ev_pend and not c['rs_due'] and not x['prog_valid'])
    rt.step(s * Fq, inf=0, then=[('cycle', [('Q',)], ('rd_req while idle', lambda u, x, c: idle_but(u, x, c) and
                                                       x['now_s'] == u.now_q and not x['trig'] and not c['sched_idle']))])
    for same in ((False, True) if n > 1 else (True,)):
        j = 0
        g = j if same else 1
        s += 1000
        rt.step(s * Fq, acts=[('P', j, firsts[j])], inf=0)
        tag = ('a programming of the same group' if same else 'a programming of another group') + \
              ' in the cycle in which the scan finds the first due entry of a second'
        rt.step((s + 30) * Fq, inf=0, then=[
            ('wait_ptr', j),
            ('cycle', [('T', s + 60, 0), ('P', g, firsts[g])],
             (tag, lambda u, x, c: u.state == st.S_SCAN and not u.ev_pend and u.ptr == j and c['due'] and not c['rs_due']))])
    s += 1000
    rt.step(s * Fq + Fq - 1, inf=0, then=[
        ('cycle', [('R',)], ('trig while idle', lambda u, x, c: idle_but(u, x, c) and x['now_s'] == u.now_q)),
        ('cycle', [('T', s + 1, 0)], ('then now_s changes in the cycle in which the read would start',
                                      lambda u, x, c: u.state == st.S_SCAN and u.ev_pend and u.clean == n and
                                      x['now_s'] != u.now_q and not c['found'] and not x['prog_valid']))])
    s += 1000
    rt.step(s * Fq, acts=[('R',), ('Q',)], inf=0,
            arms=[(lambda u, x: u.state == st.S_SCAN and u.ev_pend and 0 < u.clean < n and not x['prog_valid'],
                   [('P', n - 1, firsts[n - 1])], 'a programming while a joint read is pending')] if n > 1 else [])
    rt.fired.append('rd_req and trig in the same cycle')


def scenario_rule(p, seed, n_steps):
    """random steps, programming and triggers; time changes only while idle; no aborts. Returns (RunT, steps)."""
    rng = random.Random(seed)
    rt = RunT(p)
    q = rt.p
    n, Fq = q['N_G'], 1 << q['W_F']
    b = min(60, q['C_MAX'] // 2)
    stp = max(1, min(5, (q['C_MAX'] - b) // max(n, 1)))
    firsts = [0] + [b + stp * (j - 1) for j in range(1, n)]
    t, nxt, steps = 0, 0, []
    gaps = [1, 2, Fq // 3, Fq, 10 * Fq, 59 * Fq, 61 * Fq, 600 * Fq, 3600 * Fq, DAY * Fq, 3 * DAY * Fq]
    for i in range(n_steps):
        t += rng.choice(gaps) + rng.randrange(Fq)
        acts = []
        if nxt < n and (i == 0 or rng.random() < 0.06):
            acts.append(('P', nxt, firsts[nxt]))
            nxt += 1
        if rng.random() < 0.08:
            acts.append(('R',))
        steps.append((t, [a[0] if a[0] == 'R' else (a[0], a[1]) for a in acts]))
        rt.step(t, acts=acts, inf=0)
    rt.finish()
    return rt, steps


def rule_expect(p, steps):
    """independent enumeration of the rule (E6.1 rules 1-3, clock phase 0) at the stimulus steps: for every step,
    None (no read of all sessions) or the list of (session, reference read) read at it."""
    q = st.unit_params(p)
    T, R, wf = q['T'], q['RTAB'], q['W_F']
    tp, nref, out = {}, {}, []
    trig, prev = None, -1
    for t, acts in steps:
        s, s_prev = t >> wf, (prev >> wf) if prev >= 0 else -1
        new = False
        for g, t0 in tp.items():                            # session clock events in (prev, t], in seconds
            new |= any(s_prev < t0 + Tm <= s for Tm in T)
        if trig is not None:                                # restart events in (prev, t], in ticks
            new |= any(prev < trig + r_ <= t for r_ in R)
        for a in acts:
            if a[0] == 'P':
                tp[a[1]], nref[a[1]] = s, True
            if a == 'R':
                trig, new = t, True
        if new:
            rd = [(g, 1 if nref[g] else 0) for g in sorted(tp) if s - tp[g] >= T[0]]
            for g, _ in rd:
                nref[g] = False
            out.append(rd)
        else:
            out.append(None)
        prev = t
    return out


def rule_observed(rt, steps):
    """per step: None or the reads of the joint read started at that step (from the model run)."""
    by_time = {}
    for (s, f), rd in zip(rt.rd_times, rt.reads):
        by_time.setdefault((s << rt.p['W_F']) | f, []).append(rd)
    return [(by_time[t][0] if len(by_time.get(t, [])) == 1 else ('several' if t in by_time else None)) for t, _ in steps]


def scenario_request(p, mode, e):
    """check 6: three sessions read at their 60-s events; a trigger at t0; at t1 = t0 + e['delay_ticks'] an evaluation
    request (mode 'rd_req') or a second trigger (mode 'trig'); steps at t0 + R_k and t1 + R_k for every R_k of at most
    e['window_s'] s. Returns the run, the start times of the joint reads from t0 on (ticks) and the expected list:
    rd_req: t0, t1 and t0 + R_k (the restart clock of the trigger at t0 is not changed); trig: t0, t1 and t1 + R_k (the
    second trigger re-arms it: no read at t0 + R_k). The expected list comes from the table, not from the model."""
    rt = RunT(p)
    q = rt.p
    n, Fq, R, T = q['N_G'], 1 << q['W_F'], q['RTAB'], q['T']
    b = min(60, q['C_MAX'] // 2)
    firsts = [0] + [b + j - 1 for j in range(1, n)]
    tps = [100 * j for j in range(min(3, n))]
    t0 = e['t0_s'] * Fq + e['t0_ticks']
    t1 = t0 + e['delay_ticks']
    K = [r_ for r_ in R if r_ <= e['window_s'] * Fq]
    lo, hi = e['t0_s'] - 600, (t1 + K[-1]) // Fq + 1
    clash = [(tp, Tm) for tp in tps for Tm in T if lo < tp + Tm <= hi]
    assert not clash, f'a session clock event lies in the window of the directed test: {clash}'
    for j, t in enumerate(tps):
        rt.step(t * Fq, acts=[('P', j, firsts[j])], inf=0)
    for t in tps:
        rt.step((t + 60) * Fq, inf=0)                     # the 60-s events: reference reads
    rt.step(lo * Fq, inf=0)                               # the session events before the window are served here
    for t in sorted({t0, t1} | {t0 + r_ for r_ in K} | {t1 + r_ for r_ in K}):
        acts = [('R',)] if t == t0 else ([('Q',)] if mode == 'rd_req' else [('R',)]) if t == t1 else []
        rt.step(t, acts=acts, inf=0)
    rt.finish()
    got = [(s << q['W_F']) | f for s, f in rt.rd_times if (s << q['W_F']) | f >= t0]
    want = [t0, t1] + [(t0 if mode == 'rd_req' else t1) + r_ for r_ in K]
    return rt, got, want, K


def unit_files(q, tmp, tag, unit_src=None):
    """the RTL files for a unit case: the E4 clock table (generated for M_LUT, W_T), the restart table of the case."""
    d = os.path.join(tmp, f'rtl_{tag}')
    os.makedirs(d, exist_ok=True)
    if (q['M_LUT'], q['W_T']) == (86, 29):
        lut = os.path.join(RTL, 'swr_lut.v')
    else:
        lut = os.path.join(d, 'swr_lut.v')
        open(lut, 'w').write(gl.render(q['M_LUT'], 60, 6, 5, q['W_T'])[0])
    rl = os.path.join(d, 'swr_rlut.v')
    open(rl, 'w').write(grl.render(q['d0'], q['r'], q['horizon_s'], q['W_F'])[0])
    us = os.path.join(d, 'swr_unit_t.v')
    open(us, 'w').write(unit_src if unit_src is not None else open(os.path.join(RTL, 'swr_unit_t.v'), encoding='utf-8').read())
    return [lut, rl, os.path.join(RTL, 'swr_div.v'), os.path.join(RTL, 'swr_lane.v'), us]


def run_unit_tb(rt, files, tmp, tag):
    q = rt.p
    evf, logf = os.path.join(tmp, f'ev_{tag}.txt'), os.path.join(tmp, f'log_{tag}.txt')
    open(evf, 'w').write('\n'.join(rt.ev) + '\n')
    params = {k: q[k] for k in ('N_G', 'C_MAX', 'P', 'W_S', 'I_G', 'F_G', 'W_A', 'W_T', 'M_LUT', 'W_F', 'M_R', 'W_R')}
    t = time.time()
    code, out = e4t.iverilog('tb_swr_unit_t', [os.path.join(TB, 'tb_swr_unit_t.v')] + files, params, tmp, dict(EV=evf, LOG=logf))
    got = open(logf).read().splitlines() if os.path.exists(logf) else []
    first = next((k for k, (x, y) in enumerate(zip(got, rt.log)) if x != y), None)
    same = code == 0 and got == rt.log
    detail = '' if same else (f'first difference at line {first}: rtl {got[first]!r} model {rt.log[first]!r}' if first is not None
                              else f'exit {code}, {len(got)} against {len(rt.log)} lines: ' + out[-300:])
    return same, detail, round(time.time() - t, 1)


def case_params(c):
    q = dict(c['params'])
    q.update(d0=c['d0_s'], r=c['r'], horizon_s=c.get('horizon_s', 604800))
    return q


DIRECTED_ALL = ['rd_req in S_CAL', 'rd_req in S_DIV', 'rd_req in S_SEL', 'rd_req in S_ABORT', 'trig in S_ABORT',
                'rd_req in S_ABORT while the stream is flushed',
                'rd_req in the first cycle of a read', 'rd_req in the start cycle of a read', 'rd_req while idle',
                'rd_req and trig in the same cycle',
                'a programming of the same group in the cycle in which the scan finds the first due entry of a second',
                'trig while idle', 'then now_s changes in the cycle in which the read would start']
DIRECTED_MULTI = ['a programming of another group in the cycle in which the scan finds the first due entry of a second',
                  'a programming while a joint read is pending']          # N_G > 1 only

REARM = "rs_on   <= 1'b1;\n                rs_org  <= now_t;\n                rs_k    <= {W_K{1'b0}};\n                ev_pend <= 1'b1;"
MUTANTS_T = [
    ('only the session at the scan pointer is read (no joint read)',
     "wire sel_read = valid_f[cal_group] && (m_f[cal_group*W_M +: W_M] != {W_M{1'b0}});",
     "wire sel_read = valid_f[cal_group] && (m_f[cal_group*W_M +: W_M] != {W_M{1'b0}}) && (cal_group == ptr);"),
    ('the trigger is ignored', 'if (trig) begin', "if (1'b0) begin"),
    ('a trigger does not request a read', "rs_k    <= {W_K{1'b0}};\n                ev_pend <= 1'b1;",
     "rs_k    <= {W_K{1'b0}};\n                ev_pend <= ev_pend;"),
    ('a trigger does not re-arm the restart clock index', "rs_k    <= {W_K{1'b0}};", 'rs_k    <= rs_k;'),
    ('a trigger does not move the restart origin', 'rs_org  <= now_t;', 'rs_org  <= rs_org;'),
    ('the restart table is read one entry late', '.k(rs_k)', '.k(rs_k + 1\'b1)'),
    ('the reference flag is not cleared by a programming', "rf_f[prog_group]                 <= 1'b0;", ''),
    ('sessions younger than their 60-s event are read',
     "(m_f[cal_group*W_M +: W_M] != {W_M{1'b0}})", "1'b1"),
    ('an abort ends the joint read',
     "if (!flush_cal && !div_busy && !div_start) begin\n                        if (last_grp) state <= S_SCAN;",
     "if (!flush_cal && !div_busy && !div_start) begin\n                        if (1'b1) state <= S_SCAN;"),
    ('a joint read starts without a clean scan', 'end else if (ev_pend && (clean == N_G) && (now_s == now_q) && !prog_valid) begin',
     'end else if (ev_pend && (now_s == now_q) && !prog_valid) begin'),
    ('the restart clock is ignored by sched_idle', '!ev_pend && !rs_due && !trig &&', '!ev_pend && !trig &&'),
    ('a reference read takes the read-out without the last beat', 'ref_f[cal_group*W_A +: W_A]  <= acc_nx;',
     'ref_f[cal_group*W_A +: W_A]  <= acc;'),
    ('a joint read may start in the cycle in which now_s changes (review M1)',
     'end else if (ev_pend && (clean == N_G) && (now_s == now_q) && !prog_valid) begin',
     'end else if (ev_pend && (clean == N_G) && !prog_valid) begin'),
    ('an entry blocked by a programming still marks a read (review M3)', 'wire found    = (due && !prog_valid) || rs_due;',
     'wire found    = due || rs_due;'),
    ('rd_req re-arms the restart clock (as trig)', "if (rd_req) ev_pend <= 1'b1;",
     "if (rd_req) begin ev_pend <= 1'b1; rs_on <= 1'b1; rs_org <= now_t; rs_k <= {W_K{1'b0}}; end"),
    ('rd_req is ignored', "if (rd_req) ev_pend <= 1'b1;", "if (1'b0) ev_pend <= 1'b1;"),
    ('sched_idle ignores rd_req', "!trig &&\n                        !rd_req;", '!trig;'),
    ('rd_req lost in S_DIV (review round 2)', "if (rd_req) ev_pend <= 1'b1;", "if (rd_req && state != S_DIV) ev_pend <= 1'b1;"),
    ('rd_req lost in S_ABORT (review round 2)', "if (rd_req) ev_pend <= 1'b1;", "if (rd_req && state != S_ABORT) ev_pend <= 1'b1;"),
    ('trig lost in S_DIV (review round 2)', 'if (trig) begin', 'if (trig && state != S_DIV) begin'),
    ('trig lost in S_ABORT (review round 2)', 'if (trig) begin', 'if (trig && state != S_ABORT) begin'),
    ('trig in S_DIV requests a read but does not re-arm the restart clock (review round 3)', REARM,
     REARM.replace("rs_on   <= 1'b1;\n                rs_org  <= now_t;\n                rs_k    <= {W_K{1'b0}};",
                   "if (state != S_DIV) begin rs_on <= 1'b1; rs_org <= now_t; rs_k <= {W_K{1'b0}}; end")),
    ('trig in S_ABORT requests a read but does not re-arm the restart clock (review round 3)', REARM,
     REARM.replace("rs_on   <= 1'b1;\n                rs_org  <= now_t;\n                rs_k    <= {W_K{1'b0}};",
                   "if (state != S_ABORT) begin rs_on <= 1'b1; rs_org <= now_t; rs_k <= {W_K{1'b0}}; end")),
    ('rd_req lost in S_ABORT while the stream is flushed (review round 3)', "if (rd_req) ev_pend <= 1'b1;",
     "if (rd_req && !(state == S_ABORT && flush_cal)) ev_pend <= 1'b1;"),
]


# ---------------------------------------------------------------- 8-9 CNd
class RunN:
    """closed-loop run of the model CndT with NrmEnv."""

    def __init__(self, p):
        self.u = st.CndT(p)
        self.p = self.u.p
        self.env = st.NrmEnv(self.p['P'], self.p['W_S'])
        self.n, self.req = 0, 0
        self.ev, self.log, self.prev, self.arms, self.fired = [], [], {}, [], []
        self.cnt = dict(normalizations=0, factors=0, saturated=0, zero_roots=0, outputs=0, outputs_beyond=0, starts_ignored=0)
        self.err = []

    def cycle(self, evs=()):
        u, n, P = self.u, self.n, self.p['P']
        x = dict(nrm_start=0, nrm_ncols=0, nrm_k=0, inf_valid=0, inf_col0=0, inf_scores=[0] * P)
        v, last, smp = self.env.step(n, u.nrm_req, u.nrm_col0)
        x.update(cal_valid=v, cal_last=last, cal_samples=smp)
        evs, keep = list(evs), []
        for pred, e, tag in self.arms:
            if pred(u, x):
                evs += e
                self.fired.append(tag)
            else:
                keep.append((pred, e, tag))
        self.arms = keep
        for e in evs:
            if e[0] == 'N':
                x.update(nrm_start=1, nrm_ncols=e[1], nrm_k=e[2])
                self.env.ncols, self.env.d = e[1], e[3]
                self.ev.append(f'{n} N {e[1]} {e[2]} {e[3]}')
                if u.nst != st.N_IDLE:
                    self.cnt['starts_ignored'] += 1
                else:
                    self.cnt['normalizations'] += 1
            elif e[0] == 'I':
                x.update(inf_valid=1, inf_col0=e[1], inf_scores=list(e[2]))
                self.ev.append(f'{n} I {e[1]} ' + ' '.join(str(s) for s in e[2]))
                self.cnt['outputs'] += 1
                self.cnt['outputs_beyond'] += int(e[1] + P > self.p['C_F'])
        self.log += st.changed_lines(n, u.trace(x), self.prev)
        if u.nst == st.N_DIVW and u.div.done:
            cl = u.col + u.li
            self.cnt['factors'] += 1
            acc = u.acc[u.li]
            nroot = math.isqrt(acc << (2 * self.p['X_N']))
            self.cnt['zero_roots'] += int(nroot == 0)
            sat = u.div.q == (1 << self.p['W_G']) - 1
            self.cnt['saturated'] += int(sat)
            if not sat and nroot > 0 and acc > 0 and u.kq > 0:
                ideal = (u.kq / 2 ** self.p['X_N']) / math.sqrt(acc)
                self.err.append(abs(u.div.q / 2 ** self.p['F_G'] - ideal) / ideal)
        u.clock(x)
        self.n += 1

    def settle(self, limit=5_000_000):
        k = 0
        while self.u.nst != st.N_IDLE or self.env.st == 1 or self.u.nrm_busy:
            self.cycle()
            k += 1
            assert k < limit, 'the model did not finish'
        self.arms = []
        self.cycle()

    def inference(self, col0=None):
        self.req += 1
        P, CF = self.p['P'], self.p['C_F']
        c = (sg.h32(self.req, 5, 6, 7) % ((1 << self.p['CW']) - P + 1)) if col0 is None else col0
        self.cycle([('I', c, [sg.inf_score(self.req, lane, self.p['W_S']) for lane in range(P)])])
        self.cycle()

    def finish(self):
        self.cycle()
        self.ev.append(f'{self.n - 1} E')


def scenario_cnd(p, seed, short=False):
    rng = random.Random(seed)
    rt = RunN(p)
    q = rt.p
    CF, P, W_A, X = q['C_F'], q['P'], q['W_A'], q['X_N']
    kmax = (1 << W_A) - 1
    k1 = 1 << (X + 9)                                   # about the norm of 64 uniform 8-bit samples (factor near 1)
    for _ in range(4):
        rt.inference()
    if short:
        runs = [(CF, k1, 2), (CF - 1, kmax, 1)]
    else:
        runs = [(CF, k1, 64), (max(CF - 3, 1), 0, 1), (CF + 5, kmax, 7), (0, k1, 3), (1, k1, 3), (CF, k1 >> 2, 512),
                (min(CF, 2 * P + 1), rng.randrange(1, kmax), 5)]
    for i, (nc, k, d) in enumerate(runs):
        arms = []
        if i == 0:
            arms = [(lambda u, x: u.nst == st.N_ACC and x['cal_valid'], [('I', 0, [3] * P)], 'inference during the read'),
                    (lambda u, x: u.nst == st.N_SQW, [('I', 1 % CF, [-5] * P)], 'inference during the square root'),
                    (lambda u, x: u.nst == st.N_DIVW and u.col > 0, [('N', nc, 99, d)], 'a start while busy is ignored')]
        rt.cycle([('N', nc, k, d)])
        rt.arms += arms
        rt.settle()
        for _ in range(3 if not short else 2):
            rt.inference()
        rt.inference(col0=max(0, (1 << q['CW']) - P))     # the last columns of the address space (>= C_F when C_F < 2^CW)
    rt.finish()
    return rt


def run_cnd_tb(rt, files, tmp, tag):
    q = rt.p
    evf, logf = os.path.join(tmp, f'nev_{tag}.txt'), os.path.join(tmp, f'nlog_{tag}.txt')
    open(evf, 'w').write('\n'.join(rt.ev) + '\n')
    params = {k: q[k] for k in ('C_F', 'P', 'W_S', 'I_G', 'F_G', 'W_A', 'X_N')}
    t = time.time()
    code, out = e4t.iverilog('tb_swr_cnd', [os.path.join(TB, 'tb_swr_cnd.v')] + files, params, tmp, dict(EV=evf, LOG=logf))
    got = open(logf).read().splitlines() if os.path.exists(logf) else []
    first = next((k for k, (x, y) in enumerate(zip(got, rt.log)) if x != y), None)
    same = code == 0 and got == rt.log
    detail = '' if same else (f'first difference at line {first}: rtl {got[first]!r} model {rt.log[first]!r}' if first is not None
                              else f'exit {code}, {len(got)} against {len(rt.log)} lines: ' + out[-300:])
    return same, detail, round(time.time() - t, 1)


def cnd_files(tmp, tag, cnd_src=None, lane_src=None):
    d = os.path.join(tmp, f'nrtl_{tag}')
    os.makedirs(d, exist_ok=True)
    f1, f2 = os.path.join(d, 'swr_cnd.v'), os.path.join(d, 'swr_cnd_lane.v')
    open(f1, 'w').write(cnd_src if cnd_src is not None else open(os.path.join(RTL, 'swr_cnd.v'), encoding='utf-8').read())
    open(f2, 'w').write(lane_src if lane_src is not None else open(os.path.join(RTL, 'swr_cnd_lane.v'), encoding='utf-8').read())
    return [f1, f2, os.path.join(RTL, 'swr_isqrt.v'), os.path.join(RTL, 'swr_div.v'), os.path.join(RTL, 'swr_lane.v')]


MUTANTS_N = [
    ('swr_cnd_lane.v', 'the square is taken unsigned', '$signed(sample) * $signed(sample)', 'sample * sample'),
    ('swr_cnd_lane.v', 'invalid beats are accumulated (no enable)', "else if (en)  acc <= acc + sq_x;", 'else acc <= acc + sq_x;'),
    ('swr_cnd.v', 'the factor is written to the first column of the group', 'factor_f[col_li[CW-1:0]*W_G +: W_G] <= div_q;',
     'factor_f[col[CW-1:0]*W_G +: W_G] <= div_q;'),
    ('swr_cnd.v', 'the last group is not cut at nrm_ncols', "wire          last_ln  = (li == P - 1) || (col_li + 1'b1 >= {1'b0, ncols});",
     'wire          last_ln  = (li == P - 1);'),
    ('swr_cnd.v', 'the squared sums are not cleared between groups', 'wire             lclr = (nst == N_REQ) && (col < ncols);',
     "wire             lclr = 1'b0;"),
    ('swr_cnd.v', 'nrm_ncols is not clamped to C_F', 'ncols    <= (nrm_ncols > C_FX) ? C_FX : nrm_ncols;', 'ncols    <= nrm_ncols;'),
    ('swr_cnd.v', 'columns >= C_F use a stored factor', "(colx < C_FX) ? factor_f[colx[CW-1:0]*W_G +: W_G] : {W_G{1'b0}}",
     'factor_f[colx[CW-1:0]*W_G +: W_G]'),
    ('swr_cnd.v', 'the norm has no fraction bits', ".rad({acc_sel, {(2*X_N){1'b0}}})", ".rad({{(2*X_N){1'b0}}, acc_sel})"),
]


# ---------------------------------------------------------------- 10 toy synthesis
def toy_synth(yosys, liberty, tmp, top, files, params, tag):
    d = os.path.join(tmp, f'syn_{tag}')
    os.makedirs(d)
    names = []
    for f in files:
        names.append(os.path.basename(f))
        open(os.path.join(d, names[-1]), 'w').write(open(f).read())
    open(os.path.join(d, 'cells.lib'), 'w').write(open(liberty).read())
    ch = ' '.join(f'-set {k} {v}' for k, v in params.items())
    ys = [f'read_verilog -sv {" ".join(names)}', 'read_liberty -lib cells.lib', f'chparam {ch} {top}', f'synth -top {top} -flatten',
          'check -assert',
          'select -assert-none t:$dlatch t:$_DLATCH_*', 'dfflibmap -liberty cells.lib', 'abc -liberty cells.lib', 'opt_clean',
          'check -assert', 'stat -liberty cells.lib']
    open(os.path.join(d, 'toy.ys'), 'w').write('\n'.join(ys) + '\n')
    code, out = e4t.run([yosys, '-q', '-l', 'toy.log', 'toy.ys'], d)
    log = open(os.path.join(d, 'toy.log')).read() if os.path.exists(os.path.join(d, 'toy.log')) else out
    os.remove(os.path.join(d, 'cells.lib'))
    return code == 0 and 'Chip area' in log, '' if code == 0 else log[-400:]


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', default='yowasp-yosys')
    ap.add_argument('--liberty', required=True, help='sky130_fd_sc_hd__tt_025C_1v80.lib (regression and toy synthesis)')
    a = ap.parse_args()
    for k in ('yosys', 'liberty'):                # the tools run inside temporary folders: absolute paths
        v = getattr(a, k)
        if v and (os.sep in v or os.path.exists(v)):
            setattr(a, k, os.path.abspath(v))
    cfg = json.load(open(os.path.join(ROOT, 'e44_config.json'), encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    S = cfg['selftest']
    print('E4.4 RTL self-test (fake data only)')
    print(f"e44_config.json SHA-256 (canonical) {ep.canonical_sha256(cfg)} | frozen: {cfg['frozen'][:40]}")
    limit = next((j.get('time_limit_s') for j in cfg['design']['jobs'] if j.get('name') == 'selftest_rtl'), None)
    if limit:
        start_time_limit(limit)
    print(f'time limit of the job selftest_rtl (design.jobs): {limit} s from the start', flush=True)
    # 0 regression
    same, n_lines, diff = regression(a.yosys, a.liberty)
    check('regression: the E4 RTL self-test reproduces logs/e4_selftest_rtl_selftest.log', same,
          f'{n_lines} report lines identical' if same else diff)
    if not same:
        print('\nE4.4 RTL self-test: STOPPED (the regression failed; nothing else ran)')
        sys.exit(1)
    mm = ep.mismatches(cfg4)
    check('E4 pins: the reused modules swr_lut.v, swr_div.v, swr_lane.v and the E4 code are as frozen', not mm,
          'all as frozen' if not mm else ', '.join(mm))
    code44 = cfg['pinned_at_freeze']['code']
    print(f'E4.4 code: canonical SHA-256 of the LF SHA-256 of the {len(code44)} files of pinned_at_freeze.code '
          f"{ep.canonical_sha256({f: ep.sha256_lf(os.path.join(ep.PROJ, f)) for f in code44})}")
    if cfg['frozen'].startswith('DRAFT'):
        print('  E4.4 pins: not checked (DRAFT plan: the pins are written at the freeze)')
    else:
        D = cfg.get('depends_on', {})
        pins = dict(D.get('code_sha256_lf', {}), **D.get('inputs_sha256_lf', {}))
        mm44 = [f for f, v in pins.items() if not os.path.exists(os.path.join(ep.PROJ, f)) or ep.sha256_lf(os.path.join(ep.PROJ, f)) != v]
        check('E4.4 pins: the code and inputs pinned by e44_config.json are as frozen', bool(pins) and not mm44,
              f'{len(pins)} files as frozen' if pins and not mm44 else (', '.join(mm44) or 'no pins'))
    seeds = S['stimulus_seeds']
    # 1 restart tables
    prim = cfg['configs'][0]['restart']
    text, R0, _ = grl.render(prim['d0_s'], prim['r'], prim['horizon_s'], cfg['rtl_unit']['base_params']['W_F'])
    check('rtl/swr_rlut.v generated from the primary setting of the plan',
          open(os.path.join(RTL, 'swr_rlut.v'), encoding='utf-8').read() == text,
          f"d0 {prim['d0_s']} s, r {prim['r']}: {len(R0)} entries, R_0..R_2 = {R0[:3]} ticks, last {R0[-1]} ticks")
    det, ok1 = [], True
    for key, t in cfg['restart_tables'].items():
        R = grl.table(t['d0_s'], t['r'], cfg['rtl_unit']['restart_horizon_s'], cfg['rtl_unit']['base_params']['W_F'])
        RS, nk = spec_rtab(t['d0_s'], t['r'], cfg['rtl_unit']['restart_horizon_s'], cfg['rtl_unit']['base_params']['W_F'])
        good = R == RS and len(R) == nk == t['M_R'] and R[-1] == t['last_ticks']
        ok1 &= good
        det.append(f"{key}: {len(R)} entries{'' if good else ' DIFFER'}")
    check('restart tables = independent decimal computation; entries = floor(ln(H/d0)/ln r) + 1', ok1, '; '.join(det))
    with tempfile.TemporaryDirectory() as tmp:
        # 2 isqrt
        for w in S['isqrt_widths']:
            vec = isqrt_vectors(w, seeds[0] + w)
            code, m, out = run_isqrt(w, vec, tmp, [os.path.join(RTL, 'swr_isqrt.v')], 'ok')
            good = code == 0 and m is not None and int(m.group(1)) == len(vec) and m.group(2) == '0' and m.group(3) == '0'
            check(f'swr_isqrt W_R={w} against math.isqrt', good, m.group(0) if m else out[-300:])
        src = open(os.path.join(RTL, 'swr_isqrt.v'), encoding='utf-8').read()
        caught = []
        for k, (name, x, y) in enumerate(MUTANTS_Q):
            d = os.path.join(tmp, f'qmut{k}')
            os.makedirs(d)
            open(os.path.join(d, 'swr_isqrt.v'), 'w').write(src.replace(x, y))
            code, m, _ = run_isqrt(6, isqrt_vectors(6, 0), d, [os.path.join(d, 'swr_isqrt.v')], f'm{k}')
            caught.append((name, x in src, m is not None and (m.group(2) != '0' or m.group(3) != '0')))
        check(f'the isqrt test fails on each of {len(MUTANTS_Q)} broken copies of swr_isqrt.v', all(ap_ and c for _, ap_, c in caught),
              '; '.join(f"{n}: {'caught' if c else 'NOT caught'}" + ('' if ap_ else ' (not applicable)') for n, ap_, c in caught))
        # 3 CNd arithmetic
        getcontext().prec = 200
        rng = random.Random(seeds[1])
        bad, n_v, worst = 0, 0, 0.0
        for c in S['cnd_cases']:
            q = st.cnd_params(c['params'])
            for _ in range(4000):
                acc = rng.choice([0, 1, 2, rng.randrange(1 << 10), rng.randrange(1 << 20), rng.randrange(1 << q['W_A'])])
                k = rng.choice([0, 1, rng.randrange(1 << 12), rng.randrange(1 << (q['X_N'] + 12)), (1 << q['W_A']) - 1])
                rad = acc << (2 * q['X_N'])
                nd = int(Decimal(rad).sqrt().to_integral_value(rounding=ROUND_FLOOR))
                nd -= 1 if nd * nd > rad else 0
                qmax = (1 << q['W_G']) - 1
                spec = qmax if nd == 0 else min(math.floor(Fraction(k << q['F_G'], nd) + Fraction(1, 2)), qmax)
                got = st.cnd_factor(acc, k, q['X_N'], q['F_G'], q['W_G'])
                n_v += 1
                bad += got != spec
                if 0 < got < qmax and acc >= 256 and k > 0 and q['X_N'] == 8 and q['F_G'] == 8:
                    ideal = (k / 2 ** q['X_N']) / math.sqrt(acc)
                    if ideal * 2 ** q['F_G'] >= 64:                 # factors of at least 64 LSB (report only)
                        worst = max(worst, abs(got / 2 ** q['F_G'] - ideal) / ideal)
        check('CNd factor of the model = exact specification (floor sqrt, round half up, saturation)', bad == 0,
              f'{n_v} vectors, {bad} differ; largest relative error against (K/2^X_N)/sqrt(acc) at the widths of the plan '
              f'(X_N = 8, F = 8), acc >= 256, factors >= 64 LSB: {worst:.2e} (report only)')
        # 4 the unit, cycle for cycle
        runs_t = {}
        for i, c in enumerate(S['unit_cases']):
            q = case_params(c)
            t0 = time.time()
            rt = scenario_full(q, seeds[2 + i % 8], short=c['scenario'] == 'short')
            tm = round(time.time() - t0, 1)
            runs_t[c['id']] = rt
            same, detail, tr = run_unit_tb(rt, unit_files(rt.p, tmp, c['id']), tmp, c['id'])
            C = rt.cnt
            ph = sorted(set(x.split(' ')[1] for x in rt.fired if x.startswith('abort ')))
            need = c['scenario'] == 'full'
            want = set(DIRECTED_ALL) | (set(DIRECTED_MULTI) if rt.p['N_G'] > 1 else set())
            missing = sorted(want - set(rt.fired))
            cover = (rt.max_k == rt.p['M_R'] and C['joint_empty'] >= 0 and C['saturated'] > 0 and C['zero'] > 0 and
                     C['aborts'] > 0 and (not need or rt.p['N_G'] < 2 or set(ph) >= {'pre', 'mid', 'last', 'div0', 'divmid', 'divdone'})
                     and not missing)
            check(f"swr_unit_t {c['id']} N_G={q['N_G']} P={q['P']} W_S={q['W_S']} F_G={q['F_G']} restart {q['d0']} s, {q['r']} "
                  f"({rt.p['M_R']} entries) cycle for cycle", same and cover,
                  f"{rt.n} cycles, {len(rt.log)} log lines identical; joint reads {C['joint']}, reads {C['reads']} "
                  f"(references {C['refs']}, divisions {C['divisions']}, saturated {C['saturated']}, zero read-outs {C['zero']}), "
                  f"aborts {C['aborts']} (phases {ph}), triggers {C['trig']} (re-arms {C['rearm']}), evaluation requests "
                  f"{C['rd_req']}, restart entries consumed {C['rs_consumed']} (highest index reached {rt.max_k} of {rt.p['M_R']}), "
                  f"highest clock index {rt.max_m}, outputs {C['outputs']}; directed events fired {len(rt.fired)} (required "
                  f"{len(want)}, fired {len(want) - len(missing)}); model {tm} s, RTL {tr} s"
                  + ('' if same else ' | ' + detail) + ('' if cover else f' | COVERAGE INCOMPLETE {missing}'))
        # 5 rule check
        rc = S['rule_case']
        cu = next(c for c in S['unit_cases'] if c['id'] == rc['id'])
        okr, det = True, []
        for k_seed in seeds[:3]:
            q = case_params(cu)
            rt, steps = scenario_rule(q, k_seed, rc['steps'])
            exp, obs = rule_expect(q, steps), rule_observed(rt, steps)
            n_read = sum(1 for x in exp if x is not None)
            n_refs = sum(r for x in exp if x for _, r in x)
            bad_steps = [i for i, (x, y) in enumerate(zip(exp, obs)) if x != y]
            same, detail, _ = run_unit_tb(rt, unit_files(rt.p, tmp, f'rule{k_seed}'), tmp, f'rule{k_seed}')
            okr &= not bad_steps and same and rt.cnt['aborts'] == 0
            det.append(f'seed {k_seed}: {len(steps)} steps, {n_read} with a joint read, {n_refs} references'
                       + (f', {len(bad_steps)} steps differ (first {bad_steps[0]}: rule {exp[bad_steps[0]]} unit {obs[bad_steps[0]]})' if bad_steps else '')
                       + ('' if same else ' RTL differs: ' + detail))
        check('rule check (idle-time scenarios): joint reads = an independent enumeration of the rule (e61_config.json rule 1-3) '
              'at clock phase 0; the same runs pass check 4', okr, '; '.join(det))
        # 6 evaluation request, directed
        e = S['request_case']
        cu = next(c for c in S['unit_cases'] if c['id'] == e['id'])
        ok6, det = True, []
        for mode in ('rd_req', 'trig'):
            q = case_params(cu)
            rt, got, want, K = scenario_request(q, mode, e)
            same, detail, _ = run_unit_tb(rt, unit_files(rt.p, tmp, f'req_{mode}'), tmp, f'req_{mode}')
            good = got == want and same
            ok6 &= good
            Fq = 1 << rt.p['W_F']
            rel = [round((t - want[0]) / Fq, 4) for t in want]
            det.append(f"{mode} at t0 + {e['delay_ticks']} ticks ({e['delay_ticks'] / Fq:.4f} s): joint reads at t0 + "
                       f"{rel[:6]} ... {rel[-1]} s ({len(want)} expected, {len(got)} observed"
                       + (', equal' if got == want else f', DIFFERENT: first {next((i for i, (a_, b_) in enumerate(zip(got, want)) if a_ != b_), min(len(got), len(want)))}')
                       + ('' if same else ', RTL differs: ' + detail) + ')')
        check(f"evaluation request ({e['id']}, restart {cu['d0_s']} s, {cu['r']}): rd_req leaves the restart reads of the "
              f"trigger at their times and adds one read; trig in its place re-arms the restart clock", ok6, '; '.join(det))
        # 7 mutants of the unit, on every mutant case
        src = open(os.path.join(RTL, 'swr_unit_t.v'), encoding='utf-8').read()
        caught = []
        for k, (name, x, y) in enumerate(MUTANTS_T):
            res = []
            for mid in S['mutant_cases']:
                rt = runs_t[mid]
                same, _, _ = run_unit_tb(rt, unit_files(rt.p, tmp, f'mut{k}_{mid}', unit_src=src.replace(x, y)), tmp, f'mut{k}_{mid}')
                res.append((mid, not same))
            caught.append((name, src.count(x) == 1, res))
        check(f"check 4 fails on each of {len(MUTANTS_T)} broken copies of swr_unit_t.v on each of {', '.join(S['mutant_cases'])}",
              all(ap_ and all(c for _, c in res) for _, ap_, res in caught),
              '; '.join(f"{n}: " + ', '.join(f"{mid} {'caught' if c else 'NOT caught'}" for mid, c in res) +
                        ('' if ap_ else ' (not applicable)') for n, ap_, res in caught))
        # 8 the CNd normalizer, cycle for cycle
        runs_n = {}
        for i, c in enumerate(S['cnd_cases']):
            q = dict(c['params'])
            t0 = time.time()
            rt = scenario_cnd(q, seeds[3 + i % 7], short=c.get('scenario') == 'short')
            tm = round(time.time() - t0, 1)
            runs_n[c['id']] = rt
            same, detail, tr = run_cnd_tb(rt, cnd_files(tmp, c['id']), tmp, c['id'])
            C = rt.cnt
            cover = C['factors'] > 0 and C['saturated'] > 0 and (c.get('scenario') == 'short' or (C['zero_roots'] > 0 and C['starts_ignored'] == 1))
            check(f"swr_cnd {c['id']} C_F={q['C_F']} P={q['P']} W_S={q['W_S']} F_G={q['F_G']} W_A={q['W_A']} X_N={q['X_N']} cycle for cycle",
                  same and cover,
                  f"{rt.n} cycles, {len(rt.log)} log lines identical; normalizations {C['normalizations']} (a start while busy "
                  f"ignored: {C['starts_ignored']}), factors written {C['factors']} (saturated {C['saturated']}, zero norms "
                  f"{C['zero_roots']}), outputs {C['outputs']} ({C['outputs_beyond']} reaching columns >= C_F); largest relative "
                  f"factor error {max(rt.err) if rt.err else 0:.2e} (report only); model {tm} s, RTL {tr} s"
                  + ('' if same else ' | ' + detail) + ('' if cover else ' | COVERAGE INCOMPLETE'))
        # 9 mutants of the CNd normalizer
        mc = S['cnd_mutant_case']
        rt = runs_n[mc]
        srcs = {f: open(os.path.join(RTL, f), encoding='utf-8').read() for f in ('swr_cnd.v', 'swr_cnd_lane.v')}
        caught = []
        for k, (f, name, x, y) in enumerate(MUTANTS_N):
            mut = dict(srcs)
            mut[f] = srcs[f].replace(x, y)
            same, _, _ = run_cnd_tb(rt, cnd_files(tmp, f'nmut{k}', cnd_src=mut['swr_cnd.v'], lane_src=mut['swr_cnd_lane.v']), tmp, f'nmut{k}')
            caught.append((name, srcs[f].count(x) == 1, not same))
        check(f'check 8 fails on each of {len(MUTANTS_N)} broken copies of swr_cnd.v and swr_cnd_lane.v ({mc})',
              all(ap_ and c for _, ap_, c in caught),
              '; '.join(f"{n}: {'caught' if c else 'NOT caught'}" + ('' if ap_ else ' (not applicable)') for n, ap_, c in caught))
        # 10 toy synthesis
        tu = S['toy_unit']
        q = st.unit_params(dict(tu['params'], d0=tu['d0_s'], r=tu['r'], horizon_s=tu['horizon_s']))
        files = unit_files(q, tmp, 'toysyn')
        params = dict(tu['params'], M_R=q['M_R'], W_R=q['W_R'])
        ok, det = toy_synth(a.yosys, a.liberty, tmp, 'swr_unit_t', files, params, 'unit')
        tn = S['toy_cnd']
        ok2, det2 = toy_synth(a.yosys, a.liberty, tmp, 'swr_cnd', cnd_files(tmp, 'toysyn'), tn['params'], 'cnd')
        check('toy configurations of swr_unit_t and swr_cnd synthesize with the sky130 cells (no latches, check -assert)',
              ok and ok2, (det + ' ' + det2).strip())
    print(f"\nE4.4 RTL self-test: {'ALL PASSED' if not FAIL else str(len(FAIL)) + ' FAILED: ' + '; '.join(FAIL)}")
    sys.exit(1 if FAIL else 0)


if __name__ == '__main__':
    try:
        main()
    except TimeLimit as e:
        n_stopped = stop_group()
        print(f'\nE4.4 RTL self-test: NOT COMPLETED within {e.args[0] / 3600:g} h (the time limit of the job in the plan; the '
              f'checks above were completed; {n_stopped} tool process(es) stopped)', flush=True)
        sys.exit(1)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
