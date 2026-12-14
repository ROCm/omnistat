# Scale and sampling

Contents:
1. [Sampling interval](#sampling-interval)
2. [Push interval and exporter memory](#push-interval-and-exporter-memory)
3. [Node count](#node-count)
4. [Cost per tier](#cost-per-tier)
5. [Overhead on the application](#overhead-on-the-application)
6. [Measuring your own run](#measuring-your-own-run)

## Sampling interval

- Set only on the command line: `omnistat-usermode --start --interval <seconds>` (or `--startexporters --interval`). No config key or environment variable sets it. The default is 10 s; give a positive value (`0` keeps the default).
- The minimum is 0.005 s; exporters do not start below it.
- The effective value appears as `[usermode]: Standalone sampling interval = X` in the `--start` output, as `Telemetry data will be sampled every X seconds` in `exporter.log`, and afterwards as the `interval_secs` label of `omnistat_info` in the database (the summary's `sampling interval` line).
- Samples are not on a fixed clock: each loop samples and then sleeps a full interval, at low priority (`nice`), so spacing stretches on a busy node.

Choosing it:

| Situation | Interval |
|---|---|
| Basic or counters, typical job | 1 s (the site examples) |
| Long jobs where 1 s gives more points than needed | up to 10 s |
| Either trace stream on | 5 s or less, 1 s typically, so trace records arrive within the collector's time window ([tracing.md](tracing.md#timing-interval-hold-window-exit)) |
| Short, bursty phases | below 1 s, with a lower `--pushinterval` (next section) |

Hardware counters are read once per interval, so the interval is also their time resolution; `periodic` profiles cycle one set per interval. Keep the same interval across passes you intend to compare.

**Query interval.** Use the sampling interval for `omnistat-query --interval` (its own default is 30 s). VictoriaMetrics returns at most 90 000 points per series per query, so one query at the sampling step covers: 0.01 s → 15 min, 0.1 s → 2.5 h, 1 s → 25 h, 5 s → 5.2 days. For longer jobs, query with a coarser `--interval`. `omnistat-query` also needs at least 5 query intervals of runtime, otherwise it prints `Unsupported query: short job duration` and exits 0 with no report. In `omnistat-query`, `--step` is a job-step filter, not a query step.

## Push interval and exporter memory

- `--pushinterval <minutes>` on `--start` (float, default 5, minimum 1).
- Each exporter keeps every sample in memory until the push, as a formatted line of roughly 156 B. Memory and push size scale with series × push interval / interval. As an estimate, 500 series per node at a 5 min push is about 23 MB per exporter at 1 s, 230 MB at 0.1 s and 2.3 GB at 0.01 s. For sub-second intervals, lower `--pushinterval` and watch `Memory growth at stop` in `exporter.log`.
- The first push comes at a random time within the first push interval, later pushes every interval, and a final push at `--stopexporters`. A job killed at walltime before teardown loses up to one push interval of data. That is why the template bounds the application with `APP_LIMIT`; lower `--pushinterval` too for jobs at risk.
- If a push is still running when the next is due, sampling waits for it, which leaves gaps. `omnistat-inspect` flags this as `push_exceeded` (it needs at least 2 periodic pushes, so runs of roughly 10 minutes or more at the default).
- With tracing, each push carries every trace line since the last one: 2 lines per active (GPU, kernel) series per bin, each with the full kernel name. Total data per hour does not depend on `--pushinterval`, but push size and exporter memory grow in proportion to it. On Lux, 1,000 kernel series active every second (names of about 250 bytes, `--interval 1`) gave pushes of about 230 MB at 5 minutes and 46 MB at 1 minute, and exporter memory growth of about 110 MB and 50 MB. Sampling, trace delivery, the final push (about 1 s) and the application were the same at both settings. With kernel tracing at high kernel counts, use `--pushinterval 1` to keep pushes and exporter memory small.
- The final push at `--stopexporters` has about 120 s to complete. On Lux, pushes went out at 40-70 MB/s, so on one node it stays far below that limit unless the node has tens of thousands of active kernel series.
- **At large node counts the push interval matters most at teardown.** Periodic pushes from different nodes start at random times, so they spread out, and VictoriaMetrics sees the same load per minute at any push interval; a shorter interval only makes each push shorter. At `--stopexporters`, though, every node's final push starts within seconds, each carrying up to one push interval of data, and all of them must go through the one VictoriaMetrics before each exporter's 120 s are up. With tracing on many nodes, use `--pushinterval 1` to keep that burst small, give VictoriaMetrics its own node, and leave walltime for teardown.

## Node count

- `--start` launches exporters over ssh, up to 256 in parallel, on every allocated node, including nodes the application does not use. Allocate only the nodes you want measured.
- It then waits 5 s (up to 8 nodes), 15 s (up to 128) or 30 s (more) before checking each exporter's port. A slow start (for example slow imports from Lustre) can be reported as missing although the exporter comes up later; the summary's `GPUs reporting` and `nodes with job data` lines tell the difference.
- Job information is staged with one `srun` across all nodes (90 s timeout, one retry).
- All exporters push to one VictoriaMetrics on the node that runs `--start`, the job's first node (limited to 4 threads). Above 64 nodes, final pushes are spread over 0-5 s.
- **VictoriaMetrics on its own node.** To keep VictoriaMetrics off the application's nodes, allocate one extra node and launch the application on the others with `srun -N $((SLURM_JOB_NUM_NODES - 1)) -r 1 ...` (`-r 1`: start at the allocation's second node). The first node still runs an exporter and reports its idle GPUs. The checklist then expects the libraries on the application's nodes only (L = N − 1, P = (N − 1) × G), while `nodes with job data` and `GPUs reporting` still count all N nodes. Use it for very large jobs: VictoriaMetrics ingests every node's pushes, and a node of its own keeps that load off the application's nodes. It does not change the cost of kernel tracing, which is in the application's processes.
- One user-mode Omnistat per node: VictoriaMetrics port 9090 and the exporter port are fixed, the job-info file in `/tmp` is shared, and `--stopserver` stops every VictoriaMetrics of yours on that node whose command line matches, including one you started for analysis.
- Budget 5-10 minutes of walltime beyond the application for startup, teardown, the query and the export.

## Cost per tier

| Tier | What grows | Scale |
|---|---|---|
| Basic | fixed series per node (GPUs × SMI metrics + host + network; plus two per live process with `enable_proc_io_stats`) | any |
| + Counters | GPUs × counters in the profile; `periodic` adds a context restart per GPU per sample | any, after a one-node profile check |
| + RCCL trace | GPUs × (collective, datatype, size bucket, communicator size) combinations actually used; work per call on the application's calling thread | full scale |
| + Kernel trace | GPUs × distinct kernel names, per bin, each line carrying the full name; work per dispatch in the application and parsing in the exporter | narrow: few nodes, short window, some ranks |

Collectors that cost the most per sample, when enabled: `enable_proc_io_stats` (scans `/proc` every sample; on in the Lux, ORNL and LLNL configs), `enable_external` (runs a script every sample), RMS `squeue` mode, and `periodic` counter profiles. Turn off what the question does not need with a `sed -i` on `omnistat.cfg` on the template's config-edit line. Some collectors run on their own timers regardless of `--interval`: host CPU load at 20 Hz (`cpu_load_sampling_interval = 0.05`), and the trace library's 10 s flush.

## Overhead on the application

- **Basic telemetry** samples from a separate low-priority process on each node, and **RCCL tracing** does a small amount of work per collective call. Neither has a measurable cost on the application.
- **Kernel tracing** adds a few microseconds of host time to every kernel dispatch, in the application's process. Whether the application notices depends on whether the dispatch is on its critical path:
  - While the GPU has work queued (kernels of a few microseconds or longer, launched ahead of time), the extra time is hidden and the cost is not measurable.
  - When the application waits for each kernel, or launches very short kernels back to back, each dispatch takes about 3 µs longer. That is about 1 % for every 3,000 such dispatches per second per process. Small-message collectives, many short kernels separated by synchronizations, and eager-mode frameworks behave like this.
  - The tracer itself keeps up with tens of thousands of dispatches per second per process without losing records.
- **Counters** add work per sample in the exporter; `periodic` profiles add a counter-set switch per GPU per sample.

**Before a long or large kernel-trace pass, get the dispatch rate** from a short pass on one node: each process's `kernel trace summary: <records>/<records>` line divided by the application's runtime is its dispatches per second. If the application dispatches more than a few thousand kernels per second per process and waits on them, kernel tracing will cost it more than about 1 %: leave it out of runs whose timing matters, trace a short window on a few ranks ([tracing.md](tracing.md#narrowing)), and use RCCL tracing for communication questions. To check a pass, compare the application's own timing or figure of merit with and without kernel tracing.

**Data volume.** An empty database takes about 2 MB. Basic telemetry at 1 s adds on the order of tens of MB per node-hour, and samples grow with 1 / interval. Basic telemetry has about 220 series per 8-GPU node, plus two per running process while `enable_proc_io_stats` is on. RCCL tracing adds series per (collective, datatype, size bucket, communicator size) combination used; kernel tracing adds 2 per kernel name per GPU.

## Measuring your own run

In the job script, while VictoriaMetrics still runs: after `summary` (which sets the window `W`) and before `--stopserver`. The template's `promq` prints the first value as an integer, which suits counts; for values in seconds, print the raw answer:

```bash
promq "count(last_over_time({__name__=~\".+\"}[$W]))"                               # series in the database
promq "sum(count_over_time({__name__=~\".+\"}[$W]))"                                # samples
promq "count(last_over_time(omnistat_kernel_dispatch_count[$W]))"                   # kernel series
raw() { curl -sG --noproxy '*' http://localhost:9090/api/v1/query --data-urlencode "query=$1"; echo; }
raw "avg by (collector) (avg_over_time(omnistat_perf_runtime_seconds[$W]))"         # seconds per sample, per collector
raw "max(max_over_time(omnistat_perf_push_background_seconds[$W]))"                 # slowest recorded periodic push
```

- Per-collector times need `enable_perf_collector_subtimers = True` (on in the Lux config); otherwise only `collector="total"` exists. They exclude trace parsing and pushes.
- Push statistics exclude the last periodic push and the final push, so short runs may have none; `omnistat_perf_push_data_bytes` describes a whole node's push, not trace data alone. Count series instead.
- After `--stopserver` and its wait loop, the database size is `du -sh "$DB"`.
- In `exporter.log`, each host's shutdown lines give `Average time/sample`, the number of pushes, `Memory growth at stop` and `Final data push duration`.

Overhead on the application is best measured directly: the same input, node count and build with and without Omnistat, and with each tier, compared on the application's own timing or figure of merit, repeated to see the noise.
