# On-Device Learning on Microcontrollers

**Companion code for:** [A System-Level Performance Analysis of On-Device Learning on an Ultra-Low-Power Edge System](https://doi.org/10.1145/3801487.3806371), *ACM Computing Frontiers (CF '26)*.

Manuele Rusci, Mohamed Amine Hamdi, Daniele Jahier Pagliari, Francesco Conti, and Alessio Burrello.

If you use this code, please cite:

```bibtex
@inproceedings{rusci2026system,
  author    = {Manuele Rusci and Mohamed Amine Hamdi and Daniele Jahier Pagliari and Francesco Conti and Alessio Burrello},
  title     = {A System-Level Performance Analysis of On-Device Learning on an Ultra-Low-Power Edge System},
  booktitle = {Proceedings of the 23rd ACM International Conference on Computing Frontiers},
  year      = {2026},
  doi       = {10.1145/3801487.3806371}
}
```

## What it is

This project shows how to generate optimized C code for end-to-end training of
deep neural networks on ultra-low-power microcontrollers based on the
PULP-platform architecture. The target system includes a RISC-V controller,
1.5 MB of L2 memory, and an accelerator with 8 RISC-V cores and 128 kB of
scratchpad (L1) memory. The platform is connected to external memory (L3),
which is used to temporarily store the activations produced during
backpropagation.

The deployment flow for on-device training is illustrated below:

![On-device learning framework](assets/img/odl_framework.png)

The framework starts from a PyTorch model description (`.pth`) and converts it
into executable C code for the PULP platform. The compiler framework has two
main components:

1. **Autodiff: generate forward/backward graphs.** This builds on
   [`tiny-training-compiler`](tiny-training-compiler/). Given a `.pth` file,
   it exports the model to ONNX, performs compile-time automatic
   differentiation, and converts the result to Relay. This produces the
   forward and backward Relay files and the parameter file. Our extended
   version includes memory-efficient backward operators for the Relay graphs.
2. **Compile with MATCH.** MATCH is a compiler based on TVM, derived from the
   original [MATCH project](https://github.com/eml-eda/match). With respect to
   the original compiler, this repository adds:
   - a `relay_odl` frontend that loads the forward
     (`model_graph_fw.relay`) and backward (`model_graph_bw.relay`) Relay
     graphs and the shared parameter file;
   - a graph executor (`--executor graph`) and memory planner that generate a
     standalone C application with on-chip/off-chip tensor placement and
     parameter/input files;
   - PULP cluster patterns that map forward and backward training operators
     (convolutions, transposed convolutions, weight gradients,
     instance-normalization tails, etc.) to PULP-TrainLib kernels.

Additionally, we release the code used to train the PyTorch models and verify
training effectiveness on the benchmarks with
[`pytorch-benchmarks`](pytorch-benchmarks/).
Our experiments use the MLPerf Tiny tasks and evaluate how these models can be
trained on-device rather than used for inference only:

- keyword spotting (`kws`);
- visual wake words (`vww`);
- image classification (`imcls`).

**Note:** the flow supports on-device training that updates all parameters of
the DNN, but relies on GroupNorm and does not support BatchNorm. This allows
increasing the batch size while still executing forward and backward
sample-by-sample.

## Targets

The flow supports two targets for on-device training:

- **`pulp_open`** (default): the open 8-core RISC-V PULP-Open cluster,
  simulated with GVSoC. The MATCH target configuration is in
  `match/test/targets/pulp_open.py` (core count, L1 scratchpad, L2 shared
  memory, L3 flash, DMA mode). This is the public target used by the provided
  simulation scripts, configured with 8 cores, 128 kB L1 and 1.5 MB L2 to
  approximate the GAP9 memory budget.
- **`GAP9`**: supported by MATCH in `match/test/targets/GAP9.py`. The paper
  reports measurements on GAP9 with external 32 MiB RAM; reproducing those
  requires the GAP9 SDK and a GAP9 execution environment.

The generated application is built with the PULP SDK for the selected target.
For `pulp_open`, execution uses GVSoC simulation; for `GAP9`, it uses the GAP9
SDK/hardware environment.

> **Reproducibility scope.** The paper reports measurements on a GAP9 system
> with external 32 MiB RAM. The public scripts default to the **PULP Open**
> target simulated with GVSoC, configured with 8 cores, 128 kB L1 and 1.5 MB
> L2 to approximate the GAP9 memory budget. They reproduce the
> compilation/deployment flow and workload profiling in simulation; they do
> not reproduce GAP9 power, energy, timing, or external-RAM measurements.
> Profiling results may differ from the numbers reported in the paper because
> of software versions and platform settings.

## Clone the repository and its submodules

```bash
git clone --recursive https://github.com/mrusci/on_device_learning_on_mcu_deployment.git
cd on_device_learning_on_mcu_deployment
```

If you already cloned the repository without `--recursive`, fetch all
submodules with:

```bash
git submodule update --init --recursive
```

This checks out the companion repositories:

- `tiny-training-compiler/` — ONNX-to-Relay conversion and compile-time
  automatic differentiation for forward/backward training graphs;
- `match/` — the MATCH compiler (`odl` branch): Relay-to-C code generation,
  graph executor, memory planning, and PULP cluster patterns;
- `pytorch-benchmarks/` — PyTorch training benchmarks for `kws`, `vww`, and
  `imcls`.

The PULP-Open target additionally requires the PULP SDK, GVSoC simulator, and
PULP RISC-V toolchain.

The code has been tested with the revisions pinned by the submodules.

## Getting started

The next steps guide you through installing the tools and running on-device
training of the benchmarks on PULP. We first show how to generate code from the
already-generated Relay graphs of the benchmarks; additional information is
available in the ODL README under `match/test/`. Later we explain how to
generate new Relay graphs for new DNN models. Detailed setup and usage of the
training and export repositories are documented in their respective READMEs
(under `pytorch-benchmarks/` and `tiny-training-compiler/`); those documents
will be refined separately.

### Python environment and MATCH build

This flow has been tested on a clean Ubuntu 22.04 virtual machine. We used a
Conda environment for the installation, but a different environment can be
used as well.

```bash
conda create --name odl python=3.10
conda activate odl
```

Install MATCH (from the repository root):

```bash
cd match
pip install -r requirements.txt
pip install vcs_versioning
git submodule update --init --recursive
make build_tvm
python3 setup.py install
cd ..
```

### Install PULP

1. Install the PULP RISC-V toolchain from the repository root:

```bash
wget https://github.com/pulp-platform/pulp-riscv-gnu-toolchain/releases/download/v1.0.16/v1.0.16-pulp-riscv-gcc-ubuntu-18.tar.bz2
tar -xvjf v1.0.16-pulp-riscv-gcc-ubuntu-18.tar.bz2
rm -rf v1.0.16-pulp-riscv-gcc-ubuntu-18.tar.bz2
export PULP_RISCV_GCC_TOOLCHAIN="$PWD/v1.0.16-pulp-riscv-gcc-ubuntu-18"
```

2. Set up the PULP SDK:

```bash
cd pulp-sdk
source configs/pulp-open.sh
cd ..
```

3. Configure the simulated memory **before building GVSoC**. GVSoC and the
   PULP SDK come with different default memory configurations. The helper
   script aligns the GVSoC memory maps, PULP SDK linker script, and
   architecture headers; it can also configure the PULP SDK FC stack size and
   the GVSoC FC instruction cache at reset. It modifies only the GVSoC and
   PULP SDK checkouts and does not modify MATCH;
   `match/test/targets/pulp_open.py` is already set to the expected memory
   values.

```bash
python3 scripts/set_memory_sizes.py --show
python3 scripts/set_memory_sizes.py --l1 128KiB --l2 1600KiB
python3 scripts/set_memory_sizes.py --fc-stack 16KiB
python3 scripts/set_memory_sizes.py --icache
python3 scripts/set_memory_sizes.py --show
```

`--fc-stack` sets the FC stack size in the PULP SDK linker script (the
upstream default is 2 KiB; 16 KiB avoids overflow on large backward/training
graphs). `--icache` / `--no-icache` enable or disable the GVSoC FC instruction
cache at reset (disabled is the upstream default). Use `--restore` to restore
all upstream settings, and `--units` to list the supported size units.

4. Install GVSoC:

```bash
cd gvsoc
pip install prettytable rich typing_extensions pyelftools psutil pexpect
pip3 install -r core/requirements.txt
pip3 install -r gapy/requirements.txt
make all TARGETS=pulp-open
source sourceme.sh
cd ..
```

## Reproducing the experiments

### Pre-generated Relay fixtures

The Relay graphs used by the experiments are in:

```text
match/test/models/odl/
├── kws/          # keyword spotting (DS-CNN)
├── vww/          # visual wake words (MobileNet)
└── imcls/        # image classification (ResNet8)
```

Each model directory contains `model_graph_fw.relay`, `model_graph_bw.relay`,
and `model_params.txt`. These files are pre-generated (see
[Generating the Relay graphs](#generating-the-relay-graphs) for how to
reproduce this step).

### Automated experiment run

The experiment driver is `scripts/run_experiments.sh`. It:

1. activates the MATCH/TVM environment (and, for `pulp_open`, sources the
   PULP SDK and GVSoC environment and sets the toolchain path if available);
2. generates the application with MATCH for each selected
   model/direction/target;
3. builds and runs it with the target toolchain;
4. stores logs and a build snapshot under
   `results/<target>/<model>/<direction>/<target_dir>/`.

Default run (`pulp_open`, models `kws vww imcls`, directions `fw bw`):

```bash
conda activate odl
./scripts/run_experiments.sh
```

Run a subset:

```bash
MODELS="kws" DIRECTIONS="fw" ./scripts/run_experiments.sh
MODELS="kws vww imcls" DIRECTIONS="fw bw" TARGETS="pulp_open" ./scripts/run_experiments.sh
```

For `pulp_open`, each run is written to:

```text
results/pulp_open/<model>/<direction>/popen/
├── codegen.log
├── compilation.log
├── run.log
└── build/              # generated code + archived build snapshot
```

When you run `scripts/run_experiments.sh`, the generated MATCH application
(C sources, `Makefile`, `codegen/`, `models/`, and the compiled build) is
available under:

```text
results/pulp_open/<model>/<direction>/popen/build/
```

For the GAP9 target, the generated application is stored under:

```text
results/gap9/<model>/<direction>/gap/app/
```

## Parsing results

After running the experiments, parse the generated logs and memory-plan
metadata with:

```bash
python3 scripts/parse_results.py
```

Defaults: target `pulp_open`, base directory `results/pulp_open`, models
`kws imcls vww`, directions `fw bw`. The parser reads `compilation.log`,
`run.log`, and MATCH memory-plan metadata, and produces
`results/pulp_open/pulp_open_results.csv` (or `.xlsx` when `xlsxwriter` is
installed) and one JSON file per model/direction
(`pulp_open_results_<model>_<direction>_pulp_open.json`).
The parser reports node cycles, memory-transfer cycles, peak dynamic on-chip
memory, binary L2 size, on-chip/off-chip memory summaries, and per-model
compilation/node/memory-transfer sheets.

## Run individual experiments

From a new terminal:

```bash
conda activate odl
export PULP_RISCV_GCC_TOOLCHAIN="$PWD/v1.0.16-pulp-riscv-gcc-ubuntu-18"
cd pulp-sdk; source configs/pulp-open.sh; cd ..
cd gvsoc; source sourceme.sh; cd ..
cd match; source sourceme.sh; cd ..
```

For example, generate the code for KWS forward and backward graphs from
`match/`:

```bash
cd match

python test/test_odl.py --target pulp_open \
  --relay_model "$PWD/test/models/odl/kws/model_graph_fw.relay" \
  --relay_params_filename "$PWD/test/models/odl/kws/model_params.txt" \
  --executor graph

python test/test_odl.py --target pulp_open \
  --relay_model "$PWD/test/models/odl/kws/model_graph_bw.relay" \
  --relay_params_filename "$PWD/test/models/odl/kws/model_params.txt" \
  --executor graph
```

By default, each MATCH invocation writes the generated application (C
sources, `Makefile`, `codegen/`, `models/`, and build metadata) to:

```text
match/test/builds/last_build/
```

This directory is overwritten by the next MATCH invocation. Then build and run
on GVSoC:

```bash
cd test/builds/last_build
make clean all run
```

## Generating the Relay graphs

The model-to-Relay path is handled by the
[`tiny-training-compiler`](tiny-training-compiler/) repository: starting from a
PyTorch checkpoint, it performs the ONNX export, runs compile-time automatic
differentiation, and produces the forward/backward Relay graphs and the
parameter file.

Detailed setup and usage instructions — including the TVM prerequisite and an
input example — are available in
[`tiny-training-compiler/README.md`](tiny-training-compiler/README.md).
The generated Relay graphs can then be placed in
`match/test/models/odl/<model>/` and used by the experiment scripts as
described above.

## Reproduce the DNN training (paper results and pth model generation)

The PyTorch training experiments in the paper are run from the
`pytorch-benchmarks/examples/` directory. The commands below reproduce the
baseline BatchNorm models and the GroupNorm variants with different batch
sizes (`--model_name` selects the architecture/GroupNorm variant and
`--batch_size` sets the training batch size):

Baseline (BatchNorm):

```bash
python image_classification_example.py --log --log_dir imgcls_baseline
python visual_wake_words_example.py --log --log_dir vww_baseline
python keyword_spotting_example.py --log --log_dir kws_baseline
```

GroupNorm, batch size 8:

```bash
python visual_wake_words_example.py --log --log_dir vww_gn8_b8 --model_name mobilenet_groupnorm --batch_size 8
python keyword_spotting_example.py --log --log_dir kws_gn8_b8 --model_name ds_cnn_groupnorm --batch_size 8
python image_classification_example.py --log --log_dir imgcls_gn8_b8 --model_name resnet_8_groupnorm --batch_size 8
```

GroupNorm, batch size 1:

```bash
python visual_wake_words_example.py --log --log_dir vww_gn8_b1 --model_name mobilenet_groupnorm --batch_size 1
python keyword_spotting_example.py --log --log_dir kws_gn8_b1 --model_name ds_cnn_groupnorm --batch_size 1
python image_classification_example.py --log --log_dir imgcls_gn8_b1 --model_name resnet_8_groupnorm --batch_size 1
```

If the `pytorch-benchmarks` package is not installed, make it importable with:

```bash
export PYT_BENCH=<path_to_dir>/pytorch-benchmarks
export PYTHONPATH=$PYT_BENCH:${PYTHONPATH}
```

## Notes

- A successful build/simulation confirms that the generated application runs
  on the target model. Numerical equivalence with the reference PyTorch model
  depends on floating-point rounding, operation ordering, and the internal
  accumulator/rounding behavior of the FPU.
- The `pulp_open` results are obtained in GVSoC simulation. They are intended
  for functional and profiling evaluation of the compilation/deployment flow,
  not for reproducing GAP9 power, energy, or timing measurements.

## License and acknowledgments

The original code and documentation in this repository are licensed under the
Apache License, Version 2.0. See [LICENSE](LICENSE).

The companion repositories are separate works distributed under their own
licenses:

- `match` — Apache License 2.0
- `pytorch-benchmarks` — Apache License 2.0
- `tiny-training-compiler` — MIT License (Copyright (c) 2022 MIT HAN Lab)
- `pulp-sdk` — Apache License 2.0
- `gvsoc` — Apache License 2.0

External tools, libraries, datasets, and the PULP RISC-V toolchain remain
subject to their respective upstream licenses. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

The backend builds on [MATCH](https://github.com/mrusci/match/tree/odl), TVM,
the PULP software ecosystem, and GVSoC. The training benchmarks build on
`pytorch-benchmarks` (EML-EDA), and `tiny-training-compiler` builds on the
Tiny Training Engine / on-device training work from MIT HAN Lab. See the
paper for the full methodology and references.



