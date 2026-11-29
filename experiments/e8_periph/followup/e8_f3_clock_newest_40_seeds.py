"""Follow-up to E3.6 (exploratory, not part of any frozen plan): at drift_scale 0.05 the clock policy was 1.52 pp
below its control in the newest session on seeds 10-19. I repeat that cell on 40 fresh device seeds (100-139) to
see whether the difference is systematic. CIFAR-100, CL2N + PCMLike, engine of E3.6 unchanged."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..')))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens')))
E1 = os.path.normpath(os.path.join(HERE, '..', '..', 'e1_fscil', 'features'))
E3 = os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens'))
import json
import numpy as np
import e3_sim as e3s, e33_sim as e33s, e36_sim as e36s
from scipy import stats
cfg = json.load(open(os.path.join(E3, 'e36_config.json'))); C = cfg['common']
feat = np.load(os.path.join(E1, 'features_cifar100_cec.npz'))
task = e33s.build_task_general(feat, 'CL2N', 60, 5)
dts = [float(x) for x in C['eval_offsets_s']]; j = dts.index(float(C['decision_offset_s']))
wt = [d * 86400.0 for d in cfg['runs']['T']['write_days']]
POL = ['S2', 'S2r1.2_p0', 'Hs']
model = e3s.make_model('PCMLike', C['device_params']['PCMLike'], drift_scale=0.05)
r = e36s.simulate_last36(task, model, list(range(100, 140)), wt, dts, POL)
new = r['acc_sess'][:, 0, :, j, -1] * 100
for p in (0, 1):
    for lo, hi, lab in ((0, 10, 'seeds 100-109'), (10, 20, '110-119'), (20, 30, '120-129'), (30, 40, '130-139'), (0, 40, 'all 40')):
        d = new[lo:hi, p] - new[lo:hi, 2]; h = stats.t.ppf(0.975, len(d) - 1) * d.std(ddof=1) / np.sqrt(len(d))
        print('%-10s - Hs newest at 1 h, %-13s %+.2f [%+.2f, %+.2f]  sd %.2f' % (POL[p], lab, d.mean(), d.mean() - h, d.mean() + h, d.std(ddof=1)))
