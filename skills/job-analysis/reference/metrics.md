# Metric Reference

**GPU Metrics** (per-GPU, include `card` label):
| Metric | Description |
|--------|-------------|
| `rocm_utilization_percentage` | GPU compute utilization (%) |
| `rocm_vram_used_percentage` | GPU memory utilization (%) |
| `rocm_vram_total_bytes` | Total GPU memory (bytes) |
| `rocm_average_socket_power_watts` | Average socket power (W) |
| `rocm_sclk_clock_mhz` | GPU clock speed (MHz) |
| `rocm_mclk_clock_mhz` | Memory clock speed (MHz) |
| `rocm_temperature_celsius` | GPU temperature (C) |
| `rocm_temperature_memory_celsius` | Memory temperature (C) |

**Host Metrics** (per-node):
| Metric | Type | Description |
|--------|------|-------------|
| `rocm_num_gpus` | gauge | Number of GPUs in the node |
| `omnistat_host_cpu_aggregate_core_utilization` | gauge | Instantaneous busy CPU cores (0 to num_logical_cores) |
| `omnistat_host_cpu_load1` | gauge | 1-minute CPU load average |
| `omnistat_host_mem_available_bytes` | gauge | Available host memory (bytes) |
| `omnistat_host_mem_free_bytes` | gauge | Free host memory (bytes) |
| `omnistat_host_mem_total_bytes` | gauge | Total host memory (bytes) |
| `omnistat_host_io_read_local_total_bytes` | counter | Local disk reads (bytes, cumulative) |
| `omnistat_host_io_write_local_total_bytes` | counter | Local disk writes (bytes, cumulative) |

**Network Metrics** (per-node, per-interface via `interface` label):
| Metric | Type | Description |
|--------|------|-------------|
| `omnistat_network_tx_bytes` | counter | Bytes transmitted (cumulative) |
| `omnistat_network_rx_bytes` | counter | Bytes received (cumulative) |

**Vendor Metrics** (per-node, node-level power from platform BMC, `vendor` label):
| Metric | Type | Description |
|--------|------|-------------|
| `omnistat_vendor_power_watts` | gauge | Total node power (W) |
| `omnistat_vendor_accel_power_watts` | gauge | Accelerator (GPU) power (W) |
| `omnistat_vendor_cpu_power_watts` | gauge | CPU power (W) |
| `omnistat_vendor_memory_power_watts` | gauge | Memory power (W) |
| `omnistat_vendor_energy_joules` | counter | Total node energy (J, cumulative) |
| `omnistat_vendor_accel_energy_joules` | counter | Accelerator energy (J, cumulative) |
| `omnistat_vendor_cpu_energy_joules` | counter | CPU energy (J, cumulative) |
| `omnistat_vendor_memory_energy_joules` | counter | Memory energy (J, cumulative) |

**GPU Cumulative Counters** (compute delta for rates):
| Metric | Description |
|--------|-------------|
| `rocm_xgmi_total_read_kilobytes` | xGMI data read (KB, cumulative) |
| `rocm_xgmi_total_write_kilobytes` | xGMI data written (KB, cumulative) |
