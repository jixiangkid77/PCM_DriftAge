"""E3.5 step 2 (data preparation, run once on Google Colab): features of ALL training images of the 40 novel classes
of CIFAR-100 from the second backbone (C-FSCIL), for random episodes on that backbone.

Why: E3.5 ran the second backbone on the standard split only (its fixed 5-shot support images). The post-run
review asked whether the small accuracy cost of the bias on this backbone is a property of the backbone or of the
standard split. Answering it needs the random episodes of E9 (class order and support images redrawn), and those
need the features of every training image of the novel classes (classes 60 to 99, 500 images each). Nothing else
changes: the same trained network and checkpoint as E3.5 step 1, the same network class from the authors' code,
the same preprocessing, data readers and class order. This script only extracts features; no drift simulation is
run here, and no number of the paper depends on this script alone.

Checks (before the new file is accepted):
  - the checkpoint is the one of E3.5 step 1 (SHA-256 recorded in its manifest), at meta-training iteration 69501;
  - the standard 5-shot images are a subset of what is extracted here: their features must match the published
    E3.5 file (features_cifar100_cfscil.npz) within FEATURE_TOL and class means within MEAN_COS_MIN (bitwise
    equality is reported but not required: another GPU or library version may round differently);
  - the image index and the labels must equal those of the E9.1 file of the CEC backbone exactly (same images,
    same order), so that the episode builder of E9 can be used unchanged.

Usage (Colab; see e35_2_colab.ipynb):
    python run_step.py --tag cifar100 --threads 2 e35_2_extract_novel_train.py --upstream /content/cfscil/code \
        --ckpt <meta-training log dir>/checkpoint.pth.tar --data_root /content/cfscil/code/data \
        --published features/features_cifar100_cfscil.npz --e91 <E9.1 file> --ckpt_sha256 <from the step-1 manifest>
Outputs (in features/):
    features_cifar100_cfscil_novel_train.npz   novel_train_feats (20000, 512) float32, novel_train_labels (20000,),
                                               novel_train_index (20000,): position in the training split, as in E9.1
    e35_2_manifest_cifar100.json               checksums, versions, checks (also printed)
"""
import argparse, hashlib, json, os, platform, sys, time, types
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
E1_DIR = os.path.normpath(os.path.join(HERE, '..', 'e1_fscil'))
if E1_DIR not in sys.path:
    sys.path.insert(0, E1_DIR)
import torch                                   # noqa: E402
import torchvision                             # noqa: E402
import e1_1_extract_features as e11            # noqa: E402  E1.1: data readers, class order, checksums

DATASET = 'cifar100'
N_BASE, N_CLASSES, N_SESS, WAY, SHOT, D = 60, 100, 8, 5, 5, 512
N_PER_CLASS = 500
CKPT_ITER = 69501
FEATURE_TOL = 1e-4                   # largest allowed |difference| to the published 5-shot features (they are of order 0.01-0.1)
MEAN_COS_MIN = 0.999999              # smallest allowed cosine between recomputed and published class means
CIFAR_MD5 = {'train': '16019d7e3df5f24257cddd939b257f8d', 'test': 'f0ef6b0ae62326f3e7ffdfab6717acfc'}


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--upstream', required=True, help="the authors' code folder (contains lib/embeddings/ResNet12.py)")
    p.add_argument('--ckpt', required=True)
    p.add_argument('--ckpt_sha256', required=True, help='SHA-256 of the checkpoint recorded in e35_1_manifest_cifar100.json')
    p.add_argument('--published', required=True, help='features_cifar100_cfscil.npz of E3.5 step 1')
    p.add_argument('--e91', required=True, help='features_cifar100_cec_novel_train.npz of E9.1 (index and labels only)')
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

    ck_sha = e11.sha256_file(args.ckpt)
    if ck_sha != args.ckpt_sha256:
        sys.exit(f'the checkpoint is not the one of E3.5 step 1 (SHA-256 {ck_sha}): stop')

    # ------------------------------------------------------------------ encoder (as in E3.5 step 1)
    sys.path.insert(0, os.path.abspath(args.upstream))
    from lib.embeddings.ResNet12 import ResNet12
    net_file = os.path.join(args.upstream, 'lib', 'embeddings', 'ResNet12.py')
    enc = ResNet12(types.SimpleNamespace(image_size=(3, 32, 32), num_filters=(64, 160, 320, 640), dim_features=D,
                                         dropout_rate=0.0, dropout_rate_interm=0.0))
    ck = torch.load(args.ckpt, map_location='cpu', weights_only=False)
    if int(ck.get('train_iter', -1)) != CKPT_ITER:
        sys.exit(f"checkpoint at iteration {ck.get('train_iter')}, expected {CKPT_ITER}: stop")
    sd = {k[len('embedding.'):]: v for k, v in ck['state_dict'].items() if k.startswith('embedding.')}
    missing, unexpected = enc.load_state_dict(sd, strict=False)
    missing = [k for k in missing if not k.endswith('num_batches_tracked')]
    if missing or unexpected:
        sys.exit(f'checkpoint does not match the network: missing {missing[:5]} unexpected {unexpected[:5]}')
    enc = enc.to(device).eval()
    print(f"encoder loaded: {len(sd)} tensors, train_iter {ck.get('train_iter')}, device {device}"
          + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    @torch.no_grad()
    def encode(X, idx):
        out = []
        for i in range(0, len(idx), args.batch):
            out.append(enc(e11.cifar_tensor(X[idx[i:i + args.batch]]).to(device)).float().cpu())
        return torch.cat(out).numpy().astype(np.float32)

    Xtr, ytr, _, _, md5 = e11.cifar_arrays(args.data_root)
    manifest = {'dataset': DATASET, 'backbone': 'C-FSCIL ResNet-12 + FC 512 (the network of E3.5 step 1)',
                'ckpt': os.path.basename(args.ckpt), 'ckpt_sha256': ck_sha, 'ckpt_train_iter': int(ck['train_iter']),
                'network_file_sha256': e11.sha256_file(net_file),
                'published_features_file': os.path.basename(args.published), 'published_features_sha256': e11.sha256_file(args.published),
                'e91_file': os.path.basename(args.e91), 'e91_file_sha256': e11.sha256_file(args.e91),
                'e1_1_script_sha256': e11.sha256_file(os.path.join(E1_DIR, 'e1_1_extract_features.py')),
                'data_md5': md5, 'data_md5_matches_official': all(md5[k] == v for k, v in CIFAR_MD5.items()),
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'numpy': np.__version__,
                             'platform': platform.platform(),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'}}

    idx = e11.class_major(ytr, range(N_BASE, N_CLASSES))
    labels = ytr[idx]
    feats = encode(Xtr, idx)

    # ------------------------------------------------------------------ checks
    counts = np.bincount(labels, minlength=N_CLASSES)[N_BASE:]
    checks = {'n_images': int(len(idx)), 'feature_shape': list(feats.shape),
              'images_per_class_min_max': [int(counts.min()), int(counts.max())],
              'all_classes_have_500': bool((counts == N_PER_CLASS).all()),
              'all_finite': bool(np.isfinite(feats).all())}
    e91 = np.load(args.e91)
    checks['index_equals_e91'] = bool(np.array_equal(idx.astype(np.int64), e91['novel_train_index']))
    checks['labels_equal_e91'] = bool(np.array_equal(labels.astype(np.int64), e91['novel_train_labels']))
    pub = np.load(args.published)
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

    out = os.path.join(args.out_dir, f'features_{DATASET}_cfscil_novel_train.npz')
    arrays = dict(novel_train_feats=feats, novel_train_labels=labels.astype(np.int64), novel_train_index=idx.astype(np.int64))
    np.savez(out, **arrays)
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    manifest['features_file'] = os.path.basename(out)
    manifest['features_sha256_of_arrays'] = h.hexdigest()
    manifest['wall_time_s'] = round(time.time() - t_start, 1)
    with open(os.path.join(args.out_dir, f'e35_2_manifest_{DATASET}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))

    failed = [name for name, good in (
        ('500 images per class', checks['all_classes_have_500']),
        ('finite features', checks['all_finite']),
        ('index equals E9.1', checks['index_equals_e91']),
        ('labels equal E9.1', checks['labels_equal_e91']),
        ('published shots inside the extracted set', inside),
        ('published shot labels', checks.get('published_shot_labels_equal', False)),
        ('published shot features within FEATURE_TOL', checks.get('published_shot_features_max_abs_diff', np.inf) <= FEATURE_TOL),
        ('published class means within MEAN_COS_MIN', checks.get('published_class_mean_cosine_min', -1.0) >= MEAN_COS_MIN),
        ('official data md5', manifest['data_md5_matches_official'])) if not good]
    print('\nE3.5 step 2 checks:', 'OK' if not failed else 'PROBLEM (' + '; '.join(failed) + ') - do not use this file; keep the log')
    print('saved', out)
    sys.exit(0 if not failed else 1)


if __name__ == '__main__':
    main()
