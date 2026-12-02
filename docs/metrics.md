# Metrics available

<style>
/* Give every metric table on this page a shared fixed first-column width so
   adjacent tables line up on the same boundary instead of each auto-sizing to
   its own longest metric name. 24rem fits the longest name on the page
   (omnistat_host_cpu_aggregate_core_utilization) without wrapping. Kept inline
   here rather than in static/omnistat.css so the rule stays scoped to this page. */
#metrics-available table.table {
    table-layout: fixed;
    width: 100%;
}
#metrics-available table.table th:first-child,
#metrics-available table.table td:first-child {
    width: 24rem;
}
</style>

Omnistat supports multiple embedded data collectors to aggregate a large
collection of metrics from a variety of system sources. Many of the available
data collectors are optional and can be enabled via runtime configuration
settings (for example, via [omnistat.default](https://github.com/ROCm/omnistat/blob/main/omnistat/config/omnistat.default)). The sections and tables that follow serve to outline major data
collector variants, their associated runtime configuration control options, and
a comprehensive list of specific metric names defined for each collector.

Note that Omnistat metrics generally fall into one of the two following types:

- **Node-level metrics**: These are reported once per node and are designated
 with a *Node Metric* heading.
- **GPU-level metrics**: These are reported for each individual GPU on a node
  and include a `card` label to distinguish between them. These metric types are denoted
  with a *GPU Metric* heading.

In addition, an optional [External](#external) data collector is available to
load additional site-specific metrics not included directly in Omnistat.

Two of the collectors below, [Hardware Counters](#hardware-counters) and
[Tracing](#tracing), require additional setup beyond a runtime configuration
flag. That setup, along with their configuration options, is
covered in [Advanced Profiling](./advanced-profiling.md).

<hr style="border: 1px solid black;">

## ROCm

This core data collector provides essential metrics for monitoring AMD Instinct™ GPUs covering utilization, memory usage,
power consumption, frequencies, and temperature. These metrics can be
collected using the ROCm System Management Interface (ROCm SMI) or the AMD
System Management Interface (AMD SMI) and are fundamental for assessing GPU
health and performance.

**Collector**: `enable_rocm_smi` or `enable_amd_smi`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rocm_num_gpus`         | Number of GPUs in the node.         |

| GPU Metric                        | Description                          |
| :-------------------------------- | :----------------------------------- |
| `rocm_version_info`               | GPU model and versioning information for GPU driver and Video BIOS (VBIOS). Labels: `driver_ver`, `vbios`, `type`, `serial`. |
| `rocm_utilization_percentage`     | GPU utilization (%). |
| `rocm_vram_used_percentage`       | Memory utilization (%). |
| `rocm_vram_busy_percentage`       | Memory controller activity (%). |
| `rocm_vram_total_bytes`           | Total GPU memory (bytes). |
| `rocm_average_socket_power_watts` | Average socket power (W). |
| `rocm_energy_joules`              | Cumulative energy consumption (J). Data is accumulated since last GPU driver load. |
| `rocm_sclk_clock_mhz`             | GPU clock speed (MHz). |
| `rocm_mclk_clock_mhz`             | Memory clock speed (MHz). |
| `rocm_temperature_celsius`        | GPU temperature (°C). Labels: `location`. |
| `rocm_temperature_memory_celsius` | Memory temperature (°C). Labels: `location`. |

<hr style="border: 1px solid black;">

## Resource manager

The resource manager data collector links system-level monitoring data with specific
jobs running on the system. This is essential for attributing resource usage
to individual users or applications.

**Collector**: `enable_rms`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rmsjob_info`           | Resource manager info metric tracking running jobs. When a job is running, the `jobid` label is different than the empty string. Labels: `jobid`, `user`, `partition`, `nodes`, `batchflag`, `jobstep`, `type`. |

<hr style="border: 1px solid black;">

## Host

The host data collector optionally gathers host-oriented data including CPU and
memory utilization statistics along with general I/O metrics.

**Collector**: `enable_host_metrics`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_host_boot_time_seconds` | Node boot time (seconds since epoch). |
| `omnistat_host_mem_total_bytes`| Total host memory available (bytes). |
| `omnistat_host_mem_available_bytes` | Currently available host memory (bytes). This is typically the amount of memory available for allocation to new processes.|
| `omnistat_host_mem_free_bytes` | Free host memory available (bytes). This represents the amount of physical RAM that is currently unused - it's generally smaller than `omnistat_host_mem_available_bytes` due to caching. |
| `omnistat_host_cpu_num_physical_cores` | Number of physical CPU cores. |
| `omnistat_host_cpu_num_logical_cores` | Number of logical CPU cores. |
| `omnistat_host_cpu_aggregate_core_utilization` | Instantaneous number of busy CPU cores. Typical range varies from 0 (no load) to num_logical_cores (max load). |
| `omnistat_host_cpu_load1` | 1-minute CPU load average. This is identical to 1-minute load reported by `uptime`. |
| `omnistat_host_io_read_local_total_bytes` | Total block-level data read from **local** physical disks (bytes).|
| `omnistat_host_io_write_local_total_bytes` | Total block-level data written to **local** physical disk (bytes). |

### Process-based I/O

**Collector**: `enable_host_metrics`
<br/>
**Collector options**: `enable_proc_io_stats`

The default I/O tracking mechanism above tracks node-local I/O to physical
disks. Consequently, it doesn't have visibility to I/O directed at
network-based file systems (for example, NFS, Lustre, or Vast) that are
common in large production clusters. To enable tracking of all I/O (**including
network-based**), the host collector includes an optional mechanism to track I/O
of individual processes at the syscall level. This requires access to scan
relevant files in `/proc` and is generally appropriate for use in {ref}`User-mode <user-vs-system>`
execution where Omnistat is running under the same user ID as the application.

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_host_io_read_total_bytes` | Total data read by visible processes (bytes). This metric tracks I/O at the syscall level and includes both local and network I/O. Labels: `pid`, `cmd`.|
| `omnistat_host_io_write_total_bytes` | Total data written by visible processes (bytes). This metric tracks I/O at the syscall level and includes both local and network I/O. Labels: `pid`, `cmd`.|

<hr style="border: 1px solid black;">

## RAS

The RAS (Reliability, Availability, Serviceability) collection mechanism is an
optional capability of the ROCm data collectors and provides information
about ECC errors in different GPU blocks. There are three types of ECC errors
available for tracking:
- Correctable: Single-bit errors that are automatically corrected by the
  hardware. These don't cause data corruption or affect functionality.
- Uncorrectable: Multi-bit errors that can't be corrected by the hardware.
  These can lead to data corruption and system instability.
- Deferred: Multi-bit errors that can't be corrected by the hardware but can
  be flagged or isolated. These need to be handled to ensure data integrity
  and system stability.

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_ras_ecc`

| GPU Metric                               | Description                          |
| :--------------------------------------- | :----------------------------------- |
| `rocm_ras_umc_correctable_count`         | Correctable errors in the Unified Memory Controller block. |
| `rocm_ras_sdma_correctable_count`        | Correctable errors in the System Direct Memory Access block. |
| `rocm_ras_gfx_correctable_count`         | Correctable errors in the Graphics Processing Unit block. |
| `rocm_ras_mmhub_correctable_count`       | Correctable errors in the Multi Media Hub block. |
| `rocm_ras_pcie_bif_correctable_count`    | Correctable errors in the PCIe Bifurcation block. |
| `rocm_ras_hdp_correctable_count`         | Correctable errors in the Host Data Path block. |
| `rocm_ras_xgmi_wafl_correctable_count`   | Correctable errors in the External Global Memory Interconnect block. |
| `rocm_ras_umc_uncorrectable_count`       | Uncorrectable errors in the Unified Memory Controller block. |
| `rocm_ras_sdma_uncorrectable_count`      | Uncorrectable errors in the System Direct Memory Access block. |
| `rocm_ras_gfx_uncorrectable_count`       | Uncorrectable errors in the Graphics Processing Unit block. |
| `rocm_ras_mmhub_uncorrectable_count`     | Uncorrectable errors in the Multi Media Hub block. |
| `rocm_ras_pcie_bif_uncorrectable_count`  | Uncorrectable errors in the PCIe Bifurcation block. |
| `rocm_ras_hdp_uncorrectable_count`       | Uncorrectable errors in the Host Data Path block. |
| `rocm_ras_xgmi_wafl_uncorrectable_count` | Uncorrectable errors in the External Global Memory Interconnect block. |
| `rocm_ras_umc_deferred_count`            | Deferred\* errors in the Unified Memory Controller block. |
| `rocm_ras_sdma_deferred_count`           | Deferred\* errors in the System Direct Memory Access block. |
| `rocm_ras_gfx_deferred_count`            | Deferred\* errors in the Graphics Processing Unit block. |
| `rocm_ras_mmhub_deferred_count`          | Deferred\* errors in the Multi Media Hub block. |
| `rocm_ras_pcie_bif_deferred_count`       | Deferred\* errors in the PCIe Bifurcation block. |
| `rocm_ras_hdp_deferred_count`            | Deferred\* errors in the Host Data Path block. |
| `rocm_ras_xgmi_wafl_deferred_count`      | Deferred\* errors in the External Global Memory Interconnect block. |

> \*Note: Deferred RAS ECC counts are only available with `enable_amd_smi`, and not with `enable_rocm_smi`.

<hr style="border: 1px solid black;">

## Occupancy

The occupancy collection mechanism is another optional capability of the ROCm data collectors that provides insight to help understand how the GPU's compute units (CUs)
are being utilized. It represents the ratio of active wavefronts to the
maximum number of wavefronts that a CU can handle simultaneously.

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_cu_occupancy`

| GPU Metric                    | Description                          |
| :---------------------------- | :----------------------------------- |
| `rocm_num_compute_units`      | Number of compute units. |
| `rocm_compute_unit_occupancy` | Number of used compute units. |

<hr style="border: 1px solid black;">

## xGMI

The xGMI (External Global Memory Interconnect) data collector provides metrics
for monitoring the total data transferred over the GPU-to-GPU high-speed
interconnect. These metrics accumulate over time and are reset upon driver
load.

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_xgmi`

| GPU Metric                            | Description                           |
| :------------------------------------ | :------------------------------------ |
| `rocm_xgmi_total_read_kilobytes`      | Total data read from all xGMI links (KB).  |
| `rocm_xgmi_total_write_kilobytes`     | Total data written to all xGMI links (KB). |

<hr style="border: 1px solid black;">

## VCN

The VCN (Video Core Next) collection mechanism is an optional capability of
the AMD SMI data collector that provides metrics for monitoring video decoding
operations on AMD GPUs. GPUs can contain multiple VCN engines to handle
parallel video decoding workloads.

```{note}
The VCN collector requires enabling the AMD SMI collector (`enable_amd_smi`).
It is **not** supported by the ROCm SMI collector (`enable_rocm_smi`).
```

**Collectors**: `enable_amd_smi`, `enable_vcn`

| GPU Metric                                    | Description                          |
| :-------------------------------------------- | :----------------------------------- |
| `rocm_average_decoder_utilization_percentage` | Decoder utilization averaged across all engines in the GPU (%). |

<hr style="border: 1px solid black;">

## Power cap

The power cap collection mechanism is an optional capability of the ROCm data
collectors that reports the maximum power limit currently configured for each
GPU. This is primarily of interest on systems where the cap is adjusted from
its default value, as it allows measured power draw to be interpreted relative
to the limit in force.

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_power_cap`

| GPU Metric              | Description                          |
| :---------------------- | :----------------------------------- |
| `rocm_power_cap_watts`  | Maximum power cap of the device (W). |

<hr style="border: 1px solid black;">

## Throttling events

The event data collector tracks thermal throttling events reported by the GPU
driver. Events are gathered asynchronously on a per-GPU basis and the resulting
metric is a cumulative count that begins at zero each time the Omnistat
monitor starts.

```{note}
The event collector reads from the AMD SMI library directly and can be combined
with either SMI data collector. It does, however, require AMD SMI to be
available even when `enable_rocm_smi` is in use.
```

**Collector**: `enable_events`

| GPU Metric              | Description                          |
| :---------------------- | :----------------------------------- |
| `rocm_throttle_events`  | Number of throttling events detected. |

<hr style="border: 1px solid black;">

## Hardware counters

The ROCprofiler data collector provides access to low-level GPU hardware
counters for in-depth performance analysis. Counters are collected by sampling
the GPUs at the device level with minimal impact on application performance.

This collector requires building the hardware counters extension, as described
under Optional component(s) for {ref}`system-mode <optional-components>` or
{ref}`user-mode <user-optional-components>`, along with performance monitoring
privileges and a counter profile that selects which counters to collect. Which counters are available and how they're distributed across the
GPUs of a node is controlled by the `profile` option. See [Advanced
Profiling](./advanced-profiling.md#hardware-counters) for setup and
configuration details.

**Collector**: `enable_rocprofiler`
<br/>
**Collector options**: `profile`

| GPU Metric                                    | Description                          |
| :-------------------------------------------- | :----------------------------------- |
| `omnistat_hardware_counter`                   | GPU hardware counter value from ROCprofiler. Labels: `source`, `name`. |

<hr style="border: 1px solid black;">

## Tracing

Omnistat provides two GPU tracing streams from a single library: kernel
dispatches, recording kernel names and execution durations, and RCCL
communication, recording the collective calls an application makes and the
communicators it creates.

The library must be built as described under {ref}`Optional component(s)
<user-optional-components>` and loaded into the application being monitored.
Each stream is traced when its collector is enabled. See
[Advanced Profiling](./advanced-profiling.md#tracing) for setup and
configuration details.

### Kernel dispatches

Per-kernel time series that enable detailed analysis of GPU workload
composition over time.

**Collector**: `enable_kernel_trace`
<br/>
**Availability**: user-mode only

| GPU Metric | Description |
| :--- | :--- |
| `omnistat_kernel_dispatch_count` | Cumulative number of kernel dispatches. Labels: `kernel`. |
| `omnistat_kernel_total_duration_ns` | Cumulative kernel execution time (ns). Labels: `kernel`. |

| Node Metric | Description |
| :--- | :--- |
| `omnistat_kernel_late_records` | Cumulative number of dispatch records that couldn't be recorded because their time bin was outside the range the collector still accepts. A rising value usually means records are arriving later than the collector's hold window allows. This is an Omnistat bookkeeping metric and doesn't affect GPU execution. |

### RCCL communication

Communication activity from [RCCL](https://github.com/ROCm/rccl), the collective
communication library used by distributed workloads. Only the calls themselves
are recorded, not the GPU execution time of the resulting kernels. Communicator
teardown isn't tracked.

**Collector**: `enable_rccl_trace`
<br/>
**Availability**: user-mode only

| GPU Metric | Description |
| :--- | :--- |
| `omnistat_rccl_collective_count` | Cumulative number of RCCL communication calls. Labels: `collective`, `datatype`, `size_bucket`, `comm_size`. |
| `omnistat_rccl_collective_total_bytes` | Cumulative logical message bytes (element count multiplied by datatype size) passed to RCCL collective calls. Labels: `collective`, `datatype`, `size_bucket`, `comm_size`. |
| `omnistat_rccl_comm_created_count` | Cumulative number of communicators created, sliced by communicator size. Labels: `nranks`. |
| `omnistat_rccl_comm_init_total_duration_ns` | Cumulative wall-clock time spent inside communicator creation calls (ns). Because creation synchronizes across ranks, this is dominated by waiting for the last rank to arrive, so it reflects rank startup skew more than RCCL setup cost. |

| Node Metric | Description |
| :--- | :--- |
| `omnistat_rccl_late_records` | Cumulative number of RCCL records that couldn't be recorded because their time bin was outside the range the collector still accepts. A rising value usually means records are arriving later than the collector's hold window allows. The count is reported per node rather than per `card`. |

Label values are:

- `collective`: RCCL operation without the `nccl` prefix, one of `AllReduce`,
  `AllGather`, `Broadcast`, `Reduce`, `ReduceScatter`, `Send`, or `Recv`. These
  are the only communication calls intercepted, along with communicator
  creation. Other entry points, including `ncclAllToAll` and `ncclAllToAllv`,
  aren't traced. Frameworks that implement all-to-all as groups of `ncclSend`
  and `ncclRecv` are captured, but appear as independent `Send` and `Recv`
  records.
- `datatype`: element type of the message, such as `float32` or `bfloat16`.
  Unrecognized RCCL datatypes appear as `dtypeN` for the raw enum value `N`, and
  are counted as zero bytes in the smallest size bucket.
- `size_bucket`: upper bound of the message size, from `4K` through `4G`, or
  `inf` for anything larger.
- `comm_size` and `nranks`: number of ranks in the communicator, or `unknown`
  when it can't be determined. `comm_size` labels collectives, `nranks` labels
  communicator creation.

<hr style="border: 1px solid black;">

## Network

The network data collector enables metrics providing information about data
transfers for each network interface detected in the host platform. Every
interface carries a `device_class` label naming the type it was detected as:

- `net`: Ethernet and other standard IP interfaces.
- `infiniband`: InfiniBand.
- `cxi`: HPE (Hewlett Packard Enterprise) Slingshot.
- `ionic`: AMD Pensando AI NICs (for example, Pollara).
- `bnxt_re`: Broadcom RoCE NICs (for example, Thor).

**Collector**: `enable_network`

| Node Metric                 | Description                          |
| :-------------------------- | :----------------------------------- |
| `omnistat_network_tx_bytes` | Total bytes transmitted by network interface. Labels: `device_class`, `interface`. |
| `omnistat_network_rx_bytes` | Total bytes received by network interface. Labels: `device_class`, `interface`. |

RoCE NICs that report via sysfs `hw_counters` (`ionic`, `bnxt_re`) expose
additional throughput and fabric-health metrics. Availability depends on the
counters the driver publishes.

The ECN (Explicit Congestion Notification) and CNP (Congestion Notification Packet) metrics are the two ends of the same DCQCN (Data Center Quantized Congestion Notification) feedback loop: a
receiver counts ECN-marked packets and answers with a CNP, which the sender
counts as a request to lower its send rate. Both count packets *received*, but
they report congestion in opposite traffic directions.

| Node Metric                 | Network Type | Description                          |
| :-------------------------- | :----------- | :----------------------------------- |
| `omnistat_network_tx_packets` | `ionic`, `bnxt_re` | Total packets transmitted by network interface. |
| `omnistat_network_rx_packets` | `ionic`, `bnxt_re` | Total packets received by network interface. |
| `omnistat_network_rx_out_of_sequence_packets` | `ionic`, `bnxt_re` | Total packets received out of sequence by network interface; typically driven by in-fabric packet loss. |
| `omnistat_network_tx_retransmitted_packets` | `ionic` | Total packets retransmitted by network interface; a fabric packet-loss/congestion indicator. |
| `omnistat_network_rx_discarded_packets` | `bnxt_re` | Total packets dropped on receive by network interface; a packet-loss indicator. |
| `omnistat_network_tx_discarded_packets` | `bnxt_re` | Total packets dropped on transmit by network interface; a packet-loss indicator. |
| `omnistat_network_rx_ecn_marked_packets` | `ionic`, `bnxt_re` | Total packets received carrying the ECN congestion mark; a pre-loss indicator of congestion on **inbound** traffic. |
| `omnistat_network_rx_cnp_packets` | `ionic`, `bnxt_re` | Total congestion notification packets (CNPs) received, each requesting a lower send rate; an indicator of congestion on **outbound** traffic. |

Counters on `ionic` devices are slow to read, so they're sampled in the
background and can be up to one sampling interval old. The `ionic` interval
defaults to half the collection interval, but never below 1 second, and can be
set in seconds with the `ionic_sampling_interval` option in the
`[omnistat.collectors.network]` section.

<hr style="border: 1px solid black;">

## External

The external data collector provides a mechanism to incorporate custom,
site-specific metrics into Omnistat by executing a user-provided script at each
collection interval. The script is expected to write metrics to stdout in
[Prometheus text exposition
format](https://prometheus.io/docs/instrumenting/exposition_formats/#prometheus-text-format)
(one metric per line). Metric names and labels aren't fixed in advance --
they're discovered dynamically from the script output at runtime.

All metrics produced by the external script are automatically tagged with an
`omnistat_external="1"` label to distinguish them from native Omnistat metrics.
Any metric that is **not** present in the script output on a given invocation
will be automatically removed from Omnistat tracking, so metrics can be dynamically added or deleted via this method.

**Collector**: `enable_external`
<br/>
**Collector options**: `script`, `timeout_secs`

### Configuration

The external collector is enabled by setting `enable_external = True` in the
`[omnistat.collectors]` section. Collector options are configured in a
separate `[omnistat.collectors.external]` section where `script` specifies
the path to the executable and `timeout_secs` (default: 10 seconds) controls how
long Omnistat will wait for the script to complete before discarding its
output.

```{eval-rst}
.. code-block:: ini
   :caption: Example configuration

    [omnistat.collectors]
    enable_external = True

    [omnistat.collectors.external]
    script = /path/to/my_metrics.sh
    timeout_secs = 10
```

### Script output format

The script must print metrics to stdout using the following format:

```
metric_name value
metric_name{label1="val1",label2="val2"} value
```

Lines beginning with `#` and empty lines are ignored.

### Example

The following example script emits free disk space metrics for multiple
filesystems, using a label to distinguish between them.

```{eval-rst}
.. code-block:: bash
   :caption: my_metrics.sh

    #!/usr/bin/env bash
    # Emit free space (bytes) for monitored filesystems
    for fs in /home /scratch; do
        free_bytes=$(df --output=avail -B1 "${fs}" | tail -1)
        echo "site_disk_free_bytes{fs=\"${fs}\"} ${free_bytes}"
    done
```

Running the script produces output that Omnistat parses directly:

```{eval-rst}
.. code-block:: console

    $ ./my_metrics.sh
    site_disk_free_bytes{fs="/home"} 524288000000
    site_disk_free_bytes{fs="/scratch"} 1932735283200
```
<hr style="border: 1px solid black;">

## User-supplied

In addition to the collection mechanisms highlighted above, Omnistat has several options for
incorporating user-supplied data for overlay with existing telemetry data. The following
subsections highlight available options including *annotations* and *figures of merit*.

### Annotations

Omnistat allows users to add application-level context to telemetry data using the
`omnistat-annotate` tool. Annotations are managed by the [resource manager](#resource-manager)
collector and can be used to mark specific events or phases within an application, such as the start
and end of a computation, making it easier to correlate performance data with application behavior.
To demonstrate creation of high-level markers from within a job script, the following snippet
highlights annotation of repeated runs of an application with different command-line arguments (where
the argument size is included as text for the annotation).

```{eval-rst}
.. code-block:: bash
   :caption: Example use of high-level annotations in a job script

    for SIZE in 102400 358400 768000; do
        ${OMNISTAT_DIR}/omnistat-annotate --mode start --text  "Size=${SIZE}"
        ./my_app --size ${SIZE}
        ${OMNISTAT_DIR}/omnistat-annotate --mode stop
        sleep 5
    done
```

**Collector**: `enable_rms`
<br/>
**Collector options**: `enable_annotations`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rmsjob_annotations`    | User-provided annotations. Labels: `jobid`, `marker`. |

### Figure of merit

Many iterative applications have a natural notion of progress (for example, time per iteration, GFLOPS
achieved, number of samples processed, number of epochs completed) that can be used to quantify
application performance. Omnistat user-mode supports collection of these figures of merit (FOM)
allowing users to inject custom application performance metrics into the telemetry data stream while
an application is running. By correlating FOM values with system telemetry, users can gain insights
into how specific application performance relates to observed hardware behavior, including power and
energy consumption.

To support this feature, Omnistat exposes a `/fom` REST endpoint that accepts a JSON payload with a
user-supplied FOM name and value; the timestamp is encoded automatically at time of receipt. The
following highlights a CLI example using `curl` to report a GFLOPS measurement:

```{eval-rst}
.. code-block:: bash
   :caption: Example FOM submission using curl

    curl -X POST http://localhost:8001/fom \
      -H "Content-Type: application/json" \
      -d '{"name": "gflops", "value": 511.264069}'
```

For C++ applications, a more efficient approach is to use a header-only HTTP
client such as [cpp-httplib](https://github.com/yhirose/cpp-httplib) to issue
the POST request directly from within the application code:

```{eval-rst}
.. code-block:: cpp
   :caption: Example FOM submission from C++ using cpp-httplib

    #include "httplib.h"
    #include <iostream>
    #include <sstream>

    // Initialize connection to local Omnistat server
    httplib::Client cli("http://localhost:8001");

    // application FOM value (e.g., GFLOPS for current iteration)
    double step_gflops = 134.45;

    // build payload to send FOM to Omnistat endpoint
    std::ostringstream data;
    data << "{\"name\":\"step_gflops\",\"value\":" << step_gflops << "}";

    auto res = cli.Post("/fom", data.str(), "application/json");
    if (!res || res->status < 200 || res->status >= 300) {
        std::cerr << "FOM POST failed\n";
    }
```

Python applications can use the `requests` library to report FOM values natively:

```{eval-rst}
.. code-block:: python
   :caption: Example FOM submission from Python using requests

    import requests

    # application FOM value (e.g., GFLOPS for current iteration)
    step_gflops = 134.45

    # build payload and send FOM to Omnistat endpoint
    payload = {"name": "step_gflops", "value": step_gflops}
    res = requests.post("http://localhost:8001/fom", json=payload)
    if not res.ok:
        print(f"FOM POST failed: {res.status_code}")
```

**Availability**: user-mode only

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_fom`          | Application-supplied figure of merit value. Labels: `instance`, `name`. |

