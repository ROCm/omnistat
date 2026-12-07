# Metric Reference

Metrics Omnistat can collect, copied from Omnistat's *Metrics Available* documentation so this skill works offline. The last two sections cover metrics `omnistat-inspect` reads that the main documentation does not list.

Every series carries an `instance` label (the node). Metrics in **GPU Metric** tables also carry a `card` label, which the tables leave implicit; include it when querying per GPU. A metric is absent when its collector was off.

**Contents:** ROCm · Resource Manager · Host · Process-based I/O · RAS · Occupancy · xGMI · VCN · Hardware Counters · Kernel Dispatches · RCCL Communication · Network · External · Annotations · Figure of Merit · Vendor node power · Omnistat bookkeeping

## ROCm

**Collector**: `enable_rocm_smi` or `enable_amd_smi`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rocm_num_gpus`         | Number of GPUs in the node.          |

| GPU Metric                        | Description                          |
| :-------------------------------- | :----------------------------------- |
| `rocm_version_info`               | GPU model and versioning information for GPU driver and VBIOS. Labels: `driver_ver`, `vbios`, `type`, `serial`. |
| `rocm_utilization_percentage`     | GPU utilization (%). |
| `rocm_vram_used_percentage`       | Memory utilization (%). |
| `rocm_vram_busy_percentage`       | Memory controller activity (%): an activity level, not a share of peak HBM bandwidth. |
| `rocm_vram_total_bytes`           | Total GPU memory (bytes). |
| `rocm_average_socket_power_watts` | Average socket power (W). |
| `rocm_energy_joules`              | Cumulative energy consumption (J). Data is accumulated since last GPU driver load. |
| `rocm_sclk_clock_mhz`             | GPU clock speed (MHz). |
| `rocm_mclk_clock_mhz`             | Memory clock speed (MHz). |
| `rocm_temperature_celsius`        | GPU temperature (°C). Labels: `location`. |
| `rocm_temperature_memory_celsius` | Memory temperature (°C). Labels: `location`. |

## Resource Manager

**Collector**: `enable_rms`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rmsjob_info`           | Resource manager info metric tracking running jobs. When a job is running, the `jobid` label is different than the empty string. Labels: `jobid`, `user`, `partition`, `nodes`, `batchflag`, `jobstep`, `type`. |

## Host

**Collector**: `enable_host_metrics`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_host_boot_time_seconds` | Node boot time (seconds since epoch). |
| `omnistat_host_mem_total_bytes`| Total host memory available (bytes). |
| `omnistat_host_mem_available_bytes` | Currently available host memory (bytes). This is typically the amount of memory available for allocation to new processes.|
| `omnistat_host_mem_free_bytes` | Free host memory available (bytes). This represents the amount of physical RAM that is currently unused - it is generally smaller than `omnistat_host_mem_available_bytes` due to caching. |
| `omnistat_host_cpu_num_physical_cores` | Number of physical CPU cores. |
| `omnistat_host_cpu_num_logical_cores` | Number of logical CPU cores. |
| `omnistat_host_cpu_aggregate_core_utilization` | Instantaneous number of busy CPU cores. Typical range varies from 0 (no load) to num_logical_cores (max load). |
| `omnistat_host_cpu_load1` | 1-minute CPU load average. This is identical to 1-minute load reported by `uptime`. |
| `omnistat_host_io_read_local_total_bytes` | Total block-level data read from **local** physical disks (bytes).|
| `omnistat_host_io_write_local_total_bytes` | Total block-level data written to **local** physical disk (bytes). |

## Process-based I/O

**Collector**: `enable_host_metrics`
**Collector options**: `enable_proc_io_stats`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_host_io_read_total_bytes` | Total data read by visible processes (bytes). This metric tracks I/O at the syscall level and includes both local and network I/O. Labels: `pid`, `cmd`.|
| `omnistat_host_io_write_total_bytes` | Total data written by visible processes (bytes). This metric tracks I/O at the syscall level and includes both local and network I/O. Labels: `pid`, `cmd`.|

## RAS

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_ras_ecc`

| GPU Metric | Description |
| :--------- | :---------- |
| `rocm_ras_<block>_correctable_count` | Correctable errors: single-bit, corrected by the hardware; no data corruption. |
| `rocm_ras_<block>_uncorrectable_count` | Uncorrectable errors: multi-bit, can corrupt data and destabilize the system. |
| `rocm_ras_<block>_deferred_count` | Deferred errors: multi-bit, flagged or isolated. Only with `enable_amd_smi`. |

`<block>` is one of `umc` (Unified Memory Controller), `sdma` (System Direct Memory Access), `gfx` (Graphics Processing Unit), `mmhub` (Multi Media Hub), `pcie_bif` (PCIe Bifurcation), `hdp` (Host Data Path), `xgmi_wafl` (External Global Memory Interconnect).

## Occupancy

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_cu_occupancy`

| GPU Metric                    | Description                          |
| :---------------------------- | :----------------------------------- |
| `rocm_num_compute_units`      | Number of compute units. |
| `rocm_compute_unit_occupancy` | Number of used compute units. |

## xGMI

**Collectors**: `enable_rocm_smi` or `enable_amd_smi`, `enable_xgmi`

| GPU Metric                            | Description                           |
| :------------------------------------ | :------------------------------------ |
| `rocm_xgmi_total_read_kilobytes`      | Total data read from all xGMI links (KB).   |
| `rocm_xgmi_total_write_kilobytes`     | Total data written to all xGMI links (KB).  |

## VCN

**Collectors**: `enable_amd_smi`, `enable_vcn`

| GPU Metric                                    | Description                          |
| :-------------------------------------------- | :----------------------------------- |
| `rocm_average_decoder_utilization_percentage` | Decoder utilization averaged across all engines in the GPU (%). |

## Hardware Counters

**Collector**: `enable_rocprofiler`
**Collector options**: `profile`

| GPU Metric                                    | Description                          |
| :-------------------------------------------- | :----------------------------------- |
| `omnistat_hardware_counter`                   | GPU hardware counter value from ROCprofiler. Labels: `source`, `name`. |

## Kernel Dispatches

**Collector**: `enable_kernel_trace`

| GPU Metric | Description |
| :--- | :--- |
| `omnistat_kernel_dispatch_count` | Cumulative number of kernel dispatches. Labels: `kernel`. |
| `omnistat_kernel_total_duration_ns` | Cumulative kernel execution time (ns). Labels: `kernel`. |

| Node Metric | Description |
| :--- | :--- |
| `omnistat_kernel_late_records` | Cumulative number of dispatch records that could not be recorded because their time bin was outside the range the collector still accepts. A rising value usually means records are arriving later than the collector's hold window allows. This is an Omnistat bookkeeping metric and does not affect GPU execution. |

## RCCL Communication

**Collector**: `enable_rccl_trace`

| GPU Metric | Description |
| :--- | :--- |
| `omnistat_rccl_collective_count` | Cumulative number of RCCL communication calls. Labels: `collective`, `datatype`, `size_bucket`, `comm_size`. |
| `omnistat_rccl_collective_total_bytes` | Cumulative logical message bytes (element count multiplied by datatype size) passed to RCCL collective calls. Labels: `collective`, `datatype`, `size_bucket`, `comm_size`. |
| `omnistat_rccl_comm_created_count` | Cumulative number of communicators created, sliced by communicator size. Labels: `nranks`. |
| `omnistat_rccl_comm_init_total_duration_ns` | Cumulative wall-clock time spent inside communicator creation calls (ns), sliced by communicator size. Because creation synchronizes across ranks, this is dominated by waiting for the last rank to arrive, so it reflects rank startup skew more than RCCL setup cost. Labels: `nranks`. |

| Node Metric | Description |
| :--- | :--- |
| `omnistat_rccl_late_records` | Cumulative number of RCCL records that could not be recorded because their time bin was outside the range the collector still accepts. A rising value usually means records are arriving later than the collector's hold window allows. The count is reported per node rather than per `card`. |

## Network

**Collector**: `enable_network`

| Node Metric                 | Description                          |
| :-------------------------- | :----------------------------------- |
| `omnistat_network_tx_bytes` | Total bytes transmitted by network interface. Labels: `device_class`, `interface`. |
| `omnistat_network_rx_bytes` | Total bytes received by network interface. Labels: `device_class`, `interface`. |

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

## External

**Collector**: `enable_external`
**Collector options**: `script`, `timeout_secs`

Custom, site-specific metrics written by a user-provided script at each collection interval. Names and labels are not fixed in advance; every such series carries an `omnistat_external="1"` label.

## Annotations

**Collector**: `enable_rms`
**Collector options**: `enable_annotations`

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `rmsjob_annotations`    | User-provided annotations. Labels: `jobid`, `marker`. |

## Figure of Merit

| Node Metric             | Description                          |
| :---------------------- | :----------------------------------- |
| `omnistat_fom`          | Application-supplied figure of merit value. Labels: `instance`, `name`. |

## Vendor node power

Site-specific (HPE Cray `pm_counters`), documented on Omnistat's Frontier site page rather than the main metrics page. GPU metrics are indexed by an `accel` label whose order may differ from ROCm's `card`.

**Collector**: `enable_vendor_counters`

| Node Metric | Description |
| :---------- | :---------- |
| `omnistat_vendor_energy_joules` | Total node energy consumption (J). Labels: `vendor`. |
| `omnistat_vendor_power_watts` | Instantaneous total node power draw (W). Labels: `vendor`. |
| `omnistat_vendor_cpu_energy_joules` | Cumulative CPU energy (J). Labels: `vendor`. |
| `omnistat_vendor_cpu_power_watts` | Instantaneous CPU power (W). Labels: `vendor`. |
| `omnistat_vendor_memory_energy_joules` | Cumulative system memory energy (J). Labels: `vendor`. |
| `omnistat_vendor_memory_power_watts` | Instantaneous system memory power (W). Labels: `vendor`. |

| GPU Metric | Description |
| :--------- | :---------- |
| `omnistat_vendor_accel_energy_joules` | Cumulative accelerator (GPU) energy (J) for each device. Labels: `vendor`, `accel`. |
| `omnistat_vendor_accel_power_watts` | Instantaneous accelerator (GPU) power (W) for each device. Labels: `vendor`, `accel`. |

## Omnistat bookkeeping

Emitted by Omnistat itself to describe and time the collection; not listed on the main metrics page.

| Node Metric | Description |
| :---------- | :---------- |
| `omnistat_info` | Collector identity. Labels: `mode` (`system` or `user`), `schema`, `version`; in user mode also `interval_secs` and `push_interval_secs`. `omnistat-inspect` reads the sampling interval and version from it. |
| `omnistat_perf_runtime_seconds` | Time to complete one data-collection sample (s). Labels: `collector` (per-collector timings when `enable_perf_collector_subtimers` is set). |
| `omnistat_perf_push_seconds` | Time to start a push of buffered samples to the TSDB (s). User mode. |
| `omnistat_perf_push_background_seconds` | Duration of the previous background push to the TSDB (s). User mode; the push-health checks read it. |
| `omnistat_perf_push_data_bytes` | Size of the previous push (bytes). User mode. |
