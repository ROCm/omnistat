---
name: omnistat-job-monitoring
description: Collects GPU and node telemetry with Omnistat user-mode on every node and AMD GPU of a SLURM job's allocation, from one node to hundreds, into one database for the whole job. Covers installing Omnistat, choosing a tier (basic GPU and host telemetry, hardware counters such as FLOPS and HBM traffic, RCCL tracing, kernel tracing), the omnistat-usermode job script and ROCP_TOOL_LIBRARIES, sampling interval and scale, completeness checks (every node reporting, counters enabled, trace records delivered), and narrowing the next pass. Use when the user wants to monitor, profile or trace GPUs, kernels or RCCL across the nodes of a multi-node job (whether or not they name Omnistat), add Omnistat to a batch script, or fix a collection that came back empty or incomplete. Do NOT use for a system-mode deployment, or to summarize or diagnose a job from data already collected; use omnistat-job-report for a factual report card and omnistat-job-analysis to find why the job behaved as it did.
allowedPrompts:
  - tool: Bash
    prompt: check omnistat installation
  - tool: Bash
    prompt: check tool library files
  - tool: Bash
    prompt: check slurm job status
  - tool: Bash
    prompt: read job output and logs
  - tool: Bash
    prompt: list directory contents
---

# Job Monitoring

Run an HPC or AI job under Omnistat user-mode collection on every node and GPU of its SLURM allocation, from one node to hundreds, at the level of detail the question needs, and prove that the database it produced is complete. The outcome is a finished job that passes the checklist in section 3, and a line in `omnistat-passes.txt` that records what was collected and where the database is.

**When to use this vs omnistat-job-report / omnistat-job-analysis.** This skill produces data: it picks what to collect, writes or fixes the job script, and validates the collection. Once a database exists, **omnistat-job-report** gives a factual snapshot of it and **omnistat-job-analysis** diagnoses why the job behaved as it did. Their findings decide what the next pass collects, and that pass comes back here (section 5).

## Bash Tool Description Convention

Phrase the Bash `description` to match the `allowedPrompts` in the frontmatter so commands are auto-approved:

- `command -v`, `omnistat-query --version`, `pip show`, `module avail`, `grep` of the site config, `bash -n` of the job script → **"check omnistat installation"**
- `test -f` or `ls` on `libomnistat_*.so` → **"check tool library files"**
- `squeue`, `sacct` → **"check slurm job status"**
- reading or grepping the job output, `summary.txt`, `omnistat-*.log`, `exporter.log`, `app.err`, `trace-log.*`, `launch-logs.txt`, `omnistat-passes.txt` → **"read job output and logs"**
- `ls` of a run directory → **"list directory contents"**

`sbatch` spends the user's allocation and is never auto-approved. Before submitting, tell the user the tier, node count, interval and walltime of the pass, and confirm unless they already asked you to run it.

## Prerequisites

1. **Omnistat on every node of the job**, at the same path (a shared filesystem). Check the release with `omnistat-query --version --job 0`. Each level needs a minimum release: basic telemetry works with any recent release, hardware counters need 1.15 or newer, and kernel or RCCL tracing need 1.16 or newer. On an older install, collect only what it supports, or install the current release.
   - Your own install: `pip install` into a plain venv on shared storage, plus a VictoriaMetrics binary. Counters and tracing also need `omnistat-build-extras`, because pip does not ship the compiled parts. See [reference/install.md](reference/install.md).
   - A site install (a module on a shared system): its modules, prebuilt libraries and job-script settings are in [reference/sites.md](reference/sites.md).
2. **A site config to copy.** Never write a minimal config. Start from the config shipped for your site ([reference/sites.md](reference/sites.md)) or a fixed-up `omnistat.default` ([reference/install.md](reference/install.md#run-config)).
3. **Passwordless, non-interactive ssh** from the job's first node to its other nodes. `omnistat-usermode` starts one exporter per node over ssh.
4. **From the user:** the question the data must answer, the application's launch line, nodes and GPUs per node, walltime, the site, and the ROCm version the application runs on (it selects the tool libraries).

**Without a resource manager, on one node only.** `omnistat-usermode` finds the job's nodes through the resource manager: SLURM (the template below), Flux ([reference/sites.md](reference/sites.md#tuolumne)) or PBS. Without one it stops with `Unknown/unsupported resource manager`. On a single node with no scheduler, such as a GPU workstation or a cloud VM, pass `--localjob <name>` to `--start` and `--stopexporters`, and query with `omnistat-query --job <name>`; `--stopserver` takes no extra flag. In the template, use that name for `$SLURM_JOB_ID`, the working directory for `$SLURM_SUBMIT_DIR` and 1 for `$SLURM_JOB_NUM_NODES`; launch the application without `srun`, and drop the launch-logs `srun` line. The ssh prerequisite does not apply.

## 1. Choose the tier

Every tier includes basic telemetry. Counters, RCCL tracing and kernel tracing are independent switches on top of it. Choose the cheapest combination that answers the question.

| Tier | Answers | Costs | Needs |
|---|---|---|---|
| **Basic** | Per GPU: utilization, power and energy, temperature, clocks, memory use. Per node: CPU, memory, I/O, network bytes. Which node or GPU lags | Sampling only; a bounded set of series per node. Any scale | Omnistat, VictoriaMetrics, the site config. Nothing in the application |
| **+ Counters** | Device-wide hardware counters over time: FLOPS by precision, HBM bytes, cache hit rates, active cycles (the profile picks which). Not per kernel | Bounded: GPUs × counters. `periodic` profiles cost more per sample | Counter module in Omnistat and `libomnistat_count.so` in the application; a profile valid for the GPU; `perf_event_paranoid` ≤ 2 on compute nodes for complete values. [reference/counters.md](reference/counters.md) |
| **+ RCCL trace** | Per GPU: which collectives, how many calls, logical bytes, message-size buckets, communicator sizes and creation times. Call counts, not GPU time | Bounded label set; work on the application's calling thread per RCCL call | `libomnistat_trace.so` in the application; `--interval` ≤ 5 s. [reference/tracing.md](reference/tracing.md) |
| **+ Kernel trace** | Per GPU: which kernels ran, how often, and total GPU time per kernel over the run | Grows with distinct kernels: 2 series per (GPU, kernel name); a small amount of work per kernel dispatch in the application. Narrow it on large jobs | The same library and interval rule as RCCL; a narrow scope (nodes, duration, ranks) |

| The question | Collect |
|---|---|
| Are the GPUs busy? Idle gaps, power, thermals, stragglers | Basic |
| Compute- or memory-bound? Achieved FLOPS or HBM bandwidth | Basic + counters: an HBM profile such as `hbm_gpuid` (some site configs need it added: [reference/counters.md](reference/counters.md#profiles-and-sampling-modes)), or the site's FLOPS profile for the GPU |
| Is communication the problem? Collective mix, message sizes, imbalance across GPUs | Basic + RCCL |
| Which kernels take the GPU time? Did one regress? | Basic + kernel trace, narrowed |
| Hardware errors on a suspect GPU | Basic, plus `sed -i 's/^enable_ras_ecc *=.*/enable_ras_ecc = True/' omnistat.cfg` on the template's config-edit line (every shipped config sets it `False`) |
| First look at a distributed application | Basic + RCCL at full scale, then narrow (section 5) |

- RCCL and kernel tracing are separate dials: turn on only the stream the question needs. Kernel tracing records every kernel; scope it by which processes load the library, the node count and the run length.
- Try a new profile or tier on a short one-node run of the real application before scaling: shorten it through the application's own options, with an `APP_LIMIT` above its runtime. The exporter checks the counter profile at startup and does not start with an invalid one, so a profile problem shows up as a missing exporter (`exporter.log` gives the reason).

## 2. Write the job script

Write the job script from this template. Fill in the settings block, the site lines and the application line, and replace every `<...>` placeholder. Before anything starts, the script copies the site config into the run directory, and `setup` sets the tier's switches, checks them, checks every tool library the tier needs and builds `TOOLS`. After the query, `summary` prints a few lines from the database while VictoriaMetrics still runs, and appends the run's line to `omnistat-passes.txt`. Everything else is the checklist in section 3.

Before submitting:

- `bash -n <job script>` passes. A placeholder left in the application line is a syntax error that bash reaches only after `--start`, so the script would stop before teardown.
- `grep -E '^(enable_rms|allowed_ips) *=' <SITE_CONFIG>` shows `enable_rms = True` and `allowed_ips = 127.0.0.1, 0.0.0.0`.
- No `<...>` placeholder is left outside comments: `grep -n '<[a-z]' <job script>` shows only comment lines. `DB` and `RUN_DIR` contain `$SLURM_JOB_ID`; the script stops before `--start` when `DB` does not.

```bash
#!/bin/bash -l
#SBATCH -N 2
#SBATCH --gpus-per-node=8
#SBATCH -t 00:40:00
# Site lines here (account, partition: reference/sites.md). No "set -e": teardown must always run.
ulimit -c 0   # keep core dumps out of the shared run directory
# Load Omnistat: source <venv>/bin/activate, or the site module.

# ---- Settings for this pass ----
COUNTERS=False RCCL=False KERNEL=False             # the tier, each exactly True or False; all False = basic telemetry
PROFILE=default                                    # counter profile in SITE_CONFIG (when COUNTERS=True)
INTERVAL=1.0                                       # sampling seconds; <= 5 when RCCL or KERNEL is True
APP_LIMIT=$((30 * 60))                             # application seconds: walltime minus >= 5 min for teardown
SITE_CONFIG=/path/to/omnistat.<site>               # complete site config (reference/sites.md)
COUNT_LIB=/path/to/libomnistat_count.so            # built for the ROCm the application runs on
TRACE_LIB=/path/to/libomnistat_trace.so            # built for the ROCm the application runs on
DB=/lustre/<path>/omnistat/$SLURM_JOB_ID           # one per job, on a filesystem with flock: Lustre, not NFS $HOME
RUN_DIR=$SLURM_SUBMIT_DIR/omnistat-$SLURM_JOB_ID   # one per job, seen by every node; Lustre or GPFS, not NFS (rules below)

# ---- Run config and tool libraries, checked before anything starts ----
setup() {  # set the tier in omnistat.cfg, check it and every tool library, build TOOLS; a restart (section 5) runs it again
  [[ "$COUNTERS $RCCL $KERNEL" =~ ^(True|False)( True| False){2}$ && $DB == *"$SLURM_JOB_ID"* ]] ||
    { echo "COUNTERS, RCCL, KERNEL: True or False; DB must contain the job ID (DB=$DB)"; return 1; }
  sed -i -e "s/^enable_rocprofiler *=.*/enable_rocprofiler = $COUNTERS/" -e "s/^enable_rccl_trace *=.*/enable_rccl_trace = $RCCL/" \
    -e "s/^enable_kernel_trace *=.*/enable_kernel_trace = $KERNEL/" -e "s/^profile *=.*/profile = $PROFILE/" omnistat.cfg
  WANT=(); [ "$COUNTERS" = True ] && WANT+=("enable_rocprofiler = True" "profile = $PROFILE" "[omnistat.collectors.rocprofiler.$PROFILE]")
  [ "$RCCL" = True ] && WANT+=("enable_rccl_trace = True"); [ "$KERNEL" = True ] && WANT+=("enable_kernel_trace = True")
  for w in "${WANT[@]}"; do grep -qxF "$w" omnistat.cfg || { echo "omnistat.cfg has no '$w' line (key missing, or this Omnistat release lacks it)"; return 1; }; done
  LIBS=(); [ "$COUNTERS" = True ] && LIBS+=("$COUNT_LIB"); [[ $RCCL = True || $KERNEL = True ]] && LIBS+=("$TRACE_LIB")
  TOOLS=""   # colon-separated and colon-terminated: ROCProfiler-SDK ignores whatever follows the last colon
  for lib in "${LIBS[@]}"; do test -f "$lib" && TOOLS+="$lib:" || { echo "tool library not found: '$lib'"; return 1; }; done
}
mkdir -p "$RUN_DIR" "$(dirname "$DB")" && cd "$RUN_DIR" && cp "$SITE_CONFIG" omnistat.cfg || exit 1   # Omnistat runs here
# Config edits go here: custom counter profiles, keys the template does not set.
setup || exit 1
export OMNISTAT_CONFIG=$RUN_DIR/omnistat.cfg OMNISTAT_VICTORIA_DATADIR=$DB no_proxy=localhost,127.0.0.1${no_proxy:+,$no_proxy}
promq() {  # promq QUERY [LABEL]: the first value as an integer, or LABEL's values; "none" if empty
  curl -sG --noproxy '*' http://localhost:9090/api/v1/query --data-urlencode "query=$1" | python3 -c 'import json, sys
try: r = json.load(sys.stdin)["data"]["result"]; print((",".join(sorted({x["metric"].get(sys.argv[1], "") for x in r})) or "none") if sys.argv[1:] else int(float(r[0]["value"][1])))
except Exception: print("none")' ${2:+"$2"}
}
summary() {  # after omnistat-query, before --stopserver: a short summary, and this run's line in omnistat-passes.txt
  W="$(( $(date +%s) - T0 + ${SLACK:-60} ))s"
  { echo "nodes with job data: $(promq "count(count by (instance) (last_over_time(rmsjob_info{jobid=\"$SLURM_JOB_ID\"}[$W])))") of $SLURM_JOB_NUM_NODES"
    echo "GPUs reporting: $(promq "count(last_over_time(rocm_utilization_percentage[$W]))")"
    echo "sampling interval: $(promq "count by (interval_secs) (last_over_time(omnistat_info[$W]))" interval_secs)"
    [ "$COUNTERS" = True ] && echo "nodes whose counters grew: $(promq "count(count by (instance) (max_over_time(omnistat_hardware_counter[$W]) - min_over_time(omnistat_hardware_counter[$W]) > 0))")"
    [ "$RCCL" = True ] && echo "nodes with RCCL series: $(promq "count(count by (instance) (last_over_time(omnistat_rccl_collective_count[$W])))"), late records: $(promq "sum(last_over_time(omnistat_rccl_late_records[$W]))")"
    [ "$KERNEL" = True ] && echo "nodes with kernel series: $(promq "count(count by (instance) (last_over_time(omnistat_kernel_dispatch_count[$W])))"), late records: $(promq "sum(last_over_time(omnistat_kernel_late_records[$W]))")"
  } | sed 's/^/summary: /' | tee summary.txt
  echo "job=$SLURM_JOB_ID nodes=$SLURM_JOB_NUM_NODES counters=$COUNTERS profile=$PROFILE rccl=$RCCL kernel=$KERNEL interval=$INTERVAL" \
    "app_exit=$APP_RC app_window=$(date -u -d "@$T_APP0" +%FT%TZ)/$(date -u -d "@$T_APP1" +%FT%TZ) run=$RUN_DIR db=$DB" | tee -a "$SLURM_SUBMIT_DIR/omnistat-passes.txt"
}

# ---- Start: on the job's first node, from the shell that runs this whole script (not a short srun step) ----
T0=$(date +%s); omnistat-usermode --start --interval "$INTERVAL" > omnistat-start.log 2>&1; cat omnistat-start.log
grep -q "User mode data collectors: SUCCESS" omnistat-start.log ||   # keep the node-local launch logs, which end with the job
  timeout 120 srun -l -N "$SLURM_JOB_NUM_NODES" --ntasks-per-node=1 bash -c 'tail -n 30 /tmp/omnistat_launch_*_try*.log' > launch-logs.txt 2>&1

# ---- Application: in a subshell, so its modules and tool variables never reach Omnistat ----
T_APP0=$(date +%s)
( cd "$SLURM_SUBMIT_DIR"   # the application runs from the submit directory
  # Load application-only modules here (examples: reference/sites.md).
  [ -n "$TOOLS" ] && export ROCP_TOOL_LIBRARIES="$TOOLS"
  export OMNISTAT_TRACE_LOG_LEVEL=info OMNISTAT_TRACE_LOG_OUTPUT="$RUN_DIR/trace-log"
  export OMNISTAT_TRACE_DISABLE_RCCL=$([ "$RCCL" = True ]; echo $?) OMNISTAT_TRACE_DISABLE_KERNEL=$([ "$KERNEL" = True ]; echo $?)
  timeout -k 30 "$APP_LIMIT" srun <launch options> ./app <args> 2> "$RUN_DIR/app.err"
)
APP_RC=$?; T_APP1=$(date +%s); echo "application exit status: $APP_RC (124 or 137: APP_LIMIT reached)"

# ---- Teardown: stop exporters (final push), query and summarize, then stop the server ----
omnistat-usermode --stopexporters > omnistat-stop.log 2>&1
omnistat-query --job "$SLURM_JOB_ID" --interval "$INTERVAL" --export csv > omnistat-report.txt 2>&1
summary
omnistat-usermode --stopserver
for i in $(seq 60); do pgrep -u "$USER" -f "storageDataPath=$DB" > /dev/null || break; sleep 1; done
# A database on node-local /tmp: copy the whole directory to shared storage here, before the job ends.
```

Rules the template encodes. Do not undo them when adapting it:

- **Teardown order is `--stopexporters`, then `omnistat-query` and `summary`, then `--stopserver`.** `--stopexporters` triggers each node's final push, so an earlier query misses data; a query after `--stopserver` fails with a connection error. Both failures exit 1, so judge the query by its report text (section 3), not its exit code. Give each `omnistat-usermode` call exactly one action flag.
- **`--start`, the query and `--stopserver` run on the job's first node, from the shell that runs the whole script.** VictoriaMetrics starts on the node that runs `--start` and every exporter pushes to it; one started inside a short `srun` step ends with that step. A batch script runs there. So does an `salloc` shell on sites that start it on the first compute node (`LaunchParameters=use_interactive_step`, as on Lux). Before running the template in an `salloc` shell, check that `hostname -s` equals the first name in `scontrol show hostnames "$SLURM_JOB_NODELIST"`: if it does, the template works unchanged there; otherwise submit it with `sbatch`.
- **No sleep is needed between the application and `--stopexporters`.** The tracer posts its last batch when each process exits, and `srun` returns only after every task has exited. If you start the application in the background, `wait` for it first. Processes that are killed (by `timeout`, a signal or `_exit`) lose their last unsent batch. At every tier, counters and basic telemetry included, `APP_LIMIT` is a safety net, not a way to shorten a measurement: a run that reaches it exits 124 or 137 and fails the Application check (section 3), even if its data covers a usable window.
- **`ROCP_TOOL_LIBRARIES` goes only into the application's environment**, never Omnistat's, and it is not `LD_PRELOAD`. The template builds it colon-separated and colon-terminated (`count.so:trace.so:`), because ROCProfiler-SDK ignores whatever follows the last colon. For the same reason, never build it as `${ROCP_TOOL_LIBRARIES}:...`: with the variable unset, that gives `:lib.so`, which loads nothing. If the site's SLURM defaults to `--export=NONE`, add `--export=ALL` to the application's `srun`.
- **Omnistat runs in the run directory, the application in the submit directory.** The template changes to `$RUN_DIR` before `--start`, so `exporter.log` and the failed-hosts files land there. Every node's exporter appends to that one `exporter.log`, so put the run directory on a parallel filesystem (Lustre, GPFS): on NFS, writes from different nodes to one file can overwrite each other. Meanwhile, and the application's subshell changes back to `$SLURM_SUBMIT_DIR`.
- **One run directory and one database per job.** Concurrent jobs in one directory clobber `exporter.log` and collide on the database lock. VictoriaMetrics' port 9090 and the exporter port are fixed, so never share a node with another Omnistat run, and never start an analysis VictoriaMetrics on a node where a job runs: `--stopserver` stops every VictoriaMetrics of yours on that node.
- **Keep the copied config intact** apart from the switches and `profile` the template sets: `enable_rms = True` (else the job cannot be found by ID), `allowed_ips = 127.0.0.1, 0.0.0.0` (exact comma-separated values, no quotes or CIDR), and one SMI collector. To change another key, add a `sed -i` on `omnistat.cfg` on the template's config-edit line (example: [reference/troubleshooting.md](reference/troubleshooting.md#startup)). Details: [reference/install.md](reference/install.md#run-config).
- **Know the expected counts before submitting.** Section 3 compares the run with N nodes, G GPUs per node, and P processes on L nodes that load the tool libraries. With one GPU process per GPU on every node, P = N × G and L = N. A launch wrapper that loads the libraries into some ranks only ([reference/tracing.md](reference/tracing.md#narrowing)), or VictoriaMetrics on its own node ([reference/scale.md](reference/scale.md#node-count)), changes P and L.
- **Modules:** load application-only modules inside the application's subshell, and do not change the batch shell's ROCm between `--start` and teardown: the exporters' counter module uses the ROCm loaded at `--start`. Site-specific launch settings are in [reference/sites.md](reference/sites.md).

For counters, pick a profile that exists in the copied config and fits the GPU count; to add your own, see [reference/counters.md](reference/counters.md#writing-a-profile). For tracing, the trace library must match the application's ROCm ([reference/tracing.md](reference/tracing.md)).

## 3. Read the result

After the job, check the collection from the job output (`slurm-<jobid>.out`) and the run directory. The launcher's exit status does not cover the exporters, the tool libraries or trace delivery; this checklist does. A pass is valid when every item that applies to its tier matches. Each run prints one block of `summary:` lines and leaves a `summary.txt` in its run directory (`run1/` for run 1 of a restart). A run without them did not reach its query, so it is not validated.

**Only the database is left** (no job output or run directory): serve it as in Hand-off, or use the URL already serving it, then review the collection with omnistat-job-report (`omnistat-inspect --tsdb-url <url> --cache-dir <dir> job <jobid> report`), not with the template's `promq` or other raw queries: without the job's time range they look only at the recent past and come back empty for an older job, which does not mean the database is empty. `health.data_collection` gives reporting against expected nodes, the activation and deactivation stagger, and how many nodes have gaps, but not which: write the raw sample times to a file with `curl -s --noproxy '*' <url>/api/v1/export -d 'match[]=rmsjob_info{jobid="<jobid>"}' > samples.jsonl` (one JSON line per series, `timestamps` in ms), merge each `metric.instance`'s lines, then compare its first and last timestamps (a late start, an early stop) and its largest step between them (a gap, when over three times the interval). In `health.health.indicators`, `push_exceeded` means a push on `worst_instance` took `worst_max_push` s, longer than `push_interval`; that node's sampling waited for it, which leaves a gap. `stats` gives the job's means, to judge whether the data is otherwise usable. A gap is missing data, not an idle GPU. If the review shows missing nodes, gaps or push delays, fix the job script as in section 2.

```bash
R=<run directory>                                                  # run= in the job's omnistat-passes.txt line
sacct -X -j <jobid> -o State                                        # job state
grep -E 'exit status|^summary:' slurm-<jobid>.out                  # application exit status, the database summary
grep -E 'exporters available|SUCCESS' $R/omnistat-start.log; ls $R/omnistat_failed_hosts.*.out
grep -c 'Received shutdown request' $R/exporter.log
grep -E '\[ERROR\]|no monitoring data|Unsupported query|Traceback' $R/omnistat-report.txt; ls $R/csv
grep -c 'Omnistat: counters enabled' $R/app.err; grep 'Omnistat: counters disabled' $R/app.err    # counters
ls $R/trace-log.* | wc -l; cat $R/trace-log.* | grep -c 'trace summary'                          # tracing: files, summaries
cat $R/trace-log.* | grep 'trace summary' | awk '{for (i = 1; i <= NF; i++) if ($i ~ /^[0-9]+\/[0-9]+$/) {
  split($i, a, "/"); if (a[1] != a[2]) { print; break } }}' | head                              # tracing: lossy summaries
cat $R/trace-log.* | grep -E 'disabled|failed|lost|invalid|could not' | head -20                 # tracing: problem messages
```

N, G, P and L are the expected counts from section 2. `none` in the summary means the query returned no data.

| Check | Where | Expect | A miss points to |
|---|---|---|---|
| Job finished | `sacct` | `COMPLETED` (not `TIMEOUT`) | walltime reached during teardown: leave more time between `APP_LIMIT` and the walltime |
| Application | `application exit status` | `0` | `124` or `137`: `APP_LIMIT` was reached, and killed ranks lost their last trace batch. Other codes: `app.err` |
| Exporters started | `omnistat-start.log`; the run directory | `N of N exporters available`, `User mode data collectors: SUCCESS`; no `omnistat_failed_hosts.*.out` | that host's lines in `exporter.log`, and `launch-logs.txt` (the node-local launch logs, saved when startup was not a full `SUCCESS`) |
| Final push | `exporter.log` (run directory on Lustre or GPFS) | N `Received shutdown request` lines | `allowed_ips` with an exact `0.0.0.0` entry, so the exporter accepts the shutdown request and makes its final push; or an exporter that stopped during the run |
| Job data | summary | `nodes with job data: N of N`, `GPUs reporting: N × G` | `enable_rms`, a stale `/tmp/omni_rmsjobinfo`, the SMI collector and `rocm_path` |
| Sampling interval | summary | `INTERVAL` as a decimal (`1.0`) | `INTERVAL` must be a positive number (`0` means the 10 s default) |
| Query | `omnistat-report.txt`, `csv/` | a report and CSV files; no `[ERROR]`, `no monitoring data`, `Unsupported query` or `Traceback` | runtime shorter than 5 × `INTERVAL`; no data for the job ID; a query outside the teardown order |
| Counters loaded (`COUNTERS=True`) | `app.err` | at least P `Omnistat: counters enabled` lines, no `counters disabled` | the reason after `counters disabled`; no `Omnistat: counters` line at all means the library did not load (check that `ROCP_TOOL_LIBRARIES` reached the application) |
| Counters grew (`COUNTERS=True`) | summary | `nodes whose counters grew: L` | `app.err` of that node's ranks; a profile whose counters the workload does not exercise on any GPU of that node |
| Tracer loaded (`RCCL` or `KERNEL`) | `trace-log.*` | at least P files, one per process that loaded the library | the library did not load in some processes (propagation, colon rule), or P does not match a narrowed pass |
| Trace delivery (`RCCL` or `KERNEL`) | `trace-log.*` | at least one `trace summary` line; the lossy-summaries command prints nothing (every `a/b` pair equal); the problem-messages command prints nothing (no `disabled`, `failed`, `lost`, `invalid` or `could not`) | wrong port, missing exporter, HTTP 403, version mismatch, RCCL not traceable |
| Trace series (`RCCL` or `KERNEL`) | summary | `nodes with RCCL series` / `nodes with kernel series` = L, `late records: 0` | no series on a node: that node's `trace-log.*` files; late records: `--interval` above 5 s, a raised `OMNISTAT_TRACE_MAX_INTERVAL`, clock skew |

Append the result to the run's line in `omnistat-passes.txt`: `checklist=pass`, or the checks that missed. On a miss, find the cause in [reference/troubleshooting.md](reference/troubleshooting.md), fix it, and repeat it on a short one-node run (section 1) before rerunning the full pass. Do not hand the database on, or plan the next pass from it, until every check matches.

## 4. Scale and sampling

- **`--interval`**: 1 s is the usual choice, and the site examples use it. With either trace stream on, use 5 s or less, so trace records arrive within the collector's time window (the summary's `late records` confirms it). The minimum is 0.005 s.
- **Query**: pass the same interval to `omnistat-query --interval` (the template does). At 1 s one series stays under the database's 90 000-point query limit for 25 h; longer jobs need a coarser query interval.
- **`--pushinterval`** (minutes, default 5, minimum 1): each exporter holds its samples in memory until the push, so push size and exporter memory grow in proportion to it; total data does not. For sub-second intervals, with kernel tracing at high kernel counts, and with tracing on many nodes (every node's final push arrives at once at `--stopexporters`), add `--pushinterval 1` to the `--start` line to keep pushes small ([reference/scale.md](reference/scale.md#push-interval-and-exporter-memory)). A job killed at walltime before teardown loses up to one push interval of data, which is why the template caps the application with `APP_LIMIT`.
- **Node count**: basic, counters and RCCL tracing are suited to full scale. Run kernel tracing on a few nodes, a few ranks or a short window, to keep its data volume down. Exporters start on every allocated node, so allocate only nodes you want measured; startup waits 5, 15 or 30 s for up to 8, up to 128 or more nodes, and the final push can take up to about 2 min. For very large jobs, give VictoriaMetrics a node of its own, so the database's load stays off the application's nodes ([reference/scale.md](reference/scale.md#node-count)).
- **Overhead**: basic telemetry and RCCL tracing have no measurable cost on the application. Kernel tracing adds a few microseconds to each kernel dispatch. That is hidden while the GPU has work queued, and shows when the application waits for its kernels or launches very short ones back to back: about 1 % for every 3,000 such dispatches per second per process. For applications like that, leave kernel tracing out of runs whose timing matters, and trace a short window on a few ranks instead. Details and how to get the dispatch rate: [reference/scale.md](reference/scale.md#overhead-on-the-application).

## 5. Next pass: narrow the collection

In a debugging or optimization loop, pass N's findings decide pass N+1's collection. Make each pass answer one question more precisely than the last. Keep basic telemetry in every pass, change one thing at a time, and keep the input, build, node count and interval fixed unless they are what is being changed, so passes compare.

| Pass N showed | Pass N+1 collects |
|---|---|
| Nothing yet: first look | Basic at full scale, + RCCL if the application uses RCCL |
| Low or uneven GPU utilization, cause unknown | + counters (`default` or an HBM profile), or + kernel trace on a few ranks |
| Communication suspected: time, imbalance, poor scaling | + RCCL at the node count where it shows |
| Which kernels dominate, or which regressed | + kernel trace, narrowed |
| Compute or memory efficiency | + counters with the matching FLOPS or HBM profile |
| One suspect node or GPU, or hardware errors | Basic with `enable_ras_ecc = True`, pinned to the suspect nodes (`#SBATCH -w <nodes>`) |
| A checklist item missed | The same tier on a short one-node run (section 1), after the fix |

Narrowing levers, combinable:

- **Fewer nodes:** the smallest node count that still shows the behaviour, or the nodes a previous pass flagged (`#SBATCH -w`).
- **Shorter window:** fewer iterations or steps, through the application's own options (not `APP_LIMIT`, which kills ranks and loses their last trace batch).
- **One tracer:** RCCL or kernel, not both. The other switch stays `False`, and the template sets its `OMNISTAT_TRACE_DISABLE_*` to 1.
- **Fewer ranks:** keep the job at scale but load the libraries into only some processes, with a launch wrapper ([reference/tracing.md](reference/tracing.md#narrowing)); the checklist then expects P and L of that wrapper.

**Counters accumulate for the whole exporter session.** Trace counts, and hardware counters in `constant` and `gpu-id` profiles, keep adding up across every `srun` between `--start` and `--stopexporters`, with no label to separate runs. Default to one pass per job. To run several in one job, either analyse per-run deltas over each run's window (`T_APP0`/`T_APP1`), never totals, or restart the exporters between runs. VictoriaMetrics keeps running and sees a counter reset, and the tier can change in between. Size every run as if it were the only one: an `APP_LIMIT` that covers its whole runtime (with the runtime unknown, the user's walltime minus 5 min, never a share of it), and a job walltime of all the runs' `APP_LIMIT`s plus 5 min per run for teardown. Insert this between the first application subshell and the teardown:

```bash
# Run 1 is done: stop its exporters, then query, summarize and record it while VictoriaMetrics still runs.
omnistat-usermode --stopexporters > omnistat-stop.log 2>&1
omnistat-query --job "$SLURM_JOB_ID" --interval "$INTERVAL" --export csv > omnistat-report.txt 2>&1
summary
mkdir -p run1 && mv exporter.log app.err trace-log.* csv summary.txt launch-logs.txt omnistat-start.log omnistat-stop.log \
  omnistat-report.txt omnistat_failed_hosts.*.out run1/ 2> /dev/null   # run 2's checklist then sees only run 2's files
RCCL=False KERNEL=True                         # only if the tier changes: run 2's switches
setup || { omnistat-usermode --stopserver; exit 1; }   # checks run 2's config and libraries, rebuilds TOOLS
T0=$(date +%s); SLACK=5                        # run 2's summary window starts here, not at run 1
# The same options as the --start line; this run 2 traces kernels, so --pushinterval 1 (section 4).
omnistat-usermode --startexporters --interval "$INTERVAL" --pushinterval 1 > omnistat-start.log 2>&1; cat omnistat-start.log
# Then run 2: the template's launch-log check and application subshell, then the teardown, unchanged.
```

`setup` checks run 2's switches and libraries before the exporters restart; when a check misses, the snippet stops VictoriaMetrics and the job ends with run 1 recorded. The final `summary` then covers run 2 with its own tier. Each run gets its own line in `omnistat-passes.txt`, with its window. Run the checklist on each run's files: run 1's in `$RUN_DIR/run1/`, run 2's in `$RUN_DIR`. Give omnistat-job-report or omnistat-job-analysis each run's window.

## Hand-off

Tell the user: the database path (`db=` in `omnistat-passes.txt`), job ID, tier and counter profile, interval, application window and exit status, and the checklist result. Add the question the pass was meant to answer to its line in `omnistat-passes.txt`; the next pass and the analysis both need it. Keep the database on shared storage and pass the whole directory on. Next steps: **omnistat-job-report** for a factual snapshot of the job, **omnistat-job-analysis** to find out why it behaved as it did; their findings choose the next pass.

When the user will run the report themselves, give the commands, not only the skill name. `--stopserver` stopped the job's VictoriaMetrics, so first serve the database in the background on a free port. Take `victoria_binary` from the run's `omnistat.cfg` or, with no run directory, from the site config ([reference/sites.md](reference/sites.md)) or the binary installed as in [reference/install.md](reference/install.md#victoriametrics); it is usually not on `PATH`.

```bash
nohup <victoria_binary> -storageDataPath=<db> -httpListenAddr=:<port> -retentionPeriod=100y -search.maxPointsPerTimeseries=90000 > victoria.log 2>&1 &
echo $! > victoria.pid
# once http://localhost:<port> answers (details: omnistat-job-report's reference/database.md):
omnistat-inspect --tsdb-url http://localhost:<port> --cache-dir <scratch dir> job <jobid> report > report.json
kill $(cat victoria.pid)
# no server: the job's CSV export, which has no GPU type, job metadata, RAS, RCCL or push-health data and no HBM temperature
omnistat-inspect --csv-dir <run dir>/csv --cache-dir <scratch dir> job <jobid> report > report.json
```

## References

- [reference/install.md](reference/install.md): pip install, VictoriaMetrics, `omnistat-build-extras`, per-ROCm builds, the run config.
- [reference/counters.md](reference/counters.md): profiles, sampling modes, writing a profile, privileges, failure modes, report caveats.
- [reference/tracing.md](reference/tracing.md): RCCL and kernel streams, `ROCP_TOOL_LIBRARIES`, tracer variables, timing, narrowing, metrics.
- [reference/sites.md](reference/sites.md): per-site modules, prebuilt libraries and job-script settings, and other SLURM clusters.
- [reference/scale.md](reference/scale.md): interval, push interval, node count, VictoriaMetrics on its own node, overhead and data volume.
- [reference/troubleshooting.md](reference/troubleshooting.md): where each log is, and symptom to cause to fix.
