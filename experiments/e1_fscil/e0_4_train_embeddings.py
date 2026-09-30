"""E0.4 step 2: stand-in feature extractors (2-layer MLP 784-512-256, 256-d ReLU embedding).

  data/embed_mlp.npz            same recipe and data as E0.2 (all 20 images of the 964 background
                                classes); with single-thread BLAS it reproduces the E0.2 embedding.
  data/embed_mlp_heldout15.npz  same recipe, trained on the first 15 images of every background class
                                only; images 16-20 are held out and later serve as base-class queries
                                in the FSCIL-like variant (base classes seen by the extractor).
"""
import os, time, warnings
import numpy as np
from sklearn.neural_network import MLPClassifier
warnings.filterwarnings('ignore')

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
d = np.load(os.path.join(DATA, 'omni28.npz'))
Xb, yb = d['Xb'], d['yb']
pos = np.zeros(len(yb), dtype=int)
for c in np.unique(yb):
    idx = np.where(yb == c)[0]
    pos[idx] = np.arange(len(idx))


def train(X, y, out):
    t = time.time()
    mlp = MLPClassifier(hidden_layer_sizes=(512, 256), activation='relu', solver='adam', batch_size=256,
                        learning_rate_init=1e-3, max_iter=40, alpha=1e-4, random_state=0, verbose=False)
    mlp.fit(X, y)
    np.savez(os.path.join(DATA, out), W1=mlp.coefs_[0], b1=mlp.intercepts_[0], W2=mlp.coefs_[1], b2=mlp.intercepts_[1])
    print(f'{out}: {len(y)} images, trained in {time.time() - t:.0f} s, final train loss {mlp.loss_:.3f}, '
          f'train acc {mlp.score(X, y):.3f}')
    return mlp


train(Xb, yb, 'embed_mlp.npz')
tr = pos < 15
mlp = train(Xb[tr], yb[tr], 'embed_mlp_heldout15.npz')
print(f'held-out images of the same 964 classes (5 per class): 964-way accuracy {mlp.score(Xb[~tr], yb[~tr]):.3f}')
