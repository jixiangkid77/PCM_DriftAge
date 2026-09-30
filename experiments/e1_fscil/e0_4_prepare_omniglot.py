"""E0.4 step 1: Omniglot as 28x28 arrays (data/omni28.npz), identical to the E0.2 probe data.

If the E0.2 probe folder already holds the arrays (..\\probe\\data\\omni28.npz), they are reused;
otherwise both zip files are downloaded from the official repository (github.com/brendenlake/omniglot)
and converted exactly as in e0_2_prep_omniglot.py. The SHA-256 of the array contents is printed so
that runs on different computers can be compared.
"""
import os, sys, shutil, zipfile, hashlib, urllib.request
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
OUT = os.path.join(DATA, 'omni28.npz')
PROBE = os.path.join(HERE, '..', 'probe', 'data', 'omni28.npz')
BASE = 'https://raw.githubusercontent.com/brendenlake/omniglot/master/python/'
os.makedirs(DATA, exist_ok=True)


def load(root):
    X, y = [], []
    cid = 0
    for alpha in sorted(os.listdir(root)):
        ap = os.path.join(root, alpha)
        for ch in sorted(os.listdir(ap)):
            cp = os.path.join(ap, ch)
            for f in sorted(os.listdir(cp)):
                im = Image.open(os.path.join(cp, f)).convert('L').resize((28, 28), Image.BILINEAR)
                X.append((1.0 - np.asarray(im, dtype=np.float32) / 255.0).reshape(-1)); y.append(cid)
            cid += 1
    return np.stack(X), np.array(y)


if os.path.exists(OUT):
    print('found', OUT)
elif os.path.exists(PROBE):
    shutil.copy(PROBE, OUT)
    print('copied from the E0.2 probe folder:', os.path.abspath(PROBE))
else:
    for name in ('images_background', 'images_evaluation'):
        zpath = os.path.join(DATA, name + '.zip')
        if not os.path.exists(zpath):
            print('downloading', BASE + name + '.zip')
            try:
                urllib.request.urlretrieve(BASE + name + '.zip', zpath)
            except Exception as exc:
                sys.exit(f'download failed ({exc}); put {name}.zip into {DATA} by hand and rerun')
        print(name + '.zip', os.path.getsize(zpath), 'bytes')
        if not os.path.isdir(os.path.join(DATA, name)):
            with zipfile.ZipFile(zpath) as zf:
                zf.extractall(DATA)
    Xb, yb = load(os.path.join(DATA, 'images_background'))
    Xe, ye = load(os.path.join(DATA, 'images_evaluation'))
    np.savez_compressed(OUT, Xb=Xb, yb=yb, Xe=Xe, ye=ye)
    print('converted and saved', OUT)
d = np.load(OUT)
h = hashlib.sha256()
for k in ('Xb', 'yb', 'Xe', 'ye'):
    h.update(np.ascontiguousarray(d[k]).tobytes())
print('background', d['Xb'].shape, len(np.unique(d['yb'])), 'classes; evaluation', d['Xe'].shape,
      len(np.unique(d['ye'])), 'classes')
print('SHA-256 of the array contents:', h.hexdigest())
