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

The steps added for the revision of the manuscript (E3.5 to E3.9, E4.4, E5.1 and E6 to E9) extend this to a second
backbone, to random class episodes, to temperature, to the peripheral circuits of the read path, to the read-out
statistic of the calibration, to refresh schedules and to the unit of the temperature-aware rule.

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
    ├── e3_sens/      E3 to E3.4, E3.6, E3.6R, E3.8, E3.9   mechanism, sensitivity, alternatives, CUB-200, ImageNet, session slots
    ├── e4_hw/        E4 to E4.4   the recalibration units: rtl/, tb/, sim/, synth/
    ├── e5_cost/      E5, E5.1     cost of full reprogramming at every session; refresh schedules
    ├── e35_backbone/ E3.5, E3.5.1 second backbone (C-FSCIL, CIFAR-100)
    ├── e37_frontier/ E3.7 to E3.7.2   what the uncompensated bias gains, and what fixed gains give
    ├── e6_temp/      E6 to E6.4   temperature: calibration schedules, trigger, accuracy
    ├── e7_readout/   E7, E7.1     the read-out statistic of the calibration, remedies for the residual
    ├── e8_periph/    E8 to E8.6   converters, calibration reads, offsets, IR drop
    ├── e9_sampling/  E9           random class episodes crossed with device seeds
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
| E5.1 | `e5_cost` | Partial and periodic refresh of old sessions against the rule: accuracy recovered against the weights programmed (a refresh is modeled as an exact re-programming, so the results are upper bounds) | `e51_simulation.py` | `e51_config.json` |
| E3.5 | `e35_backbone` | Do the bias, its removal and the gain law hold with a backbone trained by another method (C-FSCIL, CIFAR-100)? | `e35_0_prepare_upstream.py`, `e35_1_extract_features.py`, `e35_colab.ipynb`, `e35_simulation.py` | `e35_config.json` |
| E3.5.1 | `e35_backbone` | The random class episodes of E9 on the second backbone | `e35_2_extract_novel_train.py`, `e35_2_colab.ipynb`, `e351_simulation.py` | `e351_config.json` |
| E3.6 | `e3_sens` | Descriptive additions on the device seeds of E3.3: the policies held on the clock, the software reference, sessions one hour apart, drift exponents scaled down | `e36_simulation.py` | `e36_config.json` |
| E3.6R | `e3_sens` | Tables that re-read frozen result files (deficit after every session, base / older novel / newest session, decomposition of the harmonic mean); column normalization held on the clock | `e36r_reports.py`, `e36r_cndr.py`, `e36r_software.py` | `e36r_config.json` |
| E3.7 to E3.7.2 | `e37_frontier` | Is the uncompensated bias a useful trade-off between base and novel classes, and what do one, two or one-per-session fixed gains give? | `e37_simulation.py`, `e371_simulation.py`, `e372_simulation.py` | `e37_config.json`, `e371_config.json`, `e372_config.json` |
| E3.8 | `e3_sens` | Mapping headroom 1.25x and drift-exponent scale 1.5, the two sensitivity levels the E1 plan had left for later | `e38_simulation.py` | `e38_config.json` |
| E3.9 | `e3_sens` | Fewer session slots than sessions: one shared gain for the oldest sessions | `e39_simulation.py` | `e39_config.json` |
| E4.4 | `e4_hw` | The unit of the temperature-aware rule (joint reads, trigger input, read request, restarted clock: `rtl/swr_unit_t.v`) and a column-normalization unit (`rtl/swr_cnd.v`): synthesis, layout and timing | `sim/e44_selftest_rtl.py`, `synth/run_synth_e44.py` | `e44_config.json` |
| E6 | `e6_temp` | First-order temperature sensitivity of the session gains under a model built from published relations; calibration schedules under temperature steps | `e6_simulation.py` | `e6_config.json` |
| E6.1 | `e6_temp` | The rule with a temperature trigger as a whole: thresholds, clock ratios, ramps, excursions and daily cycles | `e61_simulation.py` | `e61_config.json` |
| E6.2 | `e6_temp` | The gaps left by E6.1: fast temperature changes, a shorter first delay, the Hermes model | `e62_simulation.py` | `e62_config.json` |
| E6.3 | `e6_temp` | With read noise: the cost of joint reads at constant temperature (part J) and the accuracy of the rule under temperature histories (part A) | `e63_simulation.py` | `e63_config.json` |
| E6.4 | `e6_temp` | The rule against recalibration before every evaluation under the same temperature history, on new devices | `e64_simulation.py` | `e64_config.json` |
| E7 | `e7_readout` | The read-out statistic of the calibration as an estimator of the gain; a second correction term, conductance-aware grouping and selective refresh against the residual | `e7_simulation.py` | `e7_config.json` |
| E7.1 | `e7_readout` | The residual with the Hermes model on CIFAR-100 | `e71_simulation.py` | `e71_config.json` |
| E8 | `e8_periph` | Converters on the score path, the calibration read, calibration noise and errors of the session gains; checks made after the run are in `followup/` | `e8_simulation.py` | `e8_config.json` |
| E8.1 | `e8_periph` | Input range of the converter, static column mismatch, the calibration reads, converters and reads on random episodes | `e81_simulation.py` | `e81_config.json` |
| E8.2 | `e8_periph` | Errors of the calibration read that differ between the reference read and the current read (offset, gain), and the transfer of the converter | `e82_simulation.py` | `e82_config.json` |
| E8.3 | `e8_periph` | IR drop on the score path, with a NumPy port of the time-domain IR-drop tile of aihwkit 1.2.0 | `e83_simulation.py`, `e83_irdrop.py` | `e83_config.json` |
| E8.4 | `e8_periph` | Tolerance to a shift of the calibration converter between the reference read and the current read | `e84_simulation.py` | `e84_config.json` |
| E8.5 | `e8_periph` | The read-out of the IR-drop tile on random episodes | `e85_simulation.py` | `e85_config.json` |
| E8.6 | `e8_periph` | The cells of E8.1 on the features of the second backbone | `e86_simulation.py` | `e86_config.json` |
| E9 | `e9_sampling` | Random class episodes crossed with device seeds, so that the intervals cover both sources of variability | `e9_1_extract_novel_train.py`, `e9_1_colab.ipynb`, `e9_simulation.py` | `e9_config.json` |

The docstring at the top of each main script states its inputs, outputs and usage. Most steps start with a self-test on synthetic data
(`*_selftest.py`, or `--selftest`); its log is kept with the others and contains no result.

## Frozen plans

Every step with a plan file (the "Plan" column) fixed it before the step produced any number on real data. The plan
sets the settings, the seeds and the decision rules; the scripts apply the rules and write the decisions
(`results/*decision*`, `results/E4*_results.*`, `results/E5_results.*`). The canonical SHA-256 of a plan,
`json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(',', ':'))` in UTF-8, is printed in every log of the
step, and later steps check the SHA-256 of the plans, code files and results they depend on. The plans of E1.2 to E3.3
call themselves a pre-registration; like the later ones, they were fixed and hashed before the runs, not registered on
a public platform. [`PRESPECIFIED_DECISIONS.md`](PRESPECIFIED_DECISIONS.md) lists every decision of these plans with its
outcome, and every point in which the runs or the paper depart from a plan.

For the same reason the plans, code, logs and results are kept exactly as they were run. The real runs of E4 (parts A
and B), E4.1 to E4.3 and E5 do not start without the time at which the plan was confirmed
(`--kid_confirmed "YYYY-MM-DD HH:MM"`, printed in their logs); E4.2, E4.3 and E5 also require the plan's SHA-256
(`--config_sha`).

The plans of the revision steps (E3.5 to E9) work the same way. Their field `frozen` (or `status`) gives the time at
which the plan was fixed and, in the later ones, the reviews made before that and what changed between the drafts.
E3.6 and E5.1 state no decision; their plans fix what is reported. Long steps ran in blocks (`--block i/n`): every
block has its own log and array file, and a merge step checks the blocks and writes the result files.

In the later steps, every log that prints the digest of its plan prints that of the plan file in this repository, with
one kind of exception: 14 logs of self-tests, regressions and toy runs that were made before the plan was frozen
(E3.5.1, E3.6R, E3.8, E4.4, E8.6) print the digest of the draft of that time and the word DRAFT in the same line.

Departures from the plans or their records that a reader meets in the files (Appendix B of the paper lists all of
them):

- The headers of the result files of E1.2 to E3.3 call their rules registered; the plans were fixed and hashed, not
  registered.
- The frozen plan of E6.1 contains three wrong entries (one on a setting that was run, two on outcomes known before
  freezing); they are left as they are.
- The frozen plan of E3.8 still carries the version field of its fourth draft.
- The freeze time typed into the plan of E3.9 (17:40) is later than that of the frozen file (17:30:48), which
  precedes the first run (17:31:07).
- For converter A, the trimming level computed by the frozen code of E8.6 differs from the level defined in the text
  of its plan; both are reported.
- The RTL self-test of E4.4 first stopped at its pin check, before any test, because the run copy lacked pinned files;
  it was run once more on the completed copy (`logs/e44_selftest_rtl_final_attempt1.log` and
  `logs/e44_selftest_rtl_final.log`).
- A draft-stage test of E8.6 touched the real features with device seeds 430 to 439, in a block deleted unread; these
  seeds were retired.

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

The revision adds four feature files, each with a manifest in the same folder:

| File (`experiments/`) | Bytes | SHA-256 of the file | Source |
|---|---|---|---|
| `e35_backbone/features/features_cifar100_cfscil.npz` | 82,895,144 | `d0e53360ac88627748ee7f03f4bfbde0ca09c483f8ed48d561cf21303cccb18b` | CIFAR-100, C-FSCIL ResNet-12 (512-d), trained once with the code of its authors |
| `e35_backbone/features/features_cifar100_cfscil_novel_train.npz` | 41,280,822 | `900fff91a3870482c1bce883738d93404448a0812c87985f0f0b468f44af7d8f` | the same backbone, all training images of the novel classes (E3.5.1) |
| `e9_sampling/features/features_cifar100_cec_novel_train.npz` | 5,440,822 | `513988dc321b43ca978ec0c18fecb06424f5512754789bcd84bdbe5212f1d675` | CIFAR-100, CEC backbone, all training images of the novel classes (E9) |
| `e9_sampling/features/features_mini_imagenet_cec_novel_train.npz` | 41,280,822 | `a0f66fca8580e0f64ebcd04efb22bc0d6985caa685867c77caea8e0e1c2b26f1` | miniImageNet, CEC backbone, all training images of the novel classes (E9) |

The arrays of the single blocks of the long steps (E3.5.1, E6, E6.1 to E6.4, E8.5, E8.6; 139 files, 589 MB) are not
in the repository: the merged arrays `*_runs.npz` built from them are. The block files are attached to the release
[`data-v2`](https://github.com/jixiangkid77/PCM_DriftAge/releases/tag/data-v2) as `PCM_DriftAge_blocks_v2_part1.zip`
and `PCM_DriftAge_blocks_v2_part2.zip`; unpack them at the top of the repository to repeat a merge step.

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
| C-FSCIL code and the checkpoint trained with it | E3.5 | https://github.com/IBM/constrained-FSCIL at the commit named in `e35_0_prepare_upstream.py`, which adapts a clone to current NumPy and PyTorch; `e35_config.json` gives the training settings |
| Omniglot | E0.2, E0.4 | downloaded by `probe/e0_2_get_omniglot.py` and `e1_fscil/e0_4_prepare_omniglot.py` |
| sky130 cell libraries and LEF files | E4 to E4.4, E5 | `e4_hw/e4_config.json`, `part_b.pdk_sources` and `part_b.pdk_sha256` |
| OpenRCX rules file | E4.2 to E4.4 | `e4_hw/e42_config.json`, `flow.extraction` (URL and SHA-256) |
| sky130 SRAM macros | E5 | `python e5_cost.py --fetch_sram sram_macros` (URLs and SHA-256 in `e5_config.json`) |

## Tables and figures of the paper

The numbering is that of the current version of the paper. A plan is named in the paper by its file: e2 is
`e2_config.json`, e351 is `e351_config.json`.

| In the paper | Steps | Where |
|---|---|---|
| Fig. 1, Fig. 2 | none (schematic) | `paper_figs/fig1_concept_v7.py`, `paper_figs/fig_workflow_v7.py` |
| Fig. 3 (time course), Fig. 4 (redistribution), Fig. 6 (policies) | E2 | `e2_comp/results_linux/e2_*_CL2N_PCMLike.npz`; `make_figures.py` (`fig2`, `fig3`, `fig5`) |
| Fig. 5 (gain-ratio law), Fig. 7 (granularity and clock) | E2 | `e2_comp/results_linux/E2_decision_cifar100.json`, `E2_replication_mini_imagenet.json`; `make_figures.py` (`fig4`, `fig6`) |
| Fig. 8 (residual) | E3 | `e3_sens/results/E3_decision_*.json`; `make_figures.py` (`fig7`) |
| Fig. 9 (measured against open-loop gains) | E3, E3.2 | `e3_sens/results/E3_decision_cifar100.json`, `E32_decision_mini_imagenet.json`, `e3_cifar100_S.npz`, `e32_mini_imagenet_O.npz`; `make_figures.py` (`fig8`) |
| Fig. 10 (robustness) | E3.2, E3.4 | `e3_sens/results/E32_decision_*.json`, `E34_decision_*.json`; `make_figures.py` (`fig9`) |
| Fig. 11 (recalibration unit) | E4.1, E4.3, E4.4 | `e4_hw/results/E41_results.json`, `E43_results.json`, `E44_*`; `paper_figs/fig10_hw_e44_v7.py` |
| Fig. 12 (cost of full reprogramming) | E5 | `e5_cost/results/E5_results.json`; `make_figures.py` (`fig11`) |
| Table 4 (benchmarks) | E1.1 | `e1_fscil/features/` |
| Table 6 and the means over random episodes in the text | E9 | `e9_sampling/results/` |
| Table 7 (all policies) | E3.6 (rows on device seeds 10 to 19, the seeds of E3.3), E3.6R (software row), E5.1 (refresh rows), E6.3 part J (rule row), E9 (episode rows), E4.1 and E4.4 (digital cost), E2 (device seeds 0 to 9 in the note) | `e3_sens/results/E36_*`, `E36R_*`; `e5_cost/results/E51_*`; `e6_temp/results/E63_J*`; `e9_sampling/results/`; `e4_hw/results/` |
| Table 8 (read-out statistic and remedies) | E7, E7.1 | `e7_readout/results/` |
| Table 9 (second backbone) | E3.5, E3.5.1, E8.6; E3.6R for the all-class and HM change on device seeds 30 to 39 (item E35 of its summary); E8.1 for the column on the first backbone | `e35_backbone/results/`, `e3_sens/results/E36R_summary.*`, `e8_periph/results/E86_*`, `E81_*` |
| Table 10 (peripheral circuits) | E8, E8.1 to E8.5 | `e8_periph/results/`, `e8_periph/followup/` |
| Table 11 (calibration schedules under temperature) | E6, E6.1, E6.2 (gain error), E6.3 part A and E6.4 (accuracy) | `e6_temp/results/` |
| Table 12 | E6.4 | `e6_temp/results/E64_*_statement.txt` (the statement in full), `E64_*` |
| Tables 14 and 15 (decisions) | every step with a plan | the decision and summary files in each `results/` |
| Text: what the uncompensated bias gains | E3.7 to E3.7.2 | `e37_frontier/results/` |
| Text: session slots | E3.9 | `e3_sens/results/E39_*` |
| Text: sessions one hour apart, smaller drift exponents, mapping headroom | E3.6, E3.8 | `e3_sens/results/E36_*`, `E38_*` |

## Platforms

Features were extracted on Google Colab, those of CUB-200 on Windows. The simulations ran on Google Colab, on Linux
(NumPy with OpenBLAS) and on Windows (NumPy with MKL), with one BLAS thread (the probe's second embedding was trained
with two on purpose). Where a step was run on more than
one platform, every log is kept: the suffix `_pc` marks Windows and `_linux` marks Linux, and a log without such a
suffix belongs to the files in `results/`.

The revision steps were run on Linux (x86_64, NumPy with OpenBLAS, one BLAS thread). Four parts ran on Google Colab:
the training of the second backbone and its feature extraction (E3.5), the feature extraction of E9, blocks of E6.2
and the ImageNet part of E3.6R. The header of every log gives the Python, NumPy and BLAS versions of its run.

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

A step that ran in blocks is repeated block by block and then merged, for example E6.4 on CIFAR-100 (`<h>` is the
SHA-256 of `e64_config.json`; the docstring of each script lists its commands):

```
cd experiments/e6_temp
python run_step.py --tag S0_cifar100_block1of2 e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --block 1/2
python run_step.py --tag S0_cifar100_block2of2 e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --block 2/2
python run_step.py --tag S0_cifar100_merge e64_simulation.py --plan_sha256 <h> --dataset cifar100 --setting 0 --merge 2
```

`paper_figs` needs only files in this repository (the figures use the Liberation Sans and Liberation Serif fonts):

```
cd experiments/paper_figs
python gen_numbers.py        # out/numbers.tex, out/tables/, out/numbers_ledger.csv (value and source of every number)
python make_figures.py       # figures/fig2 to fig9 and fig11
python fig1_concept.py
python fig10_hw.py
python fig1_concept_v7.py    # the three figures redrawn or added for the revised manuscript
python fig_workflow_v7.py
python fig10_hw_e44_v7.py
```

`gen_numbers.py`, `out/`, `fig1_concept.py` and `fig10_hw.py` belong to the first submitted version of the manuscript. For
the revised manuscript, `make_figures.py` was changed in three figures (`fig3_redistribution`, `fig5_compensation`,
`fig8_open_loop`), and the
scripts with the suffix `_v7` draw the concept figure, the new workflow figure and the hardware figure with the units of
E4.4; the scripts without a suffix or with `_v6` next to them are their earlier versions, which the docstrings refer
to. The revised manuscript numbers its figures 1 to 12: the workflow figure is Fig. 2, so `fig2_sawtooth` to
`fig9_robustness` are Figs. 3 to 10, `fig10_hardware_v7` is Fig. 11 and `fig11_cost` is Fig. 12. Its tables were
compiled from the result files of the steps (`results/*.json` and `results/*.txt`), not by `gen_numbers.py`; Appendix B
of the manuscript names the step behind every decision.

The hardware steps (E4 to E4.4) were run on Linux with Icarus Verilog 12.0, Yosys 0.69
(`yowasp-yosys==0.69.0.0.post1233`) and OpenROAD with OpenSTA 2.7.0 (`openroad==0.0.1`, which provides `openroadpy`),
installed in a separate virtual environment; the plans pin the Yosys, OpenSTA and OpenROAD versions, and a run with
other versions is marked invalid.

## What is not here

No measured hardware. Drift is simulated with NumPy re-implementations of the PCM-like and Hermes statistical models
of aihwkit 1.1.0, which are fitted to measured devices; the recalibration unit is synthesized, placed and routed in
sky130 and timed at the typical and slow corners, not fabricated. The layout has no power grid, fillers or DRC/LVS
sign-off, and its parasitics come from one nominal RC corner; the layout databases are not included, only the scripts,
logs and results. Temperature is not measured either: the E6 steps use a model built from published relations
(`e6_temp/e6_config.json`), and the converters and wires of E8 are behavioral models.

## License

MIT, see `LICENSE`. Third-party material is listed in `THIRD_PARTY_NOTICES.md`.
