# Omnistat ROCProfiler-SDK Integration

- [Performance Counter Sampling (Python Extension)](#performance-counter-sampling-python-extension)
- [Counter Enablement Library](#counter-enablement-library)
- [Tracing Library](#tracing-library)

---

## Performance Counter Sampling (Python Extension)

Python bindings for ROCProfiler-SDK that enables GPU performance counter
sampling for AMD GPUs. This extension provides a simple interface to collect
hardware counters from AMD GPUs directly in Python applications.

### Requirements

- ROCm 6.4+ with ROCProfiler-SDK
- Python 3.8+ with development headers
- CMake
- [cmake-build-extension](https://github.com/diegoferigo/cmake-build-extension)
- [nanobind](https://github.com/wjakob/nanobind)

### Installation

For standard installations of the extension as part of Omnistat, refer to the
documentation to [build the ROCprofiler extensions](https://rocm.docs.amd.com/projects/omnistat/en/latest/user-mode/user-install.html#optional-component-s).

For development and custom builds, the extension can be installed with CMake:
```bash
# Install build dependencies
pip install nanobind

# Build and install in place
cmake -S omnistat/rocprofiler-sdk/ -B build/
cmake --build build/
cmake --install build/ --prefix .
```

With a **`venv`** virtual environment:
```bash
python3 -m venv ~/venv/omnistat
~/venv/omnistat/bin/pip install nanobind
cmake -S omnistat/rocprofiler-sdk/ -B build/ -DPython_EXECUTABLE=~/venv/omnistat/bin/python
cmake --build build/
cmake --install build/ --prefix .
```

### Example

The following example shows how to use and test the extension, loading it
directly without Omnistat's collector.

```python
import time
import rocprofiler_sdk_extension

# Initialize the extension
rocprofiler_sdk_extension.initialize()

# Get GPU device samplers
samplers = rocprofiler_sdk_extension.get_samplers()

# Start counter collection
counters = ["GRBM_COUNT"]
for sampler in samplers:
    sampler.start(counters)

# Collect 3x samples, one every second
for i in range(3):
    for j, sampler in enumerate(samplers):
        values = sampler.sample()
        print(f"[{i}] GPU {j} number of cycles: {values[0]}")
    time.sleep(1)

# Stop counter collection
for sampler in samplers:
    sampler.stop()
```

Refer to the documentation of the [ROCprofiler
collector](https://rocm.docs.amd.com/projects/omnistat/en/latest/metrics.html#hardware-counters) for more
advanced usage using Omnistat.

---

## Counter Enablement Library

A standalone C++ shared library (`libomnistat_count.so`) that enables hardware
counter collection for the queues of the application it is loaded into, so that
a separate Omnistat instance can sample those counters. It is only needed in
user mode; in system mode, running Omnistat with the `CAP_PERFMON` capability is
enough.

The library registers a ROCProfiler-SDK device counting service and never starts
it: registration alone is what makes the application's queues visible to counter
collection. This reproduces what ROCProfiler v1 provided through
`HSA_TOOLS_LIB`, which is no longer available in ROCm 10.

It also sets `ROCPROFILER_ONDEMAND_QUEUE=1` (unless already set), so that the
registration does not open an unused queue on every GPU the process can see. The
variable is honored from ROCm 7.2.1 onward.

### Requirements

- ROCm with ROCProfiler-SDK
- CMake 3.15+

### Building

```bash
cmake -S omnistat/rocprofiler-sdk/ -B build-count/ -DBUILD_COUNT_LIB=ON
cmake --build build-count/
```

This produces `build-count/libomnistat_count.so`.

### Usage

Load the library into the application being monitored, not into Omnistat:

```bash
export ROCP_TOOL_LIBRARIES=/path/to/libomnistat_count.so
```

On startup the library prints `Omnistat: counters enabled` to the application's
standard error, or `Omnistat: counters disabled (...)` with a reason. An
application that never loads the library collects no counters and reports
nothing, so these messages are the only confirmation that it is active.

---

## Tracing Library

A standalone C++ shared library (`libomnistat_trace.so`) that streams two
independent trace streams to omnistat-standalone via HTTP:

- **Kernel dispatches** -- name, duration, and GPU of every kernel dispatch.
- **RCCL communication** -- collective enumeration (operation, message size,
  datatype) and communicator creation.

### Requirements

- ROCm 6.4+ with ROCProfiler-SDK
- HIP (used to resolve the GPU a communicator is bound to)
- C++20 compiler with libstdc++ 11 or newer
- CMake 3.15+

CMake automatically fetches the header-only `cpp-httplib` library (used to send
trace data over HTTP), and the `fmt` library when libstdc++ is older than 13 and
`std::format` is therefore unavailable.

### Building

```bash
cmake -S omnistat/rocprofiler-sdk/ -B build-trace/ -DBUILD_KERNEL_TRACE_LIB=ON
cmake --build build-trace/
```

This produces `build-trace/libomnistat_trace.so`.

### Usage

The library is loaded via rocprofiler-sdk's tool loading mechanism. Point the
`ROCP_TOOL_LIBRARIES` environment variable at the built shared library, then
run any application and both streams are traced automatically.

```bash
export ROCP_TOOL_LIBRARIES=/path/to/libomnistat_trace.so
```

Records are JSON-encoded and sent via HTTP POST to `127.0.0.1:<port>`, on
`/kernel_trace` and `/rccl_trace` respectively (default port 8001, configurable
via `OMNISTAT_TRACE_ENDPOINT_PORT`). This requires Omnistat to be running with
the corresponding trace collectors enabled.

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `OMNISTAT_TRACE_MAX_INTERVAL` | `10` (seconds) | Max time between periodic flushes (both streams) |
| `OMNISTAT_TRACE_BUFFER_SIZE` | `262144` (bytes) | Buffer size that triggers a flush (both streams) |
| `OMNISTAT_TRACE_ENDPOINT_PORT` | `8001` | Port for the HTTP endpoint receiving trace data |
| `OMNISTAT_TRACE_LOG_LEVEL` | `warning` | `warning`, `info` or `debug`; see below |
| `OMNISTAT_TRACE_LOG_OUTPUT` | `stderr` | `stderr`, `stdout`, or a path prefix |
| `OMNISTAT_TRACE_DISABLE_KERNEL` | `0` | Set to `1` to force kernel tracing off |
| `OMNISTAT_TRACE_DISABLE_RCCL` | `0` | Set to `1` to force RCCL tracing off |

Each stream is traced only when its collector is enabled: the library asks
before it starts, and a stream with no endpoint is never traced. A collector
that is not running cannot answer, so tracing goes ahead.

### Logging

Each level adds to the one before it:

| Level | Reports |
|---|---|
| `warning` | problems that stop tracing, delivery failures once per stream, and the first callback exception |
| `info` | the above, plus notes that are not failures, such as the exit summary for a stream that delivered successfully |
| `debug` | the above, plus every occurrence of a repeating failure, not just the first |

`OMNISTAT_TRACE_LOG_OUTPUT` selects where those messages go. `stderr` is the
default; anything other than `stderr` or `stdout` is treated as a path
*prefix*, with `.<hostname>.<pid>` appended so that the ranks sharing a node
each write their own file rather than overwriting one another.

### Exit Summary

When the application exits, each trace stream writes a summary line. By default
these only appear if data was lost; set `OMNISTAT_TRACE_LOG_LEVEL=info` to see
them on every run.

```
[hostname][12345][omnistat] kernel trace summary: 1234/1234 records, 12/12 flushes, POST avg 1.423ms max 8.31ms
```
