# Third-party notices

## Included

### CEC (Zhang et al., CVPR 2021), https://github.com/icoz69/CEC-CVPR2021

- `experiments/e1_fscil/index_list/`: the standard FSCIL session lists of CIFAR-100, miniImageNet and CUB-200, copied
  unchanged from commit 3a5d335; the licence is `experiments/e1_fscil/index_list/LICENSE_CEC.txt`.
- The feature-extraction scripts `experiments/e1_fscil/e1_1_extract_features.py` and
  `e1_1_extract_features_cub200.py` rebuild the CEC backbones so that the released CEC checkpoints load, and copy
  CEC's test-time preprocessing.

```
MIT License

Copyright (c) 2021 icoz69

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### IBM Analog Hardware Acceleration Kit (aihwkit) 1.1.0, https://github.com/IBM/aihwkit

`experiments/e1_fscil/pcm_model.py` re-implements in NumPy the formulas and coefficients of `PCMLikeNoiseModel`,
`HermesNoiseModel` and `SinglePairConductanceConverter` of aihwkit 1.1.0.

```
MIT License

Copyright 2020, 2021, 2022, 2023, 2024, 2025 IBM. All Rights Reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

`experiments/e8_periph/e83_irdrop.py` is a NumPy port of the time-domain IR-drop computation of aihwkit 1.2.0
(`AnalogMVMIRDropT`), under the same license.

### OpenROAD-flow-scripts, https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts

The wire RC values in `experiments/e4_hw/e41_config.json` (`flow.wire_rc`) and in
`experiments/e4_hw/synth/work_e41/*/wire_rc.tcl` are those of `flow/platforms/sky130hd/setRC.tcl`; see the licence
notes of that repository.

### Datasets

The feature files in `experiments/e1_fscil/features/`, `experiments/e35_backbone/features/` and
`experiments/e9_sampling/features/` are derived from CIFAR-100, miniImageNet (a subset of
ImageNet), CUB-200-2011 and the ImageNet-1K validation set. No image is included; the terms of each dataset apply.

## Not included

These are used by the scripts but not distributed here; the plans and manifests record the source and the SHA-256
of each file.

| Item | Source |
|---|---|
| sky130 standard-cell libraries and LEF files | SkyWater PDK and OpenROAD-flow-scripts (`e4_hw/e4_config.json`) |
| OpenRCX rules file | OpenROAD-flow-scripts (`e4_hw/e42_config.json`) |
| sky130 SRAM macros (OpenRAM) | https://github.com/VLSIDA/sky130_sram_macros (`e5_cost/e5_config.json`) |
| CEC base-session checkpoints | https://github.com/icoz69/CEC-CVPR2021 |
| torchvision ResNet-18 weights | `ResNet18_Weights.IMAGENET1K_V1` |
| C-FSCIL code (Hersche et al., CVPR 2022; Apache-2.0) and the checkpoint trained with it | https://github.com/IBM/constrained-FSCIL (`experiments/e35_backbone/e35_0_prepare_upstream.py`) |
