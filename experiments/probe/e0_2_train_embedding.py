"""E0.2 step 3: train a stand-in feature extractor (2-layer MLP, 512-256) on the 964 Omniglot
background classes; the 256-d hidden layer is the embedding. Output: data/embed_mlp.npz.
Also reports 100-way 5-shot cosine nearest-class-mean accuracy on unseen evaluation classes.
"""
import os, numpy as np, time, warnings
from sklearn.neural_network import MLPClassifier
warnings.filterwarnings('ignore')

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
d = np.load(os.path.join(DATA, 'omni28.npz')); Xb, yb, Xe, ye = d['Xb'], d['yb'], d['Xe'], d['ye']
t = time.time()
mlp = MLPClassifier(hidden_layer_sizes=(512, 256), activation='relu', solver='adam',
                    batch_size=256, learning_rate_init=1e-3, max_iter=40, alpha=1e-4,
                    random_state=0, verbose=False)
mlp.fit(Xb, yb)
print(f'trained in {time.time()-t:.0f} s, final train loss {mlp.loss_:.3f}, train acc {mlp.score(Xb, yb):.3f}')
W1, W2 = mlp.coefs_[0], mlp.coefs_[1]; b1, b2 = mlp.intercepts_[0], mlp.intercepts_[1]
import sys
OUT = sys.argv[1] if len(sys.argv) > 1 else 'embed_mlp.npz'   # optional: output file name in data/
np.savez(os.path.join(DATA, OUT), W1=W1, b1=b1, W2=W2, b2=b2)
print('saved', OUT)
def emb(X):
    h = np.maximum(X @ W1 + b1, 0); h = np.maximum(h @ W2 + b2, 0)
    return h / (np.linalg.norm(h, axis=1, keepdims=True) + 1e-12)
# quick quality check on evaluation classes: 100-way 5-shot nearest-prototype (cosine)
rng = np.random.default_rng(0); accs = []
for rep in range(5):
    cls = rng.choice(np.unique(ye), 100, replace=False); P=[]; Q=[]; L=[]
    for k, c in enumerate(cls):
        idx = rng.permutation(np.where(ye == c)[0]); E = emb(Xe[idx])
        p = E[:5].mean(0); P.append(p/np.linalg.norm(p)); Q.append(E[5:]); L += [k]*len(E[5:])
    P = np.stack(P); Q = np.vstack(Q); L = np.array(L)
    accs.append(((Q @ P.T).argmax(1) == L).mean())
print('100-way 5-shot cosine NCM accuracy on evaluation classes (5 draws):', np.round(accs, 3), 'mean', round(float(np.mean(accs)), 3))
