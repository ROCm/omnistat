# Troubleshooting a collection

Contents:
1. [Where everything is](#where-everything-is)
2. [Checklist misses](#checklist-misses)
3. [Startup](#startup)
4. [Counters](#counters)
5. [Tracing](#tracing)
6. [Teardown and query](#teardown-and-query)

After any fix, repeat the run on one node, shortened through the application's own options (with an `APP_LIMIT` above its runtime), and confirm that every item of the SKILL.md checklist (section 3) matches before rerunning the full pass.

## Where everything is

All in the run directory (`$SLURM_SUBMIT_DIR/omnistat-<jobid>`) unless noted.

| What | Contains |
|---|---|
| job output (`slurm-<jobid>.out`) | the `--start` output, the application's stdout and exit status, the `summary:` lines, the pass line; or the message of a setup check that stopped the script |
| `summary.txt` | the `summary:` lines, read from the database while VictoriaMetrics ran |
| `omnistat-start.log` | `Server start command` (with `--storageDataPath`), `VictoriaMetrics is responsive`, `Standalone sampling interval`, `Missing exporter on <host>`, `N of M exporters available`, `SUCCESS` |
| `omnistat_failed_hosts.<jobid>.out` | hosts whose exporter did not answer; written only when at least one failed |
| `launch-logs.txt` | written right after `--start` when startup was not a full `SUCCESS`: the tail of every node's `/tmp/omnistat_launch_<host>_try1.log` (Python tracebacks before logging starts, a failed `cd`, native ROCProfiler-SDK errors). Those files are node-local and gone after the job |
| `exporter.log` | every host's exporter, lines prefixed `[<host>: HH:MM:SS]`: `Allowed query IPs`, collector registration (`Number of GPU devices`, `Sampling mode`), errors, push results, shutdown statistics. `--start` and `--startexporters` delete it first |
| `vic_server.log` | VictoriaMetrics (`victoria_logfile`), e.g. lock errors |
| `app.err` | the application's stderr, including the `Omnistat: counters ...` lines |
| `trace-log.<host>.<pid>` | tracer messages at `info`, one file per process that loaded the tracer: summaries, disabled streams, failed posts |
| `omnistat-stop.log` | `exporter shutdown timing (N hosts): ... min=X` |
| `omnistat-report.txt`, `csv/` | `omnistat-query` report and CSV export |
| `$SLURM_SUBMIT_DIR/omnistat-passes.txt` | one line per pass: tier, interval, application window and exit status, run directory, database; then the checklist result and the question, added after the job |

`omnistat-usermode -v` raises the verbosity of the launcher's own output (`omnistat-start.log`).

## Checklist misses

Keyed by the checks of the SKILL.md checklist (section 3).

| Check missed | Look at |
|---|---|
| (before start) the script stopped with `COUNTERS, RCCL, KERNEL: True or False; DB must contain the job ID`, `omnistat.cfg needs a '...' line` or `tool library not found` | the settings block (a `<...>` placeholder left in `DB` makes it `/lustre/`) and the copied config; nothing was started. In a restart (SKILL.md section 5), run 1 is recorded and VictoriaMetrics was stopped |
| Job finished | `sacct` state `TIMEOUT`: the walltime was reached during teardown; leave more time between `APP_LIMIT` and the walltime |
| Application | `app.err`; exit status `124` or `137` means `APP_LIMIT` was reached |
| Exporters started | [Startup](#startup). If `nodes with job data` and `GPUs reporting` in the summary still match, the exporter started late and the data is complete |
| Final push | [Teardown](#teardown-and-query): the exporter did not accept the `/shutdown` request (`allowed_ips`), or it stopped during the run (`exporter.log`). With the run directory on NFS, `exporter.log` can lack other hosts' lines (NUL bytes in their place): rerun with the run directory on Lustre or GPFS, and judge this pass by `nodes with job data` |
| Job data: nodes | which `instance` is missing: `omnistat_failed_hosts.<jobid>.out`, that host's `exporter.log` lines (`[file-based]: reading` shows the job-info file was read; `Unable to access VictoriaMetrics server endpoint` means it cannot reach the first node on port 9090); `enable_rms`; a stale job-info file (below) |
| Job data: GPUs reporting | the expected count (N × G from `--gpus-per-node`; every allocated node reports, including one that only runs VictoriaMetrics); the SMI collector or `rocm_path` on that node (`exporter.log`) |
| Sampling interval | `--interval 0` (uses the 10 s default) or an `INTERVAL` that is not a number |
| Query | `omnistat-report.txt`: `no monitoring data` (no `rmsjob_info` for the job), `Unsupported query` (runtime shorter than 5 × `INTERVAL`), or a `ConnectionError` traceback |
| Counters loaded | [Counters](#counters) |
| Counters grew | `app.err` of that node's ranks; `Number of GPU devices` in `exporter.log`; a profile whose counters the workload does not exercise on any GPU of that node |
| Tracer loaded | fewer `trace-log.*` files than P: the library did not load in some processes (variable not propagated, colon rule), or P does not match a narrowed pass |
| Trace delivery | [Tracing](#tracing) |
| Trace series: nodes | that node's `trace-log.<host>.*` files: no file at all means the library never loaded there; `RCCL tracing disabled` means its RCCL cannot be traced |
| Trace series: late records | interval above 5 s, a raised `OMNISTAT_TRACE_MAX_INTERVAL`, an overloaded node delaying posts, or clock skew (records later than the newest bin) |

## Startup

| Symptom | Cause | Fix |
|---|---|---|
| `[ERROR]: Unable to resolve path to VictoriaMetrics binary` | `victoria_binary` is the `omnistat.default` placeholder or wrong | point it at a real binary ([install.md](install.md#victoriametrics)) |
| `VictoriaMetrics not responsive after 15s, proceeding.` | lock held by another instance (`flock.lock` in `vic_server.log`), database on a filesystem without `flock`, port 9090 taken, or an HTTP proxy | per-job database on Lustre or `/tmp`; one Omnistat per node; `no_proxy=localhost,127.0.0.1` |
| `InterpolationMissingOptionError` | `victoria_datadir` uses `%(VAR)s` with the variable unset (Lux: `SLURM_JOB_ACCOUNT`), or `job_detection_file` uses `%(VAR)s` at all | submit with `-A`, or set `OMNISTAT_VICTORIA_DATADIR` (the template does); write `job_detection_file` literally |
| `KeyError` naming a config section | a hand-written config lacks a section | copy a complete site config |
| `Only one SMI GPU data collector may be configured at a time` | `enable_rocm_smi = True` without `enable_amd_smi = False` (amd-smi defaults to on) | set both explicitly |
| `Missing exporter on <host>`, `N of M` with N < M | in `exporter.log` for that host: counter module missing or bad profile (exit 4), both SMI collectors enabled, an SMI library too old for `rocm_path`; in `launch-logs.txt`: traceback, failed `cd` (run directory not shared), wrong Python path; or ssh refused; or an interval below 0.005 s | fix the cause on one node first. A slow start can be reported missing although the exporter came up: check whether that host later logs samples |
| All exporters "available" but no data from one node | another process holds the exporter port; the availability check tests only that the port accepts connections | one Omnistat per node; clear leftover exporters (`pgrep -u "$USER" -f omnistat.standalone` on that node) |
| `omnistat-usermode` did not perform the expected action | each call takes exactly one action flag | one of `--start`, `--startexporters`, `--stopexporters`, `--stopserver` per call |
| Data carries an empty job ID or another job's | a stale `/tmp/omni_rmsjobinfo` written by another user, which yours cannot replace | use a per-user job-info file (below) |

Per-user job-info file, on the template's config-edit line (before `setup`). `omnistat.ornl` and `omnistat.llnl` have no `job_detection_file` key, so it is added under `[omnistat.collectors.rms]` there:

```bash
CFG=$RUN_DIR/omnistat.cfg
if grep -q '^job_detection_file *=' "$CFG"; then sed -i "s|^job_detection_file *=.*|job_detection_file = /tmp/omni_rmsjobinfo_$USER|" "$CFG"
else sed -i "/^\[omnistat.collectors.rms\]/a job_detection_file = /tmp/omni_rmsjobinfo_$USER" "$CFG"; fi
```

## Counters

| Symptom | Cause | Fix |
|---|---|---|
| `Missing ROCProfiler-SDK extension` (exit 4, the exporter does not start) | counter module not built | `omnistat-build-extras --counters` in your own venv |
| `Unable to load ROCProfiler-SDK extension` (exit 4) | the ROCm the module was built against is not on the `LD_LIBRARY_PATH` of the shell that ran `--start` | load that ROCm before `--start` |
| `ERROR: Unsupported counter: X`, or another profile error (exit 4) | counter not on this GPU, bad JSON, wrong mode or set count | fix the profile ([counters.md](counters.md#writing-a-profile)) |
| Privilege `WARNING` in `exporter.log` | `perf_event_paranoid` above 2 | ask an administrator; counter values may be missing |
| `Number of GPU devices = 0` | ROCProfiler found no GPU agents (native detail in `launch-logs.txt`) | check the ROCm environment at `--start` |
| No `Omnistat: counters` line at all | the library never loaded: variable not exported, not propagated (`--export=NONE`), placed after the last colon, or set with a leading colon | the `TOOLS` value the template builds; `srun --export=ALL` |
| `Omnistat: counters disabled (version mismatch ...)` | library built for another rocprofiler-sdk major version | build or pick the library for the application's ROCm |
| `counters disabled (no GPU agent found)` or `(unable to ...)` | that process sees no GPU, or ROCProfiler rejected the registration | check the ranks' GPU binding |
| Application does not progress after `Omnistat: counters enabled` | not determined from the logs | let `APP_LIMIT` end it, rerun the same short job with `COUNTERS=False` to confirm, and report it to the Omnistat developers with `app.err` and `exporter.log` |

## Tracing

| Symptom | Cause | Fix |
|---|---|---|
| Application aborts at startup once `ROCP_TOOL_LIBRARIES` is set | a listed path does not exist or cannot be loaded (fatal in ROCProfiler-SDK) | `test -f` every path; on Lux, name the `build-trace-rocm-<version>` directory explicitly |
| No `trace-log.*` files | library not loaded in any process | as for counters above |
| `enable_kernel_trace is not set on the collector` (or `enable_rccl_trace`) | the exporters run a config without that switch: `OMNISTAT_CONFIG` not the edited copy, or exporters started before the edit | check `omnistat.cfg`; restart the exporters after editing |
| `POST to 127.0.0.1:<port>/... failed (no response)` | no exporter on that node, or `OMNISTAT_TRACE_ENDPOINT_PORT` ≠ config `port` | start the application only after `SUCCESS`; match the port |
| Summary shows fewer accepted than total, `collector error` | HTTP 403: `allowed_ips` does not admit `127.0.0.1` (quoted or malformed value) | `allowed_ips = 127.0.0.1, 0.0.0.0` exactly |
| `batch rejected` | HTTP 400: the exporter did not accept a batch, so its records are not stored | keep the `trace-log.*` files and `exporter.log` and report it to the Omnistat developers |
| `tracing disabled (version mismatch ...)` | library built for another rocprofiler-sdk major version (ROCm 6.x against 7.x) | the build for the application's ROCm |
| `RCCL tracing disabled (<status>)` | the application's RCCL does not register with rocprofiler-register (possible for framework-bundled RCCL) | kernel tracing still works; RCCL data needs a registering RCCL build |
| `could not translate ... hip devices to a gpu id` | device masking hid the GPU IDs, so RCCL records use HIP device ordinals | see GPU attribution in [tracing.md](tracing.md#what-each-stream-records) |
| `invalid OMNISTAT_TRACE_... value` | `0` or a non-number | a positive integer, or leave unset |
| Totals larger than the run could produce | several `srun`s in one exporter session add up | restart the exporters between runs, or take per-window deltas |

## Teardown and query

| Symptom | Cause | Fix |
|---|---|---|
| `exporter shutdown timing` shows a few milliseconds per host (a real shutdown takes about 1 s or more); fewer `Received shutdown request` lines than nodes | the exporter did not accept the shutdown request (HTTP 403) because `allowed_ips` does not list `0.0.0.0` exactly (add it when starting from `omnistat.default`); or the exporter had already stopped | `allowed_ips = 127.0.0.1, 0.0.0.0`; for a stopped exporter, `exporter.log` |
| `[FAILED]` lines in `exporter.log` | a push to VictoriaMetrics failed | the first node's port 9090 reachable from all nodes; VictoriaMetrics still running |
| `[ERROR]: no monitoring data found for job=<id>` (exit 1) | no `rmsjob_info` for the job: exporters never flushed (shutdown rejected, job killed before teardown), query before `--stopexporters` with no periodic push yet, `enable_rms` off, stale or foreign job-info file, or a different database on port 9090 | fix the cause; teardown order; per-user job-info file |
| `ConnectionError` traceback from `omnistat-query` (also exit 1) | query after `--stopserver`, not on the first node, or sent through an HTTP proxy | teardown order; run on the job's first node, from the shell that ran `--start`; `no_proxy` |
| `Unsupported query: short job duration`, no report, exit 0 | runtime shorter than 5 × the query `--interval` | pass the sampling interval to `--interval` |
| `--output FILE` produced nothing | `--output` writes to a file that already exists | redirect stdout instead, as the template does |
| Data ends before the application did | the job reached walltime before teardown; or an exporter stopped during the run | `APP_LIMIT` with a teardown margin; that host's lines in `exporter.log` (validate `periodic` profiles on one node first) |
| Database missing or empty after the job | a node-local `/tmp` database not copied before the job ended | copy it after `--stopserver` and its wait loop |
| An analysis VictoriaMetrics stopped when a job on the same node ended | `--stopserver` stops the user's VictoriaMetrics servers on its node | run analysis servers on nodes without Omnistat jobs |
