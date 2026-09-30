"""E1.1 for CUB-200 (run once on Google Colab): frozen CEC backbone -> features of the CUB-200 FSCIL benchmark.

Third benchmark, added 2026-09-28 (KID's decision A2) for E3.3. Only feature extraction and backbone sanity checks
are done here; NO drift simulation is run on CUB-200 before the E3.3 pre-registration is frozen and confirmed.

Backbone: the CUB-200 base-session model released with CEC (Zhang et al., CVPR 2021, github.com/icoz69/CEC-CVPR2021,
MIT licence), params/cub200/session0_max_acc7552_cos.pth: ResNet-18 (ImageNet-pretrained, following TOPIC, then
trained on the 100 base classes), 512-d features; used frozen (no CEC graph module, no fine-tuning). The encoder
and the checkpoint loader are imported unchanged from e1_1_extract_features.py (the miniImageNet path); the class
ordering (class_major) is the same function, re-implemented here so that the list code runs without torch.
Split: the standard FSCIL split of TOPIC as released in the CEC repository (commit 3a5d335): 100 base classes
(all their training images) + 10 sessions x 10 classes x 5 shots; test = all test images of the seen classes.
Index lists bundled in index_list/cub200/. Data: CUB_200_2011 (images.txt, train_test_split.txt,
image_class_labels.txt), read exactly as CEC dataloader/cub200/cub200.py does (ids in ascending order; label =
class id - 1). Test-time preprocessing copied from CEC: Resize(256), CenterCrop(224), ToTensor,
Normalize(ImageNet mean, std). Feature = global average pool of the last residual stage (CEC MYNET.encode).

Checks: split and image counts (official CUB-200-2011: 11,788 images, 5,994 train, 5,794 test, 200 classes), the
checkpoint classifier shape (200 x 512), and the class-mean cosine accuracy per session against the Decoupled-Cosine
row of CEC Table 2 (CVPR 2021: 75.52, 70.95, 66.46, 61.20, 60.86, 56.88, 55.40, 53.49, 51.94, 50.93, 49.31),
computed the way CEC's test() averages it (mean of per-batch accuracies, batches of 100 in class-major order).
The exit status is 0 when the split, the counts and the classifier shape are right; a mismatch with CEC Table 2 is
printed as a WARNING (the E3.3 pre-registration decides what it means for the input checks).

Usage (Colab; see e1_1_cub_colab.ipynb):
    python run_step.py --threads 2 e1_1_extract_features_cub200.py --ckpt <.pth> --data_root /content/data \
        [--source_json features/e1_1_cub200_source.json]
    (data_root must contain the folder CUB_200_2011/)
Outputs (in features/):
    features_cub200_cec.npz        same array names as the CIFAR-100 / miniImageNet files; session_feats has shape
                                   (10, 50, 512)
    e1_1_manifest_cub200.json      checksums, versions, sanity checks (also printed)
"""
import argparse, hashlib, json, os, platform, re, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATASET = 'cub200'
N_BASE, WAY, SHOT, N_SESS, N_CLASSES = 100, 10, 5, 10, 200
OFFICIAL_COUNTS = {'n_images': 11788, 'n_train': 5994, 'n_test': 5794, 'n_classes': 200}   # CUB-200-2011
META_FILES = ('images.txt', 'train_test_split.txt', 'image_class_labels.txt')
CEC_TABLE2_DECOUPLED_COSINE = [75.52, 70.95, 66.46, 61.20, 60.86, 56.88, 55.40, 53.49, 51.94, 50.93, 49.31]
TABLE2_TOL_PP = 1.0                  # sessions 2-11 (session 1 in CEC is the max of the trained fc and class means)
OFFICIAL_TGZ_MD5 = '97eceeb196236b17998738112f37df78'   # Caltech CUB_200_2011.tgz (as listed by Avalanche)
FC_SHAPE = (200, 512)


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--ckpt', required=True)
    p.add_argument('--data_root', default='/content/data')
    p.add_argument('--out_dir', default=os.path.join(HERE, 'features'))
    p.add_argument('--batch', type=int, default=200)
    p.add_argument('--device', default='auto')
    p.add_argument('--source_json', default=None, help='archive name, size and md5 written by the Colab notebook')
    return p.parse_args(argv)


# ------------------------------------------------------------------ data lists (pure Python; testable without torch)
def read_pairs(path):
    """'<int id> <value>' per line; an id may appear only once (as in CEC list2dict)."""
    out = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip('\n').strip()
            if not line:
                continue
            k, v = line.split(' ', 1)
            k = int(k)
            if k in out:
                raise ValueError(f'{os.path.basename(path)}: id {k} appears twice')
            out[k] = v
    return out


def cub_lists(root):
    """CEC _pre_operate: train and test lists (relative image paths, 0-based labels), ids ascending."""
    cub = os.path.join(root, 'CUB_200_2011')
    id2image = read_pairs(os.path.join(cub, 'images.txt'))
    id2train = read_pairs(os.path.join(cub, 'train_test_split.txt'))
    id2class = read_pairs(os.path.join(cub, 'image_class_labels.txt'))
    if not (set(id2image) == set(id2train) == set(id2class)):
        raise ValueError('images.txt, train_test_split.txt and image_class_labels.txt list different ids')
    tr_paths, tr_lab, te_paths, te_lab = [], [], [], []
    for k in sorted(id2train):
        rel = 'CUB_200_2011/images/' + id2image[k]
        if id2train[k].strip() == '1':
            tr_paths.append(rel); tr_lab.append(int(id2class[k]) - 1)
        else:
            te_paths.append(rel); te_lab.append(int(id2class[k]) - 1)
    counts = {'n_images': len(id2image), 'n_train': len(tr_paths), 'n_test': len(te_paths),
              'n_classes': len(set(int(v) for v in id2class.values()))}
    return tr_paths, np.array(tr_lab), te_paths, np.array(te_lab), counts


def class_major(targets, classes):
    """CEC SelectfromClasses order: class by class, original order within a class (same as E1.1)."""
    return np.concatenate([np.where(targets == c)[0] for c in classes])


def read_list(name):
    with open(os.path.join(HERE, 'index_list', DATASET, name), encoding='utf-8') as f:
        return [ln.strip() for ln in f if ln.strip()]


def build_indices(tr_paths, tr_lab, te_lab):
    """Positions of the base, session and test images in the CEC lists, plus the split checks."""
    pos = {p: i for i, p in enumerate(tr_paths)}
    base_idx = class_major(tr_lab, range(N_BASE))
    test_idx = class_major(te_lab, range(N_CLASSES))
    sess_lists = [read_list(f'session_{k + 1}.txt') for k in range(1, N_SESS + 1)]
    missing = [p for lst in sess_lists for p in lst if p not in pos]
    if missing:
        raise ValueError(f'{len(missing)} session images are not training images, e.g. {missing[:2]}')
    sess_idx = np.array([[pos[p] for p in lst] for lst in sess_lists])
    s1 = read_list('session_1.txt')
    checks = {'base_set_equals_session_1_list': bool(set(base_idx.tolist()) == set(pos.get(p, -1) for p in s1)
                                                     and len(s1) == len(base_idx)),
              'session_shape': list(sess_idx.shape),
              'session_classes_as_expected': bool(sess_idx.shape == (N_SESS, WAY * SHOT) and all(
                  sorted(tr_lab[sess_idx[k]].tolist()) == [N_BASE + WAY * k + c for c in range(WAY) for _ in range(SHOT)]
                  for k in range(N_SESS)))}
    return base_idx, sess_idx, test_idx, checks


def software_checks(train_base_feats, train_base_labels, session_feats, session_labels, test_feats, test_labels, ckpt_fc):
    """Class-mean cosine accuracy per session (no PCM; global mean and CEC's mean of per-batch accuracies over batches
    of 100 in class-major order), compared with CEC Table 2, and the checkpoint classifier on the base test images."""
    def l2n(x):
        return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-12)
    protos = [train_base_feats[train_base_labels == c].mean(0) for c in range(N_BASE)]
    for k in range(N_SESS):
        protos += [session_feats[k][session_labels[k] == c].mean(0) for c in range(N_BASE + WAY * k, N_BASE + WAY * (k + 1))]
    protos = np.array(protos)
    assert (np.diff(test_labels) >= 0).all(), 'test images must be in class-major order'
    acc, acc_cec = [], []
    for s in range(N_SESS + 1):
        n_cls = N_BASE + WAY * s
        m = test_labels < n_cls                         # a prefix of the class-major test list
        ok = (l2n(test_feats[m]) @ l2n(protos[:n_cls]).T).argmax(1) == test_labels[m]
        acc.append(round(float(ok.mean() * 100), 2))
        acc_cec.append(round(float(np.mean([ok[i:i + 100].mean() for i in range(0, len(ok), 100)]) * 100), 2))
    diff = [round(a - b, 2) for a, b in zip(acc_cec, CEC_TABLE2_DECOUPLED_COSINE)]
    out = {'software_acc_class_mean_cosine_per_session': acc,
           'software_acc_cec_style_batch100_per_session': acc_cec,
           'cec_table2_decoupled_cosine': CEC_TABLE2_DECOUPLED_COSINE,
           'cec_style_minus_table2_pp': diff,
           'matches_cec_table2_sessions_2_to_11_within_1pp': bool(all(abs(d) <= TABLE2_TOL_PP for d in diff[1:]))}
    if ckpt_fc.shape[0] >= N_BASE:
        m = test_labels < N_BASE
        out['base_test_acc_with_ckpt_fc'] = round(float(((l2n(test_feats[m]) @ l2n(ckpt_fc[:N_BASE]).T).argmax(1)
                                                         == test_labels[m]).mean() * 100), 2)
        cs = (l2n(ckpt_fc[:N_BASE]) * l2n(protos[:N_BASE])).sum(1)
        out['cos_ckpt_fc_vs_class_means_min_mean'] = [round(float(cs.min()), 4), round(float(cs.mean()), 4)]
        out['ckpt_fc_rows_equal_class_means'] = bool(cs.min() >= 0.999)   # CEC data_init with the test transform
    return out


def arrays_sha256(arrays):
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    return h.hexdigest()


# ------------------------------------------------------------------ main (needs torch)
def main(argv=None):
    args = parse_args(argv)
    import torch
    import torch.nn.functional as F
    import torchvision
    import torchvision.transforms as T
    from PIL import Image
    sys.path.insert(0, HERE)
    from e1_1_extract_features import sha256_file, md5_file, build_encoder, load_ckpt   # unchanged E1.1 code

    os.makedirs(args.out_dir, exist_ok=True)
    t_start = time.time()
    cub = os.path.join(args.data_root, 'CUB_200_2011')
    miss = [f for f in META_FILES if not os.path.isfile(os.path.join(cub, f))] + \
           ([] if os.path.isdir(os.path.join(cub, 'images')) else ['images/'])
    if miss:
        sys.exit(f'CUB_200_2011 not found or incomplete under {args.data_root}: missing {miss}')
    # input checksums first, so that a problem here cannot discard a finished extraction
    list_names = [f'session_{k}.txt' for k in range(1, N_SESS + 2)]
    inputs = {'ckpt_sha256': sha256_file(args.ckpt),
              'index_list_sha256': {n: hashlib.sha256('\n'.join(read_list(n)).encode()).hexdigest() for n in list_names},
              'data_md5': {f: md5_file(os.path.join(cub, f)) for f in META_FILES}}
    source = None
    if args.source_json:
        with open(args.source_json, encoding='utf-8') as f:
            source = json.load(f)
        source['md5_equals_official_caltech_archive'] = source.get('md5') == OFFICIAL_TGZ_MD5
    device = torch.device('cuda' if (args.device == 'auto' and torch.cuda.is_available()) else
                          (args.device if args.device != 'auto' else 'cpu'))
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False

    enc, D = build_encoder('mini_imagenet')              # ResNet-18, torchvision layout without fc (CEC resnet18_encoder)
    sd = load_ckpt(args.ckpt)
    enc_sd = {k[8:]: v for k, v in sd.items() if k.startswith('encoder.')}
    missing, unexpected = enc.load_state_dict(enc_sd, strict=False)
    missing = [k for k in missing if not k.endswith('num_batches_tracked')]
    if missing or unexpected:
        sys.exit(f'checkpoint does not match the CEC ResNet-18 encoder: missing {missing[:5]} unexpected {unexpected[:5]}')
    ckpt_fc = sd['fc.weight'].float().numpy() if 'fc.weight' in sd else np.zeros((0, D), np.float32)
    if tuple(ckpt_fc.shape) != FC_SHAPE:
        print(f'WARNING: checkpoint classifier has shape {tuple(ckpt_fc.shape)}, the CEC CUB-200 model has {FC_SHAPE}')
    enc = enc.to(device).eval()
    print(f'encoder loaded: {len(enc_sd)} tensors, fc {ckpt_fc.shape}, device {device}'
          + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    tr_paths, tr_lab, te_paths, te_lab, counts = cub_lists(args.data_root)
    base_idx, sess_idx, test_idx, split_checks = build_indices(tr_paths, tr_lab, te_lab)
    tf = T.Compose([T.Resize(256), T.CenterCrop(224), T.ToTensor(),
                    T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])])

    @torch.no_grad()
    def encode(rel_paths):
        out = []
        for i in range(0, len(rel_paths), args.batch):
            xb = torch.stack([tf(Image.open(os.path.join(args.data_root, p)).convert('RGB'))
                              for p in rel_paths[i:i + args.batch]])
            f = enc(xb.to(device))
            out.append(F.adaptive_avg_pool2d(f, 1).flatten(1).float().cpu())
        return torch.cat(out).numpy().astype(np.float32)

    train_base_feats = encode([tr_paths[i] for i in base_idx]); train_base_labels = tr_lab[base_idx]
    session_feats = encode([tr_paths[i] for i in sess_idx.reshape(-1)]).reshape(N_SESS, WAY * SHOT, D)
    session_labels = tr_lab[sess_idx]
    test_feats = encode([te_paths[i] for i in test_idx]); test_labels = te_lab[test_idx]

    checks = dict(split_checks)
    checks['ckpt_fc_shape'] = list(ckpt_fc.shape)
    checks['ckpt_fc_shape_as_cec_cub200'] = bool(tuple(ckpt_fc.shape) == FC_SHAPE)
    checks['counts'] = counts
    checks['counts_as_official_cub_200_2011'] = bool(counts == OFFICIAL_COUNTS)
    checks['n_train_base'], checks['n_test'] = int(len(train_base_labels)), int(len(test_labels))
    per_class = np.bincount(test_labels, minlength=N_CLASSES)
    checks['test_images_per_class_min_max'] = [int(per_class.min()), int(per_class.max())]
    checks['feature_min'] = float(min(train_base_feats.min(), test_feats.min(), session_feats.min()))
    checks.update(software_checks(train_base_feats, train_base_labels, session_feats, session_labels,
                                  test_feats, test_labels, ckpt_fc))
    m = re.search(r'acc(\d+)', os.path.basename(args.ckpt))
    checks['checkpoint_name_accuracy_pct'] = float(m.group(1)[:2] + '.' + m.group(1)[2:]) if m else None

    manifest = {'dataset': DATASET, 'ckpt': os.path.basename(args.ckpt), 'ckpt_sha256': inputs['ckpt_sha256'],
                'split': 'TOPIC / CEC (commit 3a5d335): 100 base classes + 10 sessions x 10 classes x 5 shots',
                'index_list_sha256': inputs['index_list_sha256'],
                'data_md5': inputs['data_md5'],
                'source_archive': source,
                'preprocessing': 'Resize(256), CenterCrop(224), ToTensor, Normalize(ImageNet mean, std) (CEC test transform)',
                'run': {'batch': args.batch, 'cudnn_allow_tf32': bool(torch.backends.cudnn.allow_tf32),
                        'cuda_matmul_allow_tf32': bool(torch.backends.cuda.matmul.allow_tf32)},
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'numpy': np.__version__,
                             'platform': platform.platform(),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'},
                'sanity_checks': checks}

    out = os.path.join(args.out_dir, f'features_{DATASET}_cec.npz')
    arrays = dict(train_base_feats=train_base_feats, train_base_labels=train_base_labels.astype(np.int64),
                  train_base_index=base_idx.astype(np.int64), session_feats=session_feats,
                  session_labels=session_labels.astype(np.int64), session_index=sess_idx.astype(np.int64),
                  test_feats=test_feats, test_labels=test_labels.astype(np.int64), ckpt_fc=ckpt_fc.astype(np.float32))
    np.savez(out, **arrays)
    manifest['features_file'] = os.path.basename(out)
    manifest['features_sha256_of_arrays'] = arrays_sha256(arrays)
    manifest['wall_time_s'] = round(time.time() - t_start, 1)
    with open(os.path.join(args.out_dir, f'e1_1_manifest_{DATASET}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    ok = (checks['base_set_equals_session_1_list'] and checks['session_classes_as_expected']
          and checks['counts_as_official_cub_200_2011'] and checks['ckpt_fc_shape_as_cec_cub200'])
    print('\nE1.1 (CUB-200) sanity:', 'OK' if ok else 'PROBLEM - send this log to Claude')
    if not checks.get('matches_cec_table2_sessions_2_to_11_within_1pp', False):
        print('WARNING: the class-mean cosine accuracy differs from CEC Table 2 by more than 1 pp in sessions 2-11 '
              f"(differences {checks.get('cec_style_minus_table2_pp')}); keep the files and send the log to Claude")
    print('no drift simulation is run on CUB-200 before the E3.3 pre-registration is frozen and confirmed')
    print('saved', out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
