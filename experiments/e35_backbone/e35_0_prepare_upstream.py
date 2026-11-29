"""E3.5 step 0: make the authors' C-FSCIL code (Apache-2.0) run on a current Python / NumPy / PyTorch.

The code was written for Python 3.6 and PyTorch 1.3. I change as little as possible and nothing that affects the
training procedure: every edit below replaces one expression by an equivalent one that current libraries accept.
The script checks that each file is the released one (SHA-256) before editing, so it cannot be applied twice or
to a different version, and prints what it changed. The edited files carry a notice, as the licence requires.

Usage:  python e35_0_prepare_upstream.py --upstream /content/cfscil
"""
import argparse, hashlib, json, os, subprocess, sys

COMMIT = 'cff95a79b9a891d9ad3db58dbdf4cc9f28702c25'
NOTICE = '# Modified for E3.5 (compatibility with current NumPy / PyTorch only); see e35_0_prepare_upstream.py.\n'
EDITS = {
    'code/lib/dataloader/FSCIL/cifar100/cifar100.py': {
        'sha256': '6f3ae24c9b27cb642fc46ee95b1fbc17fd0e786daec10d0f1312ec9165cdd148',
        'why': 'comparing an array with [] is an error in current NumPy; the test is "nothing collected yet"',
        'replace': [('if data_tmp == []:', 'if len(data_tmp) == 0:', 2)]},
}


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--upstream', required=True, help='root of the cloned repository')
    args = ap.parse_args(argv)
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=args.upstream, capture_output=True, text=True).stdout.strip()
    if head != COMMIT:
        sys.exit(f'unexpected commit {head or "(not a git clone)"}; expected {COMMIT}')
    report = {'commit': head, 'files': {}}
    for rel, e in EDITS.items():
        path = os.path.join(args.upstream, rel)
        before = sha256(path)
        with open(path, encoding='utf-8', newline='') as f:
            text = f.read()
        if text.startswith(NOTICE):
            report['files'][rel] = dict(status='already prepared', sha256=before)
            continue
        if before != e['sha256']:
            sys.exit(f'{rel} is not the released file (SHA-256 {before})')
        for old, new, count in e['replace']:
            if text.count(old) != count:
                sys.exit(f'{rel}: expected {count} x "{old}", found {text.count(old)}')
            text = text.replace(old, new)
        with open(path, 'w', encoding='utf-8', newline='') as f:
            f.write(NOTICE + text)
        report['files'][rel] = dict(status='edited', why=e['why'], sha256_before=before, sha256_after=sha256(path),
                                    replacements=[dict(old=o, new=n, count=c) for o, n, c in e['replace']])
    print(json.dumps(report, indent=2))
    print('E3.5 step 0: OK')


if __name__ == '__main__':
    main()
