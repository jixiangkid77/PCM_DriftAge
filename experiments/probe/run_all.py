"""Run the complete E0.1 + E0.2 pipeline and write one log per step to ./logs/ with a runstamp header.

Usage (Windows or Linux, inside the conda env):  python run_all.py
Exact reproduction of the logged numbers needs single-thread BLAS; this driver pins the thread
count per step through environment variables (the alternative embedding is deliberately trained
with 2 threads to obtain a second, independently converged embedding for the robustness check).
"""
import os, sys, subprocess, time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, 'logs')
os.makedirs(LOGS, exist_ok=True)
JST = timezone(timedelta(hours=9))

STEPS = [  # (script, args, BLAS threads, log tag)
    ('e0_1_analytic_check.py',      [],                              1, ''),
    ('e0_1_two_column_example.py',  [],                              1, ''),
    ('e0_2_get_omniglot.py',        [],                              1, ''),
    ('e0_2_prep_omniglot.py',       [],                              1, ''),
    ('e0_2_train_embedding.py',     [],                              1, ''),
    ('e0_2_drift_age_probe.py',     [],                              1, ''),
    ('e0_2_train_embedding.py',     ['embed_mlp_alt_2threads.npz'],  2, '_alt_2threads'),
    ('e0_2_drift_age_probe.py',     ['embed_mlp_alt_2threads.npz'],  1, '_alt_embedding'),
    ('e0_2_summarize_logs.py',      [],                              1, ''),
]

def versions():
    code = ("import sys, numpy, sklearn, PIL; print('python', sys.version.split()[0], '| numpy', numpy.__version__,"
            " '| scikit-learn', sklearn.__version__, '| Pillow', PIL.__version__)")
    return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True).stdout.strip()

ENV_LINE = versions()
for script, args, threads, tag in STEPS:
    env = dict(os.environ)
    for k in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
        env[k] = str(threads)
    start = time.time()
    res = subprocess.run([sys.executable, os.path.join(HERE, script)] + args,
                         capture_output=True, text=True, env=env, cwd=HERE)
    header = (f"# runstamp: {datetime.now(JST).strftime('%Y-%m-%d %H:%M:%S')} JST\n"
              f"# env: {ENV_LINE}\n"
              f"# script: {script} {' '.join(args)}\n"
              f"# threads: OPENBLAS/OMP/MKL_NUM_THREADS={threads}\n\n")
    footer = f"\n# exit status: {res.returncode} | wall time: {time.time() - start:.0f} s\n"
    text = header + res.stdout + (('\n# stderr:\n' + res.stderr) if res.stderr.strip() else '') + footer
    log = os.path.join(LOGS, script.replace('.py', '') + tag + '.log')
    with open(log, 'w', encoding='utf-8') as f:
        f.write(text)
    print(text)
    if res.returncode != 0:
        sys.exit(f'step failed: {script} {args}')
print('all steps finished; logs in', LOGS)
