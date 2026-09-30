"""Run one experiment script, show its output while it runs, and save everything to logs/<script>[_tag].log.

Usage (conda env pcm_sim on the PC, or a Colab cell), from this folder:
    python run_step.py --tag cifar100 e2_simulation.py --dataset cifar100
    python run_step.py e2_selftest.py
Driver options (before the script name):  --tag NAME   --threads N
The BLAS thread count is pinned (default 1: OPENBLAS/OMP/MKL_NUM_THREADS) so that the numbers are reproducible.
The log starts with a runstamp header (JST, versions, threads) and ends with '# exit status: <code> | wall time'.
Difference to the E1 driver: output is streamed line by line (E1's run_step.py printed everything at the end).
"""
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, 'logs')
JST = timezone(timedelta(hours=9))

args = sys.argv[1:]
tag, threads = '', 1
while args and args[0].startswith('--'):
    if args[0] == '--tag':
        tag = '_' + args[1]; args = args[2:]
    elif args[0] == '--threads':
        threads = int(args[1]); args = args[2:]
    else:
        sys.exit('unknown driver option ' + args[0])
if not args:
    sys.exit(__doc__)
script, script_args = args[0], args[1:]
os.makedirs(LOGS, exist_ok=True)

VERSIONS = r'''
import sys, platform
out = ['python ' + sys.version.split()[0], platform.system() + ' ' + platform.machine()]
for name in ('numpy', 'matplotlib', 'torch', 'torchvision'):
    try:
        mod = __import__(name); out.append(name + ' ' + mod.__version__)
    except Exception:
        pass
try:
    import numpy
    cfg = numpy.show_config(mode='dicts')['Build Dependencies']['blas']
    out.append('BLAS ' + str(cfg.get('name')) + ' ' + str(cfg.get('version')))
except Exception:
    pass
print(' | '.join(out))
'''
env = dict(os.environ)
for k in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
    env[k] = str(threads)
env['PYTHONIOENCODING'] = 'utf-8'
env['PYTHONUNBUFFERED'] = '1'
env_line = subprocess.run([sys.executable, '-c', VERSIONS], capture_output=True, text=True, env=env).stdout.strip()
log_path = os.path.join(LOGS, os.path.splitext(os.path.basename(script))[0] + tag + '.log')
start = time.time()
started = datetime.now(JST).strftime('%Y-%m-%d %H:%M:%S')
header = (f'# started: {started} JST\n'
          f'# env: {env_line}\n'
          f"# script: {script} {' '.join(script_args)}\n"
          f'# threads: OPENBLAS/OMP/MKL_NUM_THREADS={threads}\n\n')
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
with open(log_path, 'w', encoding='utf-8') as log:
    log.write(header); log.flush()
    print(header, end='', flush=True)
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, script)] + script_args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env, cwd=HERE, text=True, encoding='utf-8', errors='replace',
                            bufsize=1)
    for line in proc.stdout:
        log.write(line); log.flush()
        print(line, end='', flush=True)
    code = proc.wait()
    footer = (f"\n# finished: {datetime.now(JST).strftime('%Y-%m-%d %H:%M:%S')} JST\n"
              f'# exit status: {code} | wall time: {time.time() - start:.0f} s\n')
    log.write(footer)
    print(footer, end='', flush=True)
print('log written to', log_path, flush=True)
sys.exit(code)
