---
name: omnistat-job-report
description: Generates a factual summary report card for a GPU job from the telemetry Omnistat recorded on every node and AMD GPU of the job, from one node to hundreds, read from an Omnistat database (VictoriaMetrics or Prometheus, port 9090 by default) or a CSV export from omnistat-query --export, using the single-shot omnistat-inspect JSON command. Use it, whether or not the user names Omnistat, when they ask for a report, summary, snapshot or overview of what a multi-node or single-node job did from its recorded telemetry (stats, energy, power, temperature, utilization, per-node figures, kernel and RCCL totals, health, data quality) without diagnosing why. For root-cause investigation, performance debugging, or comparing jobs, use omnistat-job-analysis instead. To run a job under Omnistat or fix a collection, use omnistat-job-monitoring.
allowedPrompts:
  - tool: Bash
    prompt: check for running victoriametrics
  - tool: Bash
    prompt: start victoriametrics
  - tool: Bash
    prompt: run omnistat-inspect
  - tool: Bash
    prompt: create temporary directory
  - tool: Bash
    prompt: read query results from file
  - tool: Bash
    prompt: write report to file
---

# Job Report

Generate a factual summary **report card** for an HPC or AI job, covering every node and GPU it ran on, from one node to hundreds, using the telemetry collected by Omnistat. A **single invocation** of `omnistat-inspect ... job <ID> report` returns one JSON document containing every datum needed to render the report. It supports flexible job-context resolution (`--start`/`--end` to skip discovery, `--cache-dir` for cheap repeat calls) and a home for deeper analysis subcommands (e.g. `iterations`).

**Target audience:** Application developers, researchers and system administrators who need a quick, comprehensive snapshot of a job's behavior.

**When to use this vs `omnistat-job-analysis`.** Use **omnistat-job-report** when you want a quick, factual snapshot of *what* a job did — global statistics, energy, health findings, and data quality, presented as-is. This is NOT an investigation tool: it does not form hypotheses, find root causes, or compare jobs. When you need to understand *why* a job behaved as it did (bottlenecks, throttling, stragglers, regressions, healthy-vs-degraded comparison), use **omnistat-job-analysis** instead. A common pattern is to run omnistat-job-report first for the snapshot, then omnistat-job-analysis if something looks off. **Collection advice comes from omnistat-job-monitoring:** when the user also asks what to collect next time or what to change in the collection (tier, tracing, sampling or push interval, scale, RAS), load **omnistat-job-monitoring** and answer from its sections 1 (tier), 4 (scale and sampling) and 5 (next pass), not from memory.

## Bash Tool Description Convention

When calling the Bash tool, phrase the `description` field to match the `allowedPrompts` declared in this skill's frontmatter so commands are auto-approved:

- `omnistat-inspect` invocation → **"run omnistat-inspect"**
- `mktemp` → **"create temporary directory"**
- `cat` / reading JSON output files → **"read query results from file"**
- Writing the final report → **"write report to file"**

## Prerequisites

1. **Data source** — one of:
   - **VictoriaMetrics serving the Omnistat database**. Given only the database directory (the run's `victoria_datadir`, containing `data/`), open it as in [reference/database.md](reference/database.md): reuse a VictoriaMetrics already serving that directory; otherwise start one on port 9090 if it is free, else 8428 or another free port, always with `-retentionPeriod=100y -search.maxPointsPerTimeseries=90000` (the defaults delete data older than a month and cap points too low for long jobs), saving its PID in `victoria.pid`. Never stop an instance you did not start. In the final reply, give the URL, say whether you reused or started each instance, and for one you started, that it is still running and stops with `kill $(cat <full path>/victoria.pid)`. OR
   - **CSV exports** from `omnistat-query --export`
2. **Omnistat installed** in the active Python environment, which provides `omnistat-inspect`: the latest release with `pip install --extra-index-url https://stable.repo.amd.com/rocm/extras/omnistat/whl-next/ omnistat`, or `pip install .` from a git checkout (see the user-mode installation guide at https://rocm.github.io/omnistat/). Confirm with `which omnistat-inspect`.
3. **Job ID** to report on.

## One-Shot Data Collection

`omnistat-inspect ... job <ID> report` writes the JSON document to stdout — redirect it to a file. The data source (`--tsdb-url` / `--csv-dir`) and `--cache-dir` are **global** flags (before `job`); the job ID is a positional argument of the `job` group; `report` is the subcommand.

```bash
# 1. Create a scratch directory
SCRATCH=$(mktemp -d /tmp/omnistat-report-XXXXXX)
echo "Scratch directory: $SCRATCH"

# 2a. TSDB mode
TSDB_URL="http://localhost:9090"   # the port the database is served on
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID report > $SCRATCH/report.json

# 2b. CSV mode (alternative)
omnistat-inspect --csv-dir /path/to/csv/exports --cache-dir $SCRATCH/cache job JOBID report > $SCRATCH/report.json
```

In CSV mode the export carries no GPU type, job metadata, RAS, RCCL or push-health data and no HBM temperature, so those parts of the report come back empty or `null`; say so rather than presenting them as clean. `overview.sampling_interval` is then the spacing of the exported samples, the `omnistat-query --interval` of the export (default 30 s), which can be coarser than collection: say so in the Info section, naming the collection interval when the user or the run's files give it, and that maxima can miss peaks between samples and that durations and short events are only as precise as that spacing. The export never carries RAS, even when the run collected it. A `--start`/`--end` window narrower than the export has no Proc IO rows: report Proc IO there as not available, not as zero.

Useful flags:

| Flag | Position | Purpose |
|------|----------|---------|
| `--cache-dir DIR` | global (before `job`) | Persist the discovery snapshot and per-module results so repeat calls skip the day-scan and re-computation. In CSV mode it also holds the parsed-CSV cache; without it, that cache is written into the CSV directory as `.omnistat-cache.pkl` (only a warning if the directory is read-only). Cached results are not refreshed when the CSV files change, so use a new cache directory after re-exporting into the same CSV directory. |
| `--start ISO --end ISO` | `job` group (after JOBID) | Provide the job window directly to **skip job discovery** entirely (much fewer queries). Use with `--interval` when the sampling interval is known. |
| `--interval SECONDS` | `job` group | Override discovered sampling interval; on a TSDB it also sets the query step (at least 1 s). Without it, a job longer than 90,000 sampling intervals (25 h at 1 s) is read at a step of `duration_seconds` ÷ 89,999, rounded up to whole seconds. Full resolution: [reference/database.md](reference/database.md). An `error` with `too many points ... the maximum number of points is N` (exit code 2): rerun with an `--interval` of the job's `duration_seconds` (`job JOBID info`) ÷ (N − 1), rounded up to whole seconds. |
| `--refresh` | `job` group | Force fresh discovery, ignoring any cached snapshot. |
| `--cv-threshold 0.05` | `report` subcommand | CV value above which a variance drill-down is reported (default 0.05). When the user asks for a per-node or per-GPU figure that the report gives only as a job total (e.g. energy per node), make a separate call (not for the report card) with `--cv-threshold 0`: every metric that differs at all between keys gets an entry, with each key's value in `all` (add `--verbose` above 16 keys). Per-GPU gauge and counter entries (`stats.variance.by_gpu`) cover only GPU utilization, power, temperatures and xGMI; hardware counters, kernels and RCCL have their own `variance.by_gpu` lists; energy is per node: say in the answer that these are node-level vendor-counter figures (`source` `Vendor`), not GPU-reported energy. |
| `--verbose` | `report` subcommand | Include full per-node / per-GPU arrays under `stats.variance.by_node[*].all` and `stats.variance.by_gpu[*].all`, and expand `stats.kernels.top` from the top 10 to **all** `num_kernels` kernels. |

That single invocation produces everything the report card needs; when the user asks which nodes or GPUs stood out, also make the `--verbose --cv-threshold 0.02` call described under Notable nodes / GPUs. If `report.json` holds `"error": "Job <ID> not found in the data source"` (TSDB only), list the database's jobs with `omnistat-inspect --tsdb-url $TSDB_URL db info` (jobs of the last 365 days), tell the user which it holds, name any close match to the requested ID, and ask before reporting on a different job.

### Job-context flexibility

`omnistat-inspect` resolves the job window in one of two ways:

- **Discovery (default)** — `omnistat-inspect --tsdb-url $URL job JOBID report` scans the TSDB for the job's time range. With `--cache-dir $SCRATCH/cache`, as in the TSDB line above, a second call (e.g. an `iterations` follow-up) rehydrates from the cached snapshot instead of re-scanning.
- **Direct window** — when you already know the job's start/end (e.g. from the scheduler), pass them to skip discovery:

  ```bash
  omnistat-inspect --tsdb-url $TSDB_URL job JOBID \
      --start 2026-01-01T12:00:00+00:00 --end 2026-01-01T14:30:00+00:00 --interval 10 \
      report > $SCRATCH/report.json
  ```

  The `query_stats.total_queries` field will be noticeably lower than a discovery run. (On the TSDB backend the overview still fills hosts, GPU type and driver versions, not `omnistat_version`; on CSV the direct path leaves the overview's hosts, GPU type and versions empty.) Report kernel and RCCL totals from a discovery run: with data from collectors up to Omnistat 1.16 (`overview.omnistat_version` of a discovery run), a direct window's totals can come out low, `null` or at 0 calls, even over the whole job.

## JSON Schema Reference

`report.json` is an **envelope** wrapping the report-card payload. The envelope keys are:

- `jobid` — the analyzed job id
- `generated_at` — ISO 8601 UTC timestamp of when the report was produced
- `data_source` — `{type: "tsdb"|"csv", url?, dir?}`; `url` is present for TSDB, `dir` for CSV. This is the source of the "Database" line in Report Metadata.
- `overview` — job identity/topology (below)
- `stats` — gauges, counters, hardware counters, kernels, RCCL, **and `variance`** (below)
- `health` — data-collection coverage **and** health indicators (below)
- `query_stats` — `{total_queries, total_query_time_seconds, elapsed_seconds}`; the source of the Report Metadata counts.

Note the nesting: `variance` lives under `stats`, and both the data-collection table and the health indicators live under `health`. There is no top-level `variance`, `data_collection`, or `metadata` key.

### `overview`
- `jobid`, `user`, `partition`
- `start_time`, `end_time` (ISO 8601 UTC)
- `duration_seconds`, `duration_human` (e.g. `"2h 34m 12s"`)
- `num_nodes`, `num_gpus`, `hosts[]`
- `gpu_type`, `driver_version`, `vbios_version` — each is always a sorted list of distinct strings (single-element in the common case), or `null` if the field was not present in the data.
- `omnistat_version`, `sampling_interval` (seconds)
- `annotations[]` — strings, in the order they began; empty list if none
- `figure_of_merit` — list of `{name, instance, min, max, last, num_points}` or `null`

### `stats.gauges[]`
Rows in display order. Each entry: `{source, label, name, mean, min, max, unit, n, cv, percentiles}`, with `percentiles` as `{p5, p25, p50, p75, p95}`. For plain gauges these summarize every pooled sample: `n` is the sample count and `min`/`max` are absolute sample extremes (compare with `stats.variance.by_*[].min`/`max`, which are extremes of *per-key reduced values* — see the `reduction` field there). For the counter-derived rate rows (Network RX/TX rate, xGMI read/write rate) the population is one value per node: its counter delta, summed over its interfaces or cards, divided by the whole time the node reported. Nodes whose counter did not move are left out, and `n` counts the rest. So `mean` is the average over those nodes and `max` is the busiest node's whole-job average, not a peak sample; traffic that flowed for part of the job reads proportionally lower. Only metrics that were present in the data are emitted — absent metrics are simply omitted from the list.

**Units in the JSON are each metric's native unit** (`W`, `MHz`, `°C`, `%`, `cores`, `bytes`, `KiB`, `B/s`, `KiB/s`, `J`); labels are unit-free. The renderer is responsible for picking a sensible display unit per row (see "Unit selection" below).

### `stats.counters[]`
Each entry: `{source, label, name, total, unit}`. Same base-unit convention as gauges. Same emit-only-if-present rule. With GPU energy or power collected, the first row is GPU `Energy` (J): the rise of `rocm_energy_joules`, else the integral of `rocm_average_socket_power_watts` (`name` says which).

### `stats.hardware_counters`
`null` or `{rows: [...], flops: [...] | null, variance: {...}}`.

Each `rows[]` entry: `{counter, total, unit, active_rate, effective_rate, observed_span_seconds, monotonic, num_series}`; `unit` is `count`, or `KiB` for `FETCH_SIZE` and `WRITE_SIZE` (HBM read and written), and the rates are in `unit` per second. Counters are summed per GCD (`(instance, card)`) over the full job range using reset-aware `increase()` semantics, so `total` tolerates isolated spurious zero readings. `active_rate` = `total ÷ observed_span_seconds` (mean per-GCD span actually accumulating); `effective_rate` = `total ÷ job duration` (charges startup/activation idle). `monotonic` is `false` when a sustained downward step (counter reset or multiplexing) remained after despiking. Totals and FLOPS assume a **cumulative** counter. Time-multiplexed counters (more counters than hardware slots) produce bounded, rate-like series, so their totals do not apply. When a row has `monotonic: false`, or a `total`/FLOPS is implausible (e.g. FLOPS above the per-card peak under [GPU Architecture Handling](#gpu-architecture-handling)), render the figure with a note that a counter reset or multiplexing may affect it.

Each `flops[]` entry: `{precision, kind, total_flops, active_rate_flops_per_s, effective_rate_flops_per_s}` (or the whole `flops` is `null`). `active_rate_flops_per_s` divides by the mean per-GCD active span, `effective_rate_flops_per_s` by full wall time.

`variance` carries the **per-counter-name spatial variance** of per-GCD counter totals, with the same outer shape as `stats.kernels.variance`:

```jsonc
{
  "cv_threshold": <float>,
  "metric": "counter_total",     // the compared quantity = per-GCD cumulative counter delta
  "by_node":   [ ... ],          // key fields: {instance}
  "by_gpu_id": [ ... ],          // key fields: {card}
  "by_gpu":    [ ... ]           // key fields: {instance, card}
}
```

Each list entry has the same outer shape as a `stats.variance.by_*` entry (`source`/`label`/`name`/`unit`/`reduction`/`n`/`cv`/`min`/`max`/`all`|`percentiles`) **plus a `counter` field** holding the counter name; `source` is `"GPU"`, `label`/`name` are the counter name, `unit` is the counter's row unit, and `reduction` is `"total"`. The compared quantity is each GCD's **cumulative counter total** — a direct FLOPS-imbalance proxy, since FLOPS scale with the hardware-counter total, so a single straggler GCD surfaces here. All three lists are `[]` when nothing crossed `cv_threshold`.

### `stats.kernels`
`null` when the window holds no kernel-trace data: tracing was off or no kernel ran (for a direct window, see *Job-context flexibility*). The report then omits the Top kernels table and the folded kernel-dispatch-duration variance rows. Otherwise:

```jsonc
{
  "num_kernels": <int>,            // distinct kernels seen across the job
  "total_dispatches": <int>,       // summed over all kernels/GPUs
  "total_duration_ns": <float>,    // summed GPU time over all kernels (ns)
  "late_records": <int>,           // node-level count of records dropped as late (0 if none)
  "top": [                         // top TOP_KERNELS_LIMIT (10) by default, or all num_kernels kernels under --verbose; ranked by total_duration_ns desc
    { "kernel": "<full demangled name>", "total_duration_ns": <float>,
      "dispatches": <int>, "mean_duration_ns": <float> }
  ],
  "variance": {
    "cv_threshold": <float>,
    "metric": "mean_dispatch_duration_ns",   // the compared quantity = Δduration_ns / Δdispatch_count
    "by_node":   [ ... ],   // key fields: {instance}
    "by_gpu_id": [ ... ],   // key fields: {card}
    "by_gpu":    [ ... ]    // key fields: {instance, card}
  }
}
```

`kernel` names are full demangled C++ signatures, often hundreds of bytes long — keep full names in JSON, **truncate only at render time**. `total_duration_ns` and `mean_duration_ns` are native nanoseconds (the renderer converts). A kernel's share of total GPU time is `total_duration_ns / stats.kernels.total_duration_ns` (compute it at render time — there is no stored percentage field).

The three **spatial** variance lists (`by_node`/`by_gpu_id`/`by_gpu`) carry exactly the same outer shape as `stats.variance.by_*` entries (`source`/`label`/`name`/`unit`/`reduction`/`n`/`cv`/`min`/`max`/`all`|`percentiles`) **plus a `kernel` field** holding the full kernel name; `source` is `"GPU"`, `label` is `"Mean dispatch duration"`, `unit` is `"ns"`, and `reduction` is `"ratio"` (Δduration ÷ Δdispatches). The compared quantity is each kernel's **mean dispatch duration** (ns/dispatch); it is a counter ratio rather than a temporal mean, but the outer entry shape matches a gauge entry, so these fold directly into the matching gauge variance subsection. All three variance lists are `[]` when nothing crossed `cv_threshold`. Only the **top kernels** participate in variance (under `--verbose`, "top kernels" is the full kernel set, so variance is computed for every kernel).

### `stats.rccl`
Needs an `omnistat-inspect` newer than Omnistat 1.16, the release that added RCCL tracing. With an older `omnistat-inspect`, `stats` has no `rccl` key: omit the RCCL section and never say RCCL tracing was off; if `db info` lists `omnistat_rccl_*`, say the trace exists but this `omnistat-inspect` (`pip show omnistat`) does not summarize it. `null` when the window holds no RCCL-trace data (for a direct window, see *Job-context flexibility*); the report then omits the RCCL section entirely. Otherwise:

```jsonc
{
  "total_calls": <int>, "total_logical_bytes": <int>,
  "num_gpus_reporting": <int>,     // distinct (instance, card) pairs seen
  "late_records": <int>,           // node-level; records dropped as late (0 if none)
  "collectives": [                 // total_logical_bytes desc; bounded at 7 by the collector
    { "collective": "AllReduce", "calls": <int>, "total_logical_bytes": <int>,
      "mean_logical_bytes": <float>, "comm_sizes": ["8"] }   // communicator sizes seen
  ],
  "by_size_bucket": [ { "size_bucket": "4M", "calls": <int>, "total_logical_bytes": <int> } ],
  "by_datatype":    [ { "datatype": "bfloat16", "calls": <int>, "total_logical_bytes": <int> } ],
  "communicators": {               // null when no creation or init data was traced
    "created": <int>,              // creation calls summed over GCDs: an 8-rank communicator counts 8
    "by_nranks": [ { "nranks": "8", "created": <int> } ],
    "init_total_duration_ns": <float>,
    "mean_init_duration_ns": <float | null>   // null when created is 0
  },
  "variance": { "cv_threshold": <float>, "metric": "rccl",
                "by_node": [...], "by_gpu_id": [...], "by_gpu": [...] }
}
```

Four facts govern every RCCL number and must never be contradicted in prose:

- **Bytes are logical, not wire.** `total_logical_bytes` is element count × datatype size — what the application handed RCCL. On-wire volume depends on algorithm and topology (ring AllReduce moves ≈ 2(N−1)/N × logical per rank). **Never divide these by link bandwidth** or present them as achieved network throughput.
- **Unknown datatypes count but carry 0 bytes.** A `by_datatype` row labelled `dtypeN` is a datatype the collector could not size: its calls are counted but contribute nothing to byte totals, and land in the smallest bucket. When one is present, say byte totals are a lower bound.
- **All-to-all may be absent.** `ncclAllToAll`/`ncclAllToAllv` are not traced; grouped `Send`/`Recv` appear as independent calls. Never report "no all-to-all traffic".
- **`created` counts creation calls, init time is arrival skew.** Each GCD in a communicator records its own creation, and teardown is not traced, so `created` is neither a communicator count nor a live count. `init_*_duration_ns` is dominated by waiting for the last rank, so call it rank startup skew, not setup cost.

`by_size_bucket` arrives in **ascending size order** — preserve it; do not re-sort by label (`"16M"` sorts before `"4K"` as a string). In `variance`, `metric` is the block id `"rccl"`, **not** a metric name, because the block mixes two quantities: entries carry their own `name` (`collective_calls`, with an extra `collective` field; or `comm_init_total_duration_ns`), `label`, `unit` and `reduction` (`"total"`). `collective_calls` entries can appear on all three axes; `comm_init_total_duration_ns` appears only in `by_gpu`. Otherwise the entry shape matches `stats.variance.by_*`; see the folded RCCL table rule under Variance.

### `stats.variance`
Nested under `stats` (not a top-level key).
- `cv_threshold`, `verbose`
- `by_node`, `by_gpu_id`, `by_gpu`: flat lists of per-metric entries (empty list when nothing varied along that axis).

Every entry, in every section, carries the same outer shape:

```jsonc
{
  "source": "...", "label": "...", "name": "...", "unit": "...",
  "reduction": "temporal_mean" | "rate" | "ratio" | "total",
  "n": <int>, "cv": <float>,
  "min": {<key_fields>, "value": <float>},
  "max": {<key_fields>, "value": <float>},

  // exactly one of the following, based on n (both in --verbose):
  "all": {<key>: <value>, ...}                // when n <= 16
  "percentiles": {p5, p25, p50, p75, p95}     // when n > 16
}
```

- `reduction` names how each key's whole-job series was collapsed to the single scalar being compared (and thus what `min`/`max`/`all`/`percentiles` are extremes/values *of*):
  - `temporal_mean` — the time-average of the metric's samples (plain gauges, GPU variance).
  - `rate` — a node's Δtotal ÷ the whole time that node reported (normally the full job, not only while the counter moved), so traffic that flowed for part of the job reads proportionally lower. Network RX/TX and xGMI read/write rate rows, `by_node` only.
  - `ratio` — Δa ÷ Δb between two counters (kernel `mean_dispatch_duration_ns` = Δduration ÷ Δdispatches).
  - `total` — a single cumulative-counter delta (last − first, reset-aware) per key. Used by the counter spatial entries (every `COUNTER_LIST` metric: IO, network, vendor energy, xGMI) that now appear in `stats.variance`, grouped by `source` exactly like gauges. GPU-source counters (xGMI) additionally get `by_gpu`/`by_gpu_id` entries; non-GPU counters get only `by_node`. These render through the existing transposed `Min | Typical | Max` gauge tables with **no new section** — a `reduction: "total"` row may incidentally co-exist with a `reduction: "rate"` row for the same xGMI/network metric (different comparison basis, both CV-gated).
- `n` is the per-key population size (number of nodes / card slots / GPUs that contributed). For plain gauges it differs from `stats.gauges[].n` (per-sample there, per-key here); for `rate` entries both count nodes.
- `cv` is the **between-key** CV across the per-key reduced values. For plain gauges this is not `stats.gauges[].cv` (pooled per-sample); for `rate` entries the two are equal.
- `unit` is the metric's native base unit (same convention as `stats.gauges[].unit`); the renderer picks a display unit per entry without consulting the gauge row.
- `min`/`max` are the extremes across **per-key reduced values** (the reduction named by `reduction`), each with the owning key fields plus `value`. For plain gauges these are not sample extremes (those are `stats.gauges[].min`/`max`); for `rate` entries they equal the rate row's `stats.gauges[].min`/`max`.
- `percentiles` is `{p5, p25, p50, p75, p95}` over the same per-key-value population that `cv` is computed from. Identical key shape to `stats.gauges[].percentiles`.
- `all` is emitted when `n <= 16` (every key explicitly — at this size percentiles essentially collapse to min/max and the reader can scan every key). Slots/instances whose series are exactly 0 throughout the job (e.g. MI250X odd-card power) are filtered out and simply do not appear.

Key fields per section:
- `by_node`: `{"instance": ...}` (one per hostname).
- `by_gpu_id`: `{"card": ...}` (one per card slot; n ≤ 8 on MI250X → always carries `all`). Each slot's value is the mean of that card number over every node, so on a multi-node job it does not describe a single GPU.
- `by_gpu`: `{"instance": ..., "card": ...}` (one per individual GPU). `all`, when emitted, is a list of `{instance, card, value}` triples.

A metric appears in a section iff its **between-key CV** exceeds `cv_threshold`. An empty list, or a metric missing from one, means only that the CV stayed at or below the threshold; with n > 16 one or two deviant keys can stay under it, so never infer from a missing metric that every node or GPU matched. Group entries by `source` at render time to reproduce the gpu/vendor/host/network tables for `by_node` and `by_gpu`.

### `health.data_collection`
Nested under the top-level `health` key.
- `reporting_nodes`, `expected_nodes`
- `activation_stagger_seconds`, `deactivation_stagger_seconds`
- `reporting_duration_per_node_seconds`: `{mean, min, max}` (or `null` if no data)
- `nodes_with_gaps`, `total_gaps`: a gap is a spacing over three times the sampling interval (at least 1 s) or the nodes' median spacing, whichever is longer.

### `health.health`
Nested under the top-level `health` key (i.e. `health.health.indicators`). This block carries **raw numeric indicators only** — there is **no** `status` field and **no** per-finding `severity`. The renderer derives both (see "Deriving health severity" below).

`indicators[]` — a flat list; each entry has a `category` plus category-specific numeric fields. Only "worth noticing" entries are emitted (e.g. thermal only when a GPU reached ≥ 90 °C, push_trend only when the increase exceeds 25 %), so an empty list means "nothing flagged".

| `category` | Fields | Emitted when |
|------------|--------|--------------|
| `ras` | `name`, `instance`, `card`, `delta` (int) | a `rocm_ras_*` counter increased over the job (`delta > 0`); one entry per series |
| `thermal` | `instance`, `card`, `max` (°C) | a GPU's max `rocm_temperature_celsius` ≥ 90 °C |
| `push_exceeded` | `push_interval`, `nodes_exceeded`, `worst_instance`, `worst_max_push` | any node's push duration exceeded the configured push interval |
| `push_trend` | `first_half_mean`, `second_half_mean` | mean push duration grew > 25 % from the first half of the run to the second |

### `query_stats` (envelope)
- `total_queries`, `total_query_time_seconds`, `elapsed_seconds`.

The "Database" value for Report Metadata comes from the envelope `data_source` (`url` for TSDB, `dir` for CSV), not from this block.

## Report Rendering

Read `$SCRATCH/report.json` once and produce a single markdown report at `$SCRATCH/report-JOBID.md`. The report has the fixed section structure below — each section maps to direct field lookups.

### Sections (in order)

1. **Info** — from `overview`
2. **Metrics Stats** — combined gauge table → counter totals → hardware counters → top kernels → RCCL (from `stats`; top kernels only when `stats.kernels` is non-null, RCCL only when `stats.rccl` is non-null). Hardware counters, top kernels and RCCL are rendered as peer tables within this section (no `####` subsection headings). For RCCL render the `collectives` table plus a one-line total, then, as bullets, whichever of the four RCCL facts in the `stats.rccl` section above apply to this job; include `by_size_bucket`/`by_datatype` only in verbose mode or when they carry a finding (a `dtypeN` datatype, or traffic concentrated in small buckets).
3. **Variance** — node-level → GPU-ID-level → GPU-level subsections, each combining gauge variance with the matching axes of kernel mean-dispatch-duration variance and RCCL variance (from `stats.variance`, `stats.kernels.variance` and `stats.rccl.variance`)
4. **Data Collection Quality and Hardware Health** — `health.data_collection` table + derived `health.health.indicators` findings (single combined section)
5. **Report Metadata** — from the envelope `data_source` and `query_stats`

### Info

Render the overview table. For the GPU architecture row, derive a display name from each element of `gpu_type` using the rules in "GPU Architecture Handling" below — show the deduplicated, sorted list of architecture names (e.g. `MI250X`), not the raw type strings. Include `driver_version`. Omit `vbios_version` when the list has exactly one element; include it only when multiple distinct versions are present. If `annotations` is non-empty, summarise them. If `figure_of_merit` is non-null, render a small FOM table. When the data was read at a step coarser than collection (a TSDB job over 90,000 sampling intervals, or a coarser `--interval`; see Useful flags), name that step and the collection interval: after `--interval`, `sampling_interval` shows the step, and `job JOBID info` without `--interval` gives the collection interval.

### Metrics Stats

**Combined gauge table** — one row per entry in `stats.gauges[]`, columns `Source | Metric | Mean | Max`. Use the `label` from each entry and pick a display unit per "Unit selection" below; append the unit to the metric name (e.g. `Memory available (GiB)`, `RX rate (GB/s)`). Do **not** add `Min`, `n`, or percentile columns to this default table — those fields are available in the JSON and feed the annotation rules below when they carry signal. For the rate rows (Network RX/TX, xGMI read/write), Mean and Max are per-node whole-job averages; add one table note saying so, and in Distribution notes describe these rows by node (e.g. "one node averaged far more than the others"), never as spikes or peaks.

**Counter totals table** — one row per entry in `stats.counters[]`, columns `Source | Metric | Total`. Same unit-selection rules.

Network figures (gauges, counters and `by_node`) add up every interface a node reports, of every `device_class`, and have no per-interface or over-time breakdown. When the user asks which interface carried the traffic, when, or how fast while it flowed, write `omnistat-inspect ... job <ID> timeseries --metric omnistat_network_tx_bytes --node <host> > $SCRATCH/net_tx_<host>.json` (and `omnistat_network_rx_bytes`): one `series` entry per `interface` and `device_class`, with `timestamps` and cumulative byte `values` (strings, as in the Prometheus API: convert with `float()`); the rate is the difference between consecutive samples divided by their spacing.

#### Gauge distribution annotations (optional, agent discretion)

After the gauge table, the agent MAY add a short **bullet list** under a `**Distribution notes.**` header, calling out gauge rows whose distribution shape isn't captured by Mean and Max alone. One bullet per metric (or per cluster of metrics that share the same shape). Stay silent if nothing triggers.

Each bullet is **one short sentence**, ideally under 15 words. Group related metrics in a single bullet when they share a shape (e.g. "GPU Power, Total power, and CPU power all have long lower tails"). Do not write multi-clause sentences with three different observations.

The triggers are evaluated against the entry's `percentiles` and `mean / min / max`, with `range = max − min` (skip if 0). Use the trigger to decide whether to comment — **do not quote percentile values, the rule name, or symbols like p25 / p95 in the prose**. Describe the shape in plain language. The percentiles carry no timing, so do not say when or why (startup, teardown, idle stretches, ramp-up).

- **Saturated / pinned** — `(p95 − p25) < 0.01 × range`. Phrasing: *"Frequency sits at the boost clock most of the time; a minority of lower readings pulls the mean down."* **Do not** write this bullet for GPU Utilization: near-0/near-100 utilization is the expected norm, so "utilization is bimodal/pinned" is not a useful observation on its own. Only comment on utilization shape if it is genuinely surprising for the job (e.g. most readings in a steady mid-range band, or most readings near 0) — and then describe that shape, not that it is bimodal.
- **Wide outer tail (upper or lower)** — `(max − p95) > (p95 − p5)` or `(p5 − min) > (p95 − p5)`. Phrasing: *"Memory power: most readings are 81–94 W, with a few up to 129 W."*
- **Skewed** — `|mean − p50| > 0.1 × (p95 − p5)`. Phrasing: *"GPU Power, Total power, CPU power: a long lower tail pulls the mean below the typical reading."*

Numbers in bullets come from `mean`, `min`, `max`, or are described informally as "typical" / "most of the time" — the reader never sees percentile syntax. Aim for ≤4 bullets total; collapse same-shape metrics into one bullet rather than enumerating each.

**Hardware counters table** (if `stats.hardware_counters` is non-null) — columns `Counter | Total` from `rows[]`. Convert a `KiB` row's `total` per the `KiB` row of Unit Selection (a rate per the `KiB/s` row), never labelling the raw figure as bytes. If `flops[]` is non-null, follow with a FLOPS line per precision showing **both** rates from each entry: `active_rate_flops_per_s` ("active", compute speed while accumulating) and `effective_rate_flops_per_s` ("effective", over full wall time including startup idle) alongside `total_flops`. When any contributing row has `monotonic == false`, append a note that a downward step (counter reset or multiplexing) was detected: for a reset the figures are increase-summed across the break, and for a multiplexed counter they are not a total (see the `stats.hardware_counters` schema note).

xGMI read/write appears as additional rows in the combined gauge table (rates) and counter totals table (totals) when present — no separate section.

**Top kernels** (if `stats.kernels` is non-null) — rendered as a peer table within Metrics Stats, at the **same level as the hardware counters table** (a bold lead-in, not a `####` subsection heading). Omit entirely when `stats.kernels` is null.

Lead with one summary line from the top-level fields: distinct kernels (`num_kernels`), total dispatches (`total_dispatches`), and — **only when `late_records > 0`** — call out the late-record count. Then a table, one row per entry in `stats.kernels.top`:

| Kernel | Total time | Dispatches | Mean | % time |
|--------|-----------:|-----------:|-----:|-------:|

- **Kernel** — shorten the full `kernel` name to about 60 chars, keeping the part that tells the rows apart: when names share a long wrapper prefix (e.g. Kokkos `void Kokkos::Impl::hip_parallel_launch_…<Kokkos::Impl::Parallel…<`), drop the shared part and keep the functor or function name. Mark each cut with `…`; keep it inline-code formatted.
- **Total time** — convert `total_duration_ns` to s / ms (pick a readable unit per the Unit Selection philosophy: ns → µs ÷ 1e3 → ms ÷ 1e6 → s ÷ 1e9).
- **Dispatches** — `dispatches`.
- **Mean** — convert `mean_duration_ns` to µs / ms.
- **% time** — `total_duration_ns / stats.kernels.total_duration_ns × 100`, one decimal.

Render **one row per entry in `stats.kernels.top`**. By default that is the top 10 by total GPU time; under `--verbose` the array holds **all `num_kernels` kernels**, so the verbose report lists every kernel (still ranked by total time descending).

Stay factual — do not label any kernel "slow", "hot", or a "straggler".

### Variance

A dedicated top-level section with three fixed subsections — Node-level, GPU-ID, GPU-level. Each subsection **combines gauge variance** (`stats.variance.by_*`, which now also carries counter `reduction: "total"` entries grouped by `source`) **with the matching axis of kernel mean-dispatch-duration variance** (`stats.kernels.variance.by_*`) **and hardware-counter-total variance** (`stats.hardware_counters.variance.by_*`) **and RCCL variance** (`stats.rccl.variance.by_*`); there is no standalone "Kernel variance", "Hardware counter" or "RCCL" subsection. Rendering rules below apply uniformly per section, gated only by `n`:

- **Small section (`n ≤ 16`, entry carries `all`)** — render every key in a table. Today's `by_gpu_id` pattern.
- **Large section (`n > 16`, entry carries `percentiles`)** — render a table **transposed so each metric is a row**, with columns `Min | Typical | Max` (`min.value`, the entry's `p50`, `max.value`, with units, no other annotations). The outer percentiles (`p5`, `p25`, `p75`, `p95`), `cv`, and `n` are available in the JSON and feed the optional annotations below; they do not appear in the table.

The `Min`/`Typical`/`Max` columns are extremes/median of each metric's **per-key reduced value**, where the reduction is given by the entry's `reduction` field. Because a single table groups entries that share a `reduction`, no per-cell caption is needed; instead, when a subsection mixes reductions (e.g. gauge `temporal_mean`/`rate` rows alongside the folded kernel `ratio` table), the **reduction is implied by the table's lead-in** — the gauge tables are temporal-mean/rate values and the `**Kernel mean dispatch duration**` table is a counter ratio. Do not surface the literal `reduction` enum value in the rendered report.

A small section emerges naturally in `by_gpu_id` (n ≤ 8 on MI250X), and also in `by_node`/`by_gpu` on small-cluster jobs (1–16 nodes).

**Do not write an intro paragraph for the Variance section.** Go straight from the `## Variance` heading to the first subsection heading. The column names (`Min`, `Typical`, `Max`) and the subsection headers (`Node-level variance (3 of 14 gauges varied)`) carry the necessary context; an explanatory paragraph that defines them is redundant for the intended reader.

**Folded kernel-variance table (shared rule for every subsection).** When the kernel-variance list for a subsection's axis is non-empty (`stats.kernels.variance.by_node` for Node-level, `by_gpu_id` for GPU-ID, `by_gpu` for GPU-level), append a kernel table **after** that subsection's gauge content, under a `**Kernel mean dispatch duration**` bold lead-in (no extra heading). The compared quantity is each kernel's mean dispatch duration (ns/dispatch, `reduction: ratio`). Render it **transposed** — one row per kernel, columns `Min | Typical | Max` (`min.value`; `p50` for large-n or the median of `all` for small-n; `max.value`). Convert ns → µs/ms per Unit Selection, shorten kernel names as in the Top kernels table, and add no `cv`/`n`/spread columns. Factual tone only — never call a kernel slow or a straggler.

**Folded hardware-counter-totals table (shared rule for every subsection).** When the hardware-counter-variance list for a subsection's axis is non-empty (`stats.hardware_counters.variance.by_node` for Node-level, `by_gpu_id` for GPU-ID, `by_gpu` for GPU-level), append a counter table **after** that subsection's gauge (and kernel) content, under a `**Hardware counter totals**` bold lead-in (no extra heading). The compared quantity is each GCD's cumulative counter total (`reduction: total`), a FLOPS-imbalance proxy. Render it **transposed** — one row per counter (`entry.counter`), columns `Min | Typical | Max` (`min.value`; `p50` for large-n or the median of `all` for small-n; `max.value`). Convert `KiB` entries (`FETCH_SIZE`/`WRITE_SIZE`) per Unit Selection and give counts an `M`/`G` suffix; add no `cv`/`n`/spread columns. Factual tone only — never call a GCD a straggler.

**Folded RCCL table (shared rule for every subsection).** When `stats.rccl` is non-null and its variance list for the subsection's axis is non-empty, append it **last**, under a `**RCCL**` bold lead-in (no extra heading). Render it **transposed** — one row per entry, labelled `<collective> calls` for `collective_calls` entries and `Communicator init wait` for the init entry, columns `Min | Typical | Max` (same sources as the folded kernel table). Call counts are dimensionless; convert init wait ns → s per Unit Selection. Init wait only appears at GPU level. Add no `cv`/`n`/spread columns.

#### Node-level variance
If `stats.variance.by_node`, `stats.kernels.variance.by_node`, `stats.hardware_counters.variance.by_node`, **and** `stats.rccl.variance.by_node` are all empty (`[]`), write: **"No node-level metric varied above the CV threshold."** Otherwise render whichever parts have signal: the gauge table(s) below when `stats.variance.by_node` is non-empty, then the folded `**Kernel mean dispatch duration**` table (shared rule above) when `stats.kernels.variance.by_node` is non-empty, then the folded `**Hardware counter totals**` table when `stats.hardware_counters.variance.by_node` is non-empty, then the folded `**RCCL**` table when `stats.rccl.variance.by_node` is non-empty.

For the gauge content, group entries by their `source` field (e.g. `GPU`, `Vendor`, `Host`, `Network`).

For the large-n case (most jobs), render one table per source group, **transposed** so each metric is a row and the columns are pure numeric:

| Metric            | Min | Typical | Max |
|-------------------|----:|--------:|----:|
| `<entry.label>`   | `<min.value>` | `<p50>` | `<max.value>` |
| ...               | ... | ...     | ... |

All three value columns are pure numbers in the row's display unit (no parentheticals, no node identifiers — those move to the consolidated "Notable nodes / GPUs" paragraph at the end of the Variance section). Do **not** add a `spread`, `cv`, `n`, or `p5 / p50 / p95` row, and do **not** name nodes in cells — the population, dispersion, and outlier identities live in the JSON and (for outliers) in the consolidated paragraph below.

For the small-n case (`n ≤ 16`), keep the existing per-key table (one row per key, one column per entry) — that's the GPU-ID pattern below. No transposition needed because there's no key-vs-key cross-comparison to lose.

#### GPU-ID variance
If `stats.variance.by_gpu_id`, `stats.kernels.variance.by_gpu_id`, `stats.hardware_counters.variance.by_gpu_id`, **and** `stats.rccl.variance.by_gpu_id` are all empty (`[]`), write: **"No card-slot metric varied above the CV threshold."** Otherwise render the gauge per-card table below when `stats.variance.by_gpu_id` is non-empty, then the folded `**Kernel mean dispatch duration**` table when `stats.kernels.variance.by_gpu_id` is non-empty, then the folded `**Hardware counter totals**` table when `stats.hardware_counters.variance.by_gpu_id` is non-empty, then the folded `**RCCL**` table when `stats.rccl.variance.by_gpu_id` is non-empty.

For the gauge content (small-n unless the GPUs are partitioned: a node with more than 16 card slots, such as MI355X in QPX or CPX mode, gets `percentiles` instead of `all`, so render it like a large-n section), render a single per-card table — one row per card present in any entry's `all`, one column per entry (column header = `entry.label`). Each cell shows the slot's mean (the value from `all[card]`). Slots absent from an entry's `all` (e.g. MI250X odd cards filtered out of Power) render as a dash. Pick display units per the Unit Selection rules. On a multi-node job a slot's value averages that card over every node, so never quote it as one GPU's; name individual GPUs only from `by_gpu`.

**Folded tables here follow the shared folded-table rules exactly** (one row per kernel for `**Kernel mean dispatch duration**`, one row per counter for `**Hardware counter totals**`, one row per entry for `**RCCL**`, all with `Min | Typical | Max` columns where `Typical` is the median of the entry's `all` across card slots). Only the gauge table above is per-card. Do **not** transpose the folded tables into a per-card layout — i.e. never emit `Card 0 … Card 7` (or any per-slot) columns in the folded kernel/counter tables; the per-slot values collapse into the `Min | Typical | Max` columns.

Do not write an intro paragraph above the table — the section header and table column carry the metric name, and the table itself shows the per-slot values. After the table, write at most one short line of context that adds something the table cannot show, but only when it is backed by the architecture notes under GPU Architecture Handling (e.g. a note that MI250X odd cards are filtered out of Power because the even card reports the power of both GCDs). Do not assert causal mechanisms that those notes do not document. Skip the line if there's nothing architecture-specific and documented to say.

#### GPU variance
If `stats.variance.by_gpu`, `stats.kernels.variance.by_gpu`, `stats.hardware_counters.variance.by_gpu`, **and** `stats.rccl.variance.by_gpu` are all empty (`[]`), write: **"No GPU-level metric varied above the CV threshold."** Otherwise render the gauge table(s) below when `stats.variance.by_gpu` is non-empty, then the folded `**Kernel mean dispatch duration**` table when `stats.kernels.variance.by_gpu` is non-empty, then the folded `**Hardware counter totals**` table when `stats.hardware_counters.variance.by_gpu` is non-empty, then the folded `**RCCL**` table when `stats.rccl.variance.by_gpu` is non-empty.

For the gauge content, group entries by `source`. Large-n (typical): one table per source group, **transposed so each metric is a row**, with columns `Min | Typical | Max` (`min.value`, `p50`, `max.value`) — same shape as Node-level, no `cv`/`n`/spread row. Small-n (`n ≤ 16`, rare): full per-GPU table from `all`.

#### Notable nodes / GPUs (consolidated outlier callout)

After **all** the variance subsections (Node-level, GPU-ID, Per-GPU) have been rendered, append a single combined paragraph titled **"Notable nodes / GPUs"** that lists each outlier key once with all the metrics it triggered on. This is the one place node / GPU identifiers appear in the entire Variance section — the tables stay purely numeric.

Outlier detection (same rule as before, applied per-entry per-axis):

- **Upper outlier** — `max.value > p75 + 1.5 × IQR` (with `IQR = p75 − p25`).
- **Lower outlier** — `min.value < p25 − 1.5 × IQR`.

For each axis (`by_node`, `by_gpu`) iterate entries; for each entry that fires either trigger, attribute the outlier to the identified key (`min.instance` or `max.instance`, plus `card` for `by_gpu`). Aggregate across entries and axes by key, so a single node that's a lower outlier on four different metrics appears once with its four metrics enumerated. For n > 16 an entry names only its `min` and `max` keys, so never call a named key the only outlier. When the user asks which nodes or GPUs stood out, also run `omnistat-inspect ... job JOBID report --verbose --cv-threshold 0.02 > $SCRATCH/report-verbose.json` (same `--cache-dir`) and apply the same bounds to every key in each entry's `all`; keep rendering the default tables, not the verbose per-key ones.

Rendering rules for the paragraph:

- Order keys by **trigger count, descending** — the host that fires the most outliers leads. Ties broken alphabetically by key.
- For each key, one bullet (or one sentence) listing the metrics it triggered on, with direction in parens (`low` / `high`).
- When a key also appears in a `health.health.indicators[]` entry (e.g. it is a `push_exceeded` `worst_instance` or a `thermal`/`ras` `instance`), append a brief tie-in (e.g. *"; also the node with the longest push duration"*).
- When a key appears on both `by_node` and `by_gpu`, surface it as a single line. A node's value for a GPU metric combines all its GPUs, so one GPU can move it: when the node's other GPUs are typical on that metric, name the outlying GPU or GPUs and say they move the node's value, rather than calling the node low or high ("`frontier04313` — low on Total power and Accelerator power (node); card 2 low on GPU Power, enough to lower the node's mean; also the node with the longest push duration.").
- If no outliers fired anywhere in the Variance section, omit the paragraph entirely. Do **not** write "no outliers detected."

The paragraph header is **bold "Notable nodes / GPUs."** (no `###`); it sits at the bottom of the Variance section after the last subsection's "No … varied above the CV threshold" sentence (if present).

Skew, kurtosis, the literal percentile vocabulary, Tukey/IQR rule names, and the bounds themselves never appear in the rendered report — they're tools the agent uses to gate, not language for the reader.

### Data Collection Quality and Hardware Health

Render `health.data_collection` as a single table (reporting/expected nodes, activation/deactivation stagger, reporting duration, nodes with gaps, total gaps). Immediately after (no section break), render `**Overall status: <derived status>**` followed by a findings table with columns `Check | Severity | Details`, one row per entry in `health.health.indicators[]`.

#### Deriving health severity

The JSON carries **raw indicators with no severity or status** — you assign both at render time. For each indicator, map to a severity and write the `Details` prose from its numeric fields:

| `category` | Severity heuristic | Details prose (weave in the numbers) |
|------------|--------------------|--------------------------------------|
| `ras` | `delta > 0` on any `rocm_ras_uncorrectable_*` → **critical**; `delta > 1000` on a correctable counter → **warning**; else **info** | "`<name>` rose by `<delta>` on `<instance>`:card`<card>`." |
| `thermal` | `max ≥ 100` → **critical** (throttling range); `90 ≤ max < 100` → **warning** | "`<instance>`:card`<card>` reached `<max>` °C." |
| `push_exceeded` | `nodes_exceeded ≥ 0.5 × expected_nodes` **or** `worst_max_push ≥ 5 × push_interval` → **critical**; else **warning** | "`<nodes_exceeded>` nodes exceeded the `<push_interval>` s push interval; worst `<worst_instance>` at `<worst_max_push>` s." |
| `push_trend` | `ratio = second_half_mean / first_half_mean`; `ratio ≥ 2` → **critical**; `1.25 ≤ ratio < 2` → **warning** | "Mean push duration rose from `<first_half_mean>` s to `<second_half_mean>` s (≈`<ratio>`×)." |

**Overall status** = the worst severity across all rendered rows, ordered `ok < info < warning < critical`. If `indicators[]` is empty, the status is **ok** and you write a single line (e.g. "No hardware-health indicators were flagged.") instead of a findings table. That line does not show which checks had data. On a TSDB, always run `omnistat-inspect --tsdb-url $TSDB_URL db info` and name the checks that had no data, in this section and in any health statement in the reply: with no `rocm_ras_*` metrics, "RAS counters were not collected"; with no `omnistat_perf_push_background_seconds` (runs too short for periodic pushes have none), "push timings were not recorded". In CSV mode, say that the RAS and push-health checks could not run and that there is no HBM temperature, because the export does not carry that data. When the user wants RAS next time, name `enable_ras_ecc = True` (every shipped config sets it `False`; see omnistat-job-monitoring) and, since no CSV export carries RAS, keeping the database.

Do not surface an indicator's raw JSON field names as table columns — fold them into the `Details` sentence. The severity and overall status are the whole judgement: do not add what an indicator may cause or what to do with the GPU or node.

### Report Metadata

From the envelope `data_source` and `query_stats`:

| Field | Value |
|-------|-------|
| **Database** | `data_source.url` (TSDB) or `data_source.dir` (CSV) |
| **Total queries** | `query_stats.total_queries` |
| **Total query time** | `query_stats.total_query_time_seconds` s |
| **Report generated** | `generated_at` (or today's date) |

## Unit Selection

The JSON carries values in base/SI units. The renderer picks a sensible display unit per row, balancing precision (~3–4 significant digits) and familiarity. Apply the same conversion to a row's `mean`, `max`, and `total` and to the corresponding variance entries.

Each row keeps the source metric's native unit (no upscaling to a common base) — bytes stays `bytes`, kilobytes stays `KiB`, etc. The renderer only converts *upward* from there.

| `unit` field | Conversions (divide by) |
|--------------|-------------------------|
| `bytes` | KiB ÷ 1024, MiB ÷ 1024², GiB ÷ 1024³, TiB ÷ 1024⁴, PiB ÷ 1024⁵ |
| `KiB` | MiB ÷ 1024, GiB ÷ 1024², TiB ÷ 1024³, PiB ÷ 1024⁴ |
| `B/s` | KB/s ÷ 1e3, MB/s ÷ 1e6, GB/s ÷ 1e9 (decimal prefixes are conventional for throughput) |
| `KiB/s` | MiB/s ÷ 1024, GiB/s ÷ 1024², TiB/s ÷ 1024³ (use binary prefixes since the base is binary) |
| `J` | Wh ÷ 3,600, kWh ÷ 3,600,000, MWh ÷ 3,600,000,000 |
| `W`, `MHz`, `°C`, `%`, `cores` | no conversion |

Pick the largest unit that yields a value ≥ 1 (with sensible rounding). For a gauge row, choose the unit using `max` so all rows in the table share scale; for counter rows, use `total`.

Examples of typical choices on this kind of job:

- Memory available (`bytes`, max ≈ 4.5e11) → **GiB**
- Network RX rate (`B/s`, max ≈ 1e8) → **MB/s** (or GB/s if larger)
- Network RX total (`bytes`, total ≈ 1e13) → **TiB**
- Disk write (`bytes`, total ≈ 1.4e9) → **GiB**
- Disk read (`bytes`, total = 0) → render as `0 bytes`
- Vendor total energy (`J`, total ≈ 2e8) → **kWh**
- xGMI Read rate (`KiB/s`, max ≈ 1e6) → **GiB/s** on MI250X-class workloads
- xGMI Read total (`KiB`, total ≈ 1e9) → **TiB**

For variance tables, use the **same display unit** chosen for the corresponding gauge/counter row so the numbers are directly comparable.

## GPU Architecture Handling

Map `overview.gpu_type` to a canonical architecture name using these substring rules (apply to each string when `gpu_type` is a list):

| Match (substring) | Architecture name |
|---|---|
| `MI250` or `MI200 (MCM)` | `MI250X` |
| `MI300` | `MI300X` |
| `MI355` | `MI355X` |

(`MI200 (MCM)` is used instead of bare `MI200` to avoid false-matching MI210 type strings, which also contain `MI200`.)

FLOPS arrive computed in `stats.hardware_counters.flops`. To judge whether a figure is plausible, compare its per-card rate (`active_rate_flops_per_s` ÷ the `num_series` of that precision's counters in `rows[]`, since `flops[]` sums over the cards that sampled them) with the theoretical peak per card (an Omnistat card is one GCD on MI250X and one OAM on MI300X and MI355X; dense, no sparsity):

| Architecture | FP64 vector / matrix | FP32 vector / matrix | FP16, BF16 matrix | FP8 matrix | HBM bandwidth |
|---|---|---|---|---|---|
| MI250X (per GCD) | 24.0 / 47.9 TF/s | 24.0 / 47.9 TF/s | 191.5 TF/s | — | 1.6 TB/s |
| MI300X (per OAM) | 81.7 / 163.4 TF/s | 163.4 / 163.4 TF/s | 1307.4 TF/s | 2614.9 TF/s | 5.3 TB/s |
| MI355X (per OAM) | 78.6 / 78.6 TF/s | 157.3 / 157.3 TF/s | 2516.6 TF/s | 5033.2 TF/s | 8.0 TB/s |

Architecture-specific rendering notes:

- **MI250X** — odd cards report 0 W and the even card of each package reports the power of both GCDs; `omnistat-inspect` already filters all-zero odd-card series, so Power appears with `n=256` rather than `512` in `by_gpu`. Render `GPU Power (W)` rows as-is without a "(even cards only)" qualifier. Each such value is one package's power (two GCDs), so in prose, including the reply to the user, give it per package, never per GCD.
- **MI300X** — no power-reporting quirk; each OAM is a single card, so Power `by_gpu` series count matches the full GPU count. `flops[]` has no FP8 entry; the `SQ_INSTS_VALU_MFMA_MOPS_F8` row in `rows[]` is matrix work that `flops[]` does not include.
- **MI355X** — no power-reporting quirk; each OAM is a single card, so Power `by_gpu` series count matches the full GPU count. `flops[]` has no FP8 or FP6/FP4 entries; the `SQ_INSTS_VALU_MFMA_MOPS_F8` and `_F6F4` rows in `rows[]` are matrix work that `flops[]` does not include.

## Verbose-Mode Rendering Rule

In `--verbose` mode every entry carries `all` in addition to whatever it would carry by default (`percentiles` for large-n entries; `all` is already the default for small-n). For large-n verbose runs:
- `by_node`: append a full per-node table per source group.
- `by_gpu`: append a full per-GPU table per metric.
- `by_gpu_id`: no change (already shows `all` in default mode).

Verbose mode also expands `stats.kernels.top` from the top 10 to **all `num_kernels` kernels**. The Top kernels table therefore lists every kernel (still ranked by total GPU time) in a verbose report, instead of just the top 10.

## Tone and Style Rules

- **The reply follows these rules too**, apart from what the user asked beyond the report (collection advice from omnistat-job-monitoring, the VictoriaMetrics URL and status). When you summarize the report, add no causes ("likely rank 0", "idle at the run's edges", "uneven work"), consequences ("can corrupt results"), verdicts beyond the derived health status and the Notable nodes / GPUs paragraph ("nothing concerning", "not hardware trouble", "everything else was uniform") or actions on the hardware (inspect, drain, replace). If the user wants the why, offer omnistat-job-analysis.
- **Factual and descriptive** — present numbers, do not interpret them or draw conclusions about performance.
- **Architecture-specific behaviors are facts, not anomalies** — note them matter-of-factly.
- **Health findings** — derive severity at render time per the "Deriving health severity" table; the JSON carries raw indicators only.
- **Human-readable units** — the JSON carries base units; the renderer converts (kWh, GiB/TiB, GB/s, etc.) per the Unit Selection rules above.
- **Markdown tables** for multi-value statistics — keep them scannable.
- **One combined gauge table** — all Mean/Max gauges in a single table with a Source column.
- **Variance is its own section** — never embed variability tables in Metrics Stats.
- **No recommendations, root cause analysis, or hypothesis testing in the report card.** Next-run collection advice comes from omnistat-job-monitoring, diagnosis from omnistat-job-analysis.

## Conciseness Rules

- **No table preamble that restates the overview.**
- **Minimize table notes** — only include notes for non-obvious things.
- **Uniformity notes in Variance** — single sentence when nothing to report. Do not render `cv`, `n`, or percentile values in the variance tables or the gauge table; they are gating tools only.
- **GPU table: omit MCLK, CU occupancy.**
- **Host metrics: CPU busy cores and memory only** — omit load average.
- **Data collection quality: omit gap percentiles and onset range.**
