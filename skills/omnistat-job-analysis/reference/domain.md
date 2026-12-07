# Domain reference

Interpretation guidance for the parts of the `omnistat-inspect` output that need more than the workflow itself: RAS errors, hardware counters, kernel traces, and RCCL communication.

**Contents:** RAS Error Interpretation · Hardware Counters · Kernel Trace · RCCL Communication

## RAS Error Interpretation

RAS (Reliability, Availability, Serviceability) error counters are **cumulative** -- they increase monotonically during GPU operation. To determine errors during a job, compare the start and end values (delta).

**General thresholds:**
- **Uncorrectable errors > 0**: Critical. Any uncorrectable ECC error indicates data corruption risk.
- **Correctable errors > 1000 (delta)**: Degrading. High correctable error rates suggest failing memory.
- **Correctable errors < 1000 (delta)**: Normal. Small numbers of correctable errors are routine.

Consult the GPU architecture profile for platform-specific error block names and their meanings.

## Hardware Counters

If `omnistat_hardware_counter` metrics are present, the `stats` subcommand discovers and summarizes them automatically under the `hardware_counters` key:

```bash
# hardware_counters (and derived FLOPS) are part of the stats output
omnistat-inspect --tsdb-url $TSDB_URL --cache-dir $SCRATCH/cache job JOBID stats > $SCRATCH/stats_JOBID.json
```

Hardware counters are **cumulative** — values grow monotonically within a session. The delta represents total work done during the job. `stats` computes this per GCD (`(instance, card)`) over the full job range, using reset-aware **`increase()`** summation (server-side on the TSDB; despike + client-side `increase()` on CSV), which tolerates isolated spurious zero readings (`100, 0, 100`). It emits totals, two rates, observed spans, a `monotonic` flag, per-series counts, and FLOPS for the vector F16/F32/F64 and matrix BF16/F16/F32/F64 counters present (FP8 and FP6/FP4 are not converted; the architecture profile gives their formulas).

**Time-multiplexed counters.** Totals and FLOPS assume cumulative counters. When the profiler rotates through counter sets (more counters than hardware slots), each counter restarts at every set change, possibly every sample. Its series then stays bounded (e.g. `50, 50, 60, 60, 55, 55`) instead of growing, like a rate, and the `increase()`-based totals (including the default `stats` output) do not apply to it. If a counter's totals/FLOPS look implausible (e.g. far above the architecture's per-GCD peak), check `num_series` and the shape of the raw `omnistat_hardware_counter` series. A bounded, non-monotonic series indicates multiplexing; report that a total is not available for that counter.

**Active vs effective.** Each `rows[]` entry (and each `flops[]` entry) carries two rates:
- **active** (`active_rate` / `active_rate_flops_per_s`) = total ÷ each GCD's own observed span — *how fast it computed while accumulating*.
- **effective** (`effective_rate` / `effective_rate_flops_per_s`) = total ÷ full job wall time — *includes startup/activation idle*.

`active > effective` by roughly the startup-idle fraction; a low `effective` with a healthy `active` means the GCDs were idle for much of the wall clock. Use `observed_span_seconds` to see how short the accumulating window was. Note activation stagger: on large jobs only a fraction of GCDs report at the job's first/last instants, so check `num_series` reflects the full GCD count (the fine-step range query captures staggered series that a boundary query would miss).

**Reevaluation procedure.** When a row's `monotonic` is `false`, or the numbers look inconsistent with the workload (e.g. FLOPS far above the architecture's per-GCD peak), cross-check the default against a VictoriaMetrics `increase()` query over the job range:

```promql
sum(increase(omnistat_hardware_counter{name="SQ_INSTS_VALU_MFMA_MOPS_BF16"}[<job-range>]))
```

Apply the same FLOPS formula to the `increase()` result and compare it to `total_flops`. For a cumulative counter the two should agree, because the default is a reset-aware `increase()` over the same range. This cross-check applies to cumulative counters only. For a time-multiplexed counter (see "Time-multiplexed counters" above), neither figure is a total.

The set of counters varies by job configuration (e.g., one job may have F32 VALU counters while another has F64). The `hardware_counters` block reflects whichever counters are actually present.

**Per-GCD imbalance (FLOPS-imbalance proxy).** `hardware_counters.variance` carries per-counter-name spatial variance of the per-GCD counter totals (`reduction: "total"`, `metric: "counter_total"`), with the same `by_node`/`by_gpu_id`/`by_gpu` shape as `stats.kernels.variance` plus a `counter` field. Because FLOPS scale linearly with the hardware-counter total, the between-GCD `cv` and `min`/`max` here are a **direct FLOPS-imbalance proxy** — a single straggler GCD (and the FLOPS imbalance it implies) surfaces as a `by_gpu` entry that the scalar `num_series`/`total` in `rows[]` cannot show. CV-gated like all variance, so uniform counters are absent.

The `stats` figures above are **whole-job scalars**. For the same metrics **over
time** — FLOPS, HBM read/write bandwidth, and L1/L2 cache hit rate as time series —
the architecture profile (this skill's `gpus/` directory) provides ready-to-run PromQL you paste into the
`query` subcommand (TSDB-only). Raw single-counter series (no rate) are available on
both backends via `timeseries --metric omnistat_hardware_counter --label name=<COUNTER>`.

Consult the GPU architecture profile (this skill's `gpus/` directory) for platform-specific counter names, FLOPS formulas, per-GCD peaks, and bandwidth interpretation.

## Kernel Trace

`stats.kernels.top` lists the kernels with the most GPU time (`kernel`, `total_duration_ns`, `dispatches`, `mean_duration_ns`). Its `variance` block compares each top kernel's mean duration per dispatch across nodes, card slots and GPUs (`reduction: "ratio"`); a `by_gpu` entry, present only when the spread clears `cv_threshold`, names the GPU where the kernel ran slowest (`max`) and fastest (`min`).

- **Collective kernels include waiting.** A collective kernel (e.g. `ncclDevKernel_*`, `dda…AllReduce…`) cannot finish until every rank of its communicator reaches the same call, so its time includes waiting for the slowest rank. When every GPU runs the same collectives and one GPU computes slower, that GPU has the longest compute kernels and the shortest collective kernels. A large share of time in collective kernels therefore does not by itself show that the network limits the job. When the collective kernel's `by_gpu` `min` and a compute kernel's `by_gpu` `max` name the same GPU, that GPU likely computes slower than its peers; confirm with its power in `stats.variance.by_gpu` (present when its spread clears the threshold) and its clock with `timeseries --metric rocm_sclk_clock_mhz --node HOST --card N` (clock has no per-GPU variance entry). If neither kernel entry exists, rerun `stats` with `--cv-threshold 0.02`.
- **Compare jobs by mean duration per dispatch.** Dispatch counts and total times grow with how long the job ran and how much of it was traced, so between jobs compare a kernel's `mean_duration_ns`; a difference in counts or totals alone does not show that a kernel got slower.

## RCCL Communication

`stats.rccl` carries the RCCL calls the job made. It is `null` when the window
shows no RCCL call: tracing was off, the job made no traced call (`ncclAllToAll`
is not traced, see constraint 3), or a `--start`/`--end` window read trace data
from collectors up to 1.16 (*Job-context flexibility* in [inspect.md](inspect.md)).
So `null` is never evidence that the job did not communicate. It holds totals,
breakdowns by collective, message-size bucket and datatype, communicator creation
and init wait, and a `variance` block.

What it is good for: **`variance.by_gpu` with `name: "comm_init_total_duration_ns"`
is the single most actionable entry**. Each GCD's value is its total time inside
every communicator-creation call it made (`ncclCommInitRank`, `ncclCommSplit`, …),
and creation synchronizes across ranks. When every GCD created the same
communicators, as in a data-parallel job with one world communicator, a spread
means one rank arrived late while the others blocked waiting, and **the late rank
is the entry's minimum**: it waited least because the others were already
waiting. When GCDs created different communicators (tensor- or pipeline-parallel
groups, splits), a spread can reflect that alone; compare per-GCD
`omnistat_rccl_comm_created_count` with the `query` subcommand before naming a
late rank. This entry appears only in `by_gpu`. Pair it with the activation stagger in
`health.data_collection` to separate "one rank started late" from "one rank was
slow to reach the collective". A late rank may be slow for the
whole job: before calling it a start-up delay, check the same GPU's power in
`stats.variance.by_gpu`, its clock with `timeseries`, and its kernels (*Kernel
Trace* above).

Entries named `collective_calls` (each carrying a `collective` field) show which
GCDs do different communication work, not load imbalance. Collectives such as
AllReduce never vary within a communicator, since every rank takes part; a spread
comes from point-to-point `Send`/`Recv` (expected under pipeline parallelism),
from ranks in different communicators, or, among ranks that should be symmetric,
from a rank that stopped early or a trace cut short. The default 5%
`cv_threshold` hides small differences such as one rank a single call behind;
rerun with a lower `--cv-threshold` when looking for that.

Four constraints apply to every conclusion drawn from these data:

1. **Byte totals are logical, not wire.** `total_logical_bytes` is element count ×
   datatype size. Ring AllReduce moves roughly 2(N−1)/N × that per rank, and other
   algorithms differ. **Never compute achieved bandwidth** by dividing these by
   elapsed time or link capacity, and never compare them against the network
   counters in `stats.counters` as if they measured the same thing.
2. **Unknown datatypes count but carry zero bytes.** When `by_datatype` has a
   `dtypeN` row (a datatype the collector could not size), byte totals are a lower
   bound and the smallest size bucket is inflated. Say so rather than reporting a
   mean message size as fact.
3. **Absence of all-to-all is not evidence.** `ncclAllToAll`/`ncclAllToAllv` are not
   traced. A job doing heavy all-to-all may show only `Send`/`Recv`, or
   nothing. Never conclude "the job does no all-to-all communication".
4. **`communicators.created` counts creation calls, not communicators.** Each GCD
   in a communicator records its own creation, so one 8-rank communicator counts 8;
   when every rank was traced, a `by_nranks` row's `created ÷ nranks` estimates the
   communicators of that size. Teardown is not traced, so the count only grows.

`late_records > 0` means some records fell outside the time bins the collector
still held and were not counted. Treat call counts as lower bounds and give the late-record
count in the report. This is an Omnistat bookkeeping signal, not a sign that the
application's communication had problems.
