# omnistat-inspect reference

Mechanics of the `omnistat-inspect` CLI used throughout the analysis workflow: how a job's window and sampling interval are resolved and cached, what CSV mode can and cannot provide, which query step each subcommand uses, and query recipes.

**Contents:** Job-context flexibility · CSV Mode · Step Selection · Annotation queries · Time series and ad-hoc queries · Query Patterns

## Job-context flexibility

Every `omnistat-inspect job JOBID` invocation resolves the job's time window in one of two ways:

- **Discovery (default):** omits `--start`/`--end`; the tool scans the database (on a TSDB, the last 365 days) to discover the job's time range and topology; for an older job, use a direct window. Add `--cache-dir DIR` to persist the discovery snapshot and per-section results so repeat calls are cheap (no re-scan, no re-query).
- **Direct window:** pass both `--start ISO8601` and `--end ISO8601` (optionally `--interval SECONDS`) to skip discovery entirely and analyze an exact window — useful for zooming into a single phase or iteration you found earlier. Take whole-job kernel and RCCL totals from discovery: with data from collectors up to Omnistat 1.16 (`omnistat_version` of a discovery run), a direct window's totals can come out low, `null` or at 0 calls, even over the whole job, so treat a phase's as lower bounds.

```bash
# Discovery + cache (cheap repeat calls)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID report

# Direct window (no discovery scan)
omnistat-inspect --tsdb-url $TSDB_URL job JOBID \
  --start 2026-01-01T12:00:00+00:00 --end 2026-01-01T12:10:00+00:00 report
```

### Cache-dir reuse for late-pipeline `query` / `timeseries`

The `query` and `timeseries` subcommands are typically run late in the analysis,
well after discovery. **Always pass the same `--cache-dir` you used for the
initial `report`/`info` call** so they rehydrate the cached discovery
snapshot instead of re-scanning:

```bash
# Early: discovery runs once and is cached (time range + sampling interval)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID info

# Later: query/timeseries reuse the snapshot — no re-scan, correct default step
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID \
  query --promql 'avg(rocm_utilization_percentage * on (instance) group_left() (max by (instance) (rmsjob_info{$job,$jobstep})))'
```

Because the rehydrated snapshot restores the discovered **sampling interval**,
the default query step is the sampling interval (`max(sampling_interval, 1s)`) —
full resolution unless sampling is sub-second, where `query --step` is needed, or
the job is longer than 90,000 intervals (Step Selection). Notes:

- **Do not** reach for `--start`/`--end` just to "scope to the discovered
  window" — passing them *skips* discovery, so the sampling interval is not
  known and the default step is **1 s** unless you also add `--interval`.
  Use `--start`/`--end` only when you genuinely want a narrower sub-window, and
  pair them with `--interval` to keep the step correct.
- For a deliberately coarser step on a single `query` (e.g. an overview of a
  long job), pass `--step SECONDS` directly; it overrides the default for that
  call only. (`timeseries` has no `--step`; control its resolution with
  `--interval`.)

## CSV Mode

Use CSV mode when you have CSV exports from `omnistat-query --export` and no running TSDB. All subcommands except `job query` work in CSV mode — CSV mode uses whatever metrics were exported, so if a metric wasn't included in the export, it won't be available for analysis.

```bash
# 1. Create a cache directory for this analysis session
SCRATCH=$(mktemp -d /tmp/omnistat-inspect-XXXXXX)
echo "Cache directory: $SCRATCH/cache"

# 2. Set the CSV directory path
CSV_DIR="/path/to/csv/exports"

# 3. Discover available data
omnistat-inspect --csv-dir $CSV_DIR --cache-dir $SCRATCH/cache db info

# 4. Run analysis (same subcommands as TSDB mode)
omnistat-inspect --csv-dir $CSV_DIR --cache-dir $SCRATCH/cache job JOBID info
omnistat-inspect --csv-dir $CSV_DIR --cache-dir $SCRATCH/cache job JOBID stats
omnistat-inspect --csv-dir $CSV_DIR --cache-dir $SCRATCH/cache job JOBID health
```

**Note:** The `job query` subcommand (arbitrary PromQL) is not available in CSV mode — it requires a TSDB backend.

CSV mode parses the export on the first call and caches the parsed series for later calls: in `--cache-dir` when given, otherwise as `.omnistat-cache.pkl` inside the CSV directory (if that directory is read-only, a warning is printed and every call parses again). Pass the same `--cache-dir` on every call, including `db info`, so nothing is written into the export directory. Results cached there are not refreshed when the CSV files change, so use a new cache directory after re-exporting into the same CSV directory.

An export holds a subset of the database, so some sections come back empty or `null` because their data was not exported. Report those as not available, never as clean:
- **One job per export.** CSV mode analyzes the whole export as the requested job, without filtering by job ID, so export each job to its own directory. `db info` lists jobs only when the export includes `rmsjob_info`, which it usually does not.
- **Included:** GPU utilization, memory used, temperature, clocks and power; host, network, vendor power and figure-of-merit data; and xGMI, hardware-counter and kernel-trace data when collected. A `--start`/`--end` window narrower than the export has no Proc IO rows (not available, not zero).
- **Not included:** GPU type (`rocm_version_info`, so `overview.gpu_type` is empty and no architecture profile can be selected), HBM temperature, RAS and RCCL data (so the RAS health checks and `stats.rccl` are empty), job metadata (user, partition, GPU count, annotations), and `omnistat_info`. Without `omnistat_info` the Omnistat version is unknown, the push-health checks do not run, and the sampling interval is inferred from sample spacing. RAS counters are in the database only if the run collected them (every shipped config sets `enable_ras_ecc = False`), so to record them next time name `enable_ras_ecc = True` as well as keeping the database.
- **Resolution:** samples are at the `omnistat-query --interval` used for the export (default 30 s), often coarser than collection, so peaks between samples are not captured. Prefer TSDB mode when the database is available.

On a TSDB, the `db info` subcommand verifies database connectivity and lists the jobs of the last 365 days in `jobs[]`, each with `jobid`, `start_time` and `end_time` (its first and last sample), `duration_seconds`, `num_nodes`, `user` and `partition`, then the hosts that ran them and the metrics over their span. Use this output to select a job ID and confirm you are looking at the right database.

## Step Selection

On a TSDB, most query steps derive from the sampling interval — the discovered one, or the value of `--interval`, a flag on the `job` group placed *before* the subcommand (`job JOBID --interval N stats`). In CSV mode the step does not select samples; every exported sample is read (see CSV Mode).

| Used by | Step |
|---|---|
| `stats`, `timeseries`, `query` | sampling interval, at least 1 s; on long jobs, coarser (below) |
| `query --step SECONDS` | as given |
| `iterations` | TSDB: sampling interval, or coarser to stay under the points limit; CSV: sampling interval |
| `health` data collection | none: raw sample times; on long jobs, the `stats` step |
| `health` thermal and push indicators | sampling interval, at least 5 s (15 s for jobs over 1 h, 60 s over 6 h) |
| `stats.kernels`, `stats.rccl`, RAS checks, overview (hosts, annotations, FOM) | none: every sample in the window |

Range queries are bounded by VictoriaMetrics' points-per-series limit (`-search.maxPointsPerTimeseries`, 90,000 when VictoriaMetrics is started as in [database.md](database.md)):
- **Long jobs:** on a job longer than 90,000 sampling intervals (25 h at 1 s, 250 h at 10 s), `stats`, `timeseries`, `query` and data collection step at `duration_seconds` ÷ 89,999, rounded up to whole seconds, unless `--interval` is given. State that step in the report.
- **Full resolution:** see [database.md](database.md).
- **Rejected queries:** a rejected query exits with code 2 and an `error` reading `too many points ... the maximum number of points is N`. Before reporting anything missing, rerun with an `--interval` of `duration_seconds` (`job JOBID info`) ÷ (N − 1), rounded up to whole seconds, and state that step: `sampling_interval` then shows it, so take the collection interval from `job JOBID info` without `--interval`.

## Annotation queries

**Discovering annotation time ranges:** Use `timestamp()` to find when each annotation marker was active:

```promql
timestamp(count by (marker) (rmsjob_annotations{$job} > 0))
```

This returns a time series per marker. The first and last timestamps define the region where that annotation was active. Use the `query` subcommand:

```bash
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID query \
  --promql 'timestamp(count by (marker) (rmsjob_annotations{$job} > 0))' \
  > $SCRATCH/annotation_timestamps.json
```

**Per-annotation metrics:** To compute a metric scoped to a specific annotation, join through `rmsjob_info` and `rmsjob_annotations` to propagate the `marker` label. For example, average GPU utilization per annotation region:

```promql
avg by (marker) (
  avg by (instance) (rocm_utilization_percentage)
  * on (instance) group_left(jobid,marker)
    rmsjob_info{$job}
  * on (jobid) group_left(marker)
    group by (jobid,marker) (rmsjob_annotations{$job} > 0)
)
```

This pattern works with any per-node or per-GPU metric. Replace `avg by (instance) (rocm_utilization_percentage)` with the metric of interest.

## Time series and ad-hoc queries

```bash
# Export time series to file (avoids flooding context with large data)
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID timeseries --metric rocm_utilization_percentage > $SCRATCH/util_timeseries.json

# Filter to a specific node or GPU
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID timeseries --metric rocm_utilization_percentage --node hostname1 --card 0 > $SCRATCH/node1_card0.json

# Filter by any other label with --label KEY=VALUE (repeatable). Value may be a
# regex (contains | or .*). Works on both TSDB and CSV. For example, export a
# single hardware counter's raw series by its `name` label:
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID timeseries \
  --metric omnistat_hardware_counter --label name=SQ_INSTS_VALU_FMA_F32 > $SCRATCH/fma_f32.json
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID timeseries \
  --metric omnistat_hardware_counter --label 'name=FETCH_SIZE|WRITE_SIZE' > $SCRATCH/hbm_raw.json
```

`timeseries` exports **raw** series (no aggregation, no rate). **Derived metrics
over time** — FLOPS, HBM bandwidth, and L1/L2 cache hit rate — are computed via the
`query` subcommand using the ready-to-run PromQL documented in the architecture
profile in this skill's `gpus/` directory (`gpus/mi250x.md`, `gpus/mi300x.md`, `gpus/mi355x.md`); the formulas are arch-specific (e.g.
MI300X adds F8, MI355X F8 and F6F4, MI250X neither). This derived-over-time
path is **TSDB-only** (CSV exports have no PromQL engine).

For ad-hoc investigation, use the `query` subcommand with raw PromQL:

```bash
# Custom aggregation -- average utilization across all GPUs over time
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID query \
  --promql 'avg(rocm_utilization_percentage * on (instance) group_left() (max by (instance) (rmsjob_info{$job,$jobstep})))' \
  > $SCRATCH/avg_util.json

# Max temperature per node over time
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID query \
  --promql 'max by (instance) (rocm_temperature_celsius * on (instance) group_left() (max by (instance) (rmsjob_info{$job,$jobstep})))' \
  > $SCRATCH/max_temp_per_node.json
```

## Query Patterns

### The rmsjob_info Join

All GPU/node metrics must be joined with `rmsjob_info` to filter data to a specific job's time range and nodes:

```promql
metric_name * on (instance) group_left() (max by (instance) (rmsjob_info{jobid="JOBID", jobstep=~".*"}))
```

This pattern:
1. Selects `rmsjob_info` entries matching the job ID
2. Takes the `max by (instance)` to get one series per node
3. Multiplies (`*`) with the target metric, joining on the `instance` label
4. This effectively filters the metric to only the nodes and time range where the job was running

Every subcommand except `query` applies this join itself. In `query`, `$job` only becomes `jobid="JOBID"`, which matches `rmsjob_*` series alone, so write the join into the PromQL.

### Step Selection

See Step Selection above for the step each subcommand uses. Reuse the cached discovery snapshot via `--cache-dir` so the discovered sampling interval is restored. For `query`, pass `--step 60` for a coarser overview on long jobs; omit it for the default step (Step Selection above).

### Instant vs Range Queries

- **Range queries** (`query_range`): Return time series data over a time window. Used for trends, statistics, and time series export.
- **Instant queries** (`query_instant`): Return a single value at the current time. Less useful for historical data analysis.
- **Label values API**: Returns available label values. Used for metric discovery.
