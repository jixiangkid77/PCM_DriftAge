"""Run one experiment script and save its full output to logs/<script>[_tag].log with a runstamp header.

Usage (inside the conda env or on Colab):
    python run_step.py e0_4_realistic_probe.py
    python run_step.py e1_2_g0_simulation.py --dataset cifar100
The BLAS thread count is pinned to 1 (OPENBLAS/OMP/MKL_NUM_THREADS) so that the numbers are reproducible.
Options for this driver itself (put them before the script name):  --tag NAME   --threads N
"""
import os, sys, subprocess, time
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
for name in ('numpy', 'matplotlib', 'torch', 'torchvision', 'aihwkit'):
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
env_line = subprocess.run([sys.executable, '-c', VERSIONS], capture_output=True, text=True, env=env).stdout.strip()
start = time.time()
started = datetime.now(JST).strftime('%Y-%m-%d %H:%M:%S')
res = subprocess.run([sys.executable, os.path.join(HERE, script)] + script_args, capture_output=True,
                     text=True, env=env, cwd=HERE, encoding='utf-8', errors='replace')
header = (f"# runstamp: {datetime.now(JST).strftime('%Y-%m-%d %H:%M:%S')} JST (started {started})\n"
          f"# env: {env_line}\n"
          f"# script: {script} {' '.join(script_args)}\n"
          f"# threads: OPENBLAS/OMP/MKL_NUM_THREADS={threads}\n\n")
footer = f"\n# exit status: {res.returncode} | wall time: {time.time() - start:.0f} s\n"
text = header + res.stdout + (('\n# stderr:\n' + res.stderr) if res.stderr.strip() else '') + footer
log = os.path.join(LOGS, os.path.splitext(os.path.basename(script))[0] + tag + '.log')
with open(log, 'w', encoding='utf-8') as f:
    f.write(text)
print(text)
print('log written to', log)
sys.exit(res.returncode)
