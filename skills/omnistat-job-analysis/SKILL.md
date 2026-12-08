---
name: omnistat-job-analysis
description: Analyzes why a GPU job behaved as it did from the telemetry Omnistat recorded on every node and AMD GPU of the job, from one node to hundreds, as per-node and per-GPU time series in an Omnistat database (VictoriaMetrics or Prometheus, port 9090 by default) or a CSV export from omnistat-query --export, explored with omnistat-inspect one hypothesis at a time. Use it, whether or not the user names Omnistat, to diagnose a multi-node job, or any job whose node and GPU telemetry was recorded (bottlenecks, the node or GPU that holds the others back, load imbalance, throttling, network or hardware issues), explain anomalies, compare a degraded job against a healthy baseline or a run at another scale, or open an archived Omnistat database directory for querying. For a plain factual report card of what a job did, use omnistat-job-report instead. To run a job under Omnistat or fix a collection, use omnistat-job-monitoring.
allowedPrompts:
  - tool: Bash
    prompt: check for running victoriametrics
  - tool: Bash
    prompt: start victoriametrics
  - tool: Bash
    prompt: run omnistat-inspect commands
  - tool: Bash
    prompt: execute PromQL queries via curl
  - tool: Bash
    prompt: create temporary directory
  - tool: Bash
    prompt: read query results from file
  - tool: Bash
    prompt: list directory contents
  - tool: Bash
    prompt: check victoriametrics status
  - tool: Bash
    prompt: run curl commands
---

# Job Analysis

Analyze the GPU and node telemetry Omnistat collected on every node and GPU of an HPC or AI job, from one node to hundreds. This skill guides you through a top-down, hypothesis-driven analysis of job performance, driven primarily by the `omnistat-inspect` CLI tool.

**Target audience:** Application developers, researchers and system administrators investigating job performance, GPU health, and resource utilization.

**What the analysis produces:** A structured report identifying performance bottlenecks, hardware issues, resource utilization patterns, and anomalies -- with all findings backed by data.

**When to use this vs `omnistat-job-report`.** Use **omnistat-job-analysis** when you need to understand *why* a job behaved as it did — diagnosing bottlenecks, throttling, stragglers, or regressions, or comparing a degraded job against a healthy baseline. It is hypothesis-driven and iterative. If you only need a quick factual snapshot of *what* a job did (stats, energy, health, data quality) without investigation, use **omnistat-job-report** instead. A common pattern is to run omnistat-job-report first, then reach for omnistat-job-analysis when something looks off.

## Tooling: omnistat-inspect

This skill is built entirely around `omnistat-inspect`, the consolidated analysis CLI. It is your single entry point for every phase:

- **Baseline characterization** — `omnistat-inspect --tsdb-url $TSDB_URL job JOBID report` produces the structured report card (overview, stats, variance, data-collection, health). Start every analysis here: it is the fastest way to understand scale, runtime, utilization, variance, and health in a single call.
- **Deep-dive subcommands** — `job JOBID info` (metadata/topology), `stats` (gauges, counters, hardware counters, kernel and RCCL traces, and per-node/per-GPU variance), `health` (data-collection coverage and health checks), `iterations` (iteration boundaries and per-iteration stats), `query` (arbitrary PromQL), and `timeseries` (raw series export). `query` and `timeseries` return `series: [{labels, timestamps, values, num_points}]`; each value is a string, as in the Prometheus API, so convert it with `float()` before comparing or doing arithmetic. An empty `series` list (`num_series` 0) means nothing matched, not a value of 0: `timeseries` scopes a metric to the job itself, but in `query` `$job` only becomes `jobid="JOBID"`, a label only `rmsjob_*` series carry, so other metrics need the `rmsjob_info` join (*Query Patterns* in [reference/inspect.md](reference/inspect.md)).
- **Data-source inspection** — `omnistat-inspect --tsdb-url $TSDB_URL db info` lists the jobs and metrics available in the backend (no job context required).

For anything not covered by a subcommand, drop to raw PromQL via `query` (TSDB) or `curl` against the TSDB HTTP API.

### Job context, cache and query recipes

Pass the same `--cache-dir` on every call so discovery runs once and later calls reuse it. [reference/inspect.md](reference/inspect.md) covers direct `--start`/`--end` windows, cache reuse for late `query`/`timeseries` calls, CSV mode, step selection, and query recipes such as the `rmsjob_info` join. Read *Job-context flexibility* there before using `--start`/`--end`: a direct window skips discovery and drops the sampling interval unless `--interval` is also passed.

## Prerequisites

1. **Data source** — one of:
   - **VictoriaMetrics serving the Omnistat database**. Given only the database directory (the run's `victoria_datadir`, containing `data/`), open it as in [reference/database.md](reference/database.md): reuse a VictoriaMetrics already serving that directory; otherwise start one on port 9090 if it is free, else 8428 or another free port, always with `-retentionPeriod=100y -search.maxPointsPerTimeseries=90000` (the defaults delete data older than a month and cap points too low for long jobs), saving its PID in `victoria.pid`. Never stop an instance you did not start. In the final reply, give the URL, say whether you reused or started each instance, and for one you started, that it is still running and stops with `kill $(cat <full path>/victoria.pid)`. OR
   - **CSV exports** from `omnistat-query --export` (no TSDB required)
2. **Omnistat installed** in the active Python environment, which provides `omnistat-inspect`: the latest release with `pip install --extra-index-url https://stable.repo.amd.com/rocm/extras/omnistat/whl-next/ omnistat`, or `pip install .` from a git checkout (see the user-mode installation guide at https://rocm.github.io/omnistat/). Confirm with `which omnistat-inspect`.
3. **Job ID(s)** to analyze (discover available jobs with `omnistat-inspect --tsdb-url $TSDB_URL db info`; a CSV export usually lists none, see CSV Mode)

## Setup

Before starting analysis, set up the working environment:

### TSDB Mode (default)

```bash
# 1. Create a cache directory for this analysis session (cheap repeat calls)
SCRATCH=$(mktemp -d /tmp/omnistat-inspect-XXXXXX)
echo "Cache directory: $SCRATCH/cache"

# 2. Set the TSDB URL (VictoriaMetrics or Prometheus)
TSDB_URL="http://localhost:9090"   # the port the database is served on

# 3. Verify connectivity and discover available jobs
omnistat-inspect --tsdb-url $TSDB_URL db info
```

### CSV Mode

For CSV exports from `omnistat-query --export` with no TSDB, read *CSV Mode* in [reference/inspect.md](reference/inspect.md) first. An export lacks several data sources, and results that are empty for that reason must never be reported as clean. It can also lack whole collectors (one that was off, or files not passed on): compare the metrics `db info` lists with the *Included* list there. When host (CPU, disk I/O) or network metrics are missing, say so in the Findings Summary and the reply: a cause outside the GPUs, such as checkpoint I/O or communication, then stays a hypothesis this export cannot test, so ask for those files or the database.

## Analysis Workflow

Follow this top-down, hypothesis-driven workflow. Each phase builds on the previous one. You have freedom to explore and investigate -- this is a methodology guide, not a rigid script.

### Epistemic Discipline

**Do not assume what the workload is.** Unless the user tells you the application name, or annotations/metadata explicitly identify it, treat the workload as unknown. Describe what the telemetry shows (e.g., "the GPUs spend ~40% of wall-clock idle between compute phases, each phase ~90s long") rather than what you think it means (e.g., "this is a training workload doing forward/backward passes"). Note: GPU utilization naturally sits near 0% or near 100%, so simply calling it "bimodal" is not an insight — quantify the idle fraction or phase structure instead. If you need to speculate, label it clearly as a hypothesis.

**Do not assume the workload is homogeneous.** A single job may run different tasks on different nodes or GPUs. Some nodes may run data loading, others may run compute, others may handle communication. VRAM differences across GPUs, utilization variance across nodes, or non-uniform network traffic are signals of heterogeneity, not necessarily problems. Before reporting "imbalance" as a finding, consider whether the workload is intentionally heterogeneous.

**Report what you observe, not what you expect.** If a metric looks unusual, describe the observation and its magnitude. Do not assume it is a problem unless you have evidence of impact (e.g., on runtime, throughput, or health). An observation like "5% of GPUs use 10x more VRAM than the rest" is a fact; "there is a memory imbalance problem" is an interpretation that may be wrong.

**A slowdown needs a reference.** Utilization, clocks and power show how busy the hardware was, not how fast the application progressed. A GPU or node that lags its peers within the job is evidence you can report, but whether the whole job ran slower than it should have needs a baseline job or application throughput (`overview.figure_of_merit`, or step times from the application's log). Without either, say so in the findings, finish the analysis of what the data shows, and ask for one in the reply. If nothing holds the job back, say in the Findings Summary and at the start of the reply that no faulty node or GPU was found, even when the user suspects one. A node that differs only in host activity (CPU, disk writes) while its GPUs match the rest does not hold the job back without evidence of impact: report it after that as an observation, not as the anomalous or problem node or as something to fix. Such a node often runs rank 0 (logging, checkpoint writes, data staging), and a way its extra activity could slow the job, such as CPU contention, is a hypothesis, not that evidence.

### Job Discovery and Characterization

**The first step of every analysis is the one-shot report.** It is the factual baseline the rest of the workflow builds on — a single call that returns the job overview, the full `stats` block (gauges, counters, hardware counters, kernels, RCCL, variance), and the `health` block (data-collection coverage + hardware health). Save it and reuse its embedded blocks; the downstream sections below consume this output rather than re-fetching the same data.

```bash
# First step — factual baseline. Embeds overview + stats + health in one JSON.
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID report > $SCRATCH/report_JOBID.json

# List all metrics available in the data source, plus all jobs and time ranges
omnistat-inspect --tsdb-url $TSDB_URL db info
```

The `report` JSON has top-level keys `overview`, `stats`, and `health`. Everything the "Data Collection and Hardware Health Validation" and "Statistical Analysis" sections need is already in this one document — you only issue additional `stats` / `health` / `info` calls to **drill down** (finer grouping), **re-run at a different `--interval`**, or when you deliberately **skipped** the baseline report. `job info` on its own returns just the overview subset if you ever need it in isolation.

Key information to extract:
- **Runtime**: How long did the job run?
- **Scale**: How many nodes and GPUs?
- **Sampling interval**: What time resolution is available?
- **Available metrics**: Which collectors were active? (GPU, host, network, RAS, xGMI, rocprofiler) — `db info` lists every metric present in the backend.
- **Annotations**: `rmsjob_annotations` markers (e.g., application phases, benchmark identifiers)
- **Figure of Merit**: `omnistat_fom` values (e.g., GFLOPS achieved)

The `job info` subcommand automatically includes `annotations` and `figure_of_merit` when the corresponding metrics are present in the database.

The `job info` subcommand reports the discovered sampling interval (auto-detected from the `omnistat_info` metric's `interval_secs` label). Most subcommands derive their query step from this interval (see Step Selection below), so you do not need to pass `--interval`.

### GPU Architecture Detection

After discovering the job, identify the GPU architecture from the available metrics and load the corresponding architecture profile for GPU-specific domain knowledge (power reporting quirks, thermal limits, memory characteristics, RAS error blocks, hardware counter formulas).

Architecture profiles are in this skill's `gpus/` directory. Read the matching profile before proceeding to data-collection and health validation.

**Detection:** Use `overview.gpu_type` from the report (top-level `gpu_type` in `job info` output) and apply these substring rules (`MI250` or `MI200 (MCM)` → `gpus/mi250x.md`; `MI300` → `gpus/mi300x.md`; `MI355` → `gpus/mi355x.md`; the MI355X type string is `AMD Instinct MI355 OAM`, without the X). When `gpu_type` is a list, apply the rule to each element.

The architecture profile contains critical information for correct interpretation of the data (e.g., which GPU cards report power, thermal throttling thresholds, RAS error block meanings).

### Resolution Sensitivity

Step resolution significantly affects observed statistics. Coarse steps (e.g., 60s) average over intervals, smearing peaks and troughs together. This can be seriously misleading:

- **Peak metrics are underestimated** at coarse resolution (e.g., peak FOM at 60s may be 10-25% lower than at 5s)
- **Mean metrics are mostly unaffected** by resolution (averaging preserves the mean)
- **Iteration boundaries blur** at coarse resolution, making it impossible to distinguish per-iteration behavior

**Always verify critical findings at the finest feasible resolution.** The finest meaningful resolution is the sampling interval reported by `job info` (from `omnistat_info`'s `interval_secs` label) — querying at a finer step than this adds no real data.

#### Step Selection

The step each subcommand uses, how `--interval` changes it, and the TSDB point limit on long jobs are under *Step Selection* in [reference/inspect.md](reference/inspect.md).

**On a TSDB, the step is coarser than the data** when sampling is sub-second, on jobs longer than 90,000 sampling intervals, and in the thermal and push indicators; kernel, RCCL, RAS, annotation and FOM figures read every sample in the window. When that affects a finding, state the resolution gap in the report, especially for peaks and percentiles.

**Critical rule for peak metrics:** If peak FOM, peak utilization, or peak throughput appears degraded, **always re-verify at the finest feasible step** (using `query` with an explicit `--step`) before concluding there is a peak performance difference. Apparent peak degradation is frequently an artifact of temporal averaging — the true peaks may be identical across jobs. Do not claim peak performance differs without checking at fine resolution.

### Data Collection and Hardware Health Validation

Before analyzing performance, verify that data collection was complete and reliable, and check for hardware issues. **This data is already in the baseline report's `health` block — read it from there; do not re-fetch.** Only run `health` standalone if you skipped the baseline report or need it at a different `--interval`:

```bash
# Standalone health (only if you skipped the baseline report or are refreshing)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID health
```

The `health` block covers both data-collection coverage (completeness, timing stagger, gaps) and hardware health (RAS errors, thermals, push timing).

#### Data-collection coverage (part of `health`)

Review the coverage portion of the health report for:
- **Missing nodes**: `expected_nodes` vs `reporting_nodes` — any gap means some nodes never reported
- **Activation stagger**: `activation_stagger_seconds` — how long it took for all nodes to start reporting. A spread >5% of total job duration is significant and means early-job statistics are skewed by partial participation
- **Deactivation stagger**: `deactivation_stagger_seconds` — same for shutdown. Large spread means late-job statistics are unreliable
- **Sampling gaps**: `nodes_with_gaps` and `total_gaps` — counts only, from each node's raw sample times: a gap is a spacing over three times the sampling interval (at least 1 s) or the nodes' median spacing, whichever is longer. To localize them (e.g., distinguish a clustered systemic event from distributed per-node issues), on a TSDB export the raw sample times, `curl -s $TSDB_URL/api/v1/export -d 'match[]=rmsjob_info{jobid="JOBID"}' > $SCRATCH/samples.jsonl` (one JSON line per series: merge a node's lines by `metric.instance`; `timestamps` in ms), not `timeseries`, whose grid bridges short gaps; in CSV mode, `timeseries` lists every exported sample
- **Reporting duration**: `reporting_duration_per_node_seconds` (a `{mean, min, max}` object) — nodes with significantly shorter reporting durations may have crashed or been evicted mid-job

#### Hardware health (`health`)

Review the health report for:
- **RAS errors**: Any hardware errors during the job. This check needs `rocm_ras_*` metrics (listed by `db info`); without them, report RAS as not collected, not as clean. Any uncorrectable error is critical (*RAS Error Interpretation* in [reference/domain.md](reference/domain.md))
- **Thermal issues**: GPUs running hot
- **Power anomalies**: not a `health` check. Power series that read 0 W for the whole job are left out of `stats` (expected for MI250X odd cards); `timeseries --metric rocm_average_socket_power_watts` keeps them, so use it to find a GPU that reported no power
- **Push health**: Whether pushing samples to the TSDB took longer than the configured push interval (a data-collection signal, not an application metric). This check needs `omnistat_perf_push_background_seconds` (listed by `db info`; runs shorter than about two push intervals have none); without it, say push timings were not recorded, not that pushes were normal

If critical issues are found, note them -- they may explain performance anomalies found later.

### Statistical Analysis

Follow these steps in order. **Do not skip steps or move to iteration analysis until all steps are complete.**

#### Step 1: Read the baseline stats

The job's `stats` are **already in the baseline report** (`report_JOBID.json` → `stats`): global gauge/counter summaries, hardware counters, kernel and RCCL summaries, and per-node / per-GPU variance, all in one block — no `--category` or `--level` flags exist or are needed. Read them from the baseline; only run `stats` standalone if you skipped the report or need it at a different `--interval`:

```bash
# Standalone stats (only if you skipped the baseline report or are refreshing)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID stats > $SCRATCH/stats_JOBID.json
```

The `stats` block has keys `gauges`, `counters`, `hardware_counters`, `kernels`, `rccl`, and `variance`; `hardware_counters`, `kernels` and `rccl` are `null` when the window holds no data from their collector (for a `--start`/`--end` window, see *Job-context flexibility* in [reference/inspect.md](reference/inspect.md)). `rccl` needs an `omnistat-inspect` newer than Omnistat 1.16, the release that added RCCL tracing; with an older `omnistat-inspect`, `stats` has no `rccl` key: never conclude that RCCL tracing was off; if `db info` lists `omnistat_rccl_*`, read those series with `timeseries` or `query` instead. `gauges` and `counters` are lists of rows identified by `name` (the metric) and `label`: a gauge row carries `mean`, `min`, `max`, `n`, `cv`, `unit` and `percentiles` (`{p5, p25, p50, p75, p95}`); a counter row (a cumulative metric such as bytes or energy) carries its job delta as `total`, and `unit`. With GPU energy or power collected, `counters` starts with GPU `Energy` (J): the rise of `rocm_energy_joules`, else the integral of `rocm_average_socket_power_watts` (`name` says which). Standalone `stats` prints these keys at the top level of its output, with no `stats` wrapper. The `cv` (coefficient of variation) field measures relative dispersion — high CV indicates non-uniform distribution across GPUs or nodes.

#### Step 2: Identify anomalous metrics

Review the gauge and counter stats. For each metric, check for:
- High `cv` (uneven distribution across nodes/GPUs)
- Unexpected values (rates, totals, or distributions that differ from expectation)
- Large gaps between percentiles (for GPU utilization specifically, a near-0/near-100 split is the expected norm — not a finding; quantify idle time or phase structure rather than labeling it "bimodal")

**In comparative analysis:** compare each metric between the healthy and degraded jobs. Identify which show significant differences (>10% in rates or totals, >5 percentage points in gauge means).

#### Step 3: Inspect the variance breakdown

The `variance` block in the same `stats` output already drills into any metric whose between-node or between-GPU CV exceeds the threshold (default `cv_threshold=0.05`; override with `--cv-threshold`). Each entry first collapses every spatial key's whole-job series to **one scalar** — the `reduction` field names which one: `temporal_mean` (time-average of samples; plain gauges), `rate` (a node's Δtotal ÷ the whole time that node reported, normally the full job rather than only while the counter moved; network RX/TX and xGMI rate gauges, `by_node` only), `ratio` (Δa ÷ Δb between two counters; kernel mean dispatch duration = Δduration ÷ Δdispatches), or `total` (a single reset-aware cumulative-counter delta per key). Counter metrics (`COUNTER_LIST`: IO, network, vendor energy, xGMI) now participate in `stats.variance` with `reduction: "total"`, grouped by `source` like gauges — every counter gets a `by_node` entry; GPU-source counters (xGMI) also get `by_gpu`/`by_gpu_id`. It then carries the **between-key `cv`** (dispersion across those per-key reduced values), `min`/`max` (the lowest/highest per-key reduced value and the key that owns it — extremes of per-key reductions, **not** absolute sample minima/maxima; for plain gauges those are `stats.gauges[].min`/`max`, while the rate rows there carry these same per-node rates), and either `all` listing every key (when `n ≤ 16`) or `percentiles` over the per-key values (when `n > 16`; `--verbose` adds `all` too). `min` and `max` are objects holding `value` plus the grouping's key fields below; `all` is a `{key: value}` map in `by_node` and `by_gpu_id` but a list of `{instance, card, value}` objects in `by_gpu`. `variance` itself is an object; the three groupings below are its lists of entries:
- `by_node` — one reduced value per node (`{instance}`); straggler nodes, systemic vs. node-local effects
- `by_gpu_id` — one per card slot (`{card}`), the mean of that card number over every node; card-position effects
- `by_gpu` — one per (node, card) (`{instance, card}`); individual GPU stragglers

Use `--verbose` to force full per-entity arrays even for large jobs. On large jobs a missing entry does not show that the GPUs were uniform: from about 100 GPUs one GPU at half its peers' value stays under the default 0.05, and from about 400 an idle one does. A `by_gpu` `min` or `max` far outside the entry's `percentiles` is a single outlying GPU (`--verbose` lists any others): check that GPU's other metrics even when its node looks normal. To raise sensitivity, and on any job of about 100 GPUs or more, lower `--cv-threshold`:

```bash
# More sensitive variance drill-down: run for BOTH jobs (variance is at the top level of this output, not under stats)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID stats --cv-threshold 0.02 --verbose > $SCRATCH/stats_verbose_JOBID.json
```

On a job longer than 90,000 sampling intervals these calls read at a coarser step, and a `too many points` error needs a coarser `--interval`: see *Step Selection* in [reference/inspect.md](reference/inspect.md).

The variance breakdown answers critical questions that the global summary cannot:
- Is the anomaly systemic (all nodes/GPUs equally affected) or localized?
- Is there a straggler node or a systematic card-position effect?

**In comparative analysis:** examine the `variance` block for **both** the healthy and degraded jobs so you can compare at each grouping.

**GPU-specific guidance:**
- Use **`by_gpu_id`** to check for systematic card-position effects (e.g., all card-0s behaving differently)
- Use **`by_gpu`** to catch individual GPU outliers, and name and quote an outlier GPU only from `by_gpu` (`{instance, card}`). One GPU is diluted in its node's average and in its card slot: on a multi-node job a `by_gpu_id` value averages that card over every node, so one idle GPU on one of two nodes puts its slot's utilization at about half the busy value, and on many nodes it barely moves the slot
- High CV in utilization may indicate load imbalance, but may also reflect intentionally heterogeneous workloads (e.g., data-parallel workers with unequal partition sizes). Do not assume imbalance is a problem without further evidence
- VRAM near 100% = high memory usage (may or may not indicate pressure — some workloads intentionally fill VRAM)
- `rocm_vram_busy_percentage` (listed by `db info`, not in the report) is memory-controller activity, not how full VRAM is and not a share of peak HBM bandwidth: do not convert it to TB/s or use it alone to decide whether a job is memory-bandwidth-bound. HBM bandwidth needs the `FETCH_SIZE`/`WRITE_SIZE` hardware counters (architecture profile)
- Non-uniform VRAM (`Memory utilization` in `by_node`; it has no per-GPU variance entry, so check single GPUs with `timeseries --metric rocm_vram_used_percentage`) = different nodes or GPUs may be doing different work; investigate before labeling as imbalance

**Network/host guidance:**
- Network and host gauges appear in `by_node`; compare per-node uniformity (CV) — low CV with all nodes equally affected points to systemic causes (topology, congestion); high CV points to node-specific differences (one node with only more host activity: *A slowdown needs a reference*)
- If a counter total (e.g., network bytes) differs between jobs but `by_node` CV is low, the difference is systemic rather than localized to a few nodes
- Network rates (`stats.gauges` rows and `by_node` `rate` entries) are per-node whole-job averages summed over every interface and `device_class`, so traffic that flowed for part of the job reads proportionally lower; never quote them as the rate while traffic flowed. For that rate, and for which interface carried the traffic and when, export `job JOBID timeseries --metric omnistat_network_tx_bytes --node <host>` (and `omnistat_network_rx_bytes`) to a file: raw cumulative bytes per `interface` and `device_class`; divide the difference between consecutive samples by their spacing

#### Gate check before proceeding

Before moving to iteration analysis or time-series analysis, verify:
- [ ] For every metric that shows a significant anomaly or cross-job difference in the global summary, have you examined the `variance` groupings (`by_node`, `by_gpu_id`, `by_gpu`) to determine whether the issue is systemic or localized?
- [ ] If a metric is uniform in the global summary but you expect variance, have you lowered `--cv-threshold` to confirm it is genuinely uniform rather than below the default gate?
- [ ] Have you followed up every `by_node` and `by_gpu` `min` or `max` far outside its entry's `percentiles`, in the default and the lowered-threshold output? Report each such node or GPU with what sets it apart, even when others already explain the user's symptom: a ranking on one metric (e.g. clock) does not clear the others, so call no set of nodes or GPUs the only outliers before this check.
- [ ] If GPU utilization differs, have you checked `by_node` to see whether all nodes are equally affected or if there are outliers?

If the answer to any of these is no, go back and analyze the relevant variance data before proceeding.

### Iteration-Level Analysis

Some workloads have repetitive phases that produce visible idle gaps in the averaged GPU utilization signal. The `iterations` subcommand attempts to detect these boundaries automatically. **However, iteration detection is not always meaningful** — it depends on the workload having a clear, repetitive structure visible in the GPU-averaged utilization signal. Only include iteration analysis in your report if the results are conclusive and consistent.

```bash
# Detect iterations and compute per-iteration stats
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID iterations

# With custom thresholds
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID iterations \
  --low-threshold 15 --high-threshold 75 --min-idle-seconds 20 --min-iteration-seconds 45
```

The `iterations` subcommand:
1. **Identifies iteration boundaries** from averaged GPU utilization (or another metric via `--metric`) — finds sustained idle periods (below `--low-threshold` for at least `--min-idle-seconds`) that separate iterations
2. **Computes per-iteration duration** — often the single most informative metric for detecting performance degradation
3. **Computes the utilization integral** — total GPU-%-seconds per iteration, measuring actual GPU compute work delivered independent of how long it took:
   - If utilization integral is constant across iterations but duration varies → the GPUs do the same work but something else (communication, I/O) takes longer
   - If utilization integral varies → the GPUs are doing different amounts of work per iteration
4. **Counts idle dips** — transitions from high utilization (>`--high-threshold`) to low utilization (<`--low-threshold`) within an iteration
5. **Computes time in utilization bands** — percentage of iteration spent below 20%, below 50%, above 80%, characterizing the balance between compute and communication phases

The `--min-idle-seconds` parameter prevents brief utilization dips within an iteration from being misidentified as iteration boundaries. The `--min-iteration-seconds` parameter filters out spurious short segments at job start/end.

#### When to Report Iteration Results

**Include** iteration analysis when:
- Iterations have consistent durations (low coefficient of variation)
- The number of detected iterations matches what you'd expect from the job's structure
- Per-iteration metrics tell a clear story (e.g., steady-state behavior, or a clear trend)

**Omit or flag as inconclusive** when:
- The detector finds an unexpected or irregular number of iterations
- Iteration durations vary wildly with no clear pattern
- The averaged signal doesn't show clean idle separations (the workload may not be iteration-based)
- Results are more confusing than informative

#### Validating with Per-GPU Analysis

The default iteration detection uses the **averaged** GPU utilization signal — the mean across all GPUs at each time step. This implicitly assumes the workload is roughly homogeneous across GPUs. If the workload is heterogeneous (different GPUs doing different things), the averaged signal may produce misleading iteration boundaries.

To validate, sample a few individual GPUs and compare their iteration structure to the global result:

```bash
# Iteration detection on a single GPU (node + card)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID query \
  --promql 'rocm_utilization_percentage{instance="HOSTNAME",card="0"} * on (instance) group_left() (max by (instance) (rmsjob_info{$job,$jobstep}))' \
  > $SCRATCH/single_gpu_util.json
```

If individual GPUs show a different iteration pattern than the global average, the workload is likely heterogeneous and the global iteration analysis should not be reported as definitive. Instead, note the heterogeneity as an observation.

**Key insight:** Iteration duration is often a more reliable indicator of performance than mean utilization. Two jobs can have different mean utilization (due to different amounts of idle time) but identical peak performance and compute work — the difference is entirely in how long the communication/idle phases last.

### Annotation-Based Analysis

When `job info` reports annotations (`rmsjob_annotations` markers), analyze each annotated region separately. Annotations mark application phases (e.g., "training", "validation", "checkpoint") or benchmark stages, and different regions often have very different GPU behavior — job-level statistics average over them and can be misleading.

The PromQL to find each marker's time range and to scope a metric to one region is under *Annotation queries* in [reference/inspect.md](reference/inspect.md).

**What to look for:**
- Do all annotated regions have similar utilization, or do some phases show dramatically different behavior?
- Is FOM concentrated in specific regions?
- Do idle periods between annotations explain overall low utilization?

### Time Series Analysis

For metrics or GPUs that show anomalies in the statistical analysis, fetch the raw time series.

Export commands for raw series and ad-hoc `query` examples are under *Time series and ad-hoc queries* in [reference/inspect.md](reference/inspect.md).

### Cross-Metric Reasoning

Move beyond simple correlation to form and test hypotheses about job behavior.

#### Causal Direction

When two metrics are correlated, always ask: **which is cause and which is consequence?** Or are both caused by a third factor?

Template for every correlation:
1. "X is low and Y is low. Does low X cause low Y?"
2. "Or does low Y cause low X?"
3. "Or does some Z cause both low X and low Y?"

**Example from practice:** An investigation found lower network throughput correlated with longer HPL iterations. The initial conclusion — "network bandwidth is the bottleneck" — was challenged: lower throughput could equally be a *consequence* of MPI desynchronization (nodes not ready to receive, so effective throughput drops) rather than a *cause* (fabric unable to deliver bandwidth). The telemetry alone could not distinguish the two. This distinction matters because the remediation is completely different.

**Confidence calibration:** Your reported confidence must match the strength of evidence:
- **High confidence** requires: the data unambiguously points to a single cause, alternative hypotheses have been tested and ruled out, and the finding has been verified at fine resolution
- **Moderate confidence** is appropriate when: the data is consistent with a hypothesis but the causal direction is ambiguous, or the analysis has not been performed at all available granularities
- **Low confidence** is appropriate when: multiple hypotheses are equally consistent with the data

When causal direction is ambiguous — as it often is with correlated metrics like network throughput and GPU idle time — the report **must** present the alternative hypotheses explicitly rather than asserting one as the root cause. Stating "network degradation caused longer iterations" when the data equally supports "something caused MPI desynchronization, which manifests as both lower throughput and longer iterations" is overconfident and potentially misleading.

#### Consequence Chains

Multiple metrics moving together often indicate a single root cause propagating through a chain of effects, not multiple independent problems:

```
More idle time → lower mean utilization → lower mean power → lower mean clocks → lower mean temperature
```

This looks like four separate problems (utilization, power, clocks, temperature) but is actually one (more idle time). **Before listing multiple degraded metrics as separate findings, check whether they are all consequences of a single upstream cause.**

Indicators of a consequence chain:
- All metrics move in the same direction
- The magnitudes are proportional (e.g., 10% less utilization → ~10% less power)
- One metric logically depends on another (GPUs clock down when idle → lower power is a physical consequence, not an independent problem)

Many GPU metrics are physically linked this way: when GPUs idle (waiting for MPI, I/O, or data), utilization drops → GPU clocks reduce (DVFS) → power drops → temperature drops. Mean power, clock speed, and temperature are all **consequences** of utilization, not independent indicators. **When comparing jobs**, do not count lower mean power, lower mean clocks, and lower mean temperature as separate problems if utilization is also lower — they are all effects of the same cause (more idle time).

#### Correlation Patterns

Use these patterns as starting hypotheses, but always verify the causal direction:

| Observation | Possible Interpretation | What to check |
|---|---|---|
| Same peak performance, longer iterations | Communication/I/O bottleneck | Utilization integral (should be constant), network throughput during idle phases |
| Lower peak performance, same iteration duration | GPU compute degradation | Temperature (throttling?), clock speeds, RAS errors |
| High utilization + low FOM | Inefficient compute | Hardware counters if available, memory bandwidth |
| Low utilization + normal power | Memory-bound workload | VRAM usage, HBM bandwidth counters |
| All nodes equally degraded (low CV) | Systemic issue (topology, config) | Node placement, runtime configuration |
| One or few outlier nodes (high CV) | Node-specific issue (hardware, OS) | RAS errors, temperature, per-node stats |

Use the `query` subcommand or `timeseries` exports to examine metrics side-by-side during the same time windows.

## Comparative Analysis Across Jobs

When investigating performance differences between jobs (e.g., healthy vs degraded), single-job analysis is insufficient. You need structured cross-job comparison.

### When to Use Comparative Analysis

- A job is reported as degraded relative to a known baseline
- Multiple jobs run the same workload but achieve different FOM
- You need to determine whether a job's behavior is normal or anomalous

### Establishing a Baseline

1. Identify one or more **healthy reference jobs** running the same workload on the same system
2. Analyze the reference job first (all steps above) to understand normal behavior
3. Use the reference job's statistics as the baseline for comparison

**Critical: Compare at the finest available resolution.** Coarse-step comparisons can be misleading — a job that appears 23% degraded at 60s resolution may have identical peak performance at 5s resolution, with the difference being entirely in iteration duration.

### Systematic Elimination

When comparing healthy and degraded jobs, systematically check each potential cause and either confirm or rule it out:

| Check | What to compare | Rules out |
|-------|----------------|-----------|
| **Peak GPU performance** | Peak FOM or peak utilization at fine resolution | GPU hardware capability |
| **GPU compute work** | Utilization integral per iteration | Workload differences |
| **Iteration duration** | Per-iteration wall-clock time | Communication/I/O overhead |
| **Node balance** | Per-node metric CV and min/max spread | Straggler nodes |
| **GPU-ID balance** | Per-card statistics within nodes | Specific GPU failures |
| **CPU busy cores** | Mean busy cores, load1, temporal profiles | CPU contention |
| **Memory** | VRAM usage, HBM clocks (MCLK), HBM temperature | Memory issues |
| **Network throughput** | Per-interface rates while traffic flowed (from `timeseries`), total bytes per node | Network bottleneck |
| **Hardware health** | RAS errors (if collected), temperatures; GPUs that reported no power (`timeseries`) | Hardware failures |
| **Data collection** | Sampling interval, gaps, push timing, monitoring overhead | Measurement artifacts |

For each check, document whether the factor is **the same** (ruled out) or **different** (potential cause). At the end, you should have a short list of factors that actually differ, plus confidence about what does NOT explain the problem.

### Cross-Job Comparison Techniques

When comparing healthy and degraded jobs, apply the variance approach (statistical analysis) to both jobs and compare at each grouping. Key techniques for network and other metrics:

**Per-node comparison:** Compare the `by_node` variance for network metrics across both jobs. If all nodes show proportionally lower throughput in the degraded job, the issue is systemic (topology, congestion). If only specific nodes are degraded, it's localized. Use `timeseries --metric <name> --node <host>` to pull the raw series for any node that stands out, and `db info` to discover available metrics.

**Total data transferred:** Compare cumulative counter deltas (total TX bytes per iteration) rather than just rates. If the same workload transfers the same total data but at lower throughput, the network is delivering the same work more slowly.

**Temporal pattern analysis:** Some workloads have characteristic traffic patterns (e.g., increasing throughput as matrix factorization progresses in HPL). Compare the temporal shape, not just the average — a flattened pattern indicates disrupted communication phases.

**Per-node uniformity:** Compute the coefficient of variation (CV) of per-node metrics for any category. Low CV with all nodes equally affected points to systemic causes. High CV with outlier nodes points to node-specific issues.

## Domain Knowledge

GPU-specific details (power reporting quirks, thermal limits, memory characteristics, RAS error blocks, hardware counter formulas) are documented in the architecture profiles under `gpus/`. The references below cover concepts that apply universally across GPU architectures.

Read the matching reference before interpreting these parts of the output:

- **RAS counters (`db info` lists `rocm_ras_*`), whether or not `health` flags them:** *RAS Error Interpretation* in [reference/domain.md](reference/domain.md).
- **`stats.hardware_counters` is non-null:** *Hardware Counters* in [reference/domain.md](reference/domain.md), before interpreting counters or FLOPS.
- **`stats.kernels` is non-null, or `db info` lists `omnistat_kernel_*`:** *Kernel Trace* in [reference/domain.md](reference/domain.md), before comparing kernels or drawing conclusions from collective kernel time.
- **`stats.rccl` is non-null:** *RCCL Communication* in [reference/domain.md](reference/domain.md), before drawing any conclusion about communication.
- **Metric names, units and labels:** [reference/metrics.md](reference/metrics.md).

## Analysis Tracking

Every `omnistat-inspect` subcommand includes a `query_stats` block in its output:

```json
"query_stats": {
  "total_queries": 12,
  "total_query_time_seconds": 3.45,
  "elapsed_seconds": 5.12
}
```

### How to Use Tracking Data

1. **Record** the `query_stats` from each subcommand invocation during the analysis
2. **At the end of analysis**, summarize in the single consolidated Analysis Metadata table:
   - Database and report-generated date (merged in from the former Report Metadata table)
   - Number of turns (agentic tool-executing turns taken during the analysis)
   - Total number of queries across all subcommands
   - Total query time
   - Total analysis elapsed time
   - Step resolutions used and the sampling interval

Each invocation emits its own `query_stats` block; sum the `total_queries` and `total_query_time_seconds` across the JSON outputs you saved to `$SCRATCH` to get session totals. Using `--cache-dir` avoids re-running discovery and cached module queries across invocations, so repeated runs add few or no new queries.

## Reporting Guidelines

When presenting analysis results:

1. **Lead with findings** -- start with what's unusual or noteworthy, not with raw numbers. This is satisfied by the short Findings Summary at the top of the document, followed by the detailed analysis
2. **Be concise** -- summarize statistics, don't dump tables of numbers
3. **Quantify claims** -- always cite the metric, value, and context (e.g., "GPU utilization averaged 23% across all 64 GPUs, with node abc123 at 8% mean (p5=2%, p95=15%)")
4. **Flag severity** -- use the health check severity levels (critical/warning/info/ok)
5. **Separate observations from interpretations** -- "VRAM usage varies from 5% to 95% across GPUs" is an observation; "there is a memory imbalance problem" is an interpretation. Present observations first; interpretations should be labeled as hypotheses unless confirmed by additional evidence. For each hypothesis, name the evidence, missing from this data, that would confirm or refute it (application logs or settings, a baseline run, a collector that was off or not exported). The Findings Summary and the reply to the user keep the same labels as the detailed analysis
6. **Do not name the workload unless you know it** -- if the user hasn't told you what application is running, do not guess. Describe the behavior patterns you observe without attributing them to a specific application or algorithm
7. **Omit inconclusive analysis** -- if iteration detection produces confusing or inconsistent results, omit it from the report rather than presenting misleading data. Note that iteration analysis was attempted and was inconclusive, and explain why
8. **Include query resolution and resolution gap** -- always state the step/resolution used for queries in the Detailed Findings and Analysis section (e.g., "Query step: 15s, Sampling interval: 0.01s"). When the query step is much coarser than the sampling interval, explicitly note the resolution gap and which findings may be affected (especially peaks and high-percentile values)
9. **Include a consolidated Analysis Metadata table** -- end the report with a single `Field | Value` table (titled **Analysis Metadata**) that merges the metadata fields (Database, Report generated) with the tracking stats (number of turns, total queries, total query time, subcommands used, query resolution, sampling interval). There should be exactly one such table in the document
10. **Save the report** -- write it where the user asked; if no location was given, save it in the scratch directory

### Document Structure (self-contained)

The analysis is a **single self-contained document** so a reader needs nothing else. Order the sections as follows:

1. **Findings Summary.** A short executive summary at the very top — lead with what is unusual or noteworthy (guideline 1). Render it as a single uniform bullet list of **at most 5 items**, each a short, scannable sentence (one observation per bullet; avoid long multi-clause sentences). **Do not** add a separate "Health status: OK" lead line above the list; instead fold health in as the **first bullet**, naming only the checks the data supports ("**No health problems flagged** — no RAS errors, no GPU at 90 °C or above, complete data collection", writing "no RAS errors" only when `db info` lists `rocm_ras_*` (an empty `indicators` list alone does not show that RAS was checked); otherwise, as in every CSV export, end with "RAS counters not collected"). When the job has health issues, that first bullet states them and is usually the most important finding. Keep it brief — full detail lives in the Detailed Findings and Analysis section below.
2. **Detailed Findings and Analysis.** The heart of the omnistat-job-analysis value-add — observations, hypotheses (clearly labeled), cross-metric reasoning, comparative analysis, and conclusions. This is where interpretation belongs: dispersion (CV), distribution shape, per-node/per-GPU outliers, and what they imply. Include the query resolution / resolution-gap note here (guideline 8): state the step/resolution used and, when the query step is much coarser than the sampling interval, which findings may be affected.
3. **Analysis Metadata** at the very end (guideline 9). This is the **single consolidated metadata + tracking table** for the whole document. Render it as one `Field | Value` table containing: Database; Report generated; Number of turns; Total queries; Total query time; Subcommands used; Query resolution; Sampling interval.

A brief Findings Summary on top for quick orientation, then the detailed analysis, with the Analysis Metadata table last. If a factual report card of the same job is also wanted, produce it with the `omnistat-job-report` skill rather than reproducing it here. If a job script for a follow-up or confirmation run is also wanted, write it with the `omnistat-job-monitoring` skill, which starts Omnistat before the application and tears it down afterwards.
