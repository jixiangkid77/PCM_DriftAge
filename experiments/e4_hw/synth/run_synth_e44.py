"""E4.4: pre-layout synthesis (the E4.1 flow) and layout (the E4.3 flow) of the unit with the temperature rule
(rtl/swr_unit_t.v) and of the CNd normalizer (rtl/swr_cnd.v). Frozen plan: e44_config.json (its canonical SHA-256 is
printed). E4, E4.1, E4.2 and E4.3 files and results are not changed.

Usage (from the folder e4_hw, with Python 3.11 as E4; paths may be relative to e4_hw):
    python3.11 run_step.py --tag toy synth/run_synth_e44.py --toy --work <dir> --yosys <yowasp-yosys> --openroad_python <python with openroadpy> --pdk <dir>
        code self-test on TOY configurations and constructed records (not a result); writes only into <dir>
    python3.11 run_step.py --tag e44_pre_a synth/run_synth_e44.py --part pre --ids T1,T2,T3,T4,T5,N1,N2 --yosys ... --openroad_python ... --pdk <dir> --config_sha <sha> --author_confirmed "<time>"
    python3.11 run_step.py --tag e44_post_a1 synth/run_synth_e44.py --part post --ids T1 ... (after the pre part)
    python3.11 run_step.py --tag e44_combine synth/run_synth_e44.py --part combine --config_sha <sha> --author_confirmed "<time>"
    python3.11 synth/run_synth_e44.py --pins_digest     the canonical SHA-256 of the plans and of every pinned file (no run)
The jobs, their --ids and their time limits are those of the plan (design.jobs); --ids that are not a planned job of the
part are refused. The first job of a part (pre_a) does not start unless the logs of the jobs selftest_rtl and toy report
PASS with the SHA-256 of this plan and the code digest of this tree (final_log_stops). Every job has a time limit, counted
from the start of the job: when it is reached, the job stops; the configuration being run (and any configuration of the
job not started yet) gets the record "not completed within <limit>" and the records completed before it are kept in the
result file; nothing is rerun. A limit reached during the regression of a job leaves a result file without runs, with the
reason (STUB_REASON). The toy self-test and the combine part write no result when their limit is reached (the toy then
has not passed).
<dir> holds the four PDK files of e4_config.json part_b.pdk_sha256 and rcx_patterns.rules (e43_config.json flow.extraction);
the rules file is used through pdk_extra/rcx_patterns.rules as in E4.3 (a link or copy made by the author, never distributed).

Pre-layout, per configuration: synth/run_synth_e41.run_config, unchanged (Yosys: the E4 mapping with ABC buffering and
sizing; OpenROAD resizer before placement; formal equivalence of the two netlists; timing at tt and ss with the E4 script;
vectorless power, report only), while three names are substituted (context manager substituted()):
  run_synth.RTL and run_synth.RTL_FILES: a folder synth/work_e44/<id>_rtl/ with the generated restart table and copies of
      the RTL files of the configuration (run_config writes the E4 clock table swr_lut.v itself, from the E4 rule);
  run_synth_e41.yosys_script: yosys_script44, the E4.1 script with the read_verilog line, the chparam line and the synth
      line naming the E4.4 top, and one added line "rename <top> swr_unit" before write_verilog, so that every later
      E4.1 and E4.3 script, which links swr_unit, runs unchanged (checked by script_check: no other line differs);
  run_synth_e41.scan_pins (CNd normalizer only, which has no scan pointer): const_scan, every flip-flop output constant
      in idle_scan (the normalizer is idle between normalizations).
Post-layout, per configuration: synth/run_pnr_e43.run_config, unchanged (the E4.3 ladder, placement, clock tree, routing,
OpenRCX extraction, timing tt and ss, equivalence with the pre-layout netlist, power), on the E4.4 pre-layout netlist,
with the record of the pre-layout run for its consistency checks and the same scan_pins substitution for the normalizer.
Regressions before any E4.4 number (the run stops and writes nothing if a record is not identical): pre: E4.1 B5 through
run_synth_e41.run_config (record of results/E41_results.json and the pinned netlist SHA-256); post: E4.3 B5 with the full
ladder of the plan through run_pnr_e43.run_config (every attempt: 50 %/0.60 rejected, 40 %/0.50 accepted, and the record
of results/E43_results.json). Times and memory are not compared, nor the fields that E4.3 added outside run_config
(R2_NOT_COMPARED: role, e42_first_level, compare).
Record selection: the post part (its pre-layout records) and the combine part read only the result files of the planned
jobs, and only those made with this plan whose regression was identical, whose global checks passed and whose records
are those of the ids of their job, each once; a file that breaks this is not used and the reason is in the combine
report. A record is valid if it is implementation-valid and the substitutions were restored (usable).
Outputs: results/E44_<part>_<ids>.json and .txt (results/E44_combine.json and .txt: the derived numbers of the plan with
the array row reads and beats of every configuration they use, and the reporting sentences); synth/work_e44/<id>/ and
<id>_rtl/ (pre), synth/work_e44/<id>_pnr/ (post), without library copies.
"""
import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import run_synth as rs        # noqa: E402   E4 Part B helpers, unchanged (pinned by e4_config.json)
import run_synth_e41 as r41   # noqa: E402   E4.1 flow, unchanged (pinned by e41_config.json)
import run_pnr_e43 as r43     # noqa: E402   E4.3 flow, unchanged (pinned by e43_config.json)
import e4_pins as ep          # noqa: E402
import gen_swr_rlut as grl    # noqa: E402

gl = rs.gl
PLAN = os.path.join(ROOT, 'e44_config.json')
WORK = os.path.join(HERE, 'work_e44')
RESULTS = os.path.join(ROOT, 'results')
TOP = {'unit_t': 'swr_unit_t', 'cnd': 'swr_cnd'}
FILES = {'unit_t': ('swr_lut.v', 'swr_div.v', 'swr_lane.v', 'swr_rlut.v', 'swr_unit_t.v'),
         'cnd': ('swr_lut.v', 'swr_div.v', 'swr_lane.v', 'swr_isqrt.v', 'swr_cnd_lane.v', 'swr_cnd.v')}
READ = {'unit_t': FILES['unit_t'], 'cnd': FILES['cnd'][1:]}       # the normalizer does not read the clock table
TIME_KEYS = ('seconds', 'session_seconds', 'pnr_seconds', 'peak_rss_mb')
R2_NOT_COMPARED = ('role', 'e42_first_level', 'compare')        # set by E4.3 outside run_config
STUB_REASON = 'time limit reached in the regression of the job'
NO_PRE = 'no usable pre-layout record: '      # the first problem of a post-layout record of a configuration not laid out
ORIG = dict(RTL=rs.RTL, RTL_FILES=rs.RTL_FILES, yosys_script=r41.yosys_script, scan_pins=r41.scan_pins)


class TimeLimit(BaseException):
    """the time limit of a planned job was reached (a BaseException, so that no handler of the flows takes it)"""


class Params(dict):
    """the parameters of a configuration; for the CNd normalizer, which has no N_G, params['N_G'] is 1 (run_config of
    E4.1 passes params['N_G'] to its scan list, substituted for the normalizer); N_G is not a chparam of the normalizer."""

    def __missing__(self, k):
        if k == 'N_G':
            return 1
        raise KeyError(k)


def yosys_script44(kind, params, dont_use, delay_ps, out_name):
    """the E4.1 Yosys script (run_synth_e41.yosys_script) for the E4.4 top: lines 1, 3, 4 name the E4.4 files and top;
    "rename <top> swr_unit" is inserted before write_verilog"""
    ys = list(ORIG['yosys_script'](dict(params), dont_use, delay_ps, out_name))
    top = TOP[kind]
    assert ys[0].startswith('read_verilog -sv ') and ys[2].startswith('chparam ') and ys[2].endswith(' swr_unit')
    assert ys[3] == 'synth -top swr_unit -flatten' and ys[-1].startswith('write_verilog')
    ys[0] = f'read_verilog -sv {" ".join(READ[kind])}'
    ys[2] = ys[2][:-len(' swr_unit')] + f' {top}'
    ys[3] = f'synth -top {top} -flatten'
    ys.insert(len(ys) - 1, f'rename {top} swr_unit')
    return ys


def script_check(kind, params, dont_use, delay_ps):
    """the lines in which yosys_script44 differs from the E4.1 script of the same parameters, other than the four
    expected changes (read_verilog, chparam target, synth -top, the added rename line); [] if only those differ"""
    a = yosys_script44(kind, params, dont_use, delay_ps, 'netlist_abc.v')
    b = ORIG['yosys_script'](dict(params), dont_use, delay_ps, 'netlist_abc.v')
    top = TOP[kind]
    out = []
    if len(a) != len(b) + 1 or a[-2] != f'rename {top} swr_unit':
        return [f'{len(a)} lines against {len(b)} + 1, or the rename line missing']
    a = a[:-2] + a[-1:]
    for k, (x, y) in enumerate(zip(a, b)):
        expected = {0: (f'read_verilog -sv {" ".join(READ[kind])}', None), 2: (y[:-len(' swr_unit')] + f' {top}', None),
                    3: (f'synth -top {top} -flatten', None)}
        if k in expected:
            if x != expected[k][0]:
                out.append(f'line {k + 1}: {x!r}')
        elif x != y:
            out.append(f'line {k + 1}: {x!r} / {y!r}')
    return out


def const_scan(netlist_text, lib, n_g):
    """idle_scan of the CNd normalizer: every flip-flop output constant (activity 0); None if an instance name is not a
    plain identifier (as run_synth_e41.scan_pins)"""
    out = []
    for cell, inst, body in r41.instances(netlist_text):
        if not lib[cell]['ff']:
            continue
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', inst):
            return None
        for pin, net in re.findall(r'\.(Q|Q_N)\(\s*([^)]*?)\s*\)', body):
            if net:
                out.append((inst, pin, 0.0))
    return out


@contextlib.contextmanager
def substituted(kind, stage=None, synth=True):
    """the substitutions of the plan while a frozen run_config runs; restored afterwards (also on an exception)"""
    try:
        if synth:
            rs.RTL, rs.RTL_FILES = stage, FILES[kind]
            r41.yosys_script = lambda params, dont_use, delay_ps, out_name: yosys_script44(kind, params, dont_use, delay_ps, out_name)
        if kind == 'cnd':
            r41.scan_pins = const_scan
        yield
    finally:
        rs.RTL, rs.RTL_FILES = ORIG['RTL'], ORIG['RTL_FILES']
        r41.yosys_script, r41.scan_pins = ORIG['yosys_script'], ORIG['scan_pins']


def restored():
    return (rs.RTL, rs.RTL_FILES, r41.yosys_script, r41.scan_pins) == (ORIG['RTL'], ORIG['RTL_FILES'], ORIG['yosys_script'],
                                                                       ORIG['scan_pins'])


def stage_rtl(c, stage):
    """synth/work_e44/<id>_rtl/: the restart table of the configuration (sim/gen_swr_rlut.py) and copies of the RTL"""
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    for f in FILES[c['kind']][1:]:
        if f == 'swr_rlut.v':
            R = c['restart']
            text, _, w = grl.render(R['d0_s'], R['r'], R['horizon_s'], c['params']['W_F'])
            assert (w['M_R'], w['W_R']) == (c['params']['M_R'], c['params']['W_R']), 'restart table and parameters differ'
            open(os.path.join(stage, f), 'w', newline='\n').write(text)
        else:
            shutil.copy(os.path.join(ROOT, 'rtl', f), stage)
    return stage


def lut_args(cfg4):
    R = cfg4['rule']
    return (R['clock_entries'], R['delay_s'], R['clock_ratio_num'], R['clock_ratio_den'], cfg4['rtl']['W_T'])


def params_of(c, F_star):
    p = Params(c['params'])
    assert p['F_G'] == F_star, 'the gain (and factor) width must be F* of E4 Part A'
    return p


def pre_one(c, pdk, yosys, orpy, cfg4, cfg41, work_root, toy=False):
    """the E4.1 flow on one E4.4 configuration; returns the record of run_synth_e41.run_config (toy: no F* check)"""
    B, F = cfg4['part_b'], cfg41['flow']
    dec = json.load(open(os.path.join(RESULTS, 'E4_partA_decision.json'), encoding='utf-8'))
    params = Params(c['params']) if toy else params_of(c, dec['A1']['F_star'])
    stage = stage_rtl(c, os.path.join(work_root, f"{c['id']}_rtl"))
    work = os.path.join(work_root, c['id'])
    with substituted(c['kind'], stage):
        r = r41.run_config(c['id'], params, work, pdk, yosys, orpy, F['clock_period_ns'], B['dont_use_cells'], lut_args(cfg4), F)
    r['params'] = dict(params)
    r['kind'], r['role'] = c['kind'], c['role']
    r['script_check'] = script_check(c['kind'], params, B['dont_use_cells'], F['abc_delay_ps'])
    net = os.path.join(work, 'netlist.v')
    r['netlist_top'] = 'swr_unit' if os.path.exists(net) and re.search(r'^module swr_unit\s*\(', open(net).read(), re.M) else None
    if r['script_check']:
        r['impl_valid'] = False
        r['problems'] = r.get('problems', []) + ['Yosys script differs from E4.1 beyond the planned lines: ' + '; '.join(r['script_check'])]
    return r


def post_one(c, pre, pdk, yosys, orpy, cfg4, cfg41, cfg43, work_root, ladder=None):
    """the E4.3 flow on the pre-layout netlist of one E4.4 configuration; returns the record of run_pnr_e43.run_config"""
    B, F = cfg4['part_b'], cfg43['flow']
    net = os.path.join(work_root, c['id'], 'netlist.v')
    n_g = c['params'].get('N_G', 1)
    with substituted(c['kind'], synth=False):
        r = r43.run_config(c['id'], net, os.path.join(work_root, f"{c['id']}_pnr"), pdk, yosys, orpy, F, B['dont_use_cells'],
                           cfg41['flow']['wire_rc']['commands'], n_g, e41_run=pre, ladder=ladder)
    r['kind'], r['role'] = c['kind'], c['role']
    try:
        r['compare'] = r43.compare(r, pre)
    except Exception:
        r['compare'] = None
    return r


# ---------------------------------------------------------------- regressions
def strip(o, drop=()):
    """a record without the time and memory fields (any depth) and without the keys in drop (top level)"""
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in TIME_KEYS and k not in drop}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def as_written(r):
    """a record as json.dump writes it and json.load reads it back (tuples become lists): the published records are files"""
    return json.loads(json.dumps(r))


def differences(a, b, path=''):
    """paths at which two records differ (exact comparison of values and types, floats included); records read from files
    are compared with records passed through as_written"""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += differences(a.get(k), b.get(k), f'{path}/{k}') if k in a and k in b else [f'{path}/{k} (missing on one side)']
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f'{path} (length {len(a)} / {len(b)})']
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f'{path}[{i}]')]
    return [] if (type(a) is type(b) and a == b) else [path]          # equal value and type (1 and True, 1 and 1.0 differ)


def regress_pre(pdk, yosys, orpy, cfg4, cfg41, cfg42, work_root, cid='B5'):
    """E4.1 B5 again through the frozen run_config (no substitution): record and netlist as published"""
    B, F = cfg4['part_b'], cfg41['flow']
    c = next(x for x in B['configs'] if x['id'] == cid)
    e41 = json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))
    pub = next(r for r in e41['runs'] if r['id'] == cid)
    params = dict(c['params'], F_G=e41['F_star'])
    work = os.path.join(work_root, f'regress_e41_{cid}')
    e4_script = open(os.path.join(HERE, 'work', cid, 'synth.ys')).read().splitlines()
    r = r41.run_config(cid, params, work, pdk, yosys, orpy, F['clock_period_ns'], B['dont_use_cells'], lut_args(cfg4), F,
                       e4_script=e4_script, e4_netlist=os.path.join(HERE, 'work', cid, 'netlist.v'))
    d = differences(strip(as_written(r)), strip(pub, drop=('role',)))
    pin = cfg42['depends_on']['e41_outputs_sha256'][f'synth/work_e41/{cid}/netlist.v']
    net_ok = os.path.exists(os.path.join(work, 'netlist.v')) and ep.sha256_lf(os.path.join(work, 'netlist.v')) == pin
    return not d and net_ok, dict(id=cid, differences=d, netlist_as_pinned=net_ok, seconds=r.get('seconds'))


def regress_post(pdk, yosys, orpy, cfg4, cfg41, cfg43, work_root, cid='B5'):
    """E4.3 B5 again with the full ladder of the plan (e43_config.json flow.pnr.ladder) through the frozen run_config: every
    attempt (B5: 50 %/0.60 rejected for congestion, 40 %/0.50 accepted) and the whole record as published, except times and
    memory and the fields R2_NOT_COMPARED, which E4.3 set outside run_config"""
    B, F = cfg4['part_b'], cfg43['flow']
    e43 = json.load(open(os.path.join(RESULTS, 'E43_results.json'), encoding='utf-8'))
    e41 = json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))
    pub = next(r for r in e43['runs'] if r['id'] == cid)
    c = next(x for x in B['configs'] if x['id'] == cid)
    r = r43.run_config(cid, os.path.join(HERE, 'work_e41', cid, 'netlist.v'), os.path.join(work_root, f'regress_e43_{cid}'), pdk,
                       yosys, orpy, F, B['dont_use_cells'], cfg41['flow']['wire_rc']['commands'], c['params']['N_G'],
                       e41_run=next(x for x in e41['runs'] if x['id'] == cid), ladder=None)
    rw = as_written(r)
    d = differences(strip(rw, drop=R2_NOT_COMPARED), strip(pub, drop=R2_NOT_COMPARED))
    att = [[x['utilization_percent'], x['target_density'], 'accepted' if x['accepted'] else (x.get('failure') or {}).get('detail')]
           for x in rw.get('attempts') or []]
    return not d, dict(id=cid, attempts=att, differences=d, not_compared=list(R2_NOT_COMPARED),
                       seconds=r.get('session_seconds'), attempt_seconds=[x.get('seconds') for x in r.get('attempts') or []])


# ---------------------------------------------------------------- derived numbers
def sessions(v):
    """the columns of the sessions of a data set of E4 Part C (e4_config.json part_c): the base session of n_base columns,
    then N_S - 1 sessions of way columns"""
    s = [v['n_base']] + [v['way']] * (v['N_S'] - 1)
    assert sum(s) == v['C'], 'the sessions of the data set do not hold its C columns'
    return s


def row_reads(c, cfg4):
    """array row reads and beats implied by the implemented interface of an E4.4 configuration, per data set of E4 Part C
    (C, d, N_S, n_base and way of e4_config.json part_c). The costed delivery (e44_config.json read_counts): the array
    controller holds at most one row read-out at a time and delivers a calibration stream row by row, all ceil(n_j / P)
    beats of one row from one held row read-out before the next row; a stream of a session of n_j columns takes d row
    reads and d x ceil(n_j / P) beats.
    unit_t: a joint read is one calibration stream per valid session: n_valid x d row reads, n_valid = N_S (every session
    valid), also per evaluation when rd_req comes before every evaluation; beats_per_stream in session order and their sum
    per joint read; None if N_S > N_G;
    cnd: a normalization is one stream of d beats (one row each) per group of P columns: ceil(C / P) x d row reads and as
    many beats; None if C > C_F (the configuration does not hold a factor for every column)"""
    out = {}
    for ds, v in cfg4['part_c']['datasets'].items():
        C, d, ns, P = v['C'], v['d'], v['N_S'], c['params']['P']
        if c['kind'] == 'unit_t':
            ok = ns <= c['params']['N_G']
            bps = [d * -(-n // P) for n in sessions(v)]
            out[ds] = dict(per='joint read', n_valid=ns, P=P, d=d, row_reads=ns * d if ok else None,
                           beats_per_stream=bps if ok else None, beats=sum(bps) if ok else None)
        else:
            ok = C <= c['params']['C_F']
            out[ds] = dict(per='normalization', C=C, P=P, d=d, row_reads=-(-C // P) * d if ok else None,
                           streams=-(-C // P) if ok else None, beats_per_stream=d if ok else None,
                           beats=-(-C // P) * d if ok else None)
    return out


def row_reads_published(cfg4, P):
    """the published unit (E4 rtl/swr_unit.v, B1-B6) with P lanes: one calibration stream of d row reads, d x ceil(n_j / P)
    beats delivered as above, per read of one session at its own clock events; it has no read before an evaluation"""
    return {ds: dict(per='read of one session at its clock event', P=P, d=v['d'], row_reads=v['d'],
                     beats_per_stream=[v['d'] * -(-n // P) for n in sessions(v)])
            for ds, v in cfg4['part_c']['datasets'].items()}


def fmt_reads(rr):
    """the row reads and beats of one configuration per data set (combine report)"""
    def runs(b):
        out, k = [], 0
        while k < len(b):
            n = next((j for j in range(k, len(b)) if b[j] != b[k]), len(b)) - k
            out.append(f'{b[k]}' + (f' x {n}' if n > 1 else ''))
            k += n
        return ', '.join(out)

    def one(x):
        if x['row_reads'] is None:
            return 'n/a (' + ('C > C_F' if x['per'] == 'normalization' else 'N_S > N_G') + ')'
        if x['per'] == 'read of one session at its clock event':
            return f"{x['row_reads']} (beats per stream {runs(x['beats_per_stream'])})"
        return f"{x['row_reads']} ({x['beats']} beats)"
    return ', '.join(f'{ds} {one(x)}' for ds, x in rr.items()) + f" row reads per {next(iter(rr.values()))['per']}"


def level_of(r):
    return [r.get('utilization_percent'), r.get('target_density')] if r else None


def usable(r, e44=True):
    """the validity rule of the plan (labels_and_decision_rules.validity) for one record: it exists and is
    implementation-valid and, for a record of this experiment (E44; the published E4.1 and E4.3 records have no such
    field), the substitutions were restored after its run (r['restored'], written by the job)"""
    return r is not None and bool(r.get('impl_valid')) and (not e44 or r.get('restored') is True)


def not_laid_out(r):
    """a post-layout record of a configuration that the post part did not lay out (no usable pre-layout record: NO_PRE)"""
    return r is not None and not r.get('impl_valid') and str((r.get('problems') or [''])[0]).startswith(NO_PRE)


def why_not_usable(r, why=None):
    """why a record is not usable: no record (with the reason of the record selection, if any), not completed within the
    time limit, not laid out (a post-layout record made without a usable pre-layout record), not implementation-valid
    (first problem), or the substitutions not restored"""
    if r is None:
        return 'no record' + (f' ({why})' if why else '')
    if r.get('completed') is False:
        return (r.get('problems') or ['not completed'])[0].split(' (')[0]
    if not_laid_out(r):
        return f"not laid out ({r['problems'][0]})"
    if not r.get('impl_valid'):
        return 'not implementation-valid: ' + '; '.join((r.get('problems') or ['?'])[:1])[:160]
    return 'not implementation-valid: the substitutions were not restored after its run'


def derived(cfg, cfg4, pre, post):
    """the numbers of the plan's field derived, from the cell area before layout (area_um2) or after layout
    (cell_area_um2); a record is E44 (this run), E41 or E43 (published). Operations: value (a); diff (a - b, also
    relative); per_lane ((a - b) / (P_a - P_b)); per_lane_diff (the per-lane cost of a, b minus that of c, d); c_parallel
    (a normalizer reading every column in one stream: a + (C - 1) (b - a) / (P_b - P_a) for C of every data set of E4
    Part C with C <= C_F of a and b; the other data sets are not derived, since the factor storage of a and b holds C_F
    columns; derived, neither synthesized nor laid out). Valid only if every record it uses is usable (exists, is
    implementation-valid and, for E44, its substitutions were restored). After layout every item gives the ladder level
    (utilization %, target density) of every record; an item with levels_must_equal whose pairs did not use the same level
    is marked "levels differ" and has no value. Every item gives the array row reads and beats of every configuration it
    uses (row_reads, row_reads_published); an item that compares the unit (B, T) with a CNd normalizer (N) also gives the
    timing outcome of every record it uses (timing_outcome), as not_allowed requires for such a comparison."""
    e41 = {r['id']: r for r in json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))['runs']}
    e43 = {r['id']: r for r in json.load(open(os.path.join(RESULTS, 'E43_results.json'), encoding='utf-8'))['runs']}
    lanes = {c['id']: c['params']['P'] for c in cfg4['part_b']['configs']}
    lanes.update({c['id']: c['params']['P'] for c in cfg['configs']})
    confs = {c['id']: c for c in cfg['configs']}
    key = {'pre': 'area_um2', 'post': 'cell_area_um2'}
    out = {}
    for d in cfg['derived']:
        def rec(src, cid):
            return {'E44': pre if d['stage'] == 'pre' else post, 'E41': e41, 'E43': e43}[src].get(cid)
        refs = [d[x] for x in ('a', 'b', 'c', 'd') if x in d]
        rs_ = [rec(*x) for x in refs]
        ok = all(usable(r, s == 'E44') for (s, _), r in zip(refs, rs_))
        k, val, rel, extra = key[d['stage']], None, None, {}
        reads = {f'{s} {i}': (row_reads(confs[i], cfg4) if s == 'E44' else row_reads_published(cfg4, lanes[i])) for s, i in refs}
        if {confs[i]['kind'] if s == 'E44' else 'unit_t' for s, i in refs} == {'unit_t', 'cnd'}:
            extra['timing'] = {f'{s} {i}': timing_outcome(r, d['stage'], s == 'E44', i) for (s, i), r in zip(refs, rs_)}
        if d['stage'] == 'post':
            extra['levels'] = {f'{s} {i}': level_of(r) for (s, i), r in zip(refs, rs_)}
            pairs = [(level_of(rec(*x)), level_of(rec(*y))) for x, y in d.get('levels_must_equal', [])]
            extra['levels_differ'] = bool(ok and any(x != y for x, y in pairs))
        if ok and not extra.get('levels_differ'):
            v = [r[k] for r in rs_]
            if d['op'] == 'value':
                val = v[0]
            elif d['op'] == 'diff':
                val, rel = v[0] - v[1], v[0] / v[1] - 1
            elif d['op'] == 'per_lane':
                val = (v[0] - v[1]) / (lanes[refs[0][1]] - lanes[refs[1][1]])
            elif d['op'] == 'per_lane_diff':
                val = (v[0] - v[1]) / (lanes[refs[0][1]] - lanes[refs[1][1]]) - (v[2] - v[3]) / (lanes[refs[2][1]] - lanes[refs[3][1]])
            elif d['op'] == 'c_parallel':
                y = (v[1] - v[0]) / (lanes[refs[1][1]] - lanes[refs[0][1]])
                ia, ib = refs[0][1], refs[1][1]
                cf = min(confs[ia]['params']['C_F'], confs[ib]['params']['C_F'])
                extra['per_dataset'] = {
                    ds: (dict(C=x['C'], d=x['d'], area_um2=v[0] + (x['C'] - 1) * y, row_reads=x['d'], beats=x['d']) if x['C'] <= cf else
                         dict(C=x['C'], d=x['d'], not_derived=f'not derived: the factor storage of {ia} and {ib} holds {cf} columns (C_F = {cf})'))
                    for ds, x in cfg4['part_c']['datasets'].items()}
            else:
                raise ValueError(f"unknown operation {d['op']}")
        out[d['name']] = dict(d, valid=ok, value_um2=val, relative=rel, row_reads=reads, **extra)
    return out


def global_problems(part, runs, cfg4, yv_full, binaries):
    """the global checks of the flow of the part: pre (E4.1): the Yosys version and the OpenSTA / OpenROAD versions of the
    timing and resizer sessions of every run equal the frozen versions; post (E4.3): run_pnr_e43.binary_checks and
    session_checks, unchanged, the latter on the completed runs (a configuration stopped at the time limit of the job ran
    no complete session; if no configuration completed, there is no session to check)"""
    B = cfg4['part_b']
    out = []
    if part == 'pre':
        if rs.yosys_version(yv_full) != B['tools']['yosys']:
            out.append(f'Yosys version {yv_full} differs from the frozen {B["tools"]["yosys"]}')
        for r in runs:
            for src, v in (('STA', r.get('sta_versions', {})), ('resizer', r.get('resizer', {}).get('versions', {}))):
                for k in ('opensta', 'openroad_version', 'openroad_git_describe', 'openroad_pip'):
                    if v and v.get(k) != B['tools'][k]:
                        out.append(f"{r['id']}: {src} {k} {v.get(k)} differs from the frozen {B['tools'][k]}")
    else:
        e41 = json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))
        done = [r for r in runs if r.get('completed') is not False]
        out += r43.binary_checks(rs.yosys_version(yv_full), binaries, e41, cfg4) + (r43.session_checks(done, cfg4) if done else [])
    return out


def status(cfg, pre, post, why_pre=None, why_post=None):
    """per configuration and stage: valid, not valid (first problem), the substitutions not restored, not completed within
    the time limit (the record's text), or no record (with the reason of the record selection: why_pre, why_post)"""
    def one(r, why):
        if r is not None and r.get('completed') is False:
            return (r.get('problems') or ['not completed'])[0]
        return 'implementation-valid' if usable(r) else why_not_usable(r, why)
    out = {f"{c['id']} pre-layout": one(pre.get(c['id']), (why_pre or {}).get(c['id'])) for c in cfg['configs']}
    out.update({f'{i} post-layout': one(post.get(i), (why_post or {}).get(i)) for i in cfg['post_layout_ids']})
    return out


def fmt_derived(k, v):
    """one line of the combine report: the value (or why there is none), the levels after layout, the row reads and beats,
    and for an item that compares the unit with a CNd normalizer the timing outcome of every record it uses"""
    refs = ' and '.join(str(v[x]) for x in ('a', 'b', 'c', 'd') if x in v)
    s = f"{k} ({v['stage']}-layout, {v['op']} of {refs}" + (f"; {v['label']}" if v.get('label') else '') + '): '
    if not v['valid']:
        s += 'not valid (a record is missing, not implementation-valid or its substitutions were not restored)'
    elif v.get('levels_differ'):
        s += 'levels differ: not quoted'
    elif v['op'] == 'c_parallel':
        s += '; '.join(f"{ds} (C = {x['C']}): " + (x['not_derived'] if 'not_derived' in x else
                                                   f"{x['area_um2']:.1f} um2, {x['row_reads']} row reads ({x['beats']} beats) per normalization")
                       for ds, x in v['per_dataset'].items())
    else:
        s += f"{v['value_um2']:.1f} um2" + (f" ({100 * v['relative']:+.1f} %)" if v.get('relative') is not None else '')
    if v.get('levels'):
        s += ' | levels ' + ', '.join(f"{i} {x[0]} %/{x[1]:.2f}" if x and x[0] is not None else f'{i} none' for i, x in v['levels'].items())
    s += ' | row reads ' + '; '.join(f'{i}: {fmt_reads(rr)}' for i, rr in v['row_reads'].items())
    if v.get('timing'):
        s += ' | timing ' + '; '.join(f'{i}: {t}' for i, t in v['timing'].items())
    return s


def fmt_ns(x):
    return f'{x:.3f} ns' if isinstance(x, (int, float)) else 'n/a'


def not_met(r):
    """a configuration that does not meet timing at 100 MHz before layout (E4.1 rule_A.all_configurations): its tt worst
    slack and its max-slew, max-capacitance and max-fanout violation counts, given beside its f_max"""
    v = r.get('drv_violations') or {}
    return (f"tt worst slack {fmt_ns(r.get('worst_slack_ns'))}, {v.get('max_slew')} max-slew, {v.get('max_capacitance')} "
            f"max-capacitance and {v.get('max_fanout')} max-fanout violations")


def timing_clause(recs, ids):
    """the pre-layout timing clause of labels_and_decision_rules (timing_pre; also of the CNd sentence) for usable records:
    "timing met at 100 MHz ..." only if every one of them meets timing at tt (E4.1 timing_met_strict); otherwise the tt
    f_max of each, and beside the f_max of each that does not meet timing its slack and violation counts (not_met)"""
    if all(recs[i].get('timing_met_strict') for i in ids):
        return 'timing met at 100 MHz at the typical corner (tt, 25 C, 1.80 V), pre-layout'
    return ('tt f_max ' + ' and '.join(f"{recs[i]['f_max_mhz']:.1f} MHz ({i}, " +
                                       ('timing met' if recs[i].get('timing_met_strict') else 'not met: ' + not_met(recs[i])) + ')'
                                       for i in ids) + ', pre-layout')


def timing_clause_post(r):
    """the post-layout timing outcome of one usable E4.3-flow record (its tt fields as run_pnr_e43 writes them): "timing
    met at 100 MHz" only if setup and hold are met at tt (the first branch of run_pnr_e43.reporting); otherwise its tt
    all-path and register-to-register f_max, worst setup and hold slack and its violation counts"""
    t = r.get('tt') or {}
    if t.get('setup_met') and t.get('hold_met'):
        return 'timing met at 100 MHz at the typical corner after layout (tt; setup and hold met)'
    v = t.get('drv_violations') or {}

    def mhz(x):
        return f'{x:.1f} MHz' if isinstance(x, (int, float)) else 'n/a'
    return (f"not met at 100 MHz at tt after layout: all-path f_max {mhz(t.get('f_max_mhz'))}, register-to-register f_max "
            f"{mhz(t.get('reg2reg_f_max_mhz'))}, worst setup slack {fmt_ns(t.get('worst_setup_slack_ns'))}, worst hold slack "
            f"{fmt_ns(t.get('worst_hold_slack_ns'))}, {v.get('max_slew')} max-slew, {v.get('max_capacitance')} "
            f"max-capacitance and {v.get('max_fanout')} max-fanout violations")


def timing_outcome(r, stage, e44, cid):
    """the timing outcome of one record of a derived item: before layout the clause of timing_clause for that
    configuration alone, after layout timing_clause_post; "no usable record" if the record is missing or not usable"""
    if not usable(r, e44):
        return 'no usable record'
    return timing_clause({cid: r}, (cid,)) if stage == 'pre' else timing_clause_post(r)


def abstract_A(cfg4, pre):
    """[A] of the abstract (reporting_rule.abstract), always from T1 (one lane) and (T2 - T1) / (P_T2 - P_T1) per
    additional lane, whatever restart setting E6.2 leads to, with the timing clause of E4.1 rule_A: (i) T1 and T2 usable
    (implementation-valid, substitutions restored) and both meeting timing at 100 MHz before layout at tt (worst slack >= 0,
    no max-slew, max-capacitance or max-fanout violation: E4.1 timing_met_strict): "timing met at 100 MHz (pre-layout,
    typical corner)"; (ii) both usable and at least one of them not meeting timing: "f_max <x> MHz", x the lower tt f_max of
    T1 and T2, never "timing met", and every one not meeting timing with its f_max, tt worst slack and violation counts
    (E4.1 rule_A.all_configurations); (iii) T1 or T2 missing or not usable: the abstract keeps the [A] sentence of E4.1 (B1,
    B2), the body says why, and no E4.4 area is quoted. The sentence gives no row reads (as E4.1); the result gives the row
    reads and beats of the configurations whose areas it uses, for the body and the combine report"""
    e41 = json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))
    lanes = {c['id']: c['params']['P'] for c in cfg4['part_b']['configs']}
    t1, t2 = pre.get('T1'), pre.get('T2')
    if not all(usable(x) for x in (t1, t2)):
        why = '; '.join(f'{i}: ' + why_not_usable(x) for i, x in (('T1', t1), ('T2', t2)) if not usable(x))
        A = e41['A']
        return dict(case='iii', uses='E4.1 (B1, B2)', why=why,
                    sentence=f"{A['X_um2_one_lane']:.1f} um2 for one lane plus {A['Y_um2_per_additional_lane']:.1f} um2 per "
                             f"additional lane, {A['timing']} (E4.1 [A], unchanged)",
                    body=f'the unit with the temperature rule was not synthesized validly: {why}; no E4.4 area is quoted',
                    row_reads={i: row_reads_published(cfg4, lanes[i]) for i in ('B1', 'B2')})
    dl = t2['params']['P'] - t1['params']['P']
    X, Y = t1['area_um2'], (t2['area_um2'] - t1['area_um2']) / dl
    met = {'T1': bool(t1.get('timing_met_strict')), 'T2': bool(t2.get('timing_met_strict'))}
    if met['T1'] and met['T2']:
        case, timing = 'i', 'timing met at 100 MHz (pre-layout, typical corner)'
    else:
        fails = '; '.join(f"{i} f_max {x['f_max_mhz']:.1f} MHz, " + not_met(x) for i, x in (('T1', t1), ('T2', t2)) if not met[i])
        case, timing = 'ii', (f"f_max {min(t1['f_max_mhz'], t2['f_max_mhz']):.1f} MHz (pre-layout, typical corner; not meeting "
                              f"timing at 100 MHz: {fails})")
    return dict(case=case, uses='E4.4 (T1, T2)', X_um2_one_lane=X, Y_um2_per_additional_lane=Y, timing_met_tt=met,
                f_max_mhz_tt={'T1': t1['f_max_mhz'], 'T2': t2['f_max_mhz']},
                sentence=f'{X:.1f} um2 for one lane plus {Y:.1f} um2 per additional lane, {timing}',
                row_reads={i: row_reads(dict(kind='unit_t', params=x['params']), cfg4) for i, x in (('T1', t1), ('T2', t2))})


def fmt_abstract(v):
    """the [A] line of the combine report: the case, the sentence and, beside it (not in it), the row reads"""
    return (f"case {v['case']} (uses {v['uses']}): {v['sentence']}" + (f" | body: {v['body']}" if v.get('body') else '') +
            ' | row reads (body and combine report only): ' + '; '.join(f'{i}: {fmt_reads(rr)}' for i, rr in v['row_reads'].items()))


def table_pre(cfg, cfg4, pre, why_pre=None):
    """the pre-layout rows of the hardware table (reporting_rule.body): per configuration its area, tt and ss f_max and
    whether it meets timing at 100 MHz (tt); for N1-N3 and every configuration that does not meet timing also its tt worst
    slack and violation counts beside its f_max (not_met); its row reads and beats; or why there is no row"""
    out = {}
    for c in cfg['configs']:
        r = pre.get(c['id'])
        if not usable(r):
            out[c['id']] = why_not_usable(r, (why_pre or {}).get(c['id']))
            continue
        met = bool(r.get('timing_met_strict'))
        out[c['id']] = (f"area {r['area_um2']:.1f} um2, tt f_max {r['f_max_mhz']:.1f} MHz" +
                        (f', {not_met(r)}' if c['kind'] == 'cnd' or not met else '') +
                        f", ss f_max {((r.get('ss') or {}).get('f_max_mhz') or float('nan')):.1f} MHz, timing at 100 MHz (tt) "
                        f"{'met' if met else 'not met'} | row reads {fmt_reads(row_reads(c, cfg4))}")
    return out


def sentences(cfg, cfg4, cfg43, pre, post, why_pre=None, why_post=None):
    """[A] (abstract_A) and the timing sentences of labels_and_decision_rules: before layout the E4.1 definition for T1 and
    T2 (timing_clause; for the CNd sentence the same for N1 and N2), and the table rows (table_pre); after layout, if T1
    and T2 both have a usable post-layout record (from a file whose global checks passed: read_planned), the E4.3
    reporting rule (run_pnr_e43.reporting, unchanged) applied to them labelled B1 and B2; otherwise the E4.4 sentence of
    reporting_rule.post_layout_not_usable, never the E4.3 text of that case (which keeps the E4.1 statement): in [A] case
    i or ii the body keeps the pre-layout statement of T1 and T2; in case iii there is none (the abstract keeps E4.1 B1
    and B2) and the sentence gives why; a configuration not laid out reads "not laid out (no usable pre-layout record:
    ...)", never "not implementation-valid". timing_pre_cnd_1024: the timing clause of N3 (1024 columns)"""
    out = {'abstract_A': abstract_A(cfg4, pre)}
    t1, t2 = pre.get('T1'), pre.get('T2')
    if all(usable(x) for x in (t1, t2)):
        out['timing_pre'] = timing_clause(pre, ('T1', 'T2'))
        out['ss_f_max_pre_mhz'] = {'T1': t1['ss']['f_max_mhz'], 'T2': t2['ss']['f_max_mhz']}
    else:
        out['timing_pre'] = 'not stated: T1 or T2 is missing or not usable'
    out['timing_pre_cnd'] = (timing_clause(pre, ('N1', 'N2')) if all(usable(pre.get(i)) for i in ('N1', 'N2')) else
                             'not stated: N1 or N2 is missing or not usable')
    out['timing_pre_cnd_1024'] = (timing_clause(pre, ('N3',)) if usable(pre.get('N3')) else
                                  'not stated: N3 is missing or not usable')
    out['table_pre'] = table_pre(cfg, cfg4, pre, why_pre)
    p = {i: post.get(i) for i in ('T1', 'T2')}
    if all(usable(x) for x in p.values()):
        rep_ = r43.reporting(cfg43, cfg4, [dict(p['T1'], id='B1'), dict(p['T2'], id='B2')], True)
        out['timing_post'] = re.sub(r'\bB2\b', 'T2', re.sub(r'\bB1\b', 'T1', rep_['timing']))
    else:
        def one(i, x):
            if usable(x):
                return f'{i} implementation-valid'
            if x is not None and x.get('completed') is not False and not x.get('impl_valid') and not not_laid_out(x):
                return f'{i} not implementation-valid ({r43.failure_class(x)})'
            return f"{i} {why_not_usable(x, (why_post or {}).get(i))}"
        A = out['abstract_A']
        keeps = (f"[A] case iii (the unit with the temperature rule was not synthesized validly: {A['why']})" if A['case'] == 'iii'
                 else f"the pre-layout statement of T1 and T2 ([A] case {A['case']})")
        out['timing_post'] = (f"the layout of T1 and T2 is not usable ({'; '.join(one(i, x) for i, x in p.items())}): the body "
                              f"keeps {keeps} and reports the E4.4 post-layout attempts with their failure class")
    return out


# ---------------------------------------------------------------- stop conditions
E61_PLAN = 'e6_temp/e61_config.json'
PLANS = {'e4_config': 'e4_hw/e4_config.json', 'e41_config': 'e4_hw/e41_config.json', 'e42_config': 'e4_hw/e42_config.json',
         'e43_config': 'e4_hw/e43_config.json', 'e44_config': 'e4_hw/e44_config.json', 'e61_config': E61_PLAN}


def pins_digest(cfg):
    """the canonical SHA-256 of the plans (canonical SHA-256 each) and of every file of pinned_at_freeze (LF SHA-256): equal
    digests in the experiment tree and in its copy at a neutral path mean that the copy holds the same pinned files"""
    files = cfg['pinned_at_freeze']['code'] + cfg['pinned_at_freeze']['inputs']
    return ep.canonical_sha256(dict(
        plans={k: ep.canonical_sha256(json.load(open(os.path.join(ep.PROJ, v), encoding='utf-8'))) for k, v in PLANS.items()},
        files={f: (ep.sha256_lf(os.path.join(ep.PROJ, f)) if os.path.exists(os.path.join(ep.PROJ, f)) else None) for f in files}))


def code_digest(cfg):
    """the canonical SHA-256 of the LF SHA-256 of the files of pinned_at_freeze.code (as sim/e44_selftest_rtl.py prints it)"""
    return ep.canonical_sha256({f: ep.sha256_lf(os.path.join(ep.PROJ, f)) for f in cfg['pinned_at_freeze']['code']})


def planned_jobs(cfg, part=None):
    """the jobs of the plan (design.jobs) that run a part of this driver"""
    return [j for j in cfg['design']['jobs'] if j.get('part') and (part is None or j['part'] == part)]


def read_planned(cfg, h, part, results=RESULTS):
    """the records of a part (pre or post) from the result files of its planned jobs only: a file is used if it was made
    with this plan (config_sha256), its regression was identical, it is complete, its global checks passed and the ids of
    its records equal the ids of its job in design.jobs, each once (no unplanned id, no id of another job, no id missing;
    a configuration that reached the time limit has the job's own record "not completed within"); a file that breaks this
    is not used, and the reason is a note (files_read of the combine report). A file without runs written when the time
    limit came during the regression of its job (stopped_in_regression) gives its ids no record with that reason. Returns
    (records by id, notes, problems, why by id: the reason why a planned id has no record); a configuration with records in
    two used files is a problem (the part that reads them stops)"""
    recs, notes, problems, seen, why = {}, [], [], {}, {}
    owner = {i: j['name'] for j in planned_jobs(cfg, part) for i in j['ids']}      # the planned job of every id of the part
    for j in planned_jobs(cfg, part):
        js = out_paths(part, j['ids'], results)[0]
        name = os.path.basename(js)

        def none(note, reason):
            notes.append(f'{name}: {note}')
            for i in j['ids']:
                why[i] = reason
        if not os.path.exists(js):
            none('missing', f'{name} missing')
            continue
        d = json.load(open(js, encoding='utf-8'))
        if d.get('config_sha256') != h:
            none('not used (another plan)', f'{name} not used: another plan')
            continue
        if d.get('stopped_in_regression'):
            if d.get('runs') or d.get('reason') != STUB_REASON:
                none('not used (a file of a job stopped in its regression with records or another reason)',
                     f'{name} not used: a file of a job stopped in its regression with records or another reason')
            else:
                none(f'no runs ({STUB_REASON})', STUB_REASON)
            continue
        ids = [r.get('id') for r in d.get('runs', [])]
        unplanned = sorted({i for i in ids if i not in owner})
        other = sorted({i for i in ids if i in owner and owner[i] != j['name']})
        lost = [i for i in j['ids'] if i not in ids]
        twice = sorted({i for i in ids if ids.count(i) > 1})
        bad = [w for w, x in (('regression not identical', not (d.get('regression') or {}).get('identical')),
                              ('incomplete', d.get('partial', True)), ('global checks failed', not d.get('global_valid')))
               if x]
        bad += ([f"unplanned id {', '.join(unplanned)}"] if unplanned else []) + \
               [f'{i} of job {owner[i]}' for i in other] + ([f"{', '.join(lost)} missing"] if lost else []) + \
               ([f"{', '.join(twice)} twice"] if twice else [])
        if bad:
            none(f"not used ({', '.join(bad)})", f"{name} not used: {', '.join(bad)}")
            continue
        for i in ids:
            seen.setdefault(i, []).append(name)
        recs.update({r['id']: r for r in d['runs']})
        nr = [r['id'] for r in d['runs'] if r.get('restored') is not True]
        notes.append(f"{name}: used ({', '.join(ids)})" + (f"; substitutions not restored: {', '.join(nr)} (not usable)" if nr else ''))
    problems += [f'{i}: records in {", ".join(v)} (a second record of the same configuration)' for i, v in seen.items() if len(v) > 1]
    return recs, notes, problems, why


def final_log_stops(cfg, h, root=ROOT):
    """reasons for which the first job of a part (pre_a) must not start: the logs of the jobs selftest_rtl and toy of
    design.jobs must exist, end with exit status 0, report PASS ("E4.4 RTL self-test: ALL PASSED", "TOY E4.4 flow (not a
    result): PASS") and print the canonical SHA-256 of this plan and the code digest of this tree (code_digest)"""
    want = {'selftest_rtl': 'E4.4 RTL self-test: ALL PASSED', 'toy': 'TOY E4.4 flow (not a result): PASS'}
    dg, stop = code_digest(cfg), []
    for j in cfg['design']['jobs']:
        if j['name'] not in want:
            continue
        path = os.path.join(root, j['log'])
        if not os.path.exists(path):
            stop.append(f"{j['log']} (job {j['name']}) missing")
            continue
        L = open(path, encoding='utf-8', errors='replace').read().splitlines()
        why = [w for w, ok in (
            (f'no "{want[j["name"]]}"', any(x == want[j['name']] or x.startswith(want[j['name']] + ' ') for x in L)),
            ('exit status not 0', any(x.startswith('# exit status: 0 ') for x in L)),
            ('another plan SHA-256', any(x.startswith(f'e44_config.json SHA-256 (canonical) {h} ') for x in L)),
            ('another code digest', any(x.startswith('E4.4 code: ') and x.endswith(f'pinned_at_freeze.code {dg}') for x in L)))
               if not ok]
        if why:
            stop.append(f"{j['log']} (job {j['name']}): {', '.join(why)}")
    return stop


def write_stub(out, js, txt):
    """the result file of a job whose time limit came during its regression: no runs, the reason (STUB_REASON)"""
    stub = dict(out, runs=[], partial=False, stopped_in_regression=True, reason=STUB_REASON, valid=False)
    json.dump(stub, open(js, 'w', encoding='utf-8'), indent=1)
    open(txt, 'w', encoding='utf-8').write(f"E4.4 {out['part']}-layout, job {out['job']} | e44_config.json SHA-256 "
                                           f"{out['config_sha256']}\nno runs: {STUB_REASON}\n")
    return stub


def child_pids():
    """the processes whose parent is this process (from /proc; [] where it does not exist)"""
    me, out = os.getpid(), []
    if not os.path.isdir('/proc'):
        return out
    for d in os.listdir('/proc'):
        if d.isdigit():
            try:
                st = open(f'/proc/{d}/stat').read()
            except OSError:
                continue
            if int(st.rsplit(')', 1)[1].split()[1]) == me:
                out.append(int(d))
    return out


def stop_tools():
    """at a time limit: SIGKILL to every child process of this driver that is still there, to its process group when it
    leads one, and reap it. run_pnr_e43.run_log starts every OpenROAD session in a new session and only its own timeout
    kills it, so a limit reached while it waits would leave the session running; subprocess.run kills its child itself.
    Returns the number of processes stopped"""
    n = 0
    for pid in child_pids():
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            n += 1
        except (ProcessLookupError, ChildProcessError, PermissionError):
            pass
    return n


def run_configs(ids, one, limit_s=None, t_start=None, on_record=None):
    """one(id) for every id in order; with limit_s, the job stops when limit_s seconds have passed since t_start: the
    configuration being run and those not started get the record "not completed within the time limit"; the records
    completed before are kept. Returns (records, stopped). on_record(r) is called after every record (partial result
    file). A limit of an enclosing call (a timer running at entry) stays in force: the alarm comes at the earlier of the
    two, and the enclosing timer is set again on return (at once if its time passed)."""
    t_start = time.time() if t_start is None else t_start
    runs, stopped = [], False

    def alarm(signum, frame):
        raise TimeLimit()
    outer = signal.getitimer(signal.ITIMER_REAL)[0] if limit_s else 0.0
    t_in = time.time()
    old = signal.signal(signal.SIGALRM, alarm) if limit_s else None
    try:
        for i in ids:
            r, n_stopped = None, None
            if not stopped:
                if limit_s:
                    left = limit_s - (time.time() - t_start)
                    if outer:
                        left = min(left, outer - (time.time() - t_in))
                    if left <= 0:
                        stopped = True
                    else:
                        signal.setitimer(signal.ITIMER_REAL, left)
                if not stopped:
                    try:
                        try:
                            r = one(i)
                        finally:
                            if limit_s:
                                signal.setitimer(signal.ITIMER_REAL, 0)
                    except TimeLimit:          # also an alarm that came after one(i) returned
                        stopped = True
                        n_stopped = stop_tools()
                        print(f'time limit reached during {i}: {n_stopped} running tool process(es) stopped', flush=True)
            if r is None:
                r = dict(id=i, impl_valid=False, power_valid=False, completed=False,
                         problems=[f'not completed within {limit_s / 3600:g} h (the time limit of the job in the plan)'])
                if n_stopped is not None:
                    r['tools_stopped'] = n_stopped
            runs.append(r)
            if on_record:
                on_record(r)
    finally:
        if limit_s:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
            if outer:
                signal.setitimer(signal.ITIMER_REAL, max(outer - (time.time() - t_in), 1e-3))
    return runs, stopped


def tool_strings(yosys, orpy):
    yv_lines = [x for x in rs.run([yosys, '-V'], ROOT)[1].splitlines() if x.startswith('Yosys ')]
    yv_full = yv_lines[-1] if yv_lines else 'unknown'
    return yv_full, r43.tool_binaries(orpy)


def plan_stops(a, cfg, cfg4, cfg41, cfg42, cfg43):
    """reasons in the plan, its pins and the interpreter for which the real run must not start"""
    stop = []
    if cfg.get('frozen', 'DRAFT').startswith('DRAFT'):
        stop.append('e44_config.json is a DRAFT (not frozen)')
    if a.config_sha != ep.canonical_sha256(cfg):
        stop.append(f'--config_sha {a.config_sha} is not the canonical SHA-256 of e44_config.json ({ep.canonical_sha256(cfg)})')
    if not a.author_confirmed:
        stop.append('--author_confirmed is missing (the author confirms the frozen plan after the blind review)')
    if sys.version_info[:2] != (3, 11):
        stop.append(f'Python {sys.version.split()[0]}: E4 ran Python 3.11 (Python 3.12 and later change float sums in the last digit)')
    D = cfg.get('depends_on', {})
    for k, c in (('e4_config_sha256', cfg4), ('e41_config_sha256', cfg41), ('e42_config_sha256', cfg42), ('e43_config_sha256', cfg43),
                 ('e61_config_sha256', json.load(open(os.path.join(ep.PROJ, E61_PLAN), encoding='utf-8')))):
        if D.get(k) != ep.canonical_sha256(c):
            stop.append(f'{k} differs from the pinned value')
    try:
        mm = ep.mismatches(cfg4)
    except (OSError, ValueError) as e:
        mm = [f'unreadable ({e})']
    if mm:
        stop.append('E4 pinned files changed: ' + ', '.join(mm))
    pins = dict(D.get('code_sha256_lf', {}), **D.get('inputs_sha256_lf', {}))
    if not pins:
        stop.append('no pins in e44_config.json (plan not frozen)')
    for f, v in pins.items():
        path = os.path.join(ep.PROJ, f)
        if not os.path.exists(path) or ep.sha256_lf(path) != v:
            stop.append(f'{f} differs from the pinned file')
    return stop


def tool_stops(cfg4, cfg43, pdk, rules, yv_full, binaries):
    """reasons in the PDK files, the rules file and the tools for which the real run must not start"""
    stop, B = [], cfg4['part_b']
    for f in (rs.LIB, rs.TLEF, rs.MLEF, rs.LIB_SS):
        if not os.path.exists(os.path.join(pdk, f)) or rs.sha256(os.path.join(pdk, f)) != B['pdk_sha256'][f]:
            stop.append(f'PDK file {f} missing or differs from e4_config.json')
    if not os.path.exists(rules) or rs.sha256(rules) != cfg43['flow']['extraction']['rules_sha256']:
        stop.append('the OpenRCX rules file is missing or differs from e43_config.json')
    if rs.yosys_version(yv_full) != B['tools']['yosys']:
        stop.append(f'Yosys {yv_full} differs from the frozen {B["tools"]["yosys"]}')
    e41 = json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))
    if binaries != e41.get('openroadpy_binaries'):
        stop.append(f'openroadpy binaries / yowasp-yosys pip {binaries} differ from the E4.1 record')
    return stop


def out_paths(part, ids, results=RESULTS):
    label = 'all' if not ids else '+'.join(ids)
    base = os.path.join(results, f'E44_{part}_{label}' if part != 'combine' else 'E44_combine')
    return base + '.json', base + '.txt'


# ---------------------------------------------------------------- report lines
def fmt_pre(r):
    if 'ss' not in r:
        return f"{r['id']}: FAILED: " + '; '.join(r.get('problems', []))
    line = r41.fmt_run(r)
    return line + f" | script check {'passed' if not r.get('script_check') else r['script_check']} | netlist top {r.get('netlist_top')}"


def fmt_post(r):
    try:
        return r43.fmt_run(r)
    except Exception:
        return f"{r['id']}: " + ('valid' if r.get('impl_valid') else 'NOT VALID: ' + '; '.join(r.get('problems', [])[:3]))


def toy_constructed(cfg, cfg4, root, fake_pre, dv, res, yv, binaries):
    """parts (9) and (10) of the toy self-test: constructed records and files only (no tool run; the time-limit checks
    run sleeping steps); every file below root"""
    e41 = {r['id']: r for r in json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))['runs']}
    e43 = {r['id']: r for r in json.load(open(os.path.join(RESULTS, 'E43_results.json'), encoding='utf-8'))['runs']}
    confs = {c['id']: c for c in cfg['configs']}
    pc = cfg4['part_c']['datasets']
    h = ep.canonical_sha256(cfg)
    rdir = os.path.join(root, 'results_toy')
    os.makedirs(rdir, exist_ok=True)

    def put(name, runs, **kw):
        json.dump(dict(dict(config_sha256=h, regression=dict(identical=True), partial=False, global_valid=True), runs=runs, **kw),
                  open(os.path.join(rdir, name), 'w', encoding='utf-8'))

    def clear():
        for f in os.listdir(rdir):
            os.remove(os.path.join(rdir, f))

    def close(x, y):
        return isinstance(x, float) and abs(x - y) <= 1e-9 * max(1.0, abs(y))
    # (9) derived numbers: row reads and beats equal to the plan's, every value against a hand formula, the C-lane
    # estimates, ladder levels after layout, the validity rule, [A], the timing sentences and the table rows
    reads_ok = all(v['row_reads'][f'{s} {i}'] == (confs[i]['row_reads'] if s == 'E44' else cfg['row_reads_published'][i])
                   for v in dv.values() for s, i in (v[x] for x in ('a', 'b', 'c', 'd') if x in v))
    lv = {i: [e43[b]['utilization_percent'], e43[b]['target_density']] for i, b in (('T1', 'B1'), ('T2', 'B2'))}
    post_same = {i: dict(id=i, impl_valid=True, completed=True, restored=True, cell_area_um2=200.0 + 3 * k,
                         utilization_percent=lv['T2' if i == 'T2' else 'T1'][0], target_density=lv['T2' if i == 'T2' else 'T1'][1])
                 for k, i in enumerate(cfg['post_layout_ids'])}
    d_same = derived(cfg, cfg4, fake_pre, post_same)

    def hand(stage, recs):
        """every derived value of a stage by hand: (value, relative or None); 7 = P of T2, B2, N2 minus P of T1, B1, N1"""
        k = 'area_um2' if stage == 'pre' else 'cell_area_um2'
        pub = e41 if stage == 'pre' else e43

        def E(i):
            return recs[i][k]

        def B(i):
            return pub[i][k]
        s = '_' + stage
        H = {'T1_minus_B1': (E('T1') - B('B1'), E('T1') / B('B1') - 1), 'T2_minus_B2': (E('T2') - B('B2'), E('T2') / B('B2') - 1),
             'T_per_lane': ((E('T2') - E('T1')) / 7, None), 'T_per_lane_minus_B_per_lane': ((E('T2') - E('T1')) / 7 - (B('B2') - B('B1')) / 7, None),
             'N1': (E('N1'), None), 'N_per_lane': ((E('N2') - E('N1')) / 7, None), 'N1_minus_T1': (E('N1') - E('T1'), E('N1') / E('T1') - 1)}
        H = {n + s: v for n, v in H.items()}
        H['B_per_lane' + s + '_published'] = ((B('B2') - B('B1')) / 7, None)
        if stage == 'pre':
            H.update({f'{t}_minus_T1_pre': (E(t) - E('T1'), E(t) / E('T1') - 1) for t in ('T3', 'T4', 'T5')})
            H.update(N3_pre=(E('N3'), None), N1_minus_B1_pre=(E('N1') - B('B1'), E('N1') / B('B1') - 1),
                     N3_minus_B1_pre=(E('N3') - B('B1'), E('N3') / B('B1') - 1), N3_minus_T1_pre=(E('N3') - E('T1'), E('N3') / E('T1') - 1))
        return H
    hand_rows = []
    for stage, dd, recs in (('pre', dv, fake_pre), ('post', d_same, post_same)):
        H = hand(stage, recs)
        names = [v['name'] for v in cfg['derived'] if v['stage'] == stage and v['op'] != 'c_parallel']
        hand_rows.append((f'{stage}: the items with a hand formula are the items of the plan', sorted(H) == sorted(names)))
        for n in names:
            x, y = dd[n], H.get(n)
            hand_rows.append((n, y is not None and x['valid'] and close(x['value_um2'], y[0]) and
                              (x['relative'] is None if y[1] is None else close(x['relative'], y[1]))))
    lanes7 = all(confs[a]['params']['P'] - confs[b]['params']['P'] == 7 for a, b in (('T2', 'T1'), ('N2', 'N1')))
    hand_ok = lanes7 and all(ok for _, ok in hand_rows)
    d_nr = derived(cfg, cfg4, dict(fake_pre, T1=dict(fake_pre['T1'], restored=False)), {})
    restored_ok = not d_nr['T1_minus_B1_pre']['valid'] and d_nr['T2_minus_B2_pre']['valid'] and 'restored' in fmt_derived(
        'T1_minus_B1_pre', d_nr['T1_minus_B1_pre'])

    def cp_check(dd, stage, recs):
        """the C-lane estimate of a stage: the formula for the data sets with C <= C_F of N1 and N2, "not derived" else"""
        out = []
        for v in (x for x in dd.values() if x['op'] == 'c_parallel' and x['stage'] == stage):
            ia, ib = v['a'][1], v['b'][1]
            cf = min(confs[ia]['params']['C_F'], confs[ib]['params']['C_F'])
            ka = 'area_um2' if stage == 'pre' else 'cell_area_um2'
            xa, xb = recs[ia][ka], recs[ib][ka]
            y = (xb - xa) / (confs[ib]['params']['P'] - confs[ia]['params']['P'])
            ok = v['valid'] and set(v.get('per_dataset', {})) == set(pc)
            for ds, x in v.get('per_dataset', {}).items():
                if pc[ds]['C'] <= cf:
                    ok &= (abs(x['area_um2'] - (xa + (pc[ds]['C'] - 1) * y)) < 1e-9 and x['row_reads'] == x['beats'] == pc[ds]['d']
                           and 'not_derived' not in x)
                else:
                    ok &= 'area_um2' not in x and x.get('not_derived') == (f'not derived: the factor storage of {ia} and {ib} holds '
                                                                         f'{cf} columns (C_F = {cf})')
            out.append((v['name'], ok))
        return out
    cps = cp_check(dv, 'pre', fake_pre) + cp_check(d_same, 'post', post_same)
    cp_ok = [n for n, _ in cps] == ['N_c_parallel_pre', 'N_c_parallel_post'] and all(ok for _, ok in cps)
    marked = [v for v in cfg['derived'] if v.get('levels_must_equal')]
    every_marked = all(v.get('levels_must_equal') for v in cfg['derived'] if v['stage'] == 'post' and v['op'] != 'value')

    def has_value(x):
        return x['value_um2'] is not None or bool(x.get('per_dataset'))
    same_ok = all(d_same[v['name']]['valid'] and not d_same[v['name']]['levels_differ'] and has_value(d_same[v['name']]) for v in marked)
    moved = []        # (item, the E4.4 configuration moved or "published", the move, outcome as required)
    for v in marked:
        mine = sorted({x[1] for pair in v['levels_must_equal'] for x in pair if x[0] == 'E44'})
        if not mine:      # both records published: equal levels in E4.3
            moved.append((v['name'], 'published', '', all(level_of(e43[x[1]]) == level_of(e43[y[1]]) for x, y in v['levels_must_equal'])
                          and d_same[v['name']]['valid'] and has_value(d_same[v['name']])))
        for i in mine:
            for how, kw in (('both', dict(utilization_percent=20, target_density=0.3)), ('density only', dict(target_density=0.3)),
                            ('utilization only', dict(utilization_percent=20))):
                to = dict(post_same[i], **kw)
                x = derived(cfg, cfg4, fake_pre, dict(post_same, **{i: to}))[v['name']]
                moved.append((v['name'], i, how, x['levels_differ'] and x['value_um2'] is None and not x.get('per_dataset') and
                              'levels differ' in fmt_derived(v['name'], x) and x['levels'][f'E44 {i}'] == level_of(to) and
                              level_of(to) != level_of(post_same[i])))
    lv_ok = every_marked and same_ok and bool(moved) and all(ok for *_, ok in moved)
    T1, T2 = fake_pre['T1'], fake_pre['T2']
    zero = dict(max_slew=0, max_capacitance=0, max_fanout=0)

    def tm(r, met, f, slack, **drv):
        return dict(r, timing_met_strict=met, f_max_mhz=f, worst_slack_ns=slack, drv_violations=dict(zero, **drv))

    def A(t1, t2):
        return abstract_A(cfg4, {k: v for k, v in (('T1', t1), ('T2', t2)) if v is not None})
    no_met = 'not meeting timing at 100 MHz: '
    combos = {
        'both meet': (A(tm(T1, True, 101.0, 0.1), tm(T2, True, 100.4, 0.04)), 'i', 'timing met at 100 MHz (pre-layout, typical corner)'),
        'only T1': (A(tm(T1, True, 101.0, 0.1), tm(T2, False, 95.5, -0.471)), 'ii',
                    'f_max 95.5 MHz (pre-layout, typical corner; ' + no_met + 'T2 f_max 95.5 MHz, tt worst slack -0.471 ns, 0 max-slew, '
                    '0 max-capacitance and 0 max-fanout violations)'),
        'only T2': (A(tm(T1, False, 97.3, -0.277), tm(T2, True, 102.0, 0.2)), 'ii',
                    'f_max 97.3 MHz (pre-layout, typical corner; ' + no_met + 'T1 f_max 97.3 MHz, tt worst slack -0.277 ns, 0 max-slew, '
                    '0 max-capacitance and 0 max-fanout violations)'),
        'neither': (A(tm(T1, False, 98.4, -0.163), tm(T2, False, 96.1, -0.406, max_fanout=2)), 'ii',
                    'f_max 96.1 MHz (pre-layout, typical corner; ' + no_met + 'T1 f_max 98.4 MHz, tt worst slack -0.163 ns, 0 max-slew, '
                    '0 max-capacitance and 0 max-fanout violations; T2 f_max 96.1 MHz, tt worst slack -0.406 ns, 0 max-slew, 0 '
                    'max-capacitance and 2 max-fanout violations)'),
        'slack >= 0 with one max-slew violation': (A(tm(T1, False, 100.29, 0.029, max_slew=1), tm(T2, True, 101.0, 0.1)), 'ii',
                    'f_max 100.3 MHz (pre-layout, typical corner; ' + no_met + 'T1 f_max 100.3 MHz, tt worst slack 0.029 ns, 1 max-slew, '
                    '0 max-capacitance and 0 max-fanout violations)'),
    }
    combo_ok = {k: (x['case'] == c and x['sentence'].endswith(', ' + w) and (c == 'i' or 'timing met' not in x['sentence']) and
                    'row' not in x['sentence'] and x['row_reads'] == {i: confs[i]['row_reads'] for i in ('T1', 'T2')} and
                    abs(x['Y_um2_per_additional_lane'] - 1.0 / 7) < 1e-9) for k, (x, c, w) in combos.items()}
    iii = {'T1 not implementation-valid': (A(dict(T1, impl_valid=False, problems=['constructed problem']), T2), 'T1: not implementation-valid: constructed problem'),
           'T2 not implementation-valid': (A(T1, dict(T2, impl_valid=False, problems=['constructed problem'])), 'T2: not implementation-valid: constructed problem'),
           'T2 missing': (A(T1, None), 'T2: no record'), 'T1 missing': (A(None, T2), 'T1: no record'),
           'T2 substitutions not restored': (A(T1, dict(T2, restored=False)), 'T2: not implementation-valid: the substitutions were not restored'),
           'T1 not completed': (A(dict(T1, impl_valid=False, completed=False, problems=['not completed within 2 h (the time limit of the '
                                                                                       'job in the plan)']), T2), 'T1: not completed within 2 h')}
    iii_ok = {k: (x['case'] == 'iii' and 'E4.1' in x['sentence'] and w in x['body'] and str(T1['area_um2']) not in x['sentence'] and
                  x['row_reads'] == {i: cfg['row_reads_published'][i] for i in ('B1', 'B2')} and 'row reads' in fmt_abstract(x))
              for k, (x, w) in iii.items()}
    a_ok = all(combo_ok.values()) and all(iii_ok.values()) and 'row reads' in fmt_abstract(combos['neither'][0])
    # the timing sentences before layout and the table rows: a configuration not meeting timing (and every normalizer) with
    # its slack and violation counts beside its f_max
    slew = dict(fake_pre, T1=tm(T1, False, 100.29, 0.029, max_slew=1))
    s_slew = sentences(cfg, cfg4, {}, slew, {})
    s_met = sentences(cfg, cfg4, {}, fake_pre, {})
    pre_ok = (s_slew['timing_pre'] == 'tt f_max 100.3 MHz (T1, not met: tt worst slack 0.029 ns, 1 max-slew, 0 max-capacitance and 0 '
                                      'max-fanout violations) and 101.0 MHz (T2, timing met), pre-layout' and
              s_met['timing_pre'].startswith('timing met at 100 MHz') and s_met['timing_pre_cnd'].startswith('timing met at 100 MHz') and
              all(('tt worst slack' in v) == (confs[i]['kind'] == 'cnd') for i, v in s_met['table_pre'].items()) and
              'tt worst slack 0.029 ns, 1 max-slew' in s_slew['table_pre']['T1'] and 'not met' in s_slew['table_pre']['T1'] and
              sentences(cfg, cfg4, {}, {k: v for k, v in fake_pre.items() if k != 'N3'}, {})['table_pre']['N3'] == 'no record')
    # the timing sentence after layout when the layout of T1 or T2 is not usable: never the E4.3 text of that case
    bad_t1 = dict(id='T1', impl_valid=False, completed=True, restored=True, problems=['constructed layout problem'],
                  attempts=[dict(utilization_percent=50, target_density=0.6, accepted=False, failure=dict(kind='congestion'))])
    bad_t2 = dict(id='T2', impl_valid=False, completed=True, restored=True, problems=['constructed layout problem'])
    lim_t2 = dict(id='T2', impl_valid=False, power_valid=False, completed=False, restored=True,
                  problems=['not completed within 2 h (the time limit of the job in the plan)'])
    clear()
    for j in planned_jobs(cfg, 'post'):
        put(os.path.basename(out_paths('post', j['ids'])[0]), [dict(post_same[i]) for i in j['ids']], global_valid=False)
    gpost = read_planned(cfg, h, 'post', rdir)
    pre_iii = {k: v for k, v in fake_pre.items() if k != 'T1'}
    no_pre_t1 = dict(id='T1', impl_valid=False, power_valid=False, completed=True, restored=True,
                     problems=[NO_PRE + 'no record (E44_pre_T1+T2+T3+T4+T5+N1+N2.json missing)'])
    branches = {
        'T1 not implementation-valid': (fake_pre, dict(post_same, T1=bad_t1), None, 'i',
                                        ['T1 not implementation-valid (no level of the ladder completed: 50 %/0.60 congestion)',
                                         'T2 implementation-valid']),
        'T2 not implementation-valid': (fake_pre, dict(post_same, T2=bad_t2), None, 'i', ['T2 not implementation-valid (constructed layout problem)']),
        'T2 not completed within 2 h': (slew, dict(post_same, T2=lim_t2), None, 'ii', ['T2 not completed within 2 h', 'T1 implementation-valid']),
        'global checks failed': (pre_iii, gpost[0], gpost[3], 'iii', [f"T{k} no record (E44_post_T{k}.json not used: global checks failed)"
                                                                       for k in (1, 2)]),
        'T1 not laid out': (pre_iii, dict(post_same, T1=no_pre_t1), None, 'iii',
                            ['T1 not laid out (no usable pre-layout record: no record (E44_pre_T1+T2+T3+T4+T5+N1+N2.json missing))',
                             'T2 implementation-valid']),
    }
    tail = ' and reports the E4.4 post-layout attempts with their failure class'
    post_rows = {}
    for k, (pre_, post_, why_, case, want) in branches.items():
        s = sentences(cfg, cfg4, {}, pre_, post_, None, why_)
        texts = [s['timing_post'], s['timing_pre'], s['timing_pre_cnd'], s['abstract_A']['sentence'], s['abstract_A'].get('body', '')]
        keeps = ('[A] case iii (the unit with the temperature rule was not synthesized validly: T1: no record)' if case == 'iii' else
                 f'the pre-layout statement of T1 and T2 ([A] case {case})')
        post_rows[k] = (s['timing_post'].startswith('the layout of T1 and T2 is not usable (') and
                        s['timing_post'].endswith(f'): the body keeps {keeps}{tail}') and
                        all(w in s['timing_post'] for w in want) and
                        (case != 'iii' or ('pre-layout statement' not in s['timing_post'] and s['timing_pre'].startswith('not stated'))) and
                        'T1 not implementation-valid' not in (s['timing_post'] if k == 'T1 not laid out' else '') and
                        not any('E4.1 pre-layout statement' in t or 'E4.2' in t for t in texts))
    st_nl = status(cfg, pre_iii, dict(post_same, T1=no_pre_t1))['T1 post-layout']
    post_rows['status of a configuration not laid out'] = st_nl == f"not laid out ({no_pre_t1['problems'][0]})"
    # the usable branch: the E4.3 records of B1 and B2 relabelled T1 and T2 (run_pnr_e43.reporting on T1 as B1, T2 as B2;
    # a T1/T2 swap or a missing B1 -> T1 renaming changes the sentence)
    pub = {i: dict(json.loads(json.dumps(e43[b])), id=i, restored=True, completed=True) for i, b in (('T1', 'B1'), ('T2', 'B2'))}
    s_use = sentences(cfg, cfg4, {}, fake_pre, pub)['timing_post']
    w_use = re.sub(r'\bB2\b', 'T2', re.sub(r'\bB1\b', 'T1', r43.reporting({}, cfg4, [e43['B1'], e43['B2']], True)['timing']))
    frag = [f"{i} has max slew, max capacitance or max fanout violations ({v['max_slew']} max-slew, {v['max_capacitance']} "
            f"max-capacitance, {v['max_fanout']} max-fanout)" for i, v in (('T1', e43['B1']['tt']['drv_violations']),
                                                                           ('T2', e43['B2']['tt']['drv_violations']))]
    post_rows['both usable (E4.3 B1, B2 as T1, T2)'] = (s_use == w_use and not re.search(r'\bB[12]\b', s_use) and
                                                         all(f in s_use for f in frag) and 'not usable' not in s_use)
    post_ok = not gpost[0] and all(post_rows.values())
    # S2 against CNd: every derived item that compares the unit with a CNd normalizer gives the timing outcome of both, and
    # the 1024-column sentence the timing clause of N3
    cmp_names = ['N1_minus_B1_pre', 'N1_minus_T1_post', 'N1_minus_T1_pre', 'N3_minus_B1_pre', 'N3_minus_T1_pre']
    tpre = dict(fake_pre, N1=tm(fake_pre['N1'], False, 98.0, -0.204, max_capacitance=2), N3=tm(fake_pre['N3'], False, 80.0, -2.5))
    tpost = dict(post_same, T1=dict(post_same['T1'], tt=dict(setup_met=True, hold_met=True)),
                 N1=dict(post_same['N1'], tt=dict(setup_met=False, hold_met=True, f_max_mhz=91.2, reg2reg_f_max_mhz=93.4,
                                                  worst_setup_slack_ns=-0.965, worst_hold_slack_ns=0.05,
                                                  drv_violations=dict(zero, max_slew=3))))
    d_t = derived(cfg, cfg4, tpre, tpost)
    met41 = 'timing met at 100 MHz at the typical corner (tt, 25 C, 1.80 V), pre-layout'
    n1 = ('tt f_max 98.0 MHz (N1, not met: tt worst slack -0.204 ns, 0 max-slew, 2 max-capacitance and 0 max-fanout '
          'violations), pre-layout')
    n3 = ('tt f_max 80.0 MHz (N3, not met: tt worst slack -2.500 ns, 0 max-slew, 0 max-capacitance and 0 max-fanout '
          'violations), pre-layout')
    t_want = {'N1_minus_B1_pre': f'E44 N1: {n1}; E41 B1: {met41}', 'N3_minus_B1_pre': f'E44 N3: {n3}; E41 B1: {met41}',
              'N1_minus_T1_pre': f'E44 N1: {n1}; E44 T1: {met41}', 'N3_minus_T1_pre': f'E44 N3: {n3}; E44 T1: {met41}',
              'N1_minus_T1_post': ('E44 N1: not met at 100 MHz at tt after layout: all-path f_max 91.2 MHz, register-to-register '
                                   'f_max 93.4 MHz, worst setup slack -0.965 ns, worst hold slack 0.050 ns, 3 max-slew, 0 '
                                   'max-capacitance and 0 max-fanout violations; E44 T1: timing met at 100 MHz at the typical '
                                   'corner after layout (tt; setup and hold met)')}
    t_rows = {n: fmt_derived(n, d_t[n]).endswith(' | timing ' + t_want[n]) and d_t[n]['valid'] for n in cmp_names}
    t_rows['no timing clause in the other items'] = all(' | timing ' not in fmt_derived(n, v) for n, v in d_t.items() if n not in cmp_names)
    t_rows['the items with a timing clause are the S2-vs-CNd items'] = sorted(n for n, v in d_t.items() if v.get('timing')) == cmp_names
    t_rows['a missing record'] = fmt_derived('N3_minus_T1_pre', derived(cfg, cfg4, {k: v for k, v in tpre.items() if k != 'N3'}, {})[
        'N3_minus_T1_pre']).endswith(f' | timing E44 N3: no usable record; E44 T1: {met41}')
    t_rows['a record not usable'] = fmt_derived('N3_minus_T1_pre', derived(cfg, cfg4, dict(tpre, N3=dict(tpre['N3'], restored=False)), {})[
        'N3_minus_T1_pre']).endswith(f' | timing E44 N3: no usable record; E44 T1: {met41}')
    t_rows['after layout, setup met and hold not met'] = timing_clause_post(dict(tt=dict(setup_met=True, hold_met=False))).startswith(
        'not met at 100 MHz at tt after layout: ')
    t_rows['N3 (1024 columns)'] = (sentences(cfg, cfg4, {}, tpre, {})['timing_pre_cnd_1024'] == n3 and
                                   sentences(cfg, cfg4, {}, fake_pre, {})['timing_pre_cnd_1024'] == (
                                       'timing met at 100 MHz at the typical corner (tt, 25 C, 1.80 V), pre-layout') and
                                   sentences(cfg, cfg4, {}, {k: v for k, v in fake_pre.items() if k != 'N3'}, {})[
                                       'timing_pre_cnd_1024'] == 'not stated: N3 is missing or not usable')
    cnd_ok = bool(e41['B1'].get('timing_met_strict')) and all(t_rows.values())
    res['derived'] = reads_ok and hand_ok and restored_ok and cp_ok and lv_ok and a_ok and pre_ok and post_ok and cnd_ok
    print(f"(9) derived numbers on constructed records: row reads and beats of every configuration equal to the plan's ({reads_ok}); "
          f"every value and relative difference of the {len(hand_rows) - 2} items, pre- and post-layout, equal to a hand formula "
          f"({hand_ok}); a record whose substitutions were not restored is not used ({restored_ok}); the C-lane estimates "
          f"{', '.join(n for n, _ in cps)}: N1 + (C - 1) (N2 - N1) / 7 for the data sets with C <= C_F, 'not derived' for the "
          f"others ({cp_ok}); every post-layout difference of two configurations has levels_must_equal ({every_marked}); after "
          f"layout the ladder levels given, the {len(marked)} marked items valid at equal levels and 'levels differ' without a "
          f"value in each of {len(moved)} cases (one E4.4 configuration moved in utilization and density, in density only, in "
          f"utilization only) ({lv_ok}); [A] case i only if T1 and T2 both meet timing, else case ii with the lower f_max and "
          f"the slack and violation counts of each configuration not meeting timing ({combo_ok}), case iii for T1 or T2 not "
          f"valid, missing, not restored or not completed ({iii_ok}), row reads beside the sentence, never in it ({a_ok}); "
          f"timing_pre and the table rows with slack and violation counts ({pre_ok}); timing_post when the layout is not usable, "
          f"never the E4.3 text of that case, in case iii no pre-layout statement of T1 and T2, a configuration not laid out "
          f"never 'not implementation-valid', and the usable branch on the E4.3 records relabelled ({post_rows}); the timing "
          f"outcome of both beside every item comparing the unit with a CNd normalizer and the timing clause of N3 "
          f"({t_rows}): {'PASS' if res['derived'] else 'FAIL'}", flush=True)
    # (10) planned jobs, record selection, the stub of a time limit in a regression, the final logs before pre_a, and the
    # time limit of every job (nested, and a post job stopped before any of its configurations completed)
    jobs = {p_: [i for j in planned_jobs(cfg, p_) for i in j['ids']] for p_ in ('pre', 'post')}
    limits = {j['name']: j.get('time_limit_s') for j in cfg['design']['jobs']}
    cover = (sorted(jobs['pre']) == sorted(confs) and sorted(jobs['post']) == sorted(cfg['post_layout_ids']) and
             all((x or 0) > 0 for x in limits.values()))
    pj = planned_jobs(cfg, 'pre')
    fa, fb = (os.path.basename(out_paths('pre', j['ids'])[0]) for j in pj[:2])
    clear()
    put(fa, [dict(id=i, impl_valid=True, restored=True) for i in pj[0]['ids']])
    put('E44_pre_T1.json', [dict(id='T1', impl_valid=True, restored=True, area_um2=-1.0)])          # not a planned file
    put(fb, [dict(id=i, impl_valid=True, restored=True) for i in pj[1]['ids']], global_valid=False)
    r1 = read_planned(cfg, h, 'pre', rdir)
    sel = {'global checks failed': (sorted(r1[0]) == sorted(pj[0]['ids']) and r1[0]['T1'].get('area_um2') is None and not r1[2] and
                                    any(x.startswith(fb) and 'global checks failed' in x for x in r1[1]) and
                                    'global checks failed' in r1[3].get(pj[1]['ids'][0], ''))}
    cases = {'an unplanned id': (fb, [dict(id='X9', impl_valid=True, restored=True)], ['unplanned id X9', f"{pj[1]['ids'][0]} missing"]),
             'an id of another job': (fb, [dict(id=pj[0]['ids'][0], impl_valid=True, restored=True)],
                                      [f"{pj[0]['ids'][0]} of job {pj[0]['name']}", f"{pj[1]['ids'][0]} missing"]),
             'an id twice': (fb, [dict(id=pj[1]['ids'][0], impl_valid=True, restored=True)] * 2, [f"{pj[1]['ids'][0]} twice"]),
             'an id missing': (fa, [dict(id=i, impl_valid=True, restored=True) for i in pj[0]['ids'][:-1]], [f"{pj[0]['ids'][-1]} missing"])}
    for k, (f, runs, want) in cases.items():
        clear()
        for j in pj[:2]:
            put(os.path.basename(out_paths('pre', j['ids'])[0]), [dict(id=i, impl_valid=True, restored=True) for i in j['ids']])
        put(f, runs)
        r = read_planned(cfg, h, 'pre', rdir)
        bad_ids = pj[0]['ids'] if f == fa else pj[1]['ids']
        sel[k] = (not r[2] and not any(i in r[0] for i in bad_ids) and all(i in r[0] for j in pj[:2] if j['ids'] != bad_ids for i in j['ids'])
                  and any(x.startswith(f + ': not used (') and all(w in x for w in want) for x in r[1]) and
                  all(f'{f} not used' in r[3].get(i, '') for i in bad_ids) and
                  status(cfg, r[0], {}, r[3])[f'{bad_ids[0]} pre-layout'].startswith(f'no record ({f} not used: '))
    clear()
    put(fa, [dict(id=i, impl_valid=True, restored=(i != pj[0]['ids'][1])) for i in pj[0]['ids']])
    r = read_planned(cfg, h, 'pre', rdir)
    sel['substitutions not restored'] = (any('substitutions not restored: ' + pj[0]['ids'][1] in x for x in r[1]) and
                                         status(cfg, r[0], {}, r[3])[f"{pj[0]['ids'][1]} pre-layout"].endswith('not restored after its run'))
    stub = write_stub(dict(config_sha256=h, part='pre', job=pj[1]['name'], ids=pj[1]['ids'], runs=[]), *out_paths('pre', pj[1]['ids'], rdir))
    r = read_planned(cfg, h, 'pre', rdir)
    st_ = status(cfg, r[0], {}, r[3])[f"{pj[1]['ids'][0]} pre-layout"]
    put(fb, [dict(id=i, impl_valid=True, restored=True) for i in pj[1]['ids']], regression=dict(identical=False))
    r_ni = read_planned(cfg, h, 'pre', rdir)
    st_ni = status(cfg, r_ni[0], {}, r_ni[3])[f"{pj[1]['ids'][0]} pre-layout"]
    sel['time limit in the regression'] = (stub['runs'] == [] and st_ == f'no record ({STUB_REASON})' and
                                           any(STUB_REASON in x for x in r[1]) and 'regression not identical' in st_ni and
                                           STUB_REASON not in st_ni)
    sel_ok = all(sel.values())
    # the final logs of the self-tests before the first job of a part
    lroot = os.path.join(root, 'final_logs_toy')
    os.makedirs(os.path.join(lroot, 'logs'), exist_ok=True)
    logs = {j['name']: j['log'] for j in cfg['design']['jobs'] if j['name'] in ('selftest_rtl', 'toy')}
    dg = code_digest(cfg)

    def log(name, ok_line, sha=h, digest=dg, code=0):
        with open(os.path.join(lroot, logs[name]), 'w', encoding='utf-8') as f:
            f.write(f'# started: constructed\n\ne44_config.json SHA-256 (canonical) {sha} | frozen: constructed\nE4.4 code: canonical '
                    f'SHA-256 of the LF SHA-256 of the 12 files of pinned_at_freeze.code {digest}\n{ok_line}\n\n# exit status: {code} | '
                    f'wall time: 1 s\n')
    good = {'selftest_rtl': 'E4.4 RTL self-test: ALL PASSED', 'toy': 'TOY E4.4 flow (not a result): PASS {}'}
    fl = {}
    for k, kw in (('both passed', {}), ('self-test failed', dict(selftest_rtl=('E4.4 RTL self-test: 1 FAILED: x',))),
                  ('toy of another plan', dict(toy=(good['toy'], '0' * 64))), ('self-test of other code', dict(selftest_rtl=(good['selftest_rtl'], h, '0' * 64))),
                  ('toy not completed', dict(toy=('TOY E4.4 flow (not a result): NOT COMPLETED within 2 h', h, dg, 1))), ('toy missing', None)):
        for n in logs:
            log(n, *((kw or {}).get(n) or (good[n],)))
        if kw is None:
            os.remove(os.path.join(lroot, logs['toy']))
        fl[k] = final_log_stops(cfg, h, lroot)
    log_ok = (planned_jobs(cfg)[0]['name'] == 'pre_a' and fl['both passed'] == [] and
              all(len(v) == 1 for k, v in fl.items() if k != 'both passed') and 'ALL PASSED' in fl['self-test failed'][0] and
              'another plan' in fl['toy of another plan'][0] and 'another code digest' in fl['self-test of other code'][0] and
              'exit status' in fl['toy not completed'][0] and 'missing' in fl['toy missing'][0])
    shutil.rmtree(lroot)

    def sleeper(i):
        return rs.run([sys.executable, '-c', 'import time; time.sleep(60)'], root), dict(id=i)
    job_timer = signal.getitimer(signal.ITIMER_REAL)[0]          # the time limit of this toy job, running (0: none)
    t0 = time.time()
    tl = run_configs(['A', 'B', 'C'], lambda i: dict(id=i, impl_valid=True) if i == 'A' else sleeper(i)[1], limit_s=3, t_start=t0)
    took = time.time() - t0
    tl_ok = (tl[1] and [r['id'] for r in tl[0]] == ['A', 'B', 'C'] and tl[0][0].get('impl_valid') and
             all(r.get('completed') is False and 'not completed within' in r['problems'][0] for r in tl[0][1:]) and took < 10)
    inner = {}

    def enclosing(i):
        # the record of the nested call is kept by on_record, inside the nested call: when the nested call returns, the
        # enclosing limit (already passed) is set again at once and may stop this step before a return value is stored
        run_configs(['B'], lambda j: sleeper(j)[1], limit_s=30, t_start=time.time(),
                    on_record=lambda r: inner.setdefault(i, []).append(r))
        return dict(id=i, impl_valid=True)
    t1 = time.time()
    nl = run_configs(['X', 'Y'], enclosing, limit_s=2, t_start=t1)
    took2 = time.time() - t1
    after = signal.getitimer(signal.ITIMER_REAL)[0]
    nest_ok = (nl[1] and [r['id'] for r in nl[0]] == ['X', 'Y'] and nl[0][1].get('completed') is False and took2 < 10 and
               bool(inner) and all([r['id'] for r in x] == ['B'] and x[0].get('completed') is False for x in inner.values()) and
               ((0 < after < job_timer) if job_timer else after == 0))
    pp = next(j for j in planned_jobs(cfg, 'post') if len(j['ids']) == 1)
    started = []

    def session(i):             # a step that waits in the E4.3 session runner (run_pnr_e43.run_log, a new session)
        started.append(time.time() - t2)
        r43.run_log([sys.executable, '-c', 'import time; time.sleep(60)'], root, 600, os.path.join(rdir, 'session.log'))
        return dict(id=i)
    clear()
    # a limit of 3 s: the session must have been started when the limit comes (under load the start of the step can be
    # late); the limit still comes while the step waits in run_log (its session sleeps 60 s)
    t2 = time.time()
    ph = run_configs(pp['ids'], session, limit_s=3, t_start=t2)
    took3 = time.time() - t2
    left = child_pids()
    gp = global_problems('post', ph[0], cfg4, yv, binaries)
    put(os.path.basename(out_paths('post', pp['ids'])[0]), [dict(x, restored=True) for x in ph[0]], global_valid=not gp)
    r3 = read_planned(cfg, h, 'post', rdir)
    st3 = status(cfg, {}, r3[0], None, r3[3])[f"{pp['ids'][0]} post-layout"]
    stop_ok = (ph[1] and ph[0][0].get('tools_stopped') == 1 and not left and took3 < 10 and not gp and not r3[2] and
               st3.startswith('not completed within'))
    sub = {'planned jobs': (cover, limits), 'record selection': (sel_ok, sel), 'final logs': (log_ok, fl),
           'time limit': (tl_ok, dict(stopped=tl[1], records=[(r['id'], r.get('completed')) for r in tl[0]], seconds=round(took, 2))),
           'nested limit': (nest_ok, dict(stopped=nl[1], records=[(r['id'], r.get('completed')) for r in nl[0]], seconds=round(took2, 2),
                                          nested={k: [(r['id'], r.get('completed')) for r in x] for k, x in inner.items()},
                                          job_timer_s=round(job_timer, 1), after_s=round(after, 1))),
           'post job at its limit': (stop_ok, dict(stopped=ph[1], tools_stopped=ph[0][0].get('tools_stopped'), step_started_s=started,
                                                   children_left=len(left), seconds=round(took3, 2), global_problems=gp,
                                                   selection_problems=r3[2], status=st3))}
    failing = {k: v[1] for k, v in sub.items() if not v[0]}
    res['jobs'] = cover and sel_ok and log_ok and tl_ok and nest_ok and stop_ok
    print(f"(10) the planned jobs cover every configuration once per part and every job has a time limit ({limits}) ({cover}); "
          f"record selection: only the planned file names, only files with passing global checks and with exactly the ids of "
          f"their job (a file is not used, with the reason in the notes and the status, if it holds an unplanned id, an id of "
          f"another job, an id twice or misses one), a record not restored is not usable, a time limit in the regression of a "
          f"job leaves a file without runs whose reason the status gives, distinct from a regression not identical ({sel}); "
          f"the first job of a part (pre_a) starts only if the final self-test and toy logs passed with this plan and this code "
          f"({ {k: len(v) for k, v in fl.items()} } reasons) ({log_ok}); a job at its time limit (3 s, a step of 60 s) stops "
          f"after {took:.1f} s with the configurations not completed recorded ({tl_ok}); an enclosing limit of 2 s stops a nested "
          f"call (limit 30 s) after {took2:.1f} s and the limit of this toy job keeps running ({nest_ok}); a post job of one "
          f"configuration ({pp['name']}) stopped at its limit (3 s) while it waits in run_pnr_e43.run_log: after {took3:.1f} s, the "
          f"session stopped ({ph[0][0].get('tools_stopped')} process, {len(left)} child processes left), the global checks pass "
          f"({gp or 'no problem'}) and the combine status reads '{st3[:48]}...' ({stop_ok}): "
          f"{'PASS' if res['jobs'] else 'FAIL; failing sub-checks: ' + str(failing)}", flush=True)
    shutil.rmtree(rdir)
    return res


# ---------------------------------------------------------------- toy self-test
def toy(a, cfg, cfg4, cfg41, cfg42, cfg43):
    """code self-test of this driver on toy configurations (not a result); every file goes below --work"""
    B = cfg4['part_b']
    T = cfg['toy_flow']
    root = os.path.abspath(a.work)
    os.makedirs(root, exist_ok=True)
    pdk = os.path.abspath(a.pdk)
    res = {}
    # (1) the Yosys scripts of every configuration of the plan against the E4.1 script (text only)
    diffs = {c['id']: script_check(c['kind'], Params(c['params']), B['dont_use_cells'], cfg41['flow']['abc_delay_ps'])
             for c in cfg['configs']}
    bad = yosys_script44('unit_t', Params(dict(cfg['configs'][0]['params'])), B['dont_use_cells'], 10000, 'netlist_abc.v')
    bad[5] = 'opt_clean'
    res['scripts'] = all(v == [] for v in diffs.values()) and bad != yosys_script44(
        'unit_t', Params(dict(cfg['configs'][0]['params'])), B['dont_use_cells'], 10000, 'netlist_abc.v')
    print(f"(1) Yosys scripts of {', '.join(diffs)} against the E4.1 script of the same parameters, text only: "
          f"differences beyond the planned lines {diffs}: {'PASS' if res['scripts'] else 'FAIL'}", flush=True)
    # (2), (3) toy configurations through the E4.1 flow
    recs = {}
    for c in T['configs']:
        r = pre_one(c, pdk, a.yosys, a.openroad_python, cfg4, cfg41, root, toy=True)
        recs[c['id']] = r
        p = r.get('power') or {}
        ok = bool(r.get('impl_valid') and r.get('power_valid') and r.get('netlist_top') == 'swr_unit' and not r.get('script_check')
                  and r['equivalence']['proven'] and restored() and not os.path.exists(os.path.join(root, c['id'], 'cells.lib')))
        if c['kind'] == 'unit_t':
            ok &= len(p.get('scan_pins', [])) == max(1, (c['params']['N_G'] - 1).bit_length())
        else:
            ok &= p.get('scan_pins') == [] and (p.get('n_flipflop_outputs_held_constant') or 0) >= r['n_flipflops']
        res[f"pre_{c['id']}"] = ok
        print(f"({'2' if c['kind'] == 'unit_t' else '3'}) {fmt_pre(r)}", flush=True)
        print(f"    toy {c['id']} ({c['kind']}) through the E4.1 flow: implementation and power valid, netlist top swr_unit, "
              f"script check passed, equivalence proven, idle_scan pins {len(p.get('scan_pins', []))} (held constant "
              f"{p.get('n_flipflop_outputs_held_constant')}), substitutions restored, library copy deleted: {'PASS' if ok else 'FAIL'}",
              flush=True)
    # (4), (5) the same toys through the E4.3 flow
    for c in T['configs']:
        r = post_one(c, recs[c['id']], pdk, a.yosys, a.openroad_python, cfg4, cfg41, cfg43, root,
                     ladder=[tuple(x) for x in T['ladder']])
        ok = bool(r.get('impl_valid') and r.get('power_valid') and r['equivalence']['proven'] and restored())
        res[f"post_{c['id']}"] = ok
        print(f"({'4' if c['kind'] == 'unit_t' else '5'}) {fmt_post(r)}", flush=True)
        print(f"    toy {c['id']} ({c['kind']}) through the E4.3 flow: implementation and power valid, equivalence with the "
              f"pre-layout netlist proven, substitutions restored: {'PASS' if ok else 'FAIL'}", flush=True)
    # (6) the substitutions are restored after an exception inside the context
    try:
        with substituted('cnd', root):
            raise RuntimeError('constructed exception')
    except RuntimeError:
        pass
    res['restore'] = restored()
    print(f"(6) substitutions restored after an exception: {'PASS' if res['restore'] else 'FAIL'}", flush=True)
    # (7) stop conditions on constructed inputs: a draft copy of the plan without pins, a wrong --config_sha and no
    # confirmation stop the real run; the plan itself with its SHA-256 and a confirmation stops only for being a draft
    # (before the freeze) or not at all (after the freeze: its pins, the plans and E4 pins as frozen)
    ns = argparse.Namespace(config_sha='0' * 64, author_confirmed=None)
    yv, binaries = tool_strings(a.yosys, a.openroad_python)
    draft = dict(cfg, frozen='DRAFT (constructed copy)',
                 depends_on={k: v for k, v in cfg['depends_on'].items() if k not in ('code_sha256_lf', 'inputs_sha256_lf')})
    sr = plan_stops(ns, draft, cfg4, cfg41, cfg42, cfg43)
    want = ['DRAFT', '--config_sha', '--author_confirmed', 'no pins']
    is_draft = cfg.get('frozen', 'DRAFT').startswith('DRAFT')
    sr_own = plan_stops(argparse.Namespace(config_sha=ep.canonical_sha256(cfg), author_confirmed='constructed'), cfg, cfg4, cfg41,
                        cfg42, cfg43)
    own_ok = (sorted(sr_own) == sorted(['e44_config.json is a DRAFT (not frozen)', 'no pins in e44_config.json (plan not frozen)'])
              if is_draft else sr_own == [])
    good_tools = tool_stops(cfg4, cfg43, pdk, os.path.abspath(a.rules), yv, binaries)
    sr2 = tool_stops(cfg4, cfg43, root, os.path.join(root, 'none.rules'), 'Yosys 0.68 (git sha1 0)', 'x')
    res['stops'] = (all(any(w in x for x in sr) for w in want) and len(sr) == len(want) and own_ok and good_tools == [] and
                    sum('PDK file' in x for x in sr2) == 4 and any('rules' in x for x in sr2) and any('Yosys' in x for x in sr2)
                    and any('openroadpy' in x for x in sr2))
    print(f"(7) stop conditions: a draft copy without pins stops the real run ({'; '.join(x[:70] for x in sr)}); this plan with its "
          f"SHA-256 and a confirmation stops {'only as a draft' if is_draft else 'for no reason (pins, plans and E4 pins as frozen)'} "
          f"({'; '.join(x[:70] for x in sr_own) or 'none'}); the tools and PDK files of this run pass the tool checks "
          f"({good_tools or 'none'}); missing PDK files and rules, another Yosys and other binaries are caught ({len(sr2)} reasons): "
          f"{'PASS' if res['stops'] else 'FAIL'}", flush=True)
    # (8) the regression comparison and the derived numbers on constructed records
    rec = dict(id='B5', area_um2=1.0, seconds={'yosys': 1}, ss={'f_max_mhz': 50.0, 'seconds': 3}, attempts=[{'seconds': 2}])
    rec2 = json.loads(json.dumps(rec))
    rec2['seconds'] = {'yosys': 99}
    rec2['ss']['seconds'] = 9
    rec3 = json.loads(json.dumps(rec))
    rec3['area_um2'] = 1.0000000000000002
    res['compare'] = (differences(strip(rec), strip(rec2)) == [] and differences(strip(rec), strip(rec3)) == ['/area_um2'] and
                      differences({'a': 1}, {'a': True}) == ['/a'] and differences({'c': (1.0, 2.0)}, {'c': [1.0, 2.0]}) == ['/c'] and
                      differences(as_written({'c': (1.0, 2.0)}), {'c': [1.0, 2.0]}) == [])
    fake_pre = {c['id']: dict(id=c['id'], impl_valid=True, completed=True, restored=True, area_um2=100.0 + k, params=dict(c['params']),
                              timing_met_strict=True, f_max_mhz=101.0, worst_slack_ns=0.1, ss=dict(f_max_mhz=60.0),
                              drv_violations=dict(max_slew=0, max_capacitance=0, max_fanout=0)) for k, c in enumerate(cfg['configs'])}
    b1 = next(r for r in json.load(open(os.path.join(RESULTS, 'E41_results.json'), encoding='utf-8'))['runs'] if r['id'] == 'B1')
    dv = derived(cfg, cfg4, fake_pre, {})
    first = cfg['derived'][0]
    res['compare'] &= (first['a'] == ['E44', 'T1'] and first['b'] == ['E41', 'B1'] and dv[first['name']]['valid'] and
                       abs(dv[first['name']]['value_um2'] - (100.0 - b1['area_um2'])) < 1e-9 and
                       not any(v['valid'] for v in dv.values() if v['stage'] == 'post' and
                               any(v[x][0] == 'E44' for x in ('a', 'b', 'c', 'd') if x in v)))
    print(f"(8) regression comparison (times ignored, a changed last digit found, bool and int distinguished, a tuple equal to "
          f"the list written to a file) and the derived numbers on constructed records: {'PASS' if res['compare'] else 'FAIL'}",
          flush=True)
    toy_constructed(cfg, cfg4, root, fake_pre, dv, res, yv, binaries)
    res['libs_deleted'] = not any(f == 'cells.lib' for _, _, fs in os.walk(root) for f in fs)
    print(f"(11) no library copy left in the toy work folders: {'PASS' if res['libs_deleted'] else 'FAIL'}", flush=True)
    allok = all(res.values())
    print(f"TOY E4.4 flow (not a result): {'PASS' if allok else 'FAIL'} {res}", flush=True)
    return allok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--yosys', default=None)
    ap.add_argument('--openroad_python', default=None)
    ap.add_argument('--pdk', default=None)
    ap.add_argument('--toy', action='store_true')
    ap.add_argument('--work', default=None, help='work folder of the toy self-test (outside the experiment tree)')
    ap.add_argument('--part', choices=('pre', 'post', 'combine'), default=None)
    ap.add_argument('--ids', default=None, help='comma-separated configurations: the ids of one planned job of the part (design.jobs)')
    ap.add_argument('--rules', default=r43.RULES, help='the OpenRCX rules file (default pdk_extra/rcx_patterns.rules, as in E4.3)')
    ap.add_argument('--config_sha', default=None)
    ap.add_argument('--author_confirmed', default=None)
    ap.add_argument('--pins_digest', action='store_true', help='print the canonical SHA-256 of the plan and the pins digest; no run')
    a = ap.parse_args()
    t_start = time.time()
    for k in ('yosys', 'openroad_python', 'pdk', 'work'):    # the tools run inside the work folders: absolute paths
        v = getattr(a, k)
        if v and (os.sep in v or os.path.exists(v)):
            setattr(a, k, os.path.abspath(v))
    r43.RULES = os.path.abspath(a.rules)          # its location only; its SHA-256 is checked (tool_stops)
    cfg = json.load(open(PLAN, encoding='utf-8'))
    cfg4 = json.load(open(os.path.join(ROOT, 'e4_config.json'), encoding='utf-8'))
    cfg41 = json.load(open(os.path.join(ROOT, 'e41_config.json'), encoding='utf-8'))
    cfg42 = json.load(open(os.path.join(ROOT, 'e42_config.json'), encoding='utf-8'))
    cfg43 = json.load(open(os.path.join(ROOT, 'e43_config.json'), encoding='utf-8'))
    h = ep.canonical_sha256(cfg)
    print(f"e44_config.json SHA-256 (canonical) {h} | frozen: {cfg.get('frozen', '')[:60]}" +
          (f' | the author confirmed the frozen plan: {a.author_confirmed}' if a.author_confirmed else ''), flush=True)
    print(f"E4.4 code: canonical SHA-256 of the LF SHA-256 of the {len(cfg['pinned_at_freeze']['code'])} files of "
          f"pinned_at_freeze.code {code_digest(cfg)}", flush=True)
    print(f'pins digest (plans and the files of pinned_at_freeze) {pins_digest(cfg)}', flush=True)
    if a.pins_digest:
        sys.exit(0)
    print('Qualifiers (pre-layout):', cfg41['qualifiers'])
    print('Qualifiers (post-layout):', cfg43['qualifiers'], flush=True)
    if a.toy:
        if not a.work or os.path.realpath(a.work).startswith(os.path.realpath(ROOT)):
            sys.exit('the toy self-test writes only into a --work folder outside the experiment tree')
        if tool_stops(cfg4, cfg43, a.pdk, r43.RULES, *tool_strings(a.yosys, a.openroad_python)):
            sys.exit('the toy self-test needs the frozen tools, PDK files and rules: ' +
                     '; '.join(tool_stops(cfg4, cfg43, a.pdk, r43.RULES, *tool_strings(a.yosys, a.openroad_python))))
        tlim = next((j.get('time_limit_s') for j in cfg['design']['jobs'] if j['name'] == 'toy'), None)
        print(f'time limit of the job toy (design.jobs): {tlim} s from the start', flush=True)
        (tr,), stopped = run_configs(['toy'], lambda i: dict(id=i, passed=toy(a, cfg, cfg4, cfg41, cfg42, cfg43)), tlim, t_start)
        if stopped:
            print(f'TOY E4.4 flow (not a result): NOT COMPLETED within {tlim / 3600:g} h (the time limit of the job in the plan)',
                  flush=True)
            sys.exit(1)
        sys.exit(0 if tr['passed'] else 1)
    if a.part is None:
        sys.exit('give --toy, --pins_digest or --part pre|post|combine')
    ids = a.ids.split(',') if a.ids else None
    stop = []
    job = next((j for j in planned_jobs(cfg, a.part) if (j['ids'] or None) == ids), None)
    if job is None:
        stop.append(f"--ids {ids} is not a planned job of the {a.part} part "
                    f"({'; '.join(j['name'] + ' ' + ','.join(j['ids']) for j in planned_jobs(cfg, a.part))})")
    limit = (job or {}).get('time_limit_s')
    js, txt = out_paths(a.part, ids)
    stop += plan_stops(a, cfg, cfg4, cfg41, cfg42, cfg43)
    if a.part != 'combine':
        yv_full, binaries = tool_strings(a.yosys, a.openroad_python)
        print(f'Yosys: {yv_full} | openroadpy binaries and yowasp-yosys pip: {binaries}', flush=True)
        stop += tool_stops(cfg4, cfg43, a.pdk, r43.RULES, yv_full, binaries)
    if os.path.exists(js) or os.path.exists(txt):
        stop.append(f'{os.path.relpath(js, ROOT)} exists already (nothing is overwritten)')
    if job is not None and job is planned_jobs(cfg)[0]:          # pre_a: the final self-test and toy logs passed
        stop += final_log_stops(cfg, h)
    sel = {}
    for part in (('pre', 'post') if a.part == 'combine' else ('pre',) if a.part == 'post' else ()):
        sel[part] = read_planned(cfg, h, part)
        stop += sel[part][2]
    if stop:
        sys.exit('E4.4 does not run: ' + '; '.join(stop))
    if a.part == 'combine':
        pre, post = sel['pre'][0], sel['post'][0]

        def combine(_):
            return dict(config_sha256=h, author_confirmed=a.author_confirmed, pins_digest=pins_digest(cfg), time_limit_s=limit,
                        files_read=sel['pre'][1] + sel['post'][1], pre_ids=sorted(pre), post_ids=sorted(post),
                        status=status(cfg, pre, post, sel['pre'][3], sel['post'][3]), derived=derived(cfg, cfg4, pre, post),
                        sentences=sentences(cfg, cfg4, cfg43, pre, post, sel['pre'][3], sel['post'][3]))
        (out,), stopped = run_configs(['combine'], combine, limit, t_start)
        if stopped:
            sys.exit('E4.4 stops: the time limit of the job was reached; no result is written')
        json.dump(out, open(js, 'w', encoding='utf-8'), indent=1)
        lines = [f'E4.4 derived numbers | e44_config.json SHA-256 {h}', 'files read: ' + '; '.join(out['files_read'])]
        lines += [f'{k}: {v}' for k, v in out['status'].items()]
        lines += [fmt_derived(k, v) for k, v in out['derived'].items()]
        lines += [f'{k}: ' + (fmt_abstract(v) if k == 'abstract_A' else str(v)) for k, v in out['sentences'].items()
                  if k != 'table_pre']
        lines += [f'table_pre {i}: {v}' for i, v in out['sentences']['table_pre'].items()]
        open(txt, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
        print('\n'.join(lines))
        sys.exit(0)
    work_root = WORK
    os.makedirs(work_root, exist_ok=True)
    out = dict(config_sha256=h, author_confirmed=a.author_confirmed, part=a.part, job=job['name'], ids=ids, time_limit_s=limit,
               yosys=yv_full, openroadpy_binaries=binaries, python=sys.version.split()[0], pins_digest=pins_digest(cfg), runs=[])
    # regression first: nothing is written if it is not identical; if the time limit of the job comes first, a result file
    # without runs gives the reason (write_stub)
    def regression(_):
        return dict(result=(regress_pre(a.pdk, a.yosys, a.openroad_python, cfg4, cfg41, cfg42, work_root) if a.part == 'pre' else
                            regress_post(a.pdk, a.yosys, a.openroad_python, cfg4, cfg41, cfg43, work_root)))
    reg = run_configs(['regression'], regression, limit, t_start)[0][0]
    if 'result' not in reg:
        write_stub(out, js, txt)
        sys.exit(f'E4.4 stops: the time limit of the job was reached during the regression; {os.path.relpath(js, ROOT)} holds no '
                 f'runs ({STUB_REASON})')
    ok, det = reg['result']
    print(f"regression ({'E4.1' if a.part == 'pre' else 'E4.3'} {det['id']}): {'IDENTICAL' if ok else 'NOT IDENTICAL'} {det}", flush=True)
    if not ok:
        sys.exit('E4.4 stops: the regression is not identical; no result is written')
    out['regression'] = dict(identical=True, **det)
    pre_recs = sel['pre'][0] if a.part == 'post' else {}
    if a.part == 'post':
        out['pre_files_read'] = sel['pre'][1]
        print('pre-layout records: ' + '; '.join(sel['pre'][1]), flush=True)
    confs = {c['id']: c for c in cfg['configs']}

    def one(cid):
        c = confs[cid]
        try:
            if a.part == 'pre':
                r = pre_one(c, a.pdk, a.yosys, a.openroad_python, cfg4, cfg41, work_root)
            else:
                pre = pre_recs.get(cid)
                if not usable(pre):
                    r = dict(id=cid, impl_valid=False, power_valid=False,
                             problems=[NO_PRE + why_not_usable(pre, sel['pre'][3].get(cid))])
                else:
                    r = post_one(c, pre, a.pdk, a.yosys, a.openroad_python, cfg4, cfg41, cfg43, work_root)
        except Exception:
            r = dict(id=cid, impl_valid=False, power_valid=False, problems=['exception: ' + traceback.format_exc()[-800:]])
        r['completed'] = True
        return r

    def on_record(r):
        r['restored'] = restored()
        out['runs'].append(r)
        out['partial'] = True
        json.dump(out, open(js, 'w', encoding='utf-8'), indent=1)
        print(fmt_pre(r) if a.part == 'pre' else fmt_post(r), flush=True)
    _, stopped = run_configs(ids, one, limit, t_start, on_record)
    out['partial'] = False
    out['stopped_at_time_limit'] = stopped
    gp = global_problems(a.part, out['runs'], cfg4, yv_full, binaries)
    out['global_valid'], out['global_problems'] = not gp, gp
    out['implementation_valid'] = {r['id']: bool(r.get('impl_valid')) for r in out['runs']}
    out['power_valid'] = {r['id']: bool(r.get('power_valid')) for r in out['runs']}
    out['valid'] = (out['global_valid'] and not stopped and all(out['implementation_valid'].values()) and
                    all(r.get('restored') for r in out['runs']))
    json.dump(out, open(js, 'w', encoding='utf-8'), indent=1)
    head = f"E4.4 {a.part}-layout, job {job['name']} | e44_config.json SHA-256 {h} | " + (cfg41['qualifiers'] if a.part == 'pre' else cfg43['qualifiers'])
    lines = [head, f"regression: identical ({det['id']})", 'global checks: ' + ('passed' if not gp else 'FAILED: ' + '; '.join(gp)),
             'implementation valid: ' + ', '.join(f'{k} {v}' for k, v in out['implementation_valid'].items()) +
             ' | power valid: ' + ', '.join(f'{k} {v}' for k, v in out['power_valid'].items())]
    if stopped:
        lines.append(f'the job reached its time limit ({limit} s): ' + ', '.join(r['id'] for r in out['runs'] if not r.get('completed')) +
                     ' not completed')
    lines += [fmt_pre(r) if a.part == 'pre' else fmt_post(r) for r in out['runs']]
    open(txt, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    sys.exit(0 if out['valid'] else 1)


if __name__ == '__main__':
    main()
