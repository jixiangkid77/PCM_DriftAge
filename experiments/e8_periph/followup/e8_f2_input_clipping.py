"""Follow-up to E8 (exploratory, after the run): converter B raised the newest-session accuracy on miniImageNet.
I check whether the input clipping of that converter alone does this, with ideal weights (no device, no drift)."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..')))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens')))
E1 = os.path.normpath(os.path.join(HERE, '..', '..', 'e1_fscil', 'features'))
E3 = os.path.normpath(os.path.join(HERE, '..', '..', 'e3_sens'))
import numpy as np
import e3_sim as e3s, e33_sim as e33s, e8_simulation as e8m
for ds in ('cifar100', 'mini_imagenet'):
    feat = np.load(os.path.join(E1, 'features_%s_cec.npz' % ds))
    t = e33s.build_task_general(feat, 'CL2N', 60, 5)
    P, sess, Q, L = t['P'], t['sess'], t['Q'], t['L']
    r = e8m.input_range(feat, 'CL2N'); K = sess.max(); qs = sess[L]
    Qc = np.clip(Q, -r, r)
    print(ds, 'in_range %.4f | share of input elements clipped %.4f | share of queries with at least one %.3f | norm kept (median) %.3f' % (
        r, (np.abs(Q) > r).mean(), (np.abs(Q) > r).any(1).mean(), np.median(np.linalg.norm(Qc, axis=1) / np.linalg.norm(Q, axis=1))))
    for name, X in (('no clipping', Q), ('inputs clipped', Qc)):
        ok = (X @ P.T).argmax(1) == L
        print('   software, %-14s all %.2f base %.2f novel %.2f newest %.2f' % (name, ok.mean() * 100, ok[qs == 0].mean() * 100, ok[qs >= 1].mean() * 100, ok[qs == K].mean() * 100))
