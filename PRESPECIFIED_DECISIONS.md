# Pre-specified decisions and deviations

This file lists every decision rule that I fixed in a plan before the corresponding simulation ran, with its outcome, and every point in which the simulations or the paper depart from a plan or from its record. Outcomes that did not meet a rule are listed like those that did.

Each simulation is named by its configuration file (for example, e2 for `e2_config.json`). The frozen plans with their digests and freeze times, the run logs, and the result files with every cell are in this repository. They document that each plan was frozen before its run; as the plans were not registered on a public platform, they cannot prove it. The simulations e36, e5, e51, and e36r (except one branch rule) are descriptive and have no decision. Section and table numbers refer to the paper.

## Table A. Pre-specified decisions: e1 to e5

(device seeds in parentheses, 0 to 9 where none are given; CIFAR-100 / miniImageNet where both are named; temperature labels hold in the first-order model of Section V-B). Outcome: met; not met (also for the labels not shown, undecided, inconclusive, and contradicted); not evaluable (the precondition of the rule was not met); level or selection for rules that return one.

| Plan | Question | Label | Outcome |
|---|---|---|---|
| e1 | stop rule of Section V-D (CIFAR-100) | passed (8.36 pp, SE 0.24; Section VI-A) | met |
| e2 | S2 equivalent to Hs in the 28 tests | CIFAR-100: equivalence fails (one interval crosses the margin, an over-correction; equivalent with the SAME read model); miniImageNet equivalent | not met; met; met |
| e2 | coarsest grouping and smallest clock ratio equivalent to their controls; r=1.2 within 1 pp of S2 (secondary) | CIFAR-100: none; miniImageNet replication: not evaluable; secondary: passed on both | not met; not evaluable; met |
| e2 | S3 reverses the bias; S0 and S1 predict identically; the newest session gains, older ones lose; the same on miniImageNet | all hold (novel-class accuracy of S3 minus S2 at 7 days -2.02 / -2.37 pp; 0 mismatches) | met |
| e2 | gain-ratio law within 2% | 2.90 / 1.03% | not met; met |
| e3 | bias present and ≥90% removed in nine operating conditions (CIFAR-100) | both hold in all nine | met |
| e3 | device-model ablations confirm the predictions; mapping above a conductance floor reduces the residual | confirmed in five of the six evaluable settings, partially in the sixth; primary confirmation not evaluable; reading as the source of the residual withdrawn (Section VI-D); floor not supported | met; not met; not evaluable; not met |
| e3 | open loop: nominal gains sensitive to a scale mismatch; equal to measured gains at scale 1; measured gains non-inferior to the true-scale open loop | sensitive at all four scales; CIFAR-100 not equivalent at scale 1; non-inferior at every scale | met; not met; met |
| e32 | TEEN class vectors (16 combinations): bias persists; ≥90% removed; S3 reverses | 16, 14, and 16 of 16 | met; not met; met |
| e33 (10 to 19) | CNd chosen over S2 only if four criteria hold | all four hold in the CIFAR-100 primary setting only; S2 kept by the fallback | selection |
| e34 (10 to 19) | CUB-200 and ImageNet: bias present, ≥90% removed, reversed by S3, HM raised | all hold in all eight settings, except HM, which is lowered in all eight | met; not met |
| e4, e41 to e44 | gain width; area and timing of B1, of the unit of the rule, and of the CNd normalizer | 8 fraction bits; areas of Table 5; timing met at 100 MHz before layout; slew and capacitance violations after layout | level |

## Table B. Pre-specified decisions: the later simulations

.

| Plan | Question | Label | Outcome |
|---|---|---|---|
| e9 (20 to 29; episodes) | primary setting, on average: bias present; S2 and S2r equivalent to Hs; CNd above S2, and on the clock above S2r, in all-class accuracy | all hold (5.53 / 2.86 pp; 0.77 / 0.32 pp and 0.69 / 0.26 pp); other settings in Sections VI-A to VI-C | met |
| e35, e351 (30 to 39; 370 to 379) | second backbone: (i) bias present; (ii) not removed by a global gain or S3; (iii) S2 and S2r remove ≥90%; size of the all-class harm | standard split: all replicated; episodes: (i) and (iii) replicated on average, (ii) not decided, harm small on average (-0.06 pp) | met; met, not met, met |
| e36r (300 to 309) | branch rule for CNd and S2r against controls held on the clock | S2r 28 and 28 tests inside; CNd on the clock 28 and 27, fewer than before every evaluation on at least one benchmark | selection |
| e37 (60 to 69) | S2 with one constant novel gain dominates S1 | dominated up to 1 day (CIFAR-100; undecided at 3 and 7 days) and up to 3 days (miniImageNet, C-FSCIL); on the episodes at all seven times | met; not met |
| e371 (70 to 79), e372 (80 to 89) | the same with two constants on the older novel sessions; stability over the seven times; a table on the time since the last session tracks S1 | CIFAR-100 undecided (not dominated at 6 h and 1 day), miniImageNet dominated, C-FSCIL not dominated at all seven times (−0.26 pp), episodes dominated at 1 h and 1 day and undecided at 7 days; a pair set once: not shown on CIFAR-100, at least as good on miniImageNet and C-FSCIL, on the episodes within 1 pp of S1 (CIFAR-100) and at least as good (miniImageNet); more stable; tracks under the margins of the plan (with ±1 pp on every quantity, at 1 to 7 of the 7 offsets; at 7 days −2.16 pp on the newest session of CIFAR-100, cause not resolved) | not met, met, not met; met; met |
| e38 (450 to 459) | headroom 1.25 or drift-exponent scale 1.5: bias present; ≥90% removed; S2 equivalent to Hs | CIFAR-100: present and removed in all three cells; 24, 20, and 19 of 28 tests inside (over-correction) | met; not met |
| e39 (350 to 359, 400 to 419) | merging into slots against one slot per session | adequate in 16 of 20 cells, the primary cell included (on the clock: 12 adequate, 6 not shown, 2 not adequate) | met; not met |
| e6 (260 to 269) | S2 equivalent to Hs at constant temperature (the 28 tests); gain through a read-temperature step; clocks under a daily variation | CIFAR-100 not held (26 of 28), miniImageNet and episodes held; adequate up to 2 K; per-session clock up to ±0.1 K, joint clock up to 5 K | not met; met; level |
| e61 (280 to 289), e62 (290 to 299) | a trigger variant within the gain-error budget in every cell: at all instants; from 60 s; with first delay 0.5 s and ratio 1.05; with a sampled sensor | none with first delay 10 s (excess at least 5.09 / 5.77%); θ=0.25 K in 228 of 228 cells, not with the Hermes model; 130 of 130 cells for both models; no variant shown | not met; met; met; not met |
| e63 (360 to 369, 380 to 399) | joint clock against the per-session clock; against recalibration; accuracy under the temperature histories | equivalent (newest session: not shown on the standard split, equivalent on the episodes); not shown (episodes: equivalent on miniImageNet); no scenario adequate for either rule variant | met; not met; not met |
| e64 (460 to 489) | the rule against recalibration before every evaluation under the same temperature history, on average over the evaluated instants from 60 s (statement chosen after e63) | equivalent on average in 22 of 22 scenarios for both rule variants and both device models (joint clock without a trigger 6, per-session clock 0); over every single interval, not equivalent in 4 and 7 (PCM-like model) and 0 and 2 (Hermes model) scenarios, the others not shown | met |
| e7, e71 (90 to 99, episodes; 140 to 239) | one-level class vectors shrink the residual of S2, the bias stays; two hypotheses on the Hermes residual | supported on both datasets; inconclusive or contradicted | met; not met |
| e8, e81, e82 (40 to 59; 240 to 249) | behind converters A and B the bias persists, S2 removes ≥90%; smallest adequate calibration read; all read errors combined | holds, also at every input range of converter B and on the episodes; 9 bits with 0.5 LSB (single-row read through the converter of the inference path not adequate; Hermes model on CIFAR-100: none); not adequate on the standard split | met; level; not met |
| e83, e85 (250 to 259; 330 to 339) | the wire adds no effect of the time since programming; factors of the tile effect | no added effect; the tick grid and the truncation toward zero both present, no single cause named | met; level |
| e84 (320 to 329) | offset tolerance of the calibration read, both signs | 0.15 / 0.1 LSB at 9 bits, 0.4 / 0.3 LSB at 10 bits | level |
| e86 (440 to 449) | the cells of e81 on the second backbone | 15 of 20 labels differ; read of Section IV-D not adequate | not met |

## Deviations

The simulations and the paper depart from the plans or their records in 17 points.

1. The 2% tolerance of the gain-ratio law was fixed after the first simulation had run, before its gain data were analyzed.
2. The CUB-200 features were extracted on a local CPU instead of the specified cloud GPU.
3. After CUB-200 failed its input check (Section V-A), the specified fallback (S2 kept over CNd) was applied without the one permitted re-extraction.
4. CUB-200 ran before ImageNet, and a first ImageNet run was terminated by the computing environment before any result (rerun unchanged).
5. The headers of the result files of e1 to e33 call their rules registered; the plans were not registered (Section VII-B).
6. The plan of e33 placed CNd in the discussion only; the paper reports it as a comparator, with its labels unchanged.
7. The plans of e2 and e43 fixed the numbers of the abstract; it now gives the episode means of e9, as the plan of e9 requires, and the area of the unit of the rule (e44).
8. The plan of e4 excluded conclusions about converter resolution; the statements on the calibration read rest on e8 to e84, whose plans allow them.
9. The RTL self-test of e44 first stopped at its pin check, before any test, because the run copy lacked pinned files; it was run once more on the completed copy, outside the pre-specified rerun rule (both logs are kept).
10. A draft-stage test of e86 touched the real features with device seeds 430 to 439, in a block deleted unread; these seeds were retired.
11. The freeze time typed into the plan of e39 (17:40) is later than that of the frozen file (17:30:48), which precedes the first run (17:31:07).
12. The frozen plan of e61 contains three wrong entries (one on a setting that was run, two on outcomes known before freezing), disclosed and not edited.
13. The frozen plan of e38 still carries the version field of its fourth draft.
14. The frozen wording of e83 names a cause for the effect added by the tile read-out; after the factorial of e85, no single cause is named.
15. For converter A, the trimming level computed by the frozen code of e86 differs from the level defined in the text of its plan; both are reported in the result files.
16. The sensitivity analyses that the plan of e1 listed for later were run in e3, e38, e35 and e351, e8 to e86, and e9.
17. The plan of e64 allows its statement only as its full sentence, with the per-instant label, the single-instant extremes, and the step transient beside it; the paper condenses the sentence and gives the per-instant label, the lowest single-instant mean, and the step transient beside it, and its discussion quotes the label in a short form. The full sentence and the numbers of its table are in the result files.
