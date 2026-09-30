"""E1.1 for ImageNet-1K (run once on Google Colab): frozen torchvision ResNet-18 -> features of the 50,000 ImageNet
validation images, for E3.4 (ImageNet-scale stress evaluation of the explicit memory; KID's decision of 2026-09-28,
"3 + 1": three standard FSCIL benchmarks plus one ImageNet-scale stress evaluation).

Only feature extraction and backbone checks are done here; NO drift simulation is run on these features before the
E3.4 plan is frozen and confirmed by KID.

Backbone: torchvision ResNet-18 with the IMAGENET1K_V1 weights (file resnet18-f37072fd.pth; the 8 hex digits in the
file name are the start of its SHA-256), used frozen. 512-d features, the dimension of the miniImageNet and CUB-200
backbones of E1-E3.3, so that the memory-scale comparison (100 -> 200 -> 1000 classes) keeps the vector length. The
backbone was trained on all 1000 classes, so no class is new to it: E3.4 is a stress evaluation of the memory, not an
FSCIL benchmark.
Data: the ImageNet-1K (ILSVRC2012) validation set, 1000 classes x 50 images, as an ImageFolder tree (one folder per
WordNet id, e.g. n01440764/). Class index = rank of the WordNet id in sorted order (the torchvision convention);
within a class, images in sorted file-name order; overall order class-major. Hidden entries (names starting with
'.', e.g. macOS '._*' files) and '__MACOSX' folders are ignored and counted separately.
Preprocessing: ResNet18_Weights.IMAGENET1K_V1.transforms() = Resize(256, bilinear, antialias), CenterCrop(224),
ToTensor, Normalize(ImageNet mean, std) (no EXIF rotation, as in torchvision's reference evaluation). Feature = global
average pool of layer4 (the input of the fc layer). TF32 is switched off; cuDNN deterministic.

Checks that STOP before the extraction (exit 1, nothing extracted): 1000 WordNet-id folders with 50 images each and
no other folders; the set of folder names equal to the official 1000 ILSVRC2012 WordNet ids (SHA-256 of the sorted ids
joined by newlines; checked for the official 1000 x 50 layout only); the SHA-256 of the downloaded weights file starting
with the 8 hex digits in its name.
Checks after the extraction: the manual forward pass equal to torchvision's forward pass (within 1e-4 on the first
batch) and finite, non-negative features (otherwise PROBLEM, exit 1); the backbone's own Top-1 / Top-5 against the
torchvision metadata 69.758 / 89.078 %: more than 5 pp off = PROBLEM (exit 1; wrong labels, data or decoding), more than
0.5 pp off = WARNING only (the criterion used for ResNet-50 in P1's revision; the E3.4 plan decides what it means).
The files are written in both cases.

Usage (Colab; see e1_1_imagenet_colab.ipynb):
    python run_step.py --threads 2 e1_1_extract_features_imagenet.py --val_root <folder with the 1000 WordNet-id
        folders> [--source_json features/e1_1_imagenet_source.json]
Outputs (in features/):
    features_imagenet_val_r18.npz   feats (50000, 512) float32, labels (50000,), rel_paths (50000,), wnids (1000,),
                                    pred_top5 (50000, 5), image_sha256 (50000, 32) uint8 (SHA-256 of each image file),
                                    fc_weight (1000, 512), fc_bias (1000,)
    e1_1_manifest_imagenet.json     checksums, versions, checks (also printed)
"""
import argparse, hashlib, io, json, os, platform, re, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATASET = 'imagenet'
FEATURES_FILE = 'features_imagenet_val_r18.npz'
N_CLASSES, PER_CLASS = 1000, 50
TV_TOP1, TV_TOP5 = 69.758, 89.078            # torchvision ResNet18_Weights.IMAGENET1K_V1 metadata ('_metrics')
WARN_PP, GROSS_PP = 0.5, 5.0
# SHA-256 of the 1000 official ILSVRC2012 WordNet ids, sorted and joined by '\n' (n01440764 ... n15075141); the same
# value from two independent lists: valprep.sh of github.com/soumith/imagenetloader.torch and the Keras
# imagenet_class_index.json (whose index order is the sorted order)
OFFICIAL_WNIDS_SHA256 = '385e0240499426c022b773be1ae4da780f057b89c9694c7f47199f62746b6edd'
WNID_RE = re.compile(r'^n\d{8}$')
IMG_EXT = ('.jpeg', '.jpg', '.png')


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--val_root', required=True, help='folder that contains the 1000 WordNet-id folders')
    p.add_argument('--out_dir', default=os.path.join(HERE, 'features'))
    p.add_argument('--batch', type=int, default=250)
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--device', default='auto')
    p.add_argument('--source_json', default=None, help='where the images came from (written by the Colab notebook)')
    p.add_argument('--weights', default=None, help=argparse.SUPPRESS)      # code tests only: a local state_dict
    p.add_argument('--expect', default=f'{N_CLASSES}x{PER_CLASS}', help=argparse.SUPPRESS)   # code tests only
    return p.parse_args(argv)


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(chunk), b''):
            h.update(b)
    return h.hexdigest()


def arrays_sha256(arrays):
    h = hashlib.sha256()
    for k in sorted(arrays):
        a = np.ascontiguousarray(arrays[k])
        h.update(a.tobytes() if a.dtype.kind != 'U' else '\n'.join(a.tolist()).encode('utf-8'))
    return h.hexdigest()


def ignored(name):
    return name.startswith('.') or name == '__MACOSX'


# ------------------------------------------------------------------ image list (pure Python; testable without torch)
def list_images(root):
    """Sorted WordNet-id folders and, per folder, sorted image files (hidden entries ignored).
    Returns wnids, rel_paths, labels, per_class, info."""
    if not os.path.isdir(root):
        raise SystemExit(f'--val_root is not a folder: {root}')
    entries = sorted(os.listdir(root))
    hidden_root = [d for d in entries if ignored(d)]
    entries = [d for d in entries if not ignored(d)]
    folders = [d for d in entries if os.path.isdir(os.path.join(root, d))]
    wnids = [d for d in folders if WNID_RE.match(d)]
    other_folders = [d for d in folders if not WNID_RE.match(d)]
    stray_files = [d for d in entries if not os.path.isdir(os.path.join(root, d))]
    rel, lab, per_class, non_image, hidden_in_classes = [], [], [], 0, 0
    lines = []
    for c, w in enumerate(wnids):
        files = sorted(os.listdir(os.path.join(root, w)))
        hidden_in_classes += sum(ignored(f) for f in files)
        files = [f for f in files if not ignored(f)]
        imgs = [f for f in files if f.lower().endswith(IMG_EXT) and os.path.isfile(os.path.join(root, w, f))]
        non_image += len(files) - len(imgs)
        per_class.append(len(imgs))
        for f in imgs:
            r = w + '/' + f
            rel.append(r)
            lab.append(c)
            lines.append(f'{r}\t{os.path.getsize(os.path.join(root, w, f))}\n')
    info = {'n_wnid_folders': len(wnids), 'other_folders': other_folders[:10], 'n_other_folders': len(other_folders),
            'stray_files_at_root': stray_files[:10], 'n_stray_files_at_root': len(stray_files),
            'ignored_hidden_at_root': hidden_root[:10], 'n_ignored_hidden_in_class_folders': hidden_in_classes,
            'non_image_files_in_class_folders': non_image, 'n_images': len(rel),
            'images_per_class_min_max': [min(per_class), max(per_class)] if per_class else [0, 0],
            'image_list_sha256': hashlib.sha256(''.join(lines).encode('utf-8')).hexdigest(),
            'wnid_list_sha256': hashlib.sha256('\n'.join(wnids).encode('utf-8')).hexdigest(),
            'first_wnid': wnids[0] if wnids else None, 'last_wnid': wnids[-1] if wnids else None}
    return wnids, rel, np.array(lab, dtype=np.int64), per_class, info


def count_checks(info, per_class, expect):
    n_cls, n_per = (int(x) for x in expect.split('x'))
    official = (n_cls, n_per) == (N_CLASSES, PER_CLASS)
    return {'expected_classes_x_images': [n_cls, n_per],
            'counts_ok': bool(info['n_wnid_folders'] == n_cls and len(per_class) == n_cls
                              and all(k == n_per for k in per_class) and info['n_other_folders'] == 0),
            'expected_is_official_imagenet_val': bool(official),
            'wnids_equal_official_ilsvrc2012': (bool(info['wnid_list_sha256'] == OFFICIAL_WNIDS_SHA256)
                                                if official else None)}


def top_k(pred_top5, labels):
    top1 = float((pred_top5[:, 0] == labels).mean() * 100)
    top5 = float((pred_top5 == labels[:, None]).any(1).mean() * 100)
    return round(top1, 3), round(top5, 3)


class ImageList:
    """Map-style dataset (module level, so that DataLoader workers can pickle it under any start method): returns the
    transformed image, its index and the SHA-256 of the file bytes (decoded from the same bytes)."""

    def __init__(self, root, rel_paths, transform):
        self.root, self.rel_paths, self.transform = root, rel_paths, transform

    def __len__(self):
        return len(self.rel_paths)

    def __getitem__(self, i):
        from PIL import Image
        with open(os.path.join(self.root, self.rel_paths[i]), 'rb') as f:
            data = f.read()
        try:
            img = Image.open(io.BytesIO(data)).convert('RGB')
        except Exception as e:             # name the file (decoding from bytes hides it)
            raise RuntimeError(f'cannot decode {self.rel_paths[i]}: {e}') from e
        return self.transform(img), i, hashlib.sha256(data).hexdigest()


def stop(msg, info=None):
    if info is not None:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    sys.exit('STOP: ' + msg + ' - nothing was extracted; send this log to Claude')


# ------------------------------------------------------------------ main (needs torch)
def main(argv=None):
    args = parse_args(argv)
    import torch
    import torchvision
    import PIL
    from PIL import features as pil_features
    from torchvision.models import resnet18, ResNet18_Weights

    t_start = time.time()
    os.makedirs(args.out_dir, exist_ok=True)
    wnids, rel_paths, labels, per_class, list_info = list_images(args.val_root)
    checks = dict(list_info)
    checks.update(count_checks(list_info, per_class, args.expect))
    if not wnids or not rel_paths:
        stop(f'no WordNet-id folders with images under {args.val_root}', list_info)
    print(f"images: {len(rel_paths)} in {len(wnids)} WordNet-id folders ({wnids[0]} ... {wnids[-1]}), "
          f"per class {checks['images_per_class_min_max']}; counts as expected: {checks['counts_ok']}; "
          f"folder names = official ILSVRC2012 ids: {checks['wnids_equal_official_ilsvrc2012']}")
    if not checks['counts_ok']:                # stop before the long extraction; the data cannot be used as it is
        stop(f'expected {args.expect} (classes x images) in WordNet-id folders only', list_info)
    if checks['wnids_equal_official_ilsvrc2012'] is False:
        stop('the 1000 folder names are not the official ILSVRC2012 WordNet ids', list_info)

    source = None
    if args.source_json:
        with open(args.source_json, encoding='utf-8') as f:
            source = json.load(f)

    w = ResNet18_Weights.IMAGENET1K_V1
    tf = w.transforms()
    if args.weights:                       # code tests only
        model = resnet18(weights=None)
        model.load_state_dict(torch.load(args.weights, map_location='cpu'))
        weights_path = args.weights
        weights_info = {'source': 'local file given with --weights (code test only, not the torchvision weights)'}
    else:
        model = resnet18(weights=w)        # downloads resnet18-f37072fd.pth into the torch hub cache once
        weights_path = os.path.join(torch.hub.get_dir(), 'checkpoints', os.path.basename(w.url))
        weights_info = {'source': 'torchvision ResNet18_Weights.IMAGENET1K_V1', 'url': w.url}
    weights_info['file'] = os.path.basename(weights_path)
    weights_info['sha256'] = sha256_file(weights_path)
    prefix = os.path.basename(w.url).split('-')[-1].split('.')[0]          # f37072fd
    weights_info['sha256_prefix_in_url'] = prefix
    weights_info['sha256_matches_url_prefix'] = bool(weights_info['sha256'].startswith(prefix))
    weights_info['torchvision_metadata_top1_top5'] = [TV_TOP1, TV_TOP5]
    weights_info['metadata_in_this_torchvision'] = w.meta.get('_metrics', {}).get('ImageNet-1K')
    test_weights = bool(args.weights)
    if not test_weights and not weights_info['sha256_matches_url_prefix']:
        stop(f"the weights file {weights_path} does not have the SHA-256 in its name (delete it and run again)",
             weights_info)

    device = torch.device('cuda' if (args.device == 'auto' and torch.cuda.is_available()) else
                          (args.device if args.device != 'auto' else 'cpu'))
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    model = model.to(device).eval()
    print(f"backbone: ResNet-18, weights {weights_info['file']} (SHA-256 {weights_info['sha256'][:16]}...), "
          f"device {device}" + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    loader = torch.utils.data.DataLoader(ImageList(args.val_root, rel_paths, tf), batch_size=args.batch, shuffle=False,
                                         num_workers=args.workers, pin_memory=(device.type == 'cuda'))
    feats = np.zeros((len(rel_paths), model.fc.in_features), np.float32)
    pred_top5 = np.zeros((len(rel_paths), 5), np.int16)
    image_sha = np.zeros((len(rel_paths), 32), np.uint8)
    forward_max_abs_diff, seen = None, np.zeros(len(rel_paths), bool)
    with torch.no_grad():
        for xb, idx, hexes in loader:
            xb = xb.to(device, non_blocking=True)
            m = model
            x = m.maxpool(m.relu(m.bn1(m.conv1(xb))))
            x = m.layer4(m.layer3(m.layer2(m.layer1(x))))
            f = torch.flatten(m.avgpool(x), 1)
            logits = m.fc(f)
            if forward_max_abs_diff is None:               # manual forward = torchvision forward (first batch)
                forward_max_abs_diff = float((m(xb) - logits).abs().max().cpu())
            idx = idx.numpy()
            feats[idx] = f.float().cpu().numpy()
            pred_top5[idx] = logits.topk(5, dim=1).indices.cpu().numpy().astype(np.int16)
            image_sha[idx] = np.array([np.frombuffer(bytes.fromhex(h), np.uint8) for h in hexes])
            seen[idx] = True
    assert seen.all(), 'some images were not processed'
    top1, top5 = top_k(pred_top5, labels)
    d1, d5 = round(top1 - TV_TOP1, 3), round(top5 - TV_TOP5, 3)
    checks.update({'forward_manual_minus_torchvision_max_abs': forward_max_abs_diff,
                   'forward_matches_torchvision': bool(forward_max_abs_diff is not None and forward_max_abs_diff <= 1e-4),
                   'backbone_top1_pct': top1, 'backbone_top5_pct': top5,
                   'torchvision_metadata_top1_top5_pct': [TV_TOP1, TV_TOP5],
                   'top1_minus_metadata_pp': d1, 'top5_minus_metadata_pp': d5,
                   'top1_top5_within_0.5pp_of_metadata': bool(abs(d1) <= WARN_PP and abs(d5) <= WARN_PP),
                   'top1_top5_within_5pp_of_metadata': (bool(abs(d1) <= GROSS_PP and abs(d5) <= GROSS_PP)
                                                        if not test_weights else None),
                   'feature_dim': int(feats.shape[1]), 'feature_min': float(feats.min()), 'feature_max': float(feats.max()),
                   'features_finite': bool(np.isfinite(feats).all()),
                   'image_bytes_sha256_ordered': hashlib.sha256(image_sha.tobytes()).hexdigest()})
    arrays = dict(feats=feats, labels=labels, rel_paths=np.array(rel_paths), wnids=np.array(wnids),
                  pred_top5=pred_top5, image_sha256=image_sha, fc_weight=model.fc.weight.detach().float().cpu().numpy(),
                  fc_bias=model.fc.bias.detach().float().cpu().numpy())
    out = os.path.join(args.out_dir, FEATURES_FILE)
    np.savez(out, **arrays)
    code = {os.path.basename(p): sha256_file(p) for p in (os.path.abspath(__file__), os.path.join(HERE, 'run_step.py'))
            if os.path.exists(p)}
    try:
        jpeg_lib = {k: pil_features.version(k) for k in ('libjpeg_turbo', 'jpg')}
    except Exception as e:                 # older Pillow
        jpeg_lib = repr(e)
    manifest = {'dataset': DATASET, 'purpose': 'E3.4 ImageNet-scale stress evaluation (features only; no drift simulation)',
                'data': 'ImageNet-1K (ILSVRC2012) validation set as an ImageFolder tree',
                'val_root': args.val_root, 'source': source,
                'class_order': 'sorted WordNet ids (torchvision convention); images sorted by file name; class-major',
                'backbone': 'torchvision ResNet-18, frozen; feature = global average pool of layer4 (512-d)',
                'weights': weights_info,
                'preprocessing': repr(tf).replace('\n', ' '),
                'code_sha256': code,
                'run': {'batch': args.batch, 'workers': args.workers, 'cudnn_deterministic': True,
                        'cudnn_allow_tf32': bool(torch.backends.cudnn.allow_tf32),
                        'cuda_matmul_allow_tf32': bool(torch.backends.cuda.matmul.allow_tf32)},
                'versions': {'python': sys.version.split()[0], 'torch': torch.__version__,
                             'torchvision': torchvision.__version__, 'PIL': PIL.__version__, 'numpy': np.__version__,
                             'cuda': torch.version.cuda, 'cudnn': torch.backends.cudnn.version(),
                             'jpeg_library': jpeg_lib, 'platform': platform.platform(),
                             'colab_release_tag': os.environ.get('COLAB_RELEASE_TAG'),
                             'device': torch.cuda.get_device_name(0) if device.type == 'cuda' else 'cpu'},
                'sanity_checks': checks,
                'features_file': FEATURES_FILE,
                'features_sha256_of_arrays': arrays_sha256(arrays),
                'wall_time_s': round(time.time() - t_start, 1)}
    with open(os.path.join(args.out_dir, f'e1_1_manifest_{DATASET}.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    failed = [name for name, ok in (('forward pass', checks['forward_matches_torchvision']),
                                    ('finite features', checks['features_finite']),
                                    ('non-negative features', checks['feature_min'] >= 0),
                                    ('Top-1/Top-5 more than 5 pp off the metadata',
                                     checks['top1_top5_within_5pp_of_metadata'] is not False))
              if not ok]
    print('\nE1.1 (ImageNet) sanity:', 'OK' if not failed else f'PROBLEM ({", ".join(failed)}) - send this log to Claude')
    if not checks['top1_top5_within_0.5pp_of_metadata']:
        print(f'WARNING: backbone Top-1 / Top-5 {top1} / {top5} % differ from the torchvision metadata '
              f'{TV_TOP1} / {TV_TOP5} % by more than {WARN_PP} pp; keep the files and send the log to Claude')
    print('no drift simulation is run on these features before the E3.4 plan is frozen and confirmed')
    print('saved', out)
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(main())
