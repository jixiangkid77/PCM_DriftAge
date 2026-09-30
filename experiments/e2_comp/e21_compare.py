"""E2.1: compare two E2 runs of the same setting (e.g. Windows/MKL and Linux/OpenBLAS).

Usage:
  python e21_compare.py DECISION_A.json DECISION_B.json [LOG_A LOG_B]
Prints: verdicts equal or not; how many numbers of the decision json differ and by how much (full precision);
log body lines that differ after removing run times and the E1 results folder name.
"""
import json
import math
import re
import sys


def walk(a, b, path, st):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                st['other'].append(f'{path}/{k}: key only in one file')
            else:
                walk(a[k], b[k], f'{path}/{k}', st)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            st['other'].append(f'{path}: list lengths {len(a)} / {len(b)}')
        for i, (x, y) in enumerate(zip(a, b)):
            walk(x, y, f'{path}[{i}]', st)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        st['n'] += 1
        if not (a == b or (isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b))):
            st['diff'] += 1
            if abs(a - b) > st['max']:
                st['max'], st['where'] = abs(a - b), path
    elif a != b:
        st['other'].append(f'{path}: {str(a)[:60]} / {str(b)[:60]}')


TIMING = [re.compile(r'^  seed \d+: done \(\d+ s\)$'), re.compile(r'^  R2 gain ratios: \d+ of \d+ device seeds \(\d+ s\)$')]


def body(path):
    lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
    s = next(i for i, l in enumerate(lines) if l.startswith('# threads')) + 1
    e = next(i for i, l in enumerate(lines) if l.startswith('# finished'))
    out = []
    for l in lines[s:e]:
        if any(p.match(l) for p in TIMING):
            continue
        l = re.sub(r'simulated in \d+ s', 'simulated in N s', l)
        l = re.sub(r'from (\d+) device seeds in \d+ s', r'from \1 device seeds in N s', l)
        l = re.sub(r'\((results|results_pc):', '(E1 results folder:', l)
        out.append(l)
    while out and not out[-1].strip():
        out.pop()
    return out


def main():
    ja, jb = (json.load(open(p, encoding='utf-8')) for p in sys.argv[1:3])
    print('verdict summary equal:', ja.get('verdict_summary') == jb.get('verdict_summary'))
    st = dict(n=0, diff=0, max=0.0, where=None, other=[])
    walk(ja, jb, '', st)
    print(f"numbers compared {st['n']} | differing {st['diff']} | largest difference {st['max']:.3g} at {st['where']}")
    for o in st['other'][:20]:
        print('  non-numeric difference:', o)
    if len(sys.argv) >= 5:
        ba, bb = body(sys.argv[3]), body(sys.argv[4])
        d = [(i, x, y) for i, (x, y) in enumerate(zip(ba, bb)) if x != y]
        print(f'log body lines {len(ba)} / {len(bb)} | differing lines {len(d)}')
        for i, x, y in d[:20]:
            print(f'  line {i}:\n    A: {x}\n    B: {y}')


if __name__ == '__main__':
    main()
