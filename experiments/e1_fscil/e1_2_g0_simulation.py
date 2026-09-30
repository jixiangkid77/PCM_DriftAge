"""E1.2 (stage 2, CPU, NumPy only): the pre-registered G0 simulation on the real FSCIL benchmark.

Usage (PC: conda env pcm_sim; or a Colab cell):
    python run_step.py --tag cifar100 e1_2_g0_simulation.py --dataset cifar100
Inputs : features/features_<dataset>_cec.npz  (from E1.1)
         e1_config.json                        (frozen settings; its SHA-256 is printed)
Outputs (folder results/, or --results_dir):
         results/E1_G0_decision_<dataset>.txt / .json          (primary dataset only)
         results/e1_2_<dataset>_<repr>_<model>.npz               every metric per seed/policy/session/time
         results/e1_2_<dataset>_<repr>_<model>_summary.csv       mean and standard error per cell
         results/e1_2_<dataset>_<repr>_<model>_E1-{A,B,C,D}*.png  the four core figures
The primary setting (CIFAR-100, CL2N, PCMLikeNoiseModel) runs first and its G0 verdict is written before
any secondary setting is computed. Secondary settings never change the verdict.
"""
import argparse, hashlib, json, os, time
import numpy as np
import pcm_model as pm
import fscil_sim as fs

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = fs.DAY


def load_config():
    with open(os.path.join(HERE, 'e1_config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    canon = json.dumps(cfg, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return cfg, hashlib.sha256(canon).hexdigest()


def l2n(F):
    return F / (np.linalg.norm(F, axis=-1, keepdims=True) + 1e-12)


def build_task(feat, representation):
    Fb, yb = feat['train_base_feats'].astype(np.float64), feat['train_base_labels']
    Fs, ys = feat['session_feats'].astype(np.float64), feat['session_labels']
    Ft, yt = feat['test_feats'].astype(np.float64), feat['test_labels']
    n_sess = Fs.shape[0]
    if representation == 'CL2N':
        mu = Fb.mean(0)
        def tf(F): return l2n(F - mu)
        def cls_vec(F): return l2n(tf(F).mean(0))
    elif representation == 'L2':
        def tf(F): return l2n(F)
        def cls_vec(F): return l2n(F.mean(0))
    else:
        raise ValueError(representation)
    P = [cls_vec(Fb[yb == c]) for c in range(60)]
    for k in range(n_sess):
        classes = list(range(60 + 5 * k, 65 + 5 * k))
        assert sorted(set(ys[k].tolist())) == classes, f'session {k + 1} classes {sorted(set(ys[k].tolist()))}'
        P += [cls_vec(Fs[k][ys[k] == c]) for c in classes]
    sess = np.array([0] * 60 + [k for k in range(1, n_sess + 1) for _ in range(5)])
    assert set(yt.tolist()) <= set(range(len(P)))
    return dict(P=np.array(P), sess=sess, Q=tf(Ft), L=yt.astype(np.int64))


def make_device_model(name, params):
    if name == 'PCMLike':
        return pm.PCMLikeModel(**params)
    if name == 'Hermes':
        return pm.HermesModel(**params)
    raise ValueError(name)


def g0_decision(res, cfg, dts, inputs_ok=True):
    P, rule = cfg['primary'], cfg['g0_rule']
    k, j = P['decision_point']['session'], dts.index(float(P['decision_point']['offset_s']))
    iH, iS1 = fs.POLICIES.index('H'), fs.POLICIES.index('S1')
    d = (res['acc_base'][:, iH, k, j] - res['acc_base'][:, iS1, k, j]) * 100
    c = (res['capture'][:, iS1, k, j] - res['capture'][:, iH, k, j]) * 100
    n = len(d)
    # rounded so that a difference of exactly 2.0 or 1.0 pp is not lost to floating-point error
    delta, se = round(float(d.mean()), 9), round(float(d.std(ddof=1) / np.sqrt(n)), 9)
    cd, cse = round(float(c.mean()), 9), round(float(c.std(ddof=1) / np.sqrt(n)), 9)
    mism = int(res['s0_s1_pred_mismatch'].sum())
    T, m = rule['thresholds_pp'], rule['se_multiplier']
    if not inputs_ok:
        verdict = 'INVALID-INPUT'
    elif mism > 0:
        verdict = 'INVALID'
    elif delta >= T['pass'] and delta > m * se:
        verdict = 'PASS' if cd > m * cse else 'HOLD'
    elif (T['gray_low'] <= delta < T['pass'] and delta > m * se) or delta >= T['pass']:
        verdict = 'GRAY'
    else:
        verdict = 'STOP'
    return dict(verdict=verdict, verdict_rule=rule[verdict.lower().replace('-', '_')], delta_pp=delta, se_pp=se,
                capture_diff_pp=cd, capture_se_pp=cse, s0_s1_mismatches=mism, n_seeds=n,
                per_seed_delta_pp=[round(float(x), 3) for x in d],
                acc_H=[round(float(x) * 100, 3) for x in res['acc_base'][:, iH, k, j]],
                acc_S1=[round(float(x) * 100, 3) for x in res['acc_base'][:, iS1, k, j]],
                capture_S1=[round(float(x) * 100, 3) for x in res['capture'][:, iS1, k, j]],
                capture_H=[round(float(x) * 100, 3) for x in res['capture'][:, iH, k, j]])


def bootstrap_context(res, n_boot=2000, seed=12345):
    """95 % intervals of delta (H - S1, base classes) when the TEST DATA are resampled: images, or whole classes.
    Context only; not part of the G0 rule (whose SE covers device randomness only)."""
    lab = res['margin_labels'][0]
    base = np.where(lab == 0)[0]
    okH = res['margin_H'][:, base] > 0                     # (seeds, n_base_queries): correct = positive margin
    okS = res['margin_S1'][:, base] > 0
    diff_q = (okH.astype(float) - okS.astype(float)).mean(0)           # averaged over seeds, per query
    r = np.random.default_rng(seed)
    img = np.array([diff_q[r.integers(0, len(diff_q), len(diff_q))].mean() for _ in range(n_boot)]) * 100
    q_cls = res['margin_classes'][0][base]
    classes = np.unique(q_cls)
    per_cls = np.array([diff_q[q_cls == c].mean() for c in classes])
    cls = np.array([per_cls[r.integers(0, len(classes), len(classes))].mean() for _ in range(n_boot)]) * 100
    return dict(delta_from_margins_pp=float(diff_q.mean() * 100),
                ci95_images_pp=[float(np.percentile(img, 2.5)), float(np.percentile(img, 97.5))],
                ci95_classes_pp=[float(np.percentile(cls, 2.5)), float(np.percentile(cls, 97.5))])


def check_inputs(fpath, fhash, dataset):
    """E1.1 manifest must exist, match the features and report every sanity check as passed."""
    mpath = os.path.join(os.path.dirname(fpath), f'e1_1_manifest_{dataset}.json')
    if not os.path.exists(mpath):
        return False, 'E1.1 manifest not found next to the features'
    with open(mpath, encoding='utf-8') as f:
        man = json.load(f)
    sc = man.get('sanity_checks', {})
    problems = []
    if man.get('features_sha256_of_arrays') != fhash:
        problems.append('features do not match the manifest hash')
    for key in ('base_set_equals_session_1_list', 'session_classes_as_expected'):
        if sc.get(key) is not True:
            problems.append(key + ' is not true')
    if dataset == 'cifar100' and man.get('data_md5_matches_official') is not True:
        problems.append('CIFAR-100 files are not the official release (md5)')
    acc = sc.get('software_acc_class_mean_cosine_per_session') or [0.0]
    if acc[0] < 60.0:
        problems.append(f'software accuracy on the 60 base classes is {acc[0]} % (< 60 %): backbone not loaded correctly?')
    info = (f'E1.1 manifest: checkpoint {man.get("ckpt")} (SHA-256 {str(man.get("ckpt_sha256", ""))[:16]}...), '
            f'software accuracy per session (L2, no PCM): {sc.get("software_acc_class_mean_cosine_per_session")}, '
            f'base-test accuracy with the checkpoint classifier: {sc.get("base_test_acc_with_ckpt_fc")}')
    return (not problems), info + (' | PROBLEMS: ' + '; '.join(problems) if problems else ' | all input checks passed')


def fmt(v):
    v = np.asarray(v) * 100
    return f'{np.nanmean(v):5.1f}±{np.nanstd(v, ddof=1) / np.sqrt(len(v)):3.1f}'


def print_tables(res, names, K):
    print(f'{"after last write":>16} | {"policy":<4} | {"base acc":>9} | {"novel acc":>9} | {"all acc":>9} | {"base->newest":>12} | {"old->newest":>11}')
    for j, name in enumerate(names):
        for p in fs.POLICIES:
            pi = fs.POLICIES.index(p)
            print(f'{name:>16} | {p:<4} | {fmt(res["acc_base"][:, pi, K, j]):>9} | {fmt(res["acc_novel"][:, pi, K, j]):>9} | '
                  f'{fmt(res["acc_all"][:, pi, K, j]):>9} | {fmt(res["capture"][:, pi, K, j]):>12} | {fmt(res["old_to_new"][:, pi, K, j]):>11}')
    j1h = names.index('1 h')
    print('\nsawtooth, base-class accuracy 1 h after each write (session 0 = base only):')
    print('  session  ' + ' '.join(f'{k:>10d}' for k in range(K + 1)))
    for p in ('H', 'S1', 'S2', 'S3'):
        pi = fs.POLICIES.index(p)
        print(f'  {p:<7}  ' + ' '.join(f'{fmt(res["acc_base"][:, pi, k, j1h]):>10}' for k in range(K + 1)))


def save_summary_csv(res, names, K, path):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('session,offset,policy,metric,mean_pct,se_pct,n_seeds\n')
        for m in fs.METRICS:
            for pi, p in enumerate(fs.POLICIES):
                for k in range(K + 1):
                    for j, name in enumerate(names):
                        v = res[m][:, pi, k, j] * 100
                        if np.all(np.isnan(v)):
                            continue
                        f.write(f'{k},{name},{p},{m},{np.nanmean(v):.4f},{np.nanstd(v, ddof=1) / np.sqrt(len(v)):.4f},{len(v)}\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dataset', default='cifar100', choices=['cifar100', 'mini_imagenet'])
    ap.add_argument('--features', default=None)
    ap.add_argument('--no_figures', action='store_true')
    ap.add_argument('--results_dir', default='results', help='output folder, relative to this script (e.g. results_pc)')
    args = ap.parse_args()
    cfg, cfg_hash = load_config()
    P = cfg['primary']
    print(f'e1_config.json: {cfg["name"]} {cfg["version"]} | SHA-256 (canonical) {cfg_hash}')
    fpath = args.features or os.path.join(HERE, 'features', f'features_{args.dataset}_cec.npz')
    if not os.path.exists(fpath):
        raise SystemExit(f'features not found: {fpath} (run E1.1 first)')
    feat = np.load(fpath)
    fh = hashlib.sha256()
    for k in sorted(feat.files):
        fh.update(np.ascontiguousarray(feat[k]).tobytes())
    print(f'features: {os.path.basename(fpath)} | SHA-256 of arrays {fh.hexdigest()} | '
          f'base train {feat["train_base_feats"].shape}, sessions {feat["session_feats"].shape}, test {feat["test_feats"].shape}')
    inputs_ok, info = check_inputs(fpath, fh.hexdigest(), args.dataset)
    print(info)
    write_times = [d * DAY for d in P['write_days']]
    dts = [float(x) for x in P['eval_offsets_s']]
    names = P['eval_offset_names']
    K = len(write_times) - 1
    k_dec, j_dec = P['decision_point']['session'], dts.index(float(P['decision_point']['offset_s']))
    seeds = P['seeds']
    os.makedirs(os.path.join(HERE, args.results_dir), exist_ok=True)
    settings = [(P['representation'], P['device_model'], P['device_params'])]      # primary first, from the config
    for rep, mname, params in (('CL2N', 'PCMLike', P['device_params']), ('L2', 'PCMLike', P['device_params']),
                               ('CL2N', 'Hermes', {}), ('L2', 'Hermes', {})):
        if (rep, mname) != (P['representation'], P['device_model']):
            settings.append((rep, mname, params))
    is_primary_dataset = args.dataset == P['dataset']
    for si, (rep, mname, params) in enumerate(settings):
        primary = is_primary_dataset and si == 0
        model = make_device_model(mname, params)
        task = build_task(feat, rep)
        role = 'PRIMARY (G0)' if primary else 'secondary (not used for G0)'
        print(f'\n=== {role} | {args.dataset} | {rep} | {model.describe()} | {len(seeds)} seeds ===')
        t0 = time.time()
        res = fs.simulate(lambda s: task, model, seeds, write_times, dts, primary=(k_dec, j_dec), keep_margins=True,
                          log=lambda *a: None)
        n_novel_w = int((task['sess'] > 0).sum() * task['P'].shape[1])
        nd = res['acc_nodrift'][0, K]
        print(f'simulated in {time.time() - t0:.0f} s | clipped weights: {int(res["n_clipped"][0])} of {n_novel_w} novel weights | '
              f'software accuracy without PCM, all 100 classes: base {nd[0] * 100:.2f} novel {nd[1] * 100:.2f} all {nd[2] * 100:.2f} | '
              f'S0/S1 prediction mismatches: {int(res["s0_s1_pred_mismatch"].sum())}')
        tag = f'{args.dataset}_{rep}_{mname}'
        if primary:
            dec = g0_decision(res, cfg, dts, inputs_ok)
            dec['input_checks'] = info
            dec['context_only_bootstrap'] = bootstrap_context(res)
            dec.update(config_sha256=cfg_hash, features_sha256=fh.hexdigest(), setting=tag,
                       decision_point=f'{names[j_dec]} after write {k_dec + 1} (day {P["write_days"][k_dec]})',
                       device_model=model.describe())
            txt = ('G0 DECISION (pre-registered rule in e1_config.json)\n'
                   f'  setting        : {args.dataset} | {rep} | {model.describe()} | {dec["n_seeds"]} device seeds\n'
                   f'  decision point : {dec["decision_point"]}\n'
                   f'  base accuracy  : H {np.mean(dec["acc_H"]):.2f} %  S1 {np.mean(dec["acc_S1"]):.2f} %\n'
                   f'  delta H - S1   : {dec["delta_pp"]:+.2f} pp  (SE {dec["se_pp"]:.2f}, 2 x SE {2 * dec["se_pp"]:.2f}); per seed {dec["per_seed_delta_pp"]}\n'
                   f'  base -> newest : S1 {np.mean(dec["capture_S1"]):.2f} %  H {np.mean(dec["capture_H"]):.2f} %  '
                   f'diff {dec["capture_diff_pp"]:+.2f} pp (SE {dec["capture_se_pp"]:.2f})\n'
                   f'  S0/S1 prediction mismatches (whole run): {dec["s0_s1_mismatches"]}\n'
                   f'  input checks   : {"passed" if inputs_ok else "FAILED - " + info}\n'
                   f'  VERDICT        : {dec["verdict"]}  -> {dec["verdict_rule"]}\n'
                   f'  context only (not part of the rule): 95 % interval of delta when the test data are resampled: '
                   f'images {dec["context_only_bootstrap"]["ci95_images_pp"][0]:+.2f} to {dec["context_only_bootstrap"]["ci95_images_pp"][1]:+.2f} pp, '
                   f'classes {dec["context_only_bootstrap"]["ci95_classes_pp"][0]:+.2f} to {dec["context_only_bootstrap"]["ci95_classes_pp"][1]:+.2f} pp\n'
                   f'  config SHA-256 : {cfg_hash}\n')
            print('\n' + txt)
            with open(os.path.join(HERE, args.results_dir, f'E1_G0_decision_{args.dataset}.txt'), 'w', encoding='utf-8') as f:
                f.write(txt)
            with open(os.path.join(HERE, args.results_dir, f'E1_G0_decision_{args.dataset}.json'), 'w', encoding='utf-8') as f:
                json.dump(dec, f, indent=2, ensure_ascii=False)
        print_tables(res, names, K)
        predmat = res['predmat_S1'].mean(0) * 100
        print(f'\nS1 at the decision point: row = true session of the query, column = session of the predicted class (%):')
        print('       ' + ' '.join(f'{b:>6d}' for b in range(K + 1)))
        for a in range(K + 1):
            print(f'  {a:>3}  ' + ' '.join(f'{predmat[a, b]:6.1f}' for b in range(K + 1)))
        meta = dict(dataset=args.dataset, representation=rep, device_model=mname, device_params=params,
                    device_describe=model.describe(), write_days=P['write_days'], dts=dts, dt_names=names,
                    seeds=seeds, policies=fs.POLICIES, metrics=fs.METRICS, config_sha256=cfg_hash,
                    features_path=os.path.relpath(fpath, HERE), features_sha256=fh.hexdigest(), primary=primary,
                    decision_name=f'{names[j_dec]} after write {k_dec + 1}',
                    title=f'{args.dataset}, {rep}, {model.name}, {len(seeds)} seeds')
        base = os.path.join(HERE, args.results_dir, f'e1_2_{tag}')
        np.savez_compressed(base + '.npz', meta_json=json.dumps(meta), **res)
        save_summary_csv(res, names, K, base + '_summary.csv')
        if not args.no_figures:
            import e1_2_figures
            paths = e1_2_figures.make_all(res, meta, task, model, base)
            print('figures:', ', '.join(os.path.basename(p) for p in paths.values()))
    print('\nE1.2 finished.')


if __name__ == '__main__':
    main()
