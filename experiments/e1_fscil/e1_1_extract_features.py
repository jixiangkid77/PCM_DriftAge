"""E1.1 (stage 1, run once on Google Colab): frozen CEC backbone -> features of the FSCIL benchmark.

Backbone: the base-session models released with CEC (Zhang et al., CVPR 2021, github.com/icoz69/CEC-CVPR2021,
MIT licence), i.e. the networks trained on the 60 base classes that CEC training starts from; used frozen here
(the CEC graph module and CEC fine-tuning are not used):
    cifar100       params/cifar100/session0_max_acc7455_cos.pth        ResNet-20, 64-d features
    mini_imagenet  params/miniimagenet/session0_max_acc70367_cos.pth   ResNet-18, 512-d features
Split: the standard FSCIL index lists (60 base classes + 8 sessions x 5 classes x 5 shots), bundled in
index_list/ (copied from the CEC repository, commit 3a5d335). Test-time preprocessing is copied from CEC:
    cifar100       ToTensor, Normalize(mean (0.507, 0.487, 0.441), std (0.267, 0.256, 0.276))
    mini_imagenet  Resize(92, 92), CenterCrop(84), ToTensor, Normalize(ImageNet mean, std)
Feature = global average pool of the last residual stage (CEC MYNET.encode), stored as float32.

Usage (Colab; see e1_1_colab.ipynb):
    python e1_1_extract_features.py --dataset cifar100 --ckpt <.pth> --data_root /content/data
Outputs (in features/):
    features_<dataset>_cec.npz      train_base_feats/labels/index, session_feats/labels/index,
                                    test_feats/labels, ckpt_fc
    e1_1_manifest_<dataset>.json    checksums, versions, sanity checks (also printed)
"""
import argparse, hashlib, json, os, platform, sys, time
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import torchvision

HERE = os.path.dirname(os.path.abspath(__file__))


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument('--dataset', choices=['cifar100', 'mini_imagenet'], required=True)
    p.add_argument('--ckpt', required=True)
    p.add_argument('--data_root', default='/content/data')
    p.add_argument('--out_dir', default=os.path.join(HERE, 'features'))
    p.add_argument('--batch', type=int, default=500)
    p.add_argument('--device', default='auto')
    return p.parse_args()


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(chunk), b''):
            h.update(b)
    return h.hexdigest()


def md5_file(path, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(chunk), b''):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ backbones (CEC module names)
class BasicBlock(nn.Module):
    def __init__(self, inplanes, planes, stride=1, downsample=None):
        super().__init__()
        self.conv1 = nn.Conv2d(inplanes, planes, 3, stride, 1, bias=False)
        self.bn1 = nn.BatchNorm2d(planes)
        self.relu = nn.ReLU(inplace=True)
        self.conv2 = nn.Conv2d(planes, planes, 3, 1, 1, bias=False)
        self.bn2 = nn.BatchNorm2d(planes)
        self.downsample = downsample

    def forward(self, x):
        out = self.relu(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(out))
        res = x if self.downsample is None else self.downsample(x)
        return self.relu(out + res)


class ResNet20(nn.Module):
    """CEC models/resnet20_cifar.py (3 stages x 3 blocks, 16-32-64 channels), without classifier."""
    def __init__(self):
        super().__init__()
        self.inplanes = 16
        self.conv1 = nn.Conv2d(3, 16, 3, 1, 1, bias=False)
        self.bn1 = nn.BatchNorm2d(16)
        self.relu = nn.ReLU(inplace=True)
        self.layer1 = self._make_layer(16, 3)
        self.layer2 = self._make_layer(32, 3, stride=2)
        self.layer3 = self._make_layer(64, 3, stride=2)

    def _make_layer(self, planes, blocks, stride=1):
        down = None
        if stride != 1 or self.inplanes != planes:
            down = nn.Sequential(nn.Conv2d(self.inplanes, planes, 1, stride, bias=False), nn.BatchNorm2d(planes))
        layers = [BasicBlock(self.inplanes, planes, stride, down)]
        self.inplanes = planes
        layers += [BasicBlock(planes, planes) for _ in range(1, blocks)]
        return nn.Sequential(*layers)

    def forward(self, x):
        x = self.relu(self.bn1(self.conv1(x)))
        return self.layer3(self.layer2(self.layer1(x)))


def build_encoder(dataset):
    if dataset == 'cifar100':
        return ResNet20(), 64
    m = torchvision.models.resnet18(weights=None)      # CEC resnet18_encoder = torchvision layout without fc
    del m.fc
    m.forward = lambda x, m=m: m.layer4(m.layer3(m.layer2(m.layer1(m.maxpool(m.relu(m.bn1(m.conv1(x))))))))
    return m, 512


def load_ckpt(path):
    try:
        ck = torch.load(path, map_location='cpu', weights_only=True)
    except Exception as exc:                            # older torch or pickled extras
        print('weights_only load failed (' + type(exc).__name__ + '); retrying with weights_only=False')
        ck = torch.load(path, map_location='cpu', weights_only=False)
    sd = ck['params'] if isinstance(ck, dict) and 'params' in ck else ck
    return {(k[7:] if k.startswith('module.') else k): v for k, v in sd.items()}


# ------------------------------------------------------------------ data (CEC ordering)
def cifar_arrays(root):
    """Download once through torchvision (official URL + md5 check), then read the pickles as CEC does."""
    import pickle
    base = os.path.join(root, 'cifar-100-python')
    if not all(os.path.exists(os.path.join(base, f)) for f in ('train', 'test', 'meta')):
        torchvision.datasets.CIFAR100(root, train=True, download=True)
    out = []
    for split in ('train', 'test'):
        with open(os.path.join(base, split), 'rb') as f:
            entry = pickle.load(f, encoding='latin1')
        out += [entry['data'].reshape(-1, 3, 32, 32).transpose(0, 2, 3, 1), np.asarray(entry['fine_labels'])]
    md5 = {f: md5_file(os.path.join(base, f)) for f in ('train', 'test', 'meta')}
    return out[0], out[1], out[2], out[3], md5


def cifar_tensor(X):
    x = torch.from_numpy(X).permute(0, 3, 1, 2).float().div(255.0)
    mean = torch.tensor([0.507, 0.487, 0.441]).view(1, 3, 1, 1)
    std = torch.tensor([0.267, 0.256, 0.276]).view(1, 3, 1, 1)
    return (x - mean) / std


def class_major(targets, classes):
    """CEC SelectfromDefault order: class by class, original order within a class."""
    return np.concatenate([np.where(targets == c)[0] for c in classes])


def main():
    args = parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    t_start = time.time()
    device = torch.device('cuda' if (args.device == 'auto' and torch.cuda.is_available()) else
                          (args.device if args.device != 'auto' else 'cpu'))
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    enc, D = build_encoder(args.dataset)
    sd = load_ckpt(args.ckpt)
    enc_sd = {k[8:]: v for k, v in sd.items() if k.startswith('encoder.')}
    missing, unexpected = enc.load_state_dict(enc_sd, strict=False)
    missing = [k for k in missing if not k.endswith('num_batches_tracked')]
    if missing or unexpected:
        sys.exit(f'checkpoint does not match the CEC encoder: missing {missing[:5]} unexpected {unexpected[:5]}')
    ckpt_fc = sd['fc.weight'].float().numpy() if 'fc.weight' in sd else np.zeros((0, D), np.float32)
    enc = enc.to(device).eval()
    print(f'encoder loaded: {len(enc_sd)} tensors, fc {ckpt_fc.shape}, device {device}'
          + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    @torch.no_grad()
    def encode(batches):
        out = []
        for xb in batches:
            f = enc(xb.to(device))
            out.append(F.adaptive_avg_pool2d(f, 1).flatten(1).float().cpu())
        return torch.cat(out).numpy().astype(np.float32)

    def read_list(name):
        with open(os.path.join(HERE, 'index_list', args.dataset, name), encoding='utf-8') as f:
            return [ln.strip() for ln in f if ln.strip()]

    manifest = {'dataset': args.dataset, 'ckpt': os.path.basename(args.ckpt), 'ckpt_sha256': sha256_file(args.ckpt),
                'index_list_sha256': {n: hashlib.sha256('\n'.join(read_list(n)).encode()).hexdigest()
                                      for n in sorted(os.listdir(os.path.join(HERE, 'index_list', args.dataset)))},
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'numpy': np.__version__,
                             'platform': platform.platform(),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'}}

    if args.dataset == 'cifar100':
        Xtr, ytr, Xte, yte, md5 = cifar_arrays(args.data_root)
        manifest['data_md5'] = md5
        official = {'train': '16019d7e3df5f24257cddd939b257f8d', 'test': 'f0ef6b0ae62326f3e7ffdfab6717acfc'}
        manifest['data_md5_matches_official'] = all(md5[k] == v for k, v in official.items())
        if not manifest['data_md5_matches_official']:
            print('WARNING: CIFAR-100 files differ from the official release (md5); results would not be the benchmark')

        def batches_of(X, idx):
            for i in range(0, len(idx), args.batch):
                yield cifar_tensor(X[idx[i:i + args.batch]])
        base_idx = class_major(ytr, range(60))
        test_idx = class_major(yte, range(100))
        sess_idx = np.array([[int(s) for s in read_list(f'session_{k + 1}.txt')] for k in range(1, 9)])
        check_base = set(base_idx.tolist()) == set(int(s) for s in read_list('session_1.txt'))
        train_base_feats = encode(batches_of(Xtr, base_idx)); train_base_labels = ytr[base_idx]
        session_feats = encode(batches_of(Xtr, sess_idx.reshape(-1))).reshape(8, 25, D)
        session_labels = ytr[sess_idx]
        test_feats = encode(batches_of(Xte, test_idx)); test_labels = yte[test_idx]
        train_base_index, session_index = base_idx, sess_idx
    else:
        from PIL import Image
        import torchvision.transforms as T
        root = os.path.join(args.data_root, 'miniimagenet')
        tf = T.Compose([T.Resize([92, 92]), T.CenterCrop(84), T.ToTensor(),
                        T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])])

        def split(name):
            with open(os.path.join(root, 'split', name + '.csv'), encoding='utf-8') as f:
                rows = [ln.strip().split(',') for ln in f.readlines()[1:] if ln.strip()]
            wnids, lab = [], []
            for _, w in rows:
                if w not in wnids:
                    wnids.append(w)
                lab.append(wnids.index(w))
            return [r[0] for r in rows], np.array(lab), wnids
        tr_names, ytr, wn_tr = split('train')
        te_names, yte, wn_te = split('test')
        assert wn_tr == wn_te, 'train/test class order differs'
        manifest['data_md5'] = {'split/train.csv': md5_file(os.path.join(root, 'split', 'train.csv')),
                                'split/test.csv': md5_file(os.path.join(root, 'split', 'test.csv'))}

        def batches_of(names):
            for i in range(0, len(names), args.batch):
                yield torch.stack([tf(Image.open(os.path.join(root, 'images', n)).convert('RGB'))
                                   for n in names[i:i + args.batch]])
        pos = {n: i for i, n in enumerate(tr_names)}
        base_idx = class_major(ytr, range(60))
        test_idx = class_major(yte, range(100))
        sess_idx = np.array([[pos[s.split('/')[3]] for s in read_list(f'session_{k + 1}.txt')] for k in range(1, 9)])
        check_base = set(base_idx.tolist()) == set(pos.get(s.split('/')[3], -1) for s in read_list('session_1.txt'))
        train_base_feats = encode(batches_of([tr_names[i] for i in base_idx])); train_base_labels = ytr[base_idx]
        session_feats = encode(batches_of([tr_names[i] for i in sess_idx.reshape(-1)])).reshape(8, 25, D)
        session_labels = ytr[sess_idx]
        test_feats = encode(batches_of([te_names[i] for i in test_idx])); test_labels = yte[test_idx]
        train_base_index, session_index = base_idx, sess_idx

    # ------------------------------------------------------------------ sanity checks
    checks = {'base_set_equals_session_1_list': bool(check_base)}
    checks['session_classes_as_expected'] = bool(all(
        sorted(session_labels[k].tolist()) == sorted([60 + 5 * k + c for c in range(5) for _ in range(5)]) for k in range(8)))
    checks['n_train_base'], checks['n_test'] = int(len(train_base_labels)), int(len(test_labels))
    checks['feature_min'] = float(min(train_base_feats.min(), test_feats.min(), session_feats.min()))

    def l2n(x):
        return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-12)

    protos = [train_base_feats[train_base_labels == c].mean(0) for c in range(60)]
    for k in range(8):
        protos += [session_feats[k][session_labels[k] == c].mean(0) for c in range(60 + 5 * k, 65 + 5 * k)]
    protos = np.array(protos)
    acc = []
    for s in range(9):
        n_cls = 60 + 5 * s
        m = test_labels < n_cls
        pred = (l2n(test_feats[m]) @ l2n(protos[:n_cls]).T).argmax(1)
        acc.append(round(float((pred == test_labels[m]).mean() * 100), 2))
    checks['software_acc_class_mean_cosine_per_session'] = acc
    if ckpt_fc.shape[0] >= 60:
        m = test_labels < 60
        checks['base_test_acc_with_ckpt_fc'] = round(float(((l2n(test_feats[m]) @ l2n(ckpt_fc[:60]).T).argmax(1)
                                                            == test_labels[m]).mean() * 100), 2)
        cs = (l2n(ckpt_fc[:60]) * l2n(protos[:60])).sum(1)
        checks['cos_ckpt_fc_vs_class_means_min_mean'] = [round(float(cs.min()), 4), round(float(cs.mean()), 4)]
    manifest['sanity_checks'] = checks

    out = os.path.join(args.out_dir, f'features_{args.dataset}_cec.npz')
    arrays = dict(train_base_feats=train_base_feats, train_base_labels=train_base_labels.astype(np.int64),
                  train_base_index=train_base_index.astype(np.int64), session_feats=session_feats,
                  session_labels=session_labels.astype(np.int64), session_index=session_index.astype(np.int64),
                  test_feats=test_feats, test_labels=test_labels.astype(np.int64), ckpt_fc=ckpt_fc.astype(np.float32))
    np.savez(out, **arrays)
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    manifest['features_file'] = os.path.basename(out)
    manifest['features_sha256_of_arrays'] = h.hexdigest()
    manifest['wall_time_s'] = round(time.time() - t_start, 1)
    with open(os.path.join(args.out_dir, f'e1_1_manifest_{args.dataset}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    ok = (checks['base_set_equals_session_1_list'] and checks['session_classes_as_expected']
          and manifest.get('data_md5_matches_official', True))
    print('\nE1.1 sanity:', 'OK' if ok else 'PROBLEM - send this log to Claude before running E1.2')
    print('saved', out)


if __name__ == '__main__':
    main()
