"""E9.1 (data preparation, run once on Google Colab): features of ALL training images of the 40 novel classes.

Why: in E1 to E5 the five support images of every novel class are the fixed ones of the standard FSCIL index
lists, so the only random element there is the device. For the sampling-variability experiment (E9) I need to
redraw the support images, which requires the features of every training image of the novel classes
(classes 60 to 99, 500 images each). Nothing else changes: the same frozen CEC encoders, checkpoints,
preprocessing and class order as E1.1. The encoder, the checkpoint loader and the data readers are imported
unchanged from ../e1_fscil/e1_1_extract_features.py.

This script only extracts features. No drift simulation is run here, and no number of the paper depends on it.

Regression check (done before the new file is accepted): the standard 5-shot images are a subset of what is
extracted here, so their features are compared with the published ones in
../e1_fscil/features/features_<dataset>_cec.npz. The index and the labels must match exactly; the features must
agree within FEATURE_TOL (the published file came from another GPU and library version, so bitwise equality is
reported but not required).

Usage (Colab; see e9_1_colab.ipynb):
    python run_step.py --tag cifar100 --threads 2 e9_1_extract_novel_train.py --dataset cifar100 \
        --ckpt <.pth> --data_root /content/data
Outputs (in features/):
    features_<dataset>_cec_novel_train.npz   novel_train_feats (20000, D) float32, novel_train_labels (20000,),
                                             novel_train_index (20000,): position in the training split, the
                                             same convention as session_index of the E1.1 file
    e9_1_manifest_<dataset>.json             checksums, versions, checks (also printed)
"""
import argparse, hashlib, json, os, platform, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E1_DIR = os.path.normpath(os.path.join(HERE, '..', 'e1_fscil'))
if E1_DIR not in sys.path:
    sys.path.insert(0, E1_DIR)
import torch                                   # noqa: E402
import torch.nn.functional as F                # noqa: E402
import torchvision                             # noqa: E402
import e1_1_extract_features as e11            # noqa: E402  E1.1: encoders, checkpoint loader, data readers

N_BASE, N_CLASSES, N_SESS, WAY, SHOT = 60, 100, 8, 5, 5
N_PER_CLASS = 500                    # training images per class in both benchmarks
FEATURE_TOL = 1e-3                   # largest allowed |difference| to the published 5-shot features
MEAN_COS_MIN = 0.999999              # smallest allowed cosine between recomputed and published class means
CIFAR_MD5 = {'train': '16019d7e3df5f24257cddd939b257f8d', 'test': 'f0ef6b0ae62326f3e7ffdfab6717acfc'}


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--dataset', choices=['cifar100', 'mini_imagenet'], required=True)
    p.add_argument('--ckpt', required=True)
    p.add_argument('--data_root', default='/content/data')
    p.add_argument('--out_dir', default=os.path.join(HERE, 'features'))
    p.add_argument('--batch', type=int, default=500)
    p.add_argument('--device', default='auto')
    return p.parse_args(argv)


def main():
    args = parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    t_start = time.time()
    device = torch.device('cuda' if (args.device == 'auto' and torch.cuda.is_available()) else
                          (args.device if args.device != 'auto' else 'cpu'))
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False

    # ------------------------------------------------------------------ encoder (same loading rules as E1.1)
    enc, D = e11.build_encoder(args.dataset)
    sd = e11.load_ckpt(args.ckpt)
    enc_sd = {k[8:]: v for k, v in sd.items() if k.startswith('encoder.')}
    missing, unexpected = enc.load_state_dict(enc_sd, strict=False)
    missing = [k for k in missing if not k.endswith('num_batches_tracked')]
    if missing or unexpected:
        sys.exit(f'checkpoint does not match the CEC encoder: missing {missing[:5]} unexpected {unexpected[:5]}')
    enc = enc.to(device).eval()
    print(f'encoder loaded: {len(enc_sd)} tensors, feature size {D}, device {device}'
          + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    @torch.no_grad()
    def encode(batches):
        out = []
        for xb in batches:
            out.append(F.adaptive_avg_pool2d(enc(xb.to(device)), 1).flatten(1).float().cpu())
        return torch.cat(out).numpy().astype(np.float32)

    pub_path = os.path.join(E1_DIR, 'features', f'features_{args.dataset}_cec.npz')
    pub = np.load(pub_path)
    manifest = {'dataset': args.dataset, 'ckpt': os.path.basename(args.ckpt),
                'ckpt_sha256': e11.sha256_file(args.ckpt),
                'published_features_file': os.path.basename(pub_path),
                'published_features_sha256': e11.sha256_file(pub_path),
                'e1_1_script_sha256': e11.sha256_file(os.path.join(E1_DIR, 'e1_1_extract_features.py')),
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'numpy': np.__version__,
                             'platform': platform.platform(),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'}}

    novel = range(N_BASE, N_CLASSES)
    if args.dataset == 'cifar100':
        Xtr, ytr, _, _, md5 = e11.cifar_arrays(args.data_root)
        manifest['data_md5'] = md5
        manifest['data_md5_matches_official'] = all(md5[k] == v for k, v in CIFAR_MD5.items())
        idx = e11.class_major(ytr, novel)

        def batches():
            for i in range(0, len(idx), args.batch):
                yield e11.cifar_tensor(Xtr[idx[i:i + args.batch]])
    else:
        from PIL import Image
        import torchvision.transforms as T
        root = os.path.join(args.data_root, 'miniimagenet')
        tf = T.Compose([T.Resize([92, 92]), T.CenterCrop(84), T.ToTensor(),
                        T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])])
        csv = os.path.join(root, 'split', 'train.csv')
        with open(csv, encoding='utf-8') as f:
            rows = [ln.strip().split(',') for ln in f.readlines()[1:] if ln.strip()]
        wnids, lab = [], []
        for _, w in rows:                      # label = order of first appearance, as in E1.1 and in CEC
            if w not in wnids:
                wnids.append(w)
            lab.append(wnids.index(w))
        names, ytr = [r[0] for r in rows], np.array(lab)
        manifest['data_md5'] = {'split/train.csv': e11.md5_file(csv)}
        idx = e11.class_major(ytr, novel)

        def batches():
            for i in range(0, len(idx), args.batch):
                yield torch.stack([tf(Image.open(os.path.join(root, 'images', names[j])).convert('RGB'))
                                   for j in idx[i:i + args.batch]])

    labels = ytr[idx]
    feats = encode(batches())

    # ------------------------------------------------------------------ checks
    counts = np.bincount(labels, minlength=N_CLASSES)[N_BASE:]
    checks = {'n_images': int(len(idx)), 'feature_shape': list(feats.shape),
              'images_per_class_min_max': [int(counts.min()), int(counts.max())],
              'all_classes_have_500': bool((counts == N_PER_CLASS).all()),
              'feature_min': float(feats.min()), 'all_finite': bool(np.isfinite(feats).all())}

    # regression against the published 5-shot features
    where = {int(v): i for i, v in enumerate(idx)}
    s_idx, s_lab, s_feat = pub['session_index'], pub['session_labels'], pub['session_feats']
    inside = all(int(v) in where for v in s_idx.reshape(-1))
    checks['published_shots_inside_extracted_set'] = bool(inside)
    if inside:
        pos = np.array([where[int(v)] for v in s_idx.reshape(-1)])
        mine = feats[pos].reshape(s_feat.shape)
        diff = np.abs(mine.astype(np.float64) - s_feat.astype(np.float64))
        checks['published_shot_labels_equal'] = bool((labels[pos].reshape(s_lab.shape) == s_lab).all())
        checks['published_shot_features_bitwise_equal'] = bool(np.array_equal(mine, s_feat))
        checks['published_shot_features_max_abs_diff'] = float(diff.max())
        cos = []
        for k in range(N_SESS):
            for c in range(N_BASE + WAY * k, N_BASE + WAY * (k + 1)):
                a = mine[k][s_lab[k] == c].astype(np.float64).mean(0)
                b = s_feat[k][s_lab[k] == c].astype(np.float64).mean(0)
                cos.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
        checks['published_class_mean_cosine_min'] = min(cos)
    manifest['tolerances'] = {'FEATURE_TOL': FEATURE_TOL, 'MEAN_COS_MIN': MEAN_COS_MIN}
    manifest['checks'] = checks

    out = os.path.join(args.out_dir, f'features_{args.dataset}_cec_novel_train.npz')
    arrays = dict(novel_train_feats=feats, novel_train_labels=labels.astype(np.int64),
                  novel_train_index=idx.astype(np.int64))
    np.savez(out, **arrays)
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    manifest['features_file'] = os.path.basename(out)
    manifest['features_sha256_of_arrays'] = h.hexdigest()
    manifest['wall_time_s'] = round(time.time() - t_start, 1)
    with open(os.path.join(args.out_dir, f'e9_1_manifest_{args.dataset}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))

    failed = [name for name, good in (
        ('500 images per class', checks['all_classes_have_500']),
        ('finite features', checks['all_finite']),
        ('published shots inside the extracted set', inside),
        ('published shot labels', checks.get('published_shot_labels_equal', False)),
        ('published shot features within FEATURE_TOL',
         checks.get('published_shot_features_max_abs_diff', np.inf) <= FEATURE_TOL),
        ('published class means within MEAN_COS_MIN',
         checks.get('published_class_mean_cosine_min', -1.0) >= MEAN_COS_MIN),
        ('official data md5', manifest.get('data_md5_matches_official', True))) if not good]
    ok = not failed
    print('\nE9.1 checks:', 'OK' if ok else 'PROBLEM (' + '; '.join(failed) + ') - do not use this file; keep the log')
    print('saved', out)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
