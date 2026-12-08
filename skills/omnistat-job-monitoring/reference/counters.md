# Hardware counters tier

Contents:
1. [What counters answer](#what-counters-answer)
2. [Enabling counters](#enabling-counters)
3. [Profiles and sampling modes](#profiles-and-sampling-modes)
4. [Writing a profile](#writing-a-profile)
5. [Troubleshooting](#troubleshooting)
6. [Checks](#checks)
7. [Reading the results](#reading-the-results)

## What counters answer

Omnistat samples GPU hardware counters with ROCProfiler-SDK's device counting service, once per Omnistat sampling interval. The view is device-wide and time-sampled:

- Values are summed over every shader engine and CU into one value per GPU and counter, as `omnistat_hardware_counter{source="gpu", card, name}`.
- They are not attributed to kernels. For per-kernel time, use the kernel trace tier.
- Only GPU queues of processes that loaded `libomnistat_count.so` are counted; work from any other process is invisible.
- The library registers a counting service but never starts it: it adds no per-dispatch instrumentation, and leaves the application's queues, CU masks and priorities alone.

Counters have no interval rule of their own; they follow `--interval`, which is also their time resolution.

## Enabling counters

All four are needed:

1. **The counter module inside Omnistat** (`omnistat-build-extras --counters`, see [install.md](install.md#counter-and-trace-libraries-omnistat-build-extras); the Lux module has it). Check without importing it, since importing initializes ROCProfiler-SDK:
   ```bash
   ls "$(python3 -c 'import omnistat, os; print(os.path.dirname(omnistat.__file__))')"/rocprofiler_sdk_extension*.so
   ```
   Without it, every exporter logs `Missing ROCProfiler-SDK extension` and does not start (exit 4).
2. **`enable_rocprofiler = True`** in `[omnistat.collectors]` (the template's `COUNTERS=True`). It is `False` in every shipped config. Do not also enable `enable_rocprofiler_legacy`: the two are mutually exclusive.
3. **A profile**: `profile = <name>` in `[omnistat.collectors.rocprofiler]`, defined in `[omnistat.collectors.rocprofiler.<name>]` of the same file (the template's `PROFILE`, checked before `--start`).
4. **`libomnistat_count.so` in the application**: `ROCP_TOOL_LIBRARIES` in the application's environment, as in the SKILL.md template, built for the ROCm release the application runs on. Each process that loads it prints one line on stderr: `Omnistat: counters enabled`, or `Omnistat: counters disabled (<reason>)`. A process that did not load it prints neither line, so count the lines (the SKILL.md checklist does).

**Privileges.** Complete counter values in user mode need `perf_event_paranoid` ≤ 2 on the compute nodes (or `CAP_PERFMON` / `CAP_SYS_ADMIN`). Above 2, counter values can be incomplete, and the exporter logs a warning in `exporter.log`. Only an administrator can lower it. Check on a compute node:

```bash
srun -N1 -n1 cat /proc/sys/kernel/perf_event_paranoid    # want 2 or less
```

## Profiles and sampling modes

A profile has `sampling_mode` and `counters`:

| `sampling_mode` | Sets | Behaviour | Values |
|---|---|---|---|
| `constant` (default) | exactly 1 | every GPU samples the same set every interval | accumulate from exporter start |
| `gpu-id` | 2 or more | set `i % n_sets` on GPU `i`; needs at least as many GPUs per node as sets (a set with no GPU is not sampled) | accumulate |
| `periodic` | 1 or more | all GPUs rotate through the sets, one set per interval; costs more (stops and restarts every GPU's counter context each sample) | reset every interval; a set that is not active in an interval repeats its last value |

**Profile names differ between sites.** Use a name from the config you copied, and read its section before relying on it:

```bash
grep -A4 "^\[omnistat.collectors.rocprofiler.default\]" "$SITE_CONFIG"    # mode and counters of one profile
grep "^\[omnistat.collectors.rocprofiler\." "$SITE_CONFIG"            # every profile in the config
```

| Config | Profiles |
|---|---|
| `omnistat.lux` (MI355X) | `default` (GRBM_COUNT, GRBM_GUI_ACTIVE), `hbm` (FETCH_SIZE + WRITE_SIZE in one set, which MI355X cannot collect: use `hbm_gpuid`, below), `flops_gpuid` (3 sets, needs ≥ 3 GPUs), `cache_l1l2_hitrate_gpuid` (2 sets), `cache_l2_hitrate` |
| `omnistat.ornl` (Frontier) | `default`, `hbm`, `flops_gpuid` (MI250X, 2 sets), `cache_l1l2_hitrate_gpuid`, `cache_l2_hitrate` |
| `omnistat.llnl` (Tuolumne) | `default`, `hbm_read`, `hbm_gpuid`, `flops_gpuid` (2 sets), `cache_l1l2_hitrate_gpuid`, `cache_l2_hitrate` |
| `omnistat.default` | `default`, `hbm_read`, `hbm_gpuid`, `hbm_periodic`, `cache_l1l2_hitrate_gpuid`, `cache_l2_hitrate` |

The documentation's example `hbm` is a `gpu-id` profile with separate FETCH_SIZE and WRITE_SIZE sets, like `hbm_gpuid`.

| Question (Lux) | Profile |
|---|---|
| How busy were the GPUs (active cycles / total) | `default` |
| HBM bytes read and written | `hbm_gpuid`: reads on GPUs 0, 2, 4, 6, writes on 1, 3, 5, 7. `hbm_read`: reads on every GPU |
| FLOPS by precision (vector and matrix) | `flops_gpuid` |
| L1 / L2 cache hit rates | `cache_l1l2_hitrate_gpuid`, `cache_l2_hitrate` |

**HBM profiles on Lux.** On MI355X, `FETCH_SIZE` and `WRITE_SIZE` together need 5 TCC counters, more than one set holds, so the exporter does not start with a profile that puts both in one set. Use `hbm_gpuid` (or `hbm_read`), added on the template's config-edit line unless the site config already defines it:

```bash
grep -q '^\[omnistat.collectors.rocprofiler.hbm_gpuid\]' omnistat.cfg ||
  printf '\n[omnistat.collectors.rocprofiler.hbm_gpuid]\nsampling_mode = gpu-id\ncounters = [["FETCH_SIZE"], ["WRITE_SIZE"]]\n' >> omnistat.cfg
```

With `hbm_gpuid`, `omnistat-query`'s read and write totals each cover the half of the GPUs that sampled them; scale them yourself, which assumes the same workload on every GPU. `hbm_read` gives read totals for every GPU and no writes.

Lux `flops_gpuid` on an 8-GPU node: set 1 (FP64 and FP32 VALU) on GPUs 0, 3, 6; set 2 (FP16 VALU, FP64/FP32/FP16/BF16 MFMA) on GPUs 1, 4, 7; set 3 (FP8 and FP6/FP4 MFMA) on GPUs 2 and 5. No GPU has complete FLOPS, so this assumes the workload is the same on every GPU.

Which to choose:
- Whole-job totals (FLOPS, HBM bytes) in `omnistat-query`'s report: a `constant` profile.
- More counters than fit at once, symmetric workload: `gpu-id`.
- More counters than fit at once, asymmetric workload: `periodic`, accepting coarser time resolution per counter; analyse its per-interval values rather than the report totals.

## Writing a profile

Append your own profile to the job's config copy under a new name, and select it. In the template, set `PROFILE=mine` and insert this on the template's config-edit line, before `setup` (whose checks then find the new section):

```bash
cat >> omnistat.cfg << 'EOF'

[omnistat.collectors.rocprofiler.mine]
sampling_mode = constant
counters = ["GRBM_COUNT", "GRBM_GUI_ACTIVE"]
EOF
```

The exporter does not start (exit 4, reason in `exporter.log`) if the profile has any of these:

- `sampling_mode` other than exactly `constant`, `gpu-id` (hyphen) or `periodic`.
- `counters` that is not a non-empty JSON list. Use double-quoted names. A flat list is one set, a nested list is several; indent continuation lines of a multi-line list, and put no `#` comment on those lines (it would be parsed as JSON).
- The wrong number of sets for the mode: `constant` exactly 1, `gpu-id` 2 or more, `periodic` 1 or more.
- A counter the GPU does not support (`ERROR: Unsupported counter: X`). Names are checked when the exporter starts on a compute node, so test a new profile in a short job.
- A legacy `metrics` option in a profile that has no `counters`.

Hardware limits decide how counters split into sets. The Lux config notes that MI355X samples at most 8 SQ counters at once and that each TCP block has 4 counter registers; TCC (L2) counters can join TCP counters. Keep each set within these limits, and validate a new profile on a short one-node run (shortened through the application's own options, not `APP_LIMIT`) before a real run.

## Troubleshooting

| Cause | Effect | Where it shows |
|---|---|---|
| Counter module missing or fails to import (wrong ROCm on `LD_LIBRARY_PATH` at `--start`) | exporter does not start on that node (exit 4) | `Missing exporter on <host>`; `exporter.log`: `Missing ROCProfiler-SDK extension` / `Unable to load ROCProfiler-SDK extension` |
| Bad profile (section above) | exporters that use the config do not start (exit 4) | `exporter.log`: e.g. `ERROR: Unsupported counter: X` |
| ROCProfiler-SDK setup failure while the collector module loads | exporter does not start | only `/tmp/omnistat_launch_<host>_try1.log` on that node (the template saves its tail in `launch-logs.txt`) |
| `periodic` set switch fails mid-run | exporter stops during the run; that node lacks the data since its last push; the startup check already passed | `exporter.log`; fewer `Received shutdown request` lines than nodes |
| No GPU agents found | collector runs with 0 GPUs, emits nothing | `exporter.log`: `Number of GPU devices = 0`; launch log: `No agents found` |
| `perf_event_paranoid` > 2 | warning only; values may be missing | `exporter.log` warning |
| Application did not load the library (variable not exported, not propagated by `srun`, or placed after the last colon) | counters do not grow | no `Omnistat: counters` line on the application's stderr |
| rocprofiler-sdk major version differs from the library's build | counters disabled for that process | `Omnistat: counters disabled (version mismatch, compiled against ...)` |

## Checks

The SKILL.md checklist expects at least one `counters enabled` line per process that loads the library (P, by default one per GPU), no `counters disabled`, and the summary's `nodes whose counters grew` equal to the nodes that load the library (L, by default all). A growing counter confirms that counting covered the application. With a `gpu-id` FLOPS profile, a GPU whose set covers only precisions the application does not use legitimately stays flat; that is why the check counts nodes with growth, not GPUs.

To see what the collector registered on each host:

```bash
grep -E "Number of GPU devices|Sampling mode|counters = |Counters = " exporter.log | sort -u | head -20
grep -iE "rocprofiler|perf_event|paranoid|Unsupported counter" exporter.log | head
```

`Number of GPU devices = N` should equal the GPUs per node. The set lines read `Counters = [...]` (constant), `GPU ID i counters = [...]` (gpu-id) or `Period i counters = [...]` (periodic).

## Reading the results

- `constant` and `gpu-id` values accumulate from exporter start: use rates or last-minus-first over the application's window, and per-window deltas when several runs share one exporter session.
- `omnistat-query --export` writes `omnistat-rocprofiler.gpu.csv` when counter data exists.
- `omnistat-query`'s FLOPS and HBM figures assume accumulating values. With `gpu-id`, its totals cover only the GPUs that sampled each set (with Lux `flops_gpuid`, FP64/FP32 VALU on 3 of 8 GPUs per node, FP8/FP6F4 on 2 of 8), so scale them yourself, which is valid only for symmetric workloads. With `periodic`, the report totals do not apply (they assume accumulating values); use the per-interval values. Per-GPU HBM averages are unaffected.
- FLOPS: `omnistat-query` counts 64 operations per VALU instruction (FMA twice) and 512 per `MFMA_MOPS`; it treats FETCH_SIZE and WRITE_SIZE as KiB.
- The counter `card` label is the exporter's ROCProfiler GPU index. 
- Collector cost per sample is `omnistat_perf_runtime_seconds{collector="rocprofiler_sdk"}` when `enable_perf_collector_subtimers = True` (set in the Lux config).
- Do not mix in legacy paths: `enable_rocprofiler_legacy` (its `metrics` option and `omnistat_rocprofiler` metric), or `HSA_TOOLS_LIB` / `HSA_TOOLS_ROCPROFILER_V1_TOOLS`.
