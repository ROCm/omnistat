# Installing Omnistat for user-mode collection

Contents:
1. [What each tier needs](#what-each-tier-needs)
2. [Check an existing install](#check-an-existing-install)
3. [Install the release](#install-the-release)
4. [VictoriaMetrics](#victoriametrics)
5. [Counter and trace libraries: omnistat-build-extras](#counter-and-trace-libraries-omnistat-build-extras)
6. [Install from git](#install-from-git)
7. [Run config](#run-config)

On a site with a shared install, such as the Lux module, skip to [Run config](#run-config) and the site's notes in [sites.md](sites.md).

## What each tier needs

| Tier | Python side | Compiled parts | Other |
|---|---|---|---|
| Basic | `pip install omnistat` | none | ROCm on every GPU node at the config's `rocm_path`; a VictoriaMetrics binary |
| + Counters | same | `rocprofiler_sdk_extension` module inside the omnistat package, plus `libomnistat_count.so` (`omnistat-build-extras --counters`) | Omnistat ≥ 1.15; `perf_event_paranoid` ≤ 2 on compute nodes for complete values |
| + RCCL / kernel trace | same (the trace collectors are pure Python) | `libomnistat_trace.so` only (`omnistat-build-extras --tracing`), one library for both streams | Omnistat ≥ 1.16 (RCCL tracing, and the tracer settings the template uses) |

The pip wheel has no extras (`omnistat[...]`) and contains no compiled parts. Counters and tracing also need the compiled parts, built with `omnistat-build-extras` or provided by a site install.

## Check an existing install

```bash
omnistat-query --version --job 0                   # prints the version
command -v omnistat-usermode omnistat-query omnistat-build-extras
pip show omnistat 2> /dev/null | grep -E '^(Version|Location)'   # expect 1.16.x
```

An unrelated package named `omnistat` exists on PyPI (0.1.0, no console scripts). Install from the AMD index with the pin `omnistat>=1.16`, as below, so pip never selects it.

## Install the release

Requirements:
- Python 3.9 or newer.
- A filesystem that every compute node mounts at the same path. Each exporter is started over ssh with the launching node's Python interpreter path, working directory, `LD_LIBRARY_PATH` and `PYTHONPATH`, and no module or profile setup is re-run there. The venv, the package, the config file and the run directory must all exist at the same paths everywhere.
- Passwordless, non-interactive ssh from the job's first node to every node of the job.

```bash
VENV=/shared/path/omnistat-venv                    # on a filesystem every compute node mounts
python3 -m venv "$VENV"                            # a plain venv; no --system-site-packages needed
source "$VENV/bin/activate"
pip install --extra-index-url https://stable.repo.amd.com/rocm/extras/omnistat/whl-next/ "omnistat>=1.16"
```

The SMI collectors load the ROCm Python bindings and libraries straight from the config's `rocm_path` (amd-smi from `<rocm_path>/share/amd_smi`, rocm-smi from `<rocm_path>/lib`), so no `pip install amdsmi` is needed. They read `rocm_path` from the config, not `$ROCM_PATH`. Check that the configured ROCm exists on the compute nodes:

```bash
ROCM=/opt/rocm-<version>     # the config's rocm_path; run these inside an allocation
srun -N1 -n1 ls -d "$ROCM/share/amd_smi/amdsmi"                                         # amd-smi collector
srun -N1 -n1 ls "$ROCM/lib/librocm_smi64.so" "$ROCM/libexec/rocm_smi/rsmiBindings.py"   # rocm-smi collector
```

Run `omnistat-usermode` through its command (`<venv>/bin/omnistat-usermode` or the repo's top-level script), never as `python -m omnistat.omni_util`. It finds `omnistat-rms-env` next to its own path; without it no job-info file is written and the data carries no job ID.

Optional smoke test on a GPU node: `pip install --extra-index-url <same index> omnistat-tests`, then `pytest --pyargs omnistat_tests` from an empty directory. The real test is a 1-node job with the SKILL.md template.

## VictoriaMetrics

User mode needs a single-node VictoriaMetrics binary, installed separately. Pin a version (Omnistat's CI uses v1.140.0; the Lux config uses v1.109.0):

```bash
VM_VER=v1.140.0
VM_DIR=/shared/path/victoria-metrics               # keep "victoria-metrics" in the path (see below)
mkdir -p "$VM_DIR"
curl -sL "https://github.com/VictoriaMetrics/VictoriaMetrics/releases/download/${VM_VER}/victoria-metrics-linux-amd64-${VM_VER}.tar.gz" | tar xz -C "$VM_DIR"
test -x "$VM_DIR/victoria-metrics-prod" && echo ok
```

Set `victoria_binary = /shared/path/victoria-metrics/victoria-metrics-prod` in `[omnistat.usermode]` of the run config. `omnistat.default` ships only a placeholder path, and `--start` then fails with `[ERROR]: Unable to resolve path to VictoriaMetrics binary`. Site configs (Lux, Frontier, Tuolumne) already point at a site binary.

Keep the string `victoria-metrics` in the binary's path: `--stopserver` uses it to identify the server process.

VictoriaMetrics runs on the node where `--start` runs, listens on the fixed port 9090, and every exporter pushes to `<that node>:9090`. Only one user-mode server can run per node.

## Counter and trace libraries: omnistat-build-extras

Run it from the same venv that runs Omnistat, because the counter module is built for that Python interpreter:

```bash
source "$VENV/bin/activate"
module load rocm/<version>                          # the ROCm the application uses (or pass --rocm-path)
pip install "cmake>=3.24" "nanobind<3.0"            # build prerequisites
omnistat-build-extras                               # no flag (or both flags): counters and tracing, for the ROCm found
omnistat-build-extras --print-count-lib             # where libomnistat_count.so went
omnistat-build-extras --print-trace-lib             # where libomnistat_trace.so went
```

- `--counters` builds the counter module (installed inside the omnistat package, so it needs a writable package directory; on a site install, use the site's build) and `libomnistat_count.so`. `--tracing` builds `libomnistat_trace.so`. By default the libraries and a `build_info.json` go to `<site-packages>/omnistat/rocprofiler-sdk/lib/`; `--output-dir` moves them. `--print-*-lib` takes the same `--output-dir`; after a build with `--name`, list the directory instead.
- Requirements: ROCm with rocprofiler-sdk (found from `--rocm-path`, else `$ROCM_PATH`, else `hipconfig` on `PATH`); CMake 3.24 or newer; `nanobind<3.0` for counters; Python development headers; a C++20 compiler with libstdc++ 11 or newer. No GPU is needed, so a login node that sees the same ROCm works.
- Network: `--tracing` downloads cpp-httplib (and fmt when `std::format` is missing). `--counters` builds offline once cmake and nanobind are present. For an offline tracer, use the git route's cmake steps with `-DFETCHCONTENT_SOURCE_DIR_HTTPLIB=` and `-DFETCHCONTENT_SOURCE_DIR_FMT=`.
- `--no-workloads` skips rebuilding Omnistat's GPU test workloads; `--build-dir` keeps the CMake tree; `--force` starts it clean.
- The hint printed after a build (`export ROCP_TOOL_LIBRARIES=<path>`) is for one library. The collect template builds the value for the tier, with the colon rule ([tracing.md](tracing.md#loading-the-library-rocp_tool_libraries)).

**One build per ROCm release.** The libraries check the rocprofiler-sdk major version at startup and switch themselves off on a mismatch (`counters disabled (version mismatch ...)` / `tracing disabled (version mismatch ...)`). Every ROCm 7.x release ships rocprofiler-sdk 1.x, so build for the exact ROCm release the application runs on, each into its own directory named after that release, and pick the build by that name. Re-running the build overwrites the default directory:

```bash
for R in /opt/rocm-7.2.4 /opt/rocm-7.14.0; do      # every ROCm your applications run on
  omnistat-build-extras --tracing --rocm-path "$R" --output-dir "$VENV/omnistat-libs/$(basename "$R")"
done
ls "$VENV"/omnistat-libs/*/libomnistat_trace.so
```

`libomnistat_count.so` can be built per ROCm the same way (`--counters --output-dir`). The counter module inside the package is built for one ROCm, so use a separate venv for applications on another ROCm major.

**Runtime ROCm of the counter module.** The module finds the ROCm libraries through the dynamic linker, not `rocm_path`. The exporters inherit `LD_LIBRARY_PATH` from the shell that runs `omnistat-usermode --start`, so load the ROCm the module was built against before `--start`, and do not change it before teardown. If the import fails, the exporter logs `Unable to load ROCProfiler-SDK extension` and does not start on that node.

## Install from git

```bash
git clone https://github.com/ROCm/omnistat.git && cd omnistat      # dev is the default branch
pip install -r requirements.txt
# counters: Python module, then the enablement library
pip install cmake-build-extension "nanobind<3.0"
BUILD_ROCPROFILER_SDK_EXTENSION=1 python setup.py build_ext --inplace
cmake -S omnistat/rocprofiler-sdk/ -B build-count/ -DBUILD_COUNT_LIB=ON && cmake --build build-count/
# tracing
cmake -S omnistat/rocprofiler-sdk/ -B build-trace/ -DBUILD_KERNEL_TRACE_LIB=ON && cmake --build build-trace/
```

Run the top-level scripts (`<checkout>/omnistat-usermode`, `<checkout>/omnistat-query`). The libraries land in `build-count/` and `build-trace/`. Use git when you need behaviour that is on `dev` but not in the 1.16.0 release: the trace hold window is 15 s in 1.16.0 and 20 s on `dev`, and `omnistat_rccl_comm_init_total_duration_ns` gains an `nranks` label on `dev`.

## Run config

The config file is chosen by `--configfile`, else `$OMNISTAT_CONFIG`, else the packaged `omnistat.default`. The resolved path is passed to every exporter, so it must be readable at the same path on every node. The job script in SKILL.md copies the site config into the run directory and points `OMNISTAT_CONFIG` at the copy.

Start from a complete site config. The packaged configs are in `<site-packages>/omnistat/config/`. The published 1.16.0 wheel also carries `omnistat.lux`, `omnistat.ornl` and `omnistat.llnl`; if your install lacks the site's file, take it from `https://raw.githubusercontent.com/ROCm/omnistat/v1.16.0/omnistat/config/`. Do not write a minimal config by hand: Omnistat reads the `[omnistat.collectors]`, `[omnistat.collectors.rms]` and `[omnistat.usermode]` sections directly, and `omnistat-query` needs `[omnistat.query]`.

Keys to get right:

| Key (section) | Value | Wrong value does |
|---|---|---|
| `enable_rms` (`collectors`) | `True` | Code default is `False`: no `rmsjob_info`, so the job cannot be found by ID by `omnistat-query`, `omnistat-inspect` or dashboards |
| `allowed_ips` (`collectors`) | `127.0.0.1, 0.0.0.0` | `omnistat.default` and the code default allow only `127.0.0.1`, so `--stopexporters` cannot reach the exporters (HTTP 403) and the final push is skipped. Since 1.16 entries are split on commas and matched exactly: write exact addresses separated by commas (no quotes, CIDR ranges or prefixes), or the local trace posts are refused too |
| `enable_amd_smi` / `enable_rocm_smi` (`collectors`) | exactly one `True` | `enable_amd_smi` defaults to `True` when absent, so a config that enables ROCm SMI must set `enable_amd_smi = False`; otherwise the exporters do not start (`Only one SMI GPU data collector may be configured at a time`) |
| `rocm_path` (`collectors`) | a ROCm present on every compute node | SMI collectors fail to load |
| `port` (`collectors`) | 8001 unless the site differs | if changed, set `OMNISTAT_TRACE_ENDPOINT_PORT` to the same value in the application's environment |
| `victoria_binary` (`usermode`) | an existing binary | `--start` exits with an error |
| `victoria_datadir` (`usermode`) | per job, on a filesystem with `flock` (Lustre, local `/tmp`; not NFS `$HOME`) | lock errors; a shared `data_prom` mixes jobs |
| `job_detection_file` (`collectors.rms`) | a per-user path, written literally (no `%(VAR)s`) | the default `/tmp/omni_rmsjobinfo` is shared by every user of a node, so data can carry another job's ID or none |

`OMNISTAT_VICTORIA_DATADIR` overrides `victoria_datadir`, and the template sets it. `victoria_datadir` itself expands `%(VAR)s` from the environment, so every variable it names must be set (the Lux config uses `SLURM_JOB_ACCOUNT`: submit with `-A`).

`enable_proc_io_stats = True` (set in the Lux, ORNL and LLNL configs) scans `/proc` on every sample. Set it to `False` for overhead-sensitive runs that do not need per-process I/O.

Check a base config before its first job:

```bash
CFG=/shared/path/omnistat.base
grep -E '^(victoria_binary|victoria_datadir|allowed_ips|enable_rms|rocm_path|enable_(amd|rocm)_smi|port|job_detection_file) *=' "$CFG"
test -x "$(sed -n 's/^victoria_binary *= *//p' "$CFG")" && echo "VictoriaMetrics binary OK"
```
