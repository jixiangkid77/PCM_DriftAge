# PCM_DriftAge

Code, data and run records of my study of **drift-induced recency bias in phase change memory explicit memories for
few-shot class-incremental learning**, and of session-wise recalibration against it.

In few-shot class-incremental learning (FSCIL) with an explicit memory in phase change memory (PCM), the class vectors
of each session are programmed when that session arrives. Conductance drift follows a power law of the time since
programming, so vectors programmed at different times have decayed by different factors when they are read together,
and recognition shifts toward the most recently programmed classes. This repository holds the simulations that measure
this bias and test ways to compensate it, the register transfer level (RTL) design of a session-wise recalibration unit
with its synthesis and layout in the open-source sky130 130 nm technology, and the cost comparison with full
reprogramming at every session.

## Layout

```
PCM_DriftAge/
├── README.md, LICENSE, THIRD_PARTY_NOTICES.md, requirements.txt
└── experiments/
    ├── probe/        E0.1, E0.2   analytic check and Omniglot probe (illustrative drift parameters)
    ├── e1_fscil/     E0.3, E0.4, E1   device model, backbone features, FSCIL simulation
    │   ├── features/     features of the four datasets and their manifests
    │   └── index_list/   the standard FSCIL session lists
    ├── e2_comp/      E2, E2.1     compensation, calibration granularity and logarithmic clock
    ├── e3_sens/      E3 to E3.4   mechanism, sensitivity, alternatives, CUB-200, ImageNet
    ├── e4_hw/        E4 to E4.3   the recalibration unit: rtl/, tb/, sim/, synth/
    ├── e5_cost/      E5           cost of full reprogramming at every session
    └── paper_figs/   numbers and tables (out/) and figures (figures/) computed from the result files
```

The step folders keep one log per run in `logs/` and the outputs in `results/`. The layout is the working layout: scripts reach each
other by relative paths (for example `e2_comp` imports the device model and the simulation engine from `../e1_fscil`),
so it must not be flattened.

## Experiments

| Step | Folder | Purpose | Main script | Plan |
|---|---|---|---|---|
| E0.1, E0.2 | `probe` | Does session-by-session programming bias recognition, with illustrative drift parameters? | `run_all.py` | |
| E0.3 | `e1_fscil` | Does the NumPy device model reproduce the PCM noise models of aihwkit 1.1.0? | `e0_3_validate_pcm_model.py` | |
| E0.4 | `e1_fscil` | Does the bias appear in the Omniglot probe with the measurement-calibrated device models? | `e0_4_realistic_probe.py` | |
| E1.1 | `e1_fscil` | Features of the frozen CEC backbones (CIFAR-100, miniImageNet, CUB-200) and of torchvision ResNet-18 (ImageNet-1K validation set) | `e1_1_extract_features*.py`, `e1_1_*colab.ipynb` | |
| E1.2 | `e1_fscil` | Is the recency bias present on CIFAR-100, by the threshold fixed in the plan (decision G0)? | `e1_2_g0_simulation.py` | `e1_config.json` |
| E2 | `e2_comp` | Does session-wise recalibration remove the bias; which granularity and which logarithmic clock suffice; does a single-exponent law predict the gain ratios? | `e2_simulation.py` | `e2_config.json` |
| E2.1 | `e2_comp` | Cross-platform re-run, and where the residual of recalibration comes from (exploratory) | `e21_compare.py`, `e21_mechanism.py` | |
| E3 | `e3_sens` | Mechanism of the residual, sensitivity, open versus closed loop, a programming-range remedy | `e3_simulation.py` | `e3_config.json` |
| E3.1 | `e3_sens` | Why the programming-range remedy fails (exploratory) | `e31_floor.py`, `e31b_pair.py` | |
| E3.2 | `e3_sens` | TEEN, dynamic weight aligning and cosine normalization; open versus closed loop on miniImageNet | `e32_simulation.py` | `e32_config.json` |
| E3.3 | `e3_sens` | Column normalization at read-out against session-wise recalibration (CIFAR-100, miniImageNet; the CUB-200 run stopped at its input checks) | `e33_simulation.py` | `e33_config.json` |
| E3.4 | `e3_sens` | ImageNet-scale stress evaluation of the memory; CUB-200 | `e34_simulation.py`, `e34_scale.py` | `e34_config.json` |
| E4 | `e4_hw` | The recalibration unit: accuracy of its integer arithmetic (part A), synthesis and timing (B), cost (C) | `sim/e4_parta.py`, `synth/run_synth.py`, `sim/e4_cost.py` | `e4_config.json` |
| E4.1 | `e4_hw` | Timing optimization by gate sizing and buffering; power | `synth/run_synth_e41.py` | `e41_config.json` |
| E4.2 | `e4_hw` | Placement, clock tree, routing and parasitic extraction | `synth/run_pnr_e42.py` | `e42_config.json` |
| E4.3 | `e4_hw` | As E4.2, with the placement density tied to the core utilization | `synth/run_pnr_e43.py` | `e43_config.json` |
| E5 | `e5_cost` | Cost of full reprogramming at every session against the recalibration rule (analytic) | `e5_cost.py` | `e5_config.json` |

The docstring at the top of each main script states its inputs, outputs and usage. Most steps start with a self-test on synthetic data
(`*_selftest.py`, or `--selftest`); its log is kept with the others and contains no result.

## Frozen plans

Every step with a plan file (the "Plan" column) fixed it before the step produced any number on real data. The plan
sets the settings, the seeds and the decision rules; the scripts apply the rules and write the decisions
(`results/*decision*`, `results/E4*_results.*`, `results/E5_results.*`). The canonical SHA-256 of a plan,
`json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(',', ':'))` in UTF-8, is printed in every log of the
step, and later steps check the SHA-256 of the plans, code files and results they depend on. The plans of E1.2 to E3.3
call themselves a pre-registration; like the later ones, they were fixed and hashed before the runs, not registered on
a public platform.

For the same reason the plans, code, logs and results are kept exactly as they were run. The real runs of E4 (parts A
and B), E4.1 to E4.3 and E5 do not start without the time at which the plan was confirmed
(`--kid_confirmed "YYYY-MM-DD HH:MM"`, printed in their logs); E4.2, E4.3 and E5 also require the plan's SHA-256
(`--config_sha`).

## Data

The four feature files are the inputs of every simulation from E1.2 on. Each manifest `e1_1_manifest_<dataset>.json`
records the backbone weights, the sanity checks and the SHA-256 of the arrays, which the simulations verify.

| File (`experiments/e1_fscil/features/`) | Bytes | SHA-256 of the file | Source |
|---|---|---|---|
| `features_cifar100_cec.npz` | 10,882,344 | `1da4c97e2b1e88fd8715f061b24b362318998488c5e5caf6cd94c9e532acce1d` | CIFAR-100, CEC ResNet-20 (64-d) |
| `features_mini_imagenet_cec.npz` | 83,099,944 | `fbb334b2f94cbb11e55239f6c513f8eb3fd228292fac73edc697aa92af414f31` | miniImageNet, CEC ResNet-18 (512-d) |
| `features_cub200_cec.npz` | 19,548,408 | `011b94e5709c5ba76f278a3fab079e7434b87f0741b6edd714d72641d4ea0ba8` | CUB-200-2011, CEC ResNet-18 (512-d) |
| `features_imagenet_val_r18.npz` | 114,590,002 | `84c4581ada5a245b2e04eca03bcd660ce9b021645a028f8d74314f5a048166df` | ImageNet-1K validation set, torchvision ResNet-18 (512-d) |

The ImageNet file exceeds the 100 MiB file limit of a GitHub repository. It is attached to the release
[`data-v1`](https://github.com/jixiangkid77/PCM_DriftAge/releases/tag/data-v1) of this repository; put it into
`experiments/e1_fscil/features/` before running E3.4.

The CUB-200 features differ from the accuracy reported for the CEC backbone by more than one percentage point in two
sessions; E3.3 therefore stopped at its input checks, and E3.4 uses them with this limitation.

The features are derived from the datasets for non-commercial research use; no image is included, and the terms of
CIFAR-100, miniImageNet (a subset of ImageNet), CUB-200-2011 and ImageNet apply.

Not included, because they belong to others; the manifests and plans record each file and its checksum:

| Item | Used by | Where to get it |
|---|---|---|
| CIFAR-100, CUB-200-2011 | E1.1 | the official archives (MD5 sums in `e1_1_manifest_cifar100.json` and `e1_1_cub200_source.json`) |
| miniImageNet, CEC base-session checkpoints | E1.1 | the links in the CEC repository, https://github.com/icoz69/CEC-CVPR2021 (checkpoint SHA-256 in the manifests) |
| ImageNet-1K validation images, ResNet-18 weights | E1.1 | Kaggle dataset `titericz/imagenet1k-val` (`e1_1_imagenet_source.json`); torchvision `ResNet18_Weights.IMAGENET1K_V1` |
| Omniglot | E0.2, E0.4 | downloaded by `probe/e0_2_get_omniglot.py` and `e1_fscil/e0_4_prepare_omniglot.py` |
| sky130 cell libraries and LEF files | E4 to E5 | `e4_hw/e4_config.json`, `part_b.pdk_sources` and `part_b.pdk_sha256` |
| OpenRCX rules file | E4.2, E4.3 | `e4_hw/e42_config.json`, `flow.extraction` (URL and SHA-256) |
| sky130 SRAM macros | E5 | `python e5_cost.py --fetch_sram sram_macros` (URLs and SHA-256 in `e5_config.json`) |

## Platforms

Features were extracted on Google Colab, those of CUB-200 on Windows. The simulations ran on Google Colab, on Linux
(NumPy with OpenBLAS) and on Windows (NumPy with MKL), with one BLAS thread (the probe's second embedding was trained
with two on purpose). Where a step was run on more than
one platform, every log is kept: the suffix `_pc` marks Windows and `_linux` marks Linux, and a log without such a
suffix belongs to the files in `results/`.

E2 and the miniImageNet part of E3 were run on Windows (`results/`) and again on Linux (`results_linux/`). The
verdicts agree, and the numbers in the decision files differ by at most 1.2e-14. E3 on CIFAR-100, E3.2, E4, E5 and `paper_figs` read
the Linux files, and E5 checks the SHA-256 of two of them. One printed value falls on a rounding boundary: the trend slope 4.325 of the E2
reallocation test is printed as 4.33 on Windows and 4.32 on Linux. To repeat E5 exactly, copy
`e2_comp/results_linux/e2_*_CL2N_PCMLike.npz` into `e2_comp/results/` first (`git checkout -- experiments/e2_comp/results`
restores the Windows files); E3.2 and E4 part A take the folder as `--e2_results_dir` and `--e2_results`.

## Reproducing

Python 3.10 to 3.13 with the packages in `requirements.txt`. The simulation steps are run through the `run_step.py`
of their folder, which pins the BLAS threads to 1 and writes `logs/<script>[_tag].log` with the run time, the software
versions and the exit status (the probe uses `run_all.py`; E5 writes its own log):

```
cd experiments/e2_comp
python run_step.py --tag rerun e2_selftest.py
python run_step.py --tag cifar100_rerun e2_simulation.py --dataset cifar100 --results_dir results_rerun
```

The steps build on each other in the order of the table. `run_step.py` and most scripts overwrite files of the same
name, so a repetition needs a new `--tag` and, where the script offers it, a new `--results_dir` (E1.2, E2, E3 to E3.4,
E4 part A); E4.2 and E4.3 refuse to overwrite and are repeated in a copy of the tree.

`paper_figs` needs only files in this repository (the figures use the Liberation Sans and Liberation Serif fonts):

```
cd experiments/paper_figs
python gen_numbers.py        # out/numbers.tex, out/tables/, out/numbers_ledger.csv (value and source of every number)
python make_figures.py       # figures/fig2 to fig9 and fig11
python fig1_concept.py
python fig10_hw.py
```

The hardware steps (E4 to E4.3) were run on Linux with Icarus Verilog 12.0, Yosys 0.69
(`yowasp-yosys==0.69.0.0.post1233`) and OpenROAD with OpenSTA 2.7.0 (`openroad==0.0.1`, which provides `openroadpy`),
installed in a separate virtual environment; the plans pin the Yosys, OpenSTA and OpenROAD versions, and a run with
other versions is marked invalid.

## What is not here

No measured hardware. Drift is simulated with NumPy re-implementations of the PCM-like and Hermes statistical models
of aihwkit 1.1.0, which are fitted to measured devices; the recalibration unit is synthesized, placed and routed in
sky130 and timed at the typical and slow corners, not fabricated. The layout has no power grid, fillers or DRC/LVS
sign-off, and its parasitics come from one nominal RC corner; the layout databases are not included, only the scripts,
logs and results. Temperature is not modeled.

## License

MIT, see `LICENSE`. Third-party material is listed in `THIRD_PARTY_NOTICES.md`.
