"""E3.4 inputs (NumPy only): the ImageNet-1K split built from the validation-set features, and the input checks of the
ImageNet and CUB-200 features. The simulation engine and the rules are those of E3.3 (e33_sim, e33_rules), unchanged.

imagenet_split(z, sp)
    Class-incremental task from the 50,000 ImageNet validation features (1000 classes x 50 images), fixed by the frozen
    plan (e34_config.json datasets.imagenet.split):
      1. images whose file bytes occur more than once in the validation set are excluded (every copy; 29 pairs, each
         pair in two different classes);
      2. rng = numpy.random.default_rng(seed); class_perm = rng.permutation(n_classes): the class at position i of
         class_perm (index of the sorted WordNet ids) becomes class i of the task; classes 0 .. n_base - 1 are the base
         classes, classes n_base + way (k - 1) ... n_base + way k - 1 are written in session k (k = 1 .. n_sessions);
      3. then, for every class in the order of the sorted WordNet ids, its remaining images (in file-name order) are
         permuted with the same generator; the first n_test_per_class are test images, the next ones are the class-vector
         images: n_base_vector_images for a base class, n_shot for a novel class; the rest is unused.
    The returned feature dictionary has the layout of the E1.1 feature files (train_base_*, session_*, test_*), so that
    e33_sim.build_task_general(feat, representation, n_base, way) builds the class vectors as for the other benchmarks.
    split_sha256 = SHA-256 of one line per image, in the order of the arrays: "<role>\\t<class>\\t<relative path>\\n" for
    train_base, session_1 .. session_K and test, then "excluded\\t-\\t<relative path>\\n" for the excluded images (sorted).

check_inputs_imagenet(fpath, fhash, cfg_d)
    INVALID-INPUT checks of the ImageNet features (e34_config.json validity.invalid_input.imagenet); returns
    (ok, info, details, split); split is None unless every check passed.
check_inputs_cub200_e34(fpath, fhash, cfg_d)
    INVALID-INPUT checks of the CUB-200 features for E3.4: every check of E3.3 (e33_sim.check_inputs_cub200) except the
    comparison with CEC Table 2, which E3.3 failed (sessions 7 and 9; E3.3 results record) and which E3.4 reports as a
    limitation, not as a gate; in addition the features must be the file pinned by its array SHA-256 in the frozen plan,
    and the Table 2 differences recorded in its manifest must equal the ones recorded by E3.3.
"""
import hashlib
import json
import os
import sys
from collections import Counter

import numpy as np

import e3_sim as e3s

sys.path.insert(0, e3s.E1_DIR)

IMAGENET_MANIFEST = 'e1_1_manifest_imagenet.json'
CUB_MANIFEST = 'e1_1_manifest_cub200.json'
CUB_ARRAYS = ('train_base_feats', 'train_base_labels', 'session_feats', 'session_labels', 'test_feats', 'test_labels', 'ckpt_fc')


def sha256_text(lines):
    return hashlib.sha256(''.join(lines).encode('utf-8')).hexdigest()


def label_mapping_sha256(rel_paths):
    """SHA-256 of the file-name -> WordNet-id mapping, one line '<file name>\\t<WordNet id>\\n' per image, sorted by file
    name (the same text is built from valprep.sh of github.com/soumith/imagenetloader.torch for the frozen plan)."""
    pairs = sorted((p.split('/')[-1], p.split('/')[0] if '/' in p else '') for p in rel_paths)
    return sha256_text(f'{n}\t{w}\n' for n, w in pairs)


def duplicate_groups(image_sha256, rel_paths):
    """Groups of images with identical file bytes (SHA-256 of the file), each group sorted, groups sorted."""
    hexes = [bytes(r).hex() for r in np.asarray(image_sha256)]
    count = Counter(hexes)
    groups = {}
    for h, p in zip(hexes, rel_paths):
        if count[h] > 1:
            groups.setdefault(h, []).append(p)
    return sorted(sorted(g) for g in groups.values())


def imagenet_split(z, sp):
    """Build the task inputs from the ImageNet feature arrays z (dict-like) and the split parameters sp."""
    rel = [str(p) for p in np.asarray(z['rel_paths']).tolist()]
    lab = np.asarray(z['labels']).astype(np.int64)
    F = np.asarray(z['feats'])
    n_cls, n_base, way, n_sess = sp['n_classes'], sp['n_base'], sp['way'], sp['n_sessions']
    n_test, n_bv, n_shot = sp['n_test_per_class'], sp['n_base_vector_images'], sp['n_shot']
    assert n_base + way * n_sess == n_cls
    groups = duplicate_groups(z['image_sha256'], rel)
    excluded = sorted(p for g in groups for p in g)
    excl = set(excluded)
    rng = np.random.default_rng(sp['seed'])
    class_perm = rng.permutation(n_cls)                       # task class i = original class class_perm[i]
    task_of = np.empty(n_cls, dtype=np.int64)
    task_of[class_perm] = np.arange(n_cls)
    roles = {}                                                # task class -> dict(test=[...], vec=[...], unused=[...])
    short = []
    for old in range(n_cls):
        idx = [i for i in np.where(lab == old)[0].tolist() if rel[i] not in excl]
        idx = sorted(idx, key=lambda i: rel[i])               # file-name order
        order = [idx[k] for k in rng.permutation(len(idx))]
        c = int(task_of[old])
        need_vec = n_bv if c < n_base else n_shot
        if len(order) < n_test + need_vec:
            short.append([old, len(order)])
        roles[c] = dict(test=order[:n_test], vec=order[n_test:n_test + need_vec], unused=order[n_test + need_vec:])
    lines = []
    tb_idx, tb_lab = [], []
    for c in range(n_base):
        tb_idx += roles[c]['vec']
        tb_lab += [c] * len(roles[c]['vec'])
    lines += [f'train_base\t{c}\t{rel[i]}\n' for i, c in zip(tb_idx, tb_lab)]
    s_idx, s_lab = [], []
    for k in range(n_sess):
        ii, ll = [], []
        for c in range(n_base + way * k, n_base + way * (k + 1)):
            ii += roles[c]['vec']
            ll += [c] * len(roles[c]['vec'])
        s_idx.append(ii)
        s_lab.append(ll)
        lines += [f'session_{k + 1}\t{c}\t{rel[i]}\n' for i, c in zip(ii, ll)]
    t_idx, t_lab = [], []
    for c in range(n_cls):
        t_idx += roles[c]['test']
        t_lab += [c] * len(roles[c]['test'])
    lines += [f'test\t{c}\t{rel[i]}\n' for i, c in zip(t_idx, t_lab)]
    lines += [f'excluded\t-\t{p}\n' for p in excluded]
    ok_shape = all(len(ii) == way * n_shot for ii in s_idx)
    feat = dict(train_base_feats=F[tb_idx], train_base_labels=np.array(tb_lab, dtype=np.int64),
                session_feats=np.stack([F[ii] for ii in s_idx]) if ok_shape else None,
                session_labels=np.array(s_lab, dtype=np.int64) if ok_shape else None,
                test_feats=F[t_idx], test_labels=np.array(t_lab, dtype=np.int64))
    wn = [str(w) for w in np.asarray(z['wnids']).tolist()]
    info = dict(seed=sp['seed'], n_excluded=len(excluded), n_duplicate_groups=len(groups),
                n_train_base=len(tb_idx), n_session_images=[len(ii) for ii in s_idx], n_test=len(t_idx),
                n_unused=sum(len(r['unused']) for r in roles.values()), classes_short=short,
                min_images_per_class_after_exclusion=int(min(len(r['test']) + len(r['vec']) + len(r['unused']) for r in roles.values())),
                class_order_wnids_sha256=sha256_text(f'{wn[o]}\n' for o in class_perm.tolist()),
                first_classes=[wn[o] for o in class_perm[:3].tolist()],
                first_class_of_each_session=[wn[class_perm[n_base + way * k]] for k in range(n_sess)],
                split_sha256=sha256_text(lines))
    return dict(feat=feat, info=info, class_perm=class_perm, excluded=excluded, groups=groups,
                index=dict(train_base=tb_idx, sessions=s_idx, test=t_idx))


# ---------------------------------------------------------------- input checks
def _load_manifest(path):
    if not os.path.exists(path):
        return None, f'manifest {os.path.basename(path)} not found next to the features'
    try:
        with open(path, encoding='utf-8') as f:
            man = json.load(f)
    except (OSError, ValueError) as ex:
        return None, f'manifest {os.path.basename(path)} cannot be read ({type(ex).__name__}: {ex})'
    if not isinstance(man, dict) or not isinstance(man.get('sanity_checks', {}), dict):
        return None, f'manifest {os.path.basename(path)} has an unexpected structure'
    return man, None


def _shape_problems(shapes, expected):
    """E3.3 rule: every expected array present with the expected shape (None = any size in that dimension)."""
    out = []
    for k, v in expected.items():
        got = shapes.get(k)
        if got is None or len(got) != len(v) or any(e is not None and g != e for g, e in zip(got, v)):
            out.append(f'array {k} has shape {got}, expected {v}')
    return out


def imagenet_arrays_sha256(fpath):
    """Array SHA-256 of an ImageNet feature file, as defined by the extraction script (text arrays hashed as UTF-8 lines)."""
    import e1_1_extract_features_imagenet as xi                         # numpy-only at import (torch only in its main)
    with np.load(fpath, allow_pickle=False) as z:
        return xi.arrays_sha256({k: z[k] for k in z.files})


def check_inputs_imagenet(fpath, fhash, cfg_d):
    """Returns (ok, info, details, split); split is None unless every check passed (details['split'] holds the split
    information whenever the split was computed, also when a check after it failed)."""
    import e1_1_extract_features_imagenet as xi
    pin = cfg_d['inputs']
    sp = cfg_d['split']
    problems = []
    man, err = _load_manifest(os.path.join(os.path.dirname(fpath), IMAGENET_MANIFEST))
    if man is None:
        return False, 'ImageNet ' + err + ' | PROBLEMS: ' + err, dict(problems=[err]), None
    with np.load(fpath, allow_pickle=False) as z:
        arrays = {k: z[k] for k in z.files}
    shapes = {k: list(v.shape) for k, v in arrays.items()}
    problems += _shape_problems(shapes, pin['array_shapes'])
    if not problems and len(arrays['wnids']) != sp['n_classes']:
        problems.append(f"{len(arrays['wnids'])} WordNet ids, the split needs {sp['n_classes']} classes")
    if problems:
        return False, 'ImageNet features: PROBLEMS: ' + '; '.join(problems), dict(problems=problems, array_shapes=shapes), None
    sc = man.get('sanity_checks') if isinstance(man.get('sanity_checks'), dict) else {}
    if man.get('features_sha256_of_arrays') != fhash:
        problems.append('features do not match the manifest hash')
    if fhash != pin['features_sha256_of_arrays']:
        problems.append('features are not the file fixed in e34_config.json (array SHA-256)')
    for key in pin['manifest_checks_true']:
        if sc.get(key) is not True:
            problems.append(f'{key} is not true in the manifest')
    code_sha = man.get('code_sha256') if isinstance(man.get('code_sha256'), dict) else {}
    if code_sha.get('e1_1_extract_features_imagenet.py') != pin['extraction_script_sha256']:
        problems.append('the manifest names another extraction script (SHA-256)')
    lab = arrays['labels'].astype(np.int64)
    top1, top5 = xi.top_k(arrays['pred_top5'].astype(np.int64), lab)
    ref1, ref5 = pin['torchvision_metadata_top1_top5_pct']
    if [top1, top5] != [sc.get('backbone_top1_pct'), sc.get('backbone_top5_pct')]:
        problems.append(f'Top-1/Top-5 recomputed from the stored predictions ({top1}/{top5}) differ from the manifest')
    tol = pin['top1_top5_tolerance_pp']
    if abs(top1 - ref1) > tol or abs(top5 - ref5) > tol:
        problems.append(f'Top-1/Top-5 {top1}/{top5} differ from the torchvision metadata by more than {tol} pp')
    wn = [str(w) for w in arrays['wnids'].tolist()]
    if hashlib.sha256('\n'.join(wn).encode('utf-8')).hexdigest() != pin['official_wnids_sha256']:
        problems.append('the WordNet ids are not the official ILSVRC2012 ids (in sorted order)')
    rel = [str(p) for p in arrays['rel_paths'].tolist()]
    if lab.min() < 0 or lab.max() >= len(wn) or not all(p.split('/')[0] == wn[c] for p, c in zip(rel, lab.tolist())):
        problems.append('a label does not match the folder of its image')
    if len(set(rel)) != len(rel):
        problems.append('an image occurs twice in the file list')
    if label_mapping_sha256(rel) != pin['label_mapping_sha256']:
        problems.append('the file-name -> WordNet-id mapping differs from valprep.sh (label_mapping_sha256)')
    groups = duplicate_groups(arrays['image_sha256'], rel)
    if groups != pin['duplicate_groups']:
        problems.append(f'the duplicate images differ from the frozen list ({len(groups)} groups found)')
    split = None
    if not problems:
        split = imagenet_split(arrays, sp)
        si = split['info']
        if si['classes_short']:
            problems.append(f"classes with too few images after the exclusion (original class, images): {si['classes_short'][:5]}")
        if si['split_sha256'] != sp['split_sha256']:
            problems.append('the split differs from the one fixed in e34_config.json (split_sha256)')
    wts = man.get('weights') if isinstance(man.get('weights'), dict) else {}
    info = (f"ImageNet manifest: weights {wts.get('file')} (SHA-256 {str(wts.get('sha256', ''))[:16]}...), "
            f"{sc.get('n_images')} images in {sc.get('n_wnid_folders')} classes, backbone Top-1/Top-5 {top1}/{top5} % (torchvision "
            f"{ref1}/{ref5}), duplicate groups {len(groups)}"
            + (f", split {split['info']['split_sha256'][:16]}..." if split else ''))
    details = dict(features_sha256_of_arrays=fhash, array_shapes=shapes, top1_top5_recomputed=[top1, top5],
                   manifest_checks={k: sc.get(k) for k in pin['manifest_checks_true']}, weights=man.get('weights'),
                   source=man.get('source'), versions=man.get('versions'), n_duplicate_groups=len(groups),
                   split=None if split is None else split['info'], problems=problems)
    ok = not problems
    return ok, info + (' | PROBLEMS: ' + '; '.join(problems) if problems else ' | all input checks passed'), details, (split if ok else None)


def check_inputs_cub200_e34(fpath, fhash, cfg_d):
    """E3.3's CUB-200 input checks (e33_sim.check_inputs_cub200) without the CEC Table 2 gate, which is computed and
    reported as the limitation, plus the pinned file (array SHA-256) and the E3.3 record of the Table 2 differences.
    Returns (ok, info, details)."""
    import e1_1_extract_features_cub200 as xc                          # numpy-only at import (torch is imported in main)
    pin = cfg_d['inputs']
    man, err = _load_manifest(os.path.join(os.path.dirname(fpath), CUB_MANIFEST))
    if man is None:
        return False, 'CUB-200 ' + err + ' | PROBLEMS: ' + err, dict(problems=[err])
    sc = man.get('sanity_checks') if isinstance(man.get('sanity_checks'), dict) else {}
    problems = []
    if man.get('features_sha256_of_arrays') != fhash:
        problems.append('features do not match the manifest hash')
    if fhash != pin['features_sha256_of_arrays']:
        problems.append('features are not the file fixed in e34_config.json (array SHA-256)')
    for key in pin['manifest_checks_true']:
        if sc.get(key) is not True:
            problems.append(f'{key} is not true')
    if man.get('index_list_sha256') != pin['index_list_sha256']:
        problems.append('split lists differ from the standard lists pinned in e34_config.json')
    if sc.get('cec_style_minus_table2_pp') != pin['e33_recorded_minus_table2_pp']:
        problems.append('the Table 2 differences in the manifest are not the ones recorded by E3.3 (another file?)')
    with np.load(fpath) as z:
        arr = {k: z[k] for k in CUB_ARRAYS if k in z.files}
    shapes = {k: list(v.shape) for k, v in arr.items()}
    problems += _shape_problems(shapes, pin['array_shapes'])
    if 'test_labels' in arr and not bool((np.diff(arr['test_labels']) >= 0).all()):
        problems.append('test images are not in class-major order')
    recomputed, table_cmp = None, None
    if not any(p.startswith('array ') or p.startswith('test images') for p in problems):
        try:
            recomputed = xc.software_checks(arr['train_base_feats'], arr['train_base_labels'], arr['session_feats'], arr['session_labels'],
                                            arr['test_feats'], arr['test_labels'], arr['ckpt_fc'])
        except Exception as ex:                                            # malformed arrays: report, do not crash
            problems.append(f'software checks could not be computed from the features ({type(ex).__name__}: {ex})')
    if recomputed is not None:
        rtol = pin['recompute_tolerance_pp']
        for key in ('software_acc_class_mean_cosine_per_session', 'software_acc_cec_style_batch100_per_session'):
            a, b = recomputed.get(key), sc.get(key)
            try:
                same = isinstance(b, list) and len(a) == len(b) and all(abs(round(x - float(y), 2)) <= rtol for x, y in zip(a, b))
            except (TypeError, ValueError):
                same = False
            if not same:
                problems.append(f'{key} recomputed from the features differs from the manifest by more than {rtol} pp (or is missing)')
        table = pin['cec_table2_decoupled_cosine']
        rec_diff = [round(a - b, 2) for a, b in zip(recomputed['software_acc_cec_style_batch100_per_session'], table)]
        man_diff = sc.get('cec_style_minus_table2_pp')
        try:
            over = [s + 1 for s, d in enumerate(man_diff or []) if s >= 1 and abs(float(d)) > pin['table2_tolerance_pp']]
        except (TypeError, ValueError):                                    # malformed manifest values: already a listed problem
            over = None
        table_cmp = dict(table2=table, manifest_cec_style=sc.get('software_acc_cec_style_batch100_per_session'),
                         recomputed_cec_style=recomputed['software_acc_cec_style_batch100_per_session'],
                         manifest_minus_table2_pp=man_diff, recomputed_minus_table2_pp=rec_diff, sessions_over_1pp=over,
                         note='reported as the limitation of the CUB-200 features; not a gate in E3.4')
    lim = ('not computed' if table_cmp is None else
           f"CEC-style accuracy minus CEC Table 2 {table_cmp['manifest_minus_table2_pp']} (sessions over 1 pp: {table_cmp['sessions_over_1pp']})")
    info = (f"CUB-200 manifest: checkpoint {man.get('ckpt')} (SHA-256 {str(man.get('ckpt_sha256', ''))[:16]}...), counts {sc.get('counts')}, "
            f"fc shape {sc.get('ckpt_fc_shape')}; LIMITATION (reported, not a gate in E3.4): {lim}")
    details = dict(manifest_checks={k: sc.get(k) for k in pin['manifest_checks_true']}, array_shapes=shapes, recomputed=recomputed,
                   table2_comparison=table_cmp, ckpt=man.get('ckpt'), ckpt_sha256=man.get('ckpt_sha256'),
                   source_archive=man.get('source_archive'), versions=man.get('versions'), run=man.get('run'),
                   cos_ckpt_fc_vs_class_means_min_mean=sc.get('cos_ckpt_fc_vs_class_means_min_mean'), problems=problems)
    return (not problems), info + (' | PROBLEMS: ' + '; '.join(problems) if problems else ' | all other input checks passed'), details
