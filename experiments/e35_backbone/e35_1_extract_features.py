"""E3.5 step 1 (run once on Google Colab): features of the CIFAR-100 FSCIL benchmark from a second backbone.

Backbone: the C-FSCIL feature extractor (Hersche et al., CVPR 2022): ResNet-12 (64-160-320-640) followed by a
fully connected layer with 512 outputs, pretrained on the 60 base classes and then meta-trained for 70,000
iterations with the commands of the authors' README (code under Apache-2.0; no weights are released, so I train
it once with their settings and seed, see e35_colab.ipynb). I use it frozen. The network class is imported
unchanged from the authors' code (--upstream <their code folder>).

Feature = output of the fully connected layer (512-d, before any activation), evaluation mode, test-time
preprocessing of the authors' loader (ToTensor, Normalize(mean (0.507, 0.487, 0.441), std (0.267, 0.256, 0.276)),
which is also the preprocessing of E1.1). Split, index lists and class order are those of E1.1 (the index lists of
the two repositories are identical); the data readers are imported unchanged from ../e1_fscil. The output file has
the array names of the E1.1 file, so the simulation code reads it without change.

Backbone check (fixed before training): with class-mean prototypes and the similarity of C-FSCIL mode 1
(cosine of tanh of the vectors) the accuracy after each of the 9 sessions must be within BACKBONE_TOL_PP of the
mode-1 row of the paper (CIFAR-100, d = 512). My prototypes use all 500 training images of a base class without
augmentation; the paper's evaluation uses 200 augmented ones, so a small difference is expected. If the check
fails the exit status is 1 and no drift simulation is to be run on this file before the cause is understood.

Usage (Colab):
    python run_step.py --threads 2 e35_1_extract_features.py --upstream /content/cfscil/code \
        --ckpt <meta-training log dir>/checkpoint.pth.tar --data_root /content/data
Outputs (in features/):
    features_cifar100_cfscil.npz     train_base_feats/labels/index, session_feats/labels/index, test_feats/labels,
                                     ckpt_fc (empty: this backbone has no classifier)
    e35_1_manifest_cifar100.json     checksums, versions, checks (also printed)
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
PAPER_MODE1 = [77.47, 72.20, 67.53, 63.23, 59.58, 56.67, 53.94, 51.55, 49.36]   # Hersche et al. 2022, CIFAR-100, d = 512
BACKBONE_TOL_PP = 2.0
CIFAR_MD5 = {'train': '16019d7e3df5f24257cddd939b257f8d', 'test': 'f0ef6b0ae62326f3e7ffdfab6717acfc'}


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--upstream', required=True, help="the authors' code folder (contains lib/embeddings/ResNet12.py)")
    p.add_argument('--ckpt', required=True)
    p.add_argument('--data_root', default='/content/data')
    p.add_argument('--out_dir', default=os.path.join(HERE, 'features'))
    p.add_argument('--batch', type=int, default=500)
    p.add_argument('--device', default='auto')
    return p.parse_args(argv)


def l2n(x):
    return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-12)


def session_accuracy(protos, test_feats, test_labels, transform):
    acc = []
    for s in range(N_SESS + 1):
        n_cls = N_BASE + WAY * s
        m = test_labels < n_cls
        pred = (l2n(transform(test_feats[m])) @ l2n(transform(protos[:n_cls])).T).argmax(1)
        acc.append(round(float((pred == test_labels[m]).mean() * 100), 2))
    return acc


def main():
    args = parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    t_start = time.time()
    device = torch.device('cuda' if (args.device == 'auto' and torch.cuda.is_available()) else
                          (args.device if args.device != 'auto' else 'cpu'))
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False

    # ------------------------------------------------------------------ encoder (the authors' class, unchanged)
    sys.path.insert(0, os.path.abspath(args.upstream))
    from lib.embeddings.ResNet12 import ResNet12
    net_file = os.path.join(args.upstream, 'lib', 'embeddings', 'ResNet12.py')
    enc = ResNet12(types.SimpleNamespace(image_size=(3, 32, 32), num_filters=(64, 160, 320, 640), dim_features=D,
                                         dropout_rate=0.0, dropout_rate_interm=0.0))
    ck = torch.load(args.ckpt, map_location='cpu', weights_only=False)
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

    def read_list(name):
        with open(os.path.join(E1_DIR, 'index_list', DATASET, name), encoding='utf-8') as f:
            return [ln.strip() for ln in f if ln.strip()]

    Xtr, ytr, Xte, yte, md5 = e11.cifar_arrays(args.data_root)
    manifest = {'dataset': DATASET, 'backbone': 'C-FSCIL ResNet-12 + FC 512 (pretrained and meta-trained on the 60 base classes)',
                'ckpt': os.path.basename(args.ckpt), 'ckpt_sha256': e11.sha256_file(args.ckpt),
                'ckpt_train_iter': int(ck.get('train_iter', -1)),
                'network_file_sha256': e11.sha256_file(net_file),
                'index_list_sha256': {n: hashlib.sha256('\n'.join(read_list(n)).encode()).hexdigest()
                                      for n in sorted(os.listdir(os.path.join(E1_DIR, 'index_list', DATASET)))},
                'data_md5': md5, 'data_md5_matches_official': all(md5[k] == v for k, v in CIFAR_MD5.items()),
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'numpy': np.__version__,
                             'platform': platform.platform(),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'}}

    base_idx = e11.class_major(ytr, range(N_BASE))
    test_idx = e11.class_major(yte, range(N_CLASSES))
    sess_idx = np.array([[int(s) for s in read_list(f'session_{k + 1}.txt')] for k in range(1, N_SESS + 1)])
    check_base = set(base_idx.tolist()) == set(int(s) for s in read_list('session_1.txt'))
    train_base_feats, train_base_labels = encode(Xtr, base_idx), ytr[base_idx]
    session_feats = encode(Xtr, sess_idx.reshape(-1)).reshape(N_SESS, WAY * SHOT, D)
    session_labels = ytr[sess_idx]
    test_feats, test_labels = encode(Xte, test_idx), yte[test_idx]

    # ------------------------------------------------------------------ checks
    checks = {'base_set_equals_session_1_list': bool(check_base)}
    checks['session_classes_as_expected'] = bool(all(
        sorted(session_labels[k].tolist()) == sorted([N_BASE + WAY * k + c for c in range(WAY) for _ in range(SHOT)])
        for k in range(N_SESS)))
    checks['n_train_base'], checks['n_test'] = int(len(train_base_labels)), int(len(test_labels))
    checks['all_finite'] = bool(np.isfinite(train_base_feats).all() and np.isfinite(session_feats).all()
                                and np.isfinite(test_feats).all())
    protos = [train_base_feats[train_base_labels == c].astype(np.float64).mean(0) for c in range(N_BASE)]
    for k in range(N_SESS):
        protos += [session_feats[k][session_labels[k] == c].astype(np.float64).mean(0)
                   for c in range(N_BASE + WAY * k, N_BASE + WAY * (k + 1))]
    protos = np.array(protos)
    tf64 = test_feats.astype(np.float64)
    mode1 = session_accuracy(protos, tf64, test_labels, np.tanh)
    checks['acc_mode1_similarity_per_session'] = mode1
    checks['acc_plain_cosine_per_session'] = session_accuracy(protos, tf64, test_labels, lambda v: v)
    checks['paper_mode1_per_session'] = PAPER_MODE1
    diff = [round(a - b, 2) for a, b in zip(mode1, PAPER_MODE1)]
    checks['mode1_minus_paper_pp'] = diff
    checks['backbone_within_tolerance'] = bool(max(abs(v) for v in diff) <= BACKBONE_TOL_PP)
    manifest['tolerances'] = {'BACKBONE_TOL_PP': BACKBONE_TOL_PP}
    manifest['checks'] = checks

    out = os.path.join(args.out_dir, f'features_{DATASET}_cfscil.npz')
    arrays = dict(train_base_feats=train_base_feats, train_base_labels=train_base_labels.astype(np.int64),
                  train_base_index=base_idx.astype(np.int64), session_feats=session_feats,
                  session_labels=session_labels.astype(np.int64), session_index=sess_idx.astype(np.int64),
                  test_feats=test_feats, test_labels=test_labels.astype(np.int64), ckpt_fc=np.zeros((0, D), np.float32))
    np.savez(out, **arrays)
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    manifest['features_file'] = os.path.basename(out)
    manifest['features_sha256_of_arrays'] = h.hexdigest()
    manifest['wall_time_s'] = round(time.time() - t_start, 1)
    with open(os.path.join(args.out_dir, f'e35_1_manifest_{DATASET}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    failed = [name for name, good in (
        ('base set = session_1 list', checks['base_set_equals_session_1_list']),
        ('session classes', checks['session_classes_as_expected']),
        ('finite features', checks['all_finite']),
        ('official data md5', manifest['data_md5_matches_official']),
        (f'backbone within {BACKBONE_TOL_PP} pp of the paper (mode 1)', checks['backbone_within_tolerance'])) if not good]
    print('\nE3.5 step 1 checks:', 'OK' if not failed else 'PROBLEM (' + '; '.join(failed) + ') - no drift simulation on this file yet')
    print('saved', out)
    sys.exit(0 if not failed else 1)


if __name__ == '__main__':
    main()
