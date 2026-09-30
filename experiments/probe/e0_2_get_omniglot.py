"""E0.2 step 1: download and unzip Omniglot (official repo, brendenlake/omniglot) into ./data/.

Works on Windows and Linux (standard library only).
"""
import os, sys, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
BASE = 'https://raw.githubusercontent.com/brendenlake/omniglot/master/python/'
os.makedirs(DATA, exist_ok=True)
for name in ('images_background', 'images_evaluation'):
    zpath = os.path.join(DATA, name + '.zip')
    if not os.path.exists(zpath):
        print('downloading', BASE + name + '.zip')
        try:
            urllib.request.urlretrieve(BASE + name + '.zip', zpath)
        except Exception as exc:
            sys.exit(f'download failed ({exc}); download the file manually into {DATA}')
    print(name + '.zip', os.path.getsize(zpath), 'bytes')
    if not os.path.isdir(os.path.join(DATA, name)):
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(DATA)
print('ok:', sorted(d for d in os.listdir(DATA) if os.path.isdir(os.path.join(DATA, d))))
