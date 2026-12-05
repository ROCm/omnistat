# RCCL and kernel tracing tiers

Contents:
1. [Two streams, one library](#two-streams-one-library)
2. [What each stream records](#what-each-stream-records)
3. [Loading the library: ROCP_TOOL_LIBRARIES](#loading-the-library-rocp_tool_libraries)
4. [Tracer environment variables](#tracer-environment-variables)
5. [Timing: interval, hold window, exit](#timing-interval-hold-window-exit)
6. [Narrowing](#narrowing)
7. [Checks](#checks)
8. [Metrics](#metrics)

## Two streams, one library

`libomnistat_trace.so`, loaded into the application, records two independent streams and posts them over HTTP to the exporter on the same node, which bins them into time series.

| Stream | Config switch (`[omnistat.collectors]`) | Application kill switch |
|---|---|---|
| RCCL calls | `enable_rccl_trace = True` (template `RCCL=True`) | `OMNISTAT_TRACE_DISABLE_RCCL=1` |
| Kernel dispatches | `enable_kernel_trace = True` (template `KERNEL=True`) | `OMNISTAT_TRACE_DISABLE_KERNEL=1` |

- Tracing is a user-mode feature; the switches have no effect in system mode.
- RCCL tracing needs Omnistat 1.16 or newer.
- The trace collectors are pure Python inside the exporter; nothing extra is built into Omnistat. Only the application needs the library (`omnistat-build-extras --tracing`, or a site build).
- The template sets the kill switch of the stream that is off. A process with a stream killed this way prints nothing about it; without the kill switch, the library probes the exporter, gets HTTP 404 for the disabled stream and, at `info`, prints `enable_<stream>_trace is not set on the collector`.

## What each stream records

**RCCL** (bounded labels). On the host, at API entry, for `ncclAllReduce`, `ncclBroadcast`, `ncclReduce`, `ncclAllGather`, `ncclReduceScatter`, `ncclSend` and `ncclRecv`:
- Call counts and logical bytes per GPU, by collective, datatype, size bucket (4K to 4G, then inf) and communicator size.
- Bytes are per rank, as the API was called: AllGather counts `sendcount`, ReduceScatter `recvcount`, the others `count`. They are logical bytes, not wire volume. Unknown datatypes appear as `dtypeN` with 0 bytes.
- Communicator creation (`ncclCommInitRank`, `ncclCommInitAll`, `ncclCommInitRankConfig`, `ncclCommSplit`): count and host wall time inside the call, which mostly reflects how late ranks arrive.
- `comm_size` comes from a node-wide map filled when a creation is seen and kept for the exporter's lifetime; communicators created any other way show `unknown`.
- Not recorded: GPU time of collectives, AllToAll/AllToAllv (an all-to-all built from Send/Recv appears as Send/Recv), group start/end, communicator teardown.
- An RCCL library that does not register with rocprofiler-register cannot be traced. The library then prints `RCCL tracing disabled (<status>)` and keeps kernel tracing. With a framework-bundled RCCL (for example in PyTorch or JAX wheels), confirm on a short first pass that RCCL series appear.

**Kernel** (labels grow with distinct kernels). Every dispatch: GPU, demangled kernel name, start and end. The database gets a dispatch count and total duration per (GPU, kernel name) per time bin. Names are full C++ signatures, often several hundred bytes. Dispatches of kernels or agents that were not registered with the tracer are not recorded.

**GPU attribution.** RCCL records are mapped to a GPU by PCI address. If that mapping fails, the tracer logs `could not translate ...` at `info` (the checklist's trace delivery check lists it).

## Loading the library: ROCP_TOOL_LIBRARIES

- Set it in the **application's** environment only. The template exports it inside the application's subshell, after `--start`. Under SLURM the ssh-started exporters would not inherit the job script's environment anyway; with `--localjob`, an exporter started after the export would.
- It is read by ROCProfiler-SDK, not the dynamic loader: never `LD_PRELOAD`.
- **A missing or unloadable path aborts the application** (ROCProfiler-SDK treats a failed `dlopen` as fatal). `test -f` every path first (the template does).
- **Colon rule.** A value without a colon loads as is. Once the value contains a colon, only the pieces followed by a colon load. So:
  - one library: `/p/libomnistat_trace.so`, or `/p/libomnistat_trace.so:` as the template builds it (it always ends the value with a colon, so adding a second library cannot drop the last one)
  - several: `/p/libomnistat_count.so:/p/libomnistat_trace.so:` (ROCProfiler-SDK ignores whatever follows the last colon)
  - never `:/p/libomnistat_trace.so`, which is what `export ROCP_TOOL_LIBRARIES=${ROCP_TOOL_LIBRARIES}:/p/lib.so` gives when the variable was unset: it loads nothing.
  - To keep another tool the application already loads, list it too and end with a colon: `/p/other_tool.so:/p/libomnistat_trace.so:`.
- **Match the application's ROCm release.** The library checks the rocprofiler-sdk major version and disables itself on a mismatch (`tracing disabled (version mismatch ...)`). Every ROCm 7.x release ships rocprofiler-sdk 1.x, so use the build for the exact ROCm release the application runs on, picked by its directory name. Only derive the path from `$(basename "$ROCM_PATH")` when `ROCM_PATH` is set to a versioned directory (`/opt/rocm-7.2.4`) with a matching build; with `/opt/rocm` or unset, the path does not exist and the application aborts.

## Tracer environment variables

Read by the library from the application's environment; Omnistat's Python side reads none of them. The defaults suit most runs.

| Variable | Default | Use |
|---|---|---|
| `OMNISTAT_TRACE_LOG_LEVEL` | `warning` | `info` (the template) prints a summary per stream at exit, which the checklist reads; at `warning`, a clean run prints nothing |
| `OMNISTAT_TRACE_LOG_OUTPUT` | `stderr` | `stderr`, `stdout`, or a path prefix; a prefix opens `<prefix>.<hostname>.<pid>` as soon as a process loads the library (the template uses `$RUN_DIR/trace-log`, so the file count is the number of processes that loaded it) |
| `OMNISTAT_TRACE_DISABLE_KERNEL`, `OMNISTAT_TRACE_DISABLE_RCCL` | `0` | `1` turns a stream off in this process. Only `0` and `1` are accepted; `true` is rejected and the stream stays on |
| `OMNISTAT_TRACE_ENDPOINT_PORT` | `8001` | must equal `port` in `[omnistat.collectors]` (Tuolumne's config uses 8002) |
| `OMNISTAT_TRACE_MAX_INTERVAL` | `10` (s) | longest gap between sends. Never raise it (see timing) |
| `OMNISTAT_TRACE_BUFFER_SIZE` | `262144` (bytes) | batching only; does not change volume |

Numeric values must be positive integers; `0` or a non-number logs `invalid ... value` and the default is used. Trailing characters are ignored (`10s` is 10). To add one in the template, export it inside the application's subshell.

## Timing: interval, hold window, exit

**Startup.** The library probes the exporter's trace endpoints when the application starts; a stream whose switch is off on the collector (HTTP 404) is turned off for that process. Start the application only after `--start` reported every exporter available, with `port` and `allowed_ips` set as in [install.md](install.md#run-config). Otherwise the tracer cannot deliver its batches and logs `POST to 127.0.0.1:<port>/... failed (...)` (the checklist's trace delivery check lists it).

**Sampling interval.** `--interval` is also the trace bin width. The exporter holds each bin for a fixed window and counts records that arrive after their bin closed in `omnistat_kernel_late_records` / `omnistat_rccl_late_records`. The tracer sends at least every 10 s (`OMNISTAT_TRACE_MAX_INTERVAL`), plus up to 2 s of HTTP timeout. On `dev` a record is held for at least `interval × (ceil(20 / interval) − 1)` seconds: 19 s at 1 s, 18 s at 2 s, 15 s at 5 s, 10 s at 10 s (1.16.0 uses a 15 s window). Use `--interval` of 5 s or less with either stream on, 1 s typically, and check the late-record counters. If a coarse interval is unavoidable, lower `OMNISTAT_TRACE_MAX_INTERVAL` so that it plus 2 s stays below the hold. Do not coarsen the interval to save kernel-trace volume.

**Application exit.** The final batch of each stream is posted synchronously when the process exits normally (from an `atexit` handler). `srun` returns only after every task exits, so `--stopexporters` can follow immediately; no sleep is needed. Processes that end by a signal, abort, `_exit`/`os._exit`, or are killed by `timeout` or `srun` lose up to one flush interval of records. If the application runs in the background, `wait` for it before `--stopexporters`.

**Teardown.** `--stopexporters` closes every open bin and makes the final push, which has about 120 s to complete. Push size and exporter memory grow with `--pushinterval`; with kernel tracing at high kernel counts, use `--pushinterval 1` on `--start` ([scale.md](scale.md#push-interval-and-exporter-memory)).

**Accumulation.** Trace counts are cumulative for the life of the exporter, not per application run. Several `srun`s in one exporter session add together with no label separating them: take per-window deltas, or restart the exporters between runs (SKILL.md section 5). Data reaches VictoriaMetrics only on a push (every `--pushinterval` minutes, and at `--stopexporters`), so queries during the run lag.

## Narrowing

Kernel-trace volume is about two lines per active (GPU, kernel name) per bin, each repeating the full name, so it grows with distinct kernels × GPUs / interval. The levers:

- **Stream:** kernel only when the question is about kernels; leave `RCCL=False`.
- **Nodes:** the fewest nodes that reproduce the behaviour.
- **Duration:** fewer iterations or steps, through the application's own options.
- **Ranks:** `ROCP_TOOL_LIBRARIES` is per process, so keep it in only some ranks with a launch wrapper. Create it after the template's tool-library check, and launch the application through it:

```bash
cat > "$RUN_DIR/tool_ranks.sh" << 'EOF'
#!/bin/bash
# Keep the Omnistat tool libraries only in local rank 0 of each node.
[ "${SLURM_LOCALID:-0}" = 0 ] || unset ROCP_TOOL_LIBRARIES
exec "$@"
EOF
chmod +x "$RUN_DIR/tool_ranks.sh"
# Application line: timeout -k 30 "$APP_LIMIT" srun <launch options> "$RUN_DIR/tool_ranks.sh" ./app <args> 2> "$RUN_DIR/app.err"
# The checklist then expects one process per node: P = L = N
```

For the job's first node only, test `"${SLURM_NODEID:-0}"` instead, and expect L = 1 and P = the GPUs per node. With a subset traced, RCCL series cover only those ranks' calls, and counters only their GPU queues.

## Checks

The SKILL.md checklist, when either stream is on (P and L: the processes and nodes that load the library, by default every GPU process on every node):

- **Tracer loaded:** at least P `trace-log.<host>.<pid>` files, one per process that loaded the library.
- **Trace delivery:** at least one `trace summary` line, none with fewer accepted than total records or flushes; no `disabled`, `failed`, `lost`, `invalid` or `could not` line.
- **Trace series:** the summary's `nodes with RCCL series` / `nodes with kernel series` equal L, and `late records` is 0.

A summary line looks like:

```text
[node01][12345][omnistat] kernel trace summary: 1234/1234 records, 12/12 flushes, POST avg 1.423ms max 8.31ms
```

It counts batches the exporter accepted, not records the exporter later dropped as late; that is why the late-record check is separate. A stream that sent nothing prints no summary.

To size a kernel-trace pass from a short run, count its series in the job script after `summary` and before `--stopserver`, with the template's `promq` and the window `W` that `summary` sets:

```bash
promq "count(last_over_time(omnistat_kernel_dispatch_count[$W]))"
```

## Metrics

All carry `instance` and `user` labels, are cumulative, and are stamped at bin upper edges. Per-key series get samples only in bins with activity; the late-record series gets one every bin.

| Metric | Labels |
|---|---|
| `omnistat_kernel_dispatch_count`, `omnistat_kernel_total_duration_ns` | `card`, `kernel` |
| `omnistat_kernel_late_records` | per node |
| `omnistat_rccl_collective_count`, `omnistat_rccl_collective_total_bytes` | `card`, `collective`, `datatype`, `size_bucket`, `comm_size` (`unknown` when the creation was not seen) |
| `omnistat_rccl_comm_created_count` | `card`, `nranks` |
| `omnistat_rccl_comm_init_total_duration_ns` | `card` in 1.16.0; `card`, `nranks` on `dev` |
| `omnistat_rccl_late_records` | per node |
