"""E0.2 step 2: convert Omniglot to 28x28 float arrays (strokes -> 1). Output: data/omni28.npz."""
import os, numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')

def load(root):
    X, y, names = [], [], []
    cid = 0
    for alpha in sorted(os.listdir(root)):
        ap = os.path.join(root, alpha)
        for ch in sorted(os.listdir(ap)):
            cp = os.path.join(ap, ch)
            files = sorted(os.listdir(cp))
            for f in files:
                im = Image.open(os.path.join(cp, f)).convert('L').resize((28, 28), Image.BILINEAR)
                a = 1.0 - np.asarray(im, dtype=np.float32) / 255.0   # strokes -> 1
                X.append(a.reshape(-1)); y.append(cid)
            names.append(alpha + '/' + ch); cid += 1
    return np.stack(X), np.array(y), names

Xb, yb, nb = load(os.path.join(DATA, 'images_background'))
Xe, ye, ne = load(os.path.join(DATA, 'images_evaluation'))
np.savez_compressed(os.path.join(DATA, 'omni28.npz'), Xb=Xb, yb=yb, Xe=Xe, ye=ye)
print('background', Xb.shape, len(nb), 'classes; evaluation', Xe.shape, len(ne), 'classes')
print('images per class (bg):', np.bincount(yb).min(), np.bincount(yb).max())
