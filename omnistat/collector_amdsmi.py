# -------------------------------------------------------------------------------
# MIT License
#
# Copyright (c) 2023 - 2026 Advanced Micro Devices, Inc. All Rights Reserved.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
# -------------------------------------------------------------------------------

"""amd-smi based data collector

Implements a number of prometheus gauge metrics based on GPU data collected from
the amd-smi Python library interface.  The ROCm runtime must be pre-installed to use
this data collector. This data collector gathers statistics on a per GPU basis and
exposes metrics with a "rocm" prefix with individual cards denoted by labels. The
following highlights example metrics:

rocm_vram_total_bytes{card="0",kfd_id="28511"} 3.4342961152e+010
rocm_temperature_celsius{card="0",kfd_id="28511",location="edge"} 42.0
rocm_temperature_memory_celsius{card="0",kfd_id="28511",location="hbm_0"} 46.0
rocm_utilization_percentage{card="0",kfd_id="28511"} 0.0
rocm_vram_used_percentage{card="0",kfd_id="28511"} 0.0
rocm_vram_busy_percentage{card="0",kfd_id="28511"} 22.0
rocm_average_socket_power_watts{card="0",kfd_id="28511"} 35.0
rocm_energy_joules{card="0",kfd_id="28511"} 2.6181130255356e+07
rocm_mlck_clock_mhz{card="0",kfd_id="28511"} 1200.0
rocm_slck_clock_mhz{card="0",kfd_id="28511"} 300.0
"""

import configparser
import logging
import sys
from pathlib import Path

import packaging.version
from prometheus_client import Gauge

from omnistat.collector_base import Collector
from omnistat.utils import (
    count_compute_units,
    get_amdsmi_module,
    get_occupancy,
    gpu_index_mapping_based_on_guids,
)

# Shared amdsmi module
smi = get_amdsmi_module()


def check_min_version(minVersion):
    localVer = smi.amdsmi_get_lib_version()
    # deal with evolving API
    if "year" in localVer:
        localVerString = ".".join([str(localVer["year"]), str(localVer["major"]), str(localVer["minor"])])
    elif "major" in localVer and "release" in localVer:
        localVerString = ".".join([str(localVer["major"]), str(localVer["minor"]), str(localVer["release"])])
    else:
        logging.error("ERROR: Unable to determine amdsmi library version")
        sys.exit(4)
    vmin = packaging.version.Version(minVersion)
    vloc = packaging.version.Version(localVerString)
    if vloc < vmin:
        logging.error("")
        logging.error("ERROR: Minimum amdsmi version not met.")
        logging.error("--> Detected version = %s (>= %s required)" % (vloc, vmin))
        logging.error("")
        sys.exit(4)
    else:
        logging.info("--> library version = %s" % vloc)


def is_positive_int(s):
    try:
        return int(s) > 0
    except:
        return False


class AMDSMI(Collector):

    def __init__(self, config: configparser.ConfigParser):
        """Initialize the AMD SMI data collector.

        Args:
            config (configparser.ConfigParser): Cached copy of runtime configuration.
        """

        logging.debug("Initializing AMD SMI data collector")
        self.__prefix = "rocm_"
        self.__num_gpus = 0
        self.__devices = []
        self.__GPUMetrics = {}
        self.__metricMapping = {}
        self.__eccBlocks = {}
        self.__ecc_ras_monitoring = config["omnistat.collectors"].getboolean("enable_ras_ecc", True)
        self.__power_cap_monitoring = config["omnistat.collectors"].getboolean("enable_power_cap", False)
        self.__cu_occupancy_monitoring = config["omnistat.collectors"].getboolean("enable_cu_occupancy", False)
        self.__xgmi_monitoring = config["omnistat.collectors"].getboolean("enable_xgmi", False)
        self.__vcn_monitoring = config["omnistat.collectors"].getboolean("enable_vcn", False)

    def get_gpu_metrics(self, device):
        """Make GPU metric query and return dicts of tracked metrics"""
        simple_metrics = {}
        source_metrics = {}
        avg_metrics = {}
        sum_metrics = {}

        result = smi.amdsmi_get_gpu_metrics_info(device)

        for metricName, smiName in self.__metricMapping.items():
            simple_metrics[metricName] = result[smiName]

        for metricName, smiName in self.__sourceMetricMapping.items():
            source_metrics[metricName] = result[smiName]

        for metricName, (smiName, _) in self.__sumMetricMapping.items():
            sum_metrics[metricName] = result[smiName]

        for metricName, (smiName, _) in self.__avgMetricMapping.items():
            avg_metrics[metricName] = result[smiName]

        return simple_metrics, source_metrics, sum_metrics, avg_metrics

    def registerMetrics(self):
        """Query number of devices and register metrics of interest"""

        global smi
        smi = get_amdsmi_module()
        try:
            smi.amdsmi_init()
            logging.info("AMD SMI library API initialized")
        except:
            logging.error("ERROR: Unable to initialize AMD SMI python library")
            sys.exit(4)

        # verify minimum version met
        check_min_version("24.7.1")

        devices = smi.amdsmi_get_processor_handles()
        self.__devices = devices
        self.__num_gpus = len(devices)
        logging.debug(f"Number of devices = {self.__num_gpus}")

        # Register/set metrics that we do not expect to change

        # number of GPUs
        numGPUs_metric = Gauge(
            self.__prefix + "num_gpus",
            "# of GPUS available on host",
        )
        numGPUs_metric.set(self.__num_gpus)

        # determine GPU index mapping (ie. map kfd indices used by SMI lib to that of HIP_VISIBLE_DEVICES)
        guidMapping = {}
        nodeMapping = {}
        for index, device in enumerate(self.__devices):
            kfd_info = smi.amdsmi_get_gpu_kfd_info(device)
            guidMapping[index] = kfd_info["kfd_id"]
            nodeMapping[index] = kfd_info["node_id"]

        self.__guidMapping = guidMapping
        self.__indexMapping = gpu_index_mapping_based_on_guids(guidMapping, self.__num_gpus)

        # version info metric
        version_metric = Gauge(
            self.__prefix + "version_info",
            "GPU versioning information",
            labelnames=["card", "kfd_id", "driver_ver", "vbios", "type", "serial"],
        )

        for idx, device in enumerate(self.__devices):
            gpuLabel = self.__indexMapping[idx]
            vbios_info = smi.amdsmi_get_gpu_vbios_info(device)
            vbios = vbios_info["part_number"]
            asic_info = smi.amdsmi_get_gpu_asic_info(device)
            devtype = asic_info["market_name"]
            try:
                board_info = smi.amdsmi_get_gpu_board_info(device)
                serial = board_info.get("product_serial", "")
            except Exception:
                serial = ""

            driver_info = smi.amdsmi_get_gpu_driver_info(device)
            gpuDriverVer = driver_info["driver_version"]

            version_metric.labels(
                card=gpuLabel,
                kfd_id=guidMapping[idx],
                driver_ver=gpuDriverVer,
                vbios=vbios,
                type=devtype,
                serial=serial,
            ).set(1)

        # Register memory related metrics
        self.__GPUMetrics["vram_total_bytes"] = Gauge(
            self.__prefix + "vram_total_bytes", "VRAM Memory in Use (%)", labelnames=["card", "kfd_id"]
        )
        self.__GPUMetrics["vram_used_percentage"] = Gauge(
            self.__prefix + "vram_used_percentage", "VRAM Memory in Use (%)", labelnames=["card", "kfd_id"]
        )

        # Register RAS ECC related metrics
        if self.__ecc_ras_monitoring:
            for block in smi.AmdSmiGpuBlock:
                if block == smi.AmdSmiGpuBlock.INVALID:
                    continue

                logging.debug("Checking on %s ECC status.." % block)
                try:
                    status = smi.amdsmi_get_gpu_ecc_status(self.__devices[0], block)
                except smi.AmdSmiException as e:
                    logging.debug(f"Failed to get {str(block.name)} ECC status:\n{e}")
                    continue

                if status != smi.AmdSmiRasErrState.ENABLED:
                    logging.debug(f"RAS counts not enabled for {str(block)}")
                    continue

                # check if queryable
                try:
                    status = smi.amdsmi_get_gpu_ecc_count(self.__devices[0], block)
                    key = "%s" % block.name
                    key = key.removeprefix("AmdSmiGpuBlock.").lower()
                    self.__eccBlocks[key] = block
                    metric = "ras_%s_correctable_count" % key
                    self.__GPUMetrics[metric] = Gauge(
                        self.__prefix + metric,
                        "number of correctable RAS events for %s block (count)" % key,
                        labelnames=["card", "kfd_id"],
                    )
                    metric = "ras_%s_uncorrectable_count" % key
                    self.__GPUMetrics[metric] = Gauge(
                        self.__prefix + metric,
                        "number of uncorrectable RAS events for %s block (count)" % key,
                        labelnames=["card", "kfd_id"],
                    )
                    metric = "ras_%s_deferred_count" % key
                    self.__GPUMetrics[metric] = Gauge(
                        self.__prefix + metric,
                        "number of deferred RAS events for %s block (count)" % key,
                        labelnames=["card", "kfd_id"],
                    )
                except:
                    logging.debug("Skipping RAS definition for %s" % block)

        # Cache valid primary temperature location and register with location label
        dev0 = self.__devices[0]
        for item in smi.AmdSmiTemperatureType:
            try:
                temperature = smi.amdsmi_get_temp_metric(dev0, item, smi.AmdSmiTemperatureMetric.CURRENT)
            except smi.AmdSmiException:
                continue
            if temperature > 0:
                self.__temp_location_index = item
                self.__temp_location_name = item.name.lower()
                logging.info("--> Using primary temperature location at %s" % self.__temp_location_name)
                break
        self.__GPUMetrics["temperature_celsius"] = Gauge(
            self.__prefix + "temperature_celsius", "Temperature (C)", labelnames=["card", "kfd_id", "location"]
        )

        # Cache valid memory temperature location and register with location label
        self.__temp_memory_location_index = None
        dev0 = self.__devices[0]
        for item in smi.AmdSmiTemperatureType:
            if "HBM" in item.name or "VRAM" in item.name:
                try:
                    temperature = smi.amdsmi_get_temp_metric(dev0, item, smi.AmdSmiTemperatureMetric.CURRENT)
                except smi.AmdSmiException:
                    continue
                if temperature > 0:
                    self.__temp_memory_location_index = item
                    self.__temp_memory_location_name = item.name.lower()
                    logging.info("--> Using HBM temperature location at %s" % self.__temp_memory_location_name)
                    break
            else:
                continue

        if self.__temp_memory_location_index:
            self.__GPUMetrics["temperature_memory_celsius"] = Gauge(
                self.__prefix + "temperature_memory_celsius",
                "HBM Temperature (C)",
                labelnames=["card", "kfd_id", "location"],
            )

        # Define mapping from omnistat metric to amdsmi variable names, incuding units where appropriate
        self.__metricMapping = {
            # core GPU metric definitions
            "utilization_percentage": "average_gfx_activity",
            "vram_busy_percentage": "average_umc_activity",
        }

        # Source mappings: depending on architecture, amdsmi reports clock frequencies and socket power
        # via different keys - check here to determine metric availability and log the source as a label
        self.__sourceMetricMapping = {}

        source_check = {
            "sclk_clock_mhz": ["average_gfxclk_frequency", "current_gfxclk"],
            "average_socket_power_watts": ["average_socket_power", "current_socket_power"],
            "mclk_clock_mhz": ["average_uclk_frequency", "current_uclk"],
        }

        dev0 = self.__devices[0]
        metrics = smi.amdsmi_get_gpu_metrics_info(dev0)

        for desired_metric in source_check:
            found = None
            for source_metric in source_check[desired_metric]:
                if is_positive_int(metrics[source_metric]):
                    self.__sourceMetricMapping[desired_metric] = source_metric
                    found = source_metric
                    break
            if not found:
                logging.warning("--> Skipping %s metric - not available on this architecture" % desired_metric)
            else:
                logging.info("--> Using mapping %s -> %s " % (desired_metric, found))
                self.__GPUMetrics[self.__prefix + desired_metric] = Gauge(
                    self.__prefix + desired_metric, f"{desired_metric}", labelnames=["card", "kfd_id", "source"]
                )

        # Metrics with multiple values: some metrics like vcn_activity return a list of values, one
        # for each engine. Identify valid indices during initialization to avoid validation during
        # sampling. At sampling time, these metrics can be accumulated or averaged.
        self.__sumMetricMapping = {}
        self.__avgMetricMapping = {}

        if self.__xgmi_monitoring:
            for flow in ["read", "write"]:
                target_metric = f"xgmi_total_{flow}_kilobytes"
                source_metric = f"xgmi_{flow}_data_acc"

                xgmi_values = metrics[source_metric]
                xgmi_links = [i for i, v in enumerate(xgmi_values) if isinstance(v, int)]

                # Confirm same active link configuration on all GPUs
                for idx, device in enumerate(self.__devices):
                    dev_metrics = smi.amdsmi_get_gpu_metrics_info(device)
                    dev_xgmi_values = metrics[source_metric]
                    dev_xgmi_links = [i for i, v in enumerate(dev_xgmi_values) if isinstance(v, int)]
                    if dev_xgmi_links != xgmi_links:
                        logging.warning("Non-homogenous XGMI configuration across GPUs")
                        xgmi_links = []
                        break

                if len(xgmi_links) > 0:
                    logging.info(f"--> Identified {len(xgmi_links)} XGMI {flow} links")
                    self.__sumMetricMapping[target_metric] = (source_metric, xgmi_links)
                    metric_name = self.__prefix + target_metric
                    self.__GPUMetrics[metric_name] = Gauge(metric_name, target_metric, labelnames=["card", "kfd_id"])
                else:
                    logging.warning(f"XGMI {flow} metrics disabled due to absence of valid links")

        if self.__vcn_monitoring:
            # MI3xx only supports decoding, and so vcn_activity can be used as a proxy for decoding
            # utilization.
            target_metric = "average_decoder_utilization_percentage"
            source_metric = "vcn_activity"
            vcn_values = metrics[source_metric]

            # When VCN is not supported/available (e.g. MI2xx), amdsmi returns "N/A" instead of
            # integers.
            vcn_engines = []
            for i, value in enumerate(vcn_values):
                if isinstance(value, int):
                    vcn_engines.append(i)

            if len(vcn_engines) > 0:
                logging.info(f"--> Identified {len(vcn_engines)} VCN engines: {vcn_engines}")
                self.__avgMetricMapping[target_metric] = (source_metric, vcn_engines)
                metric_name = self.__prefix + target_metric
                self.__GPUMetrics[metric_name] = Gauge(metric_name, target_metric, labelnames=["card", "kfd_id"])

        # Register remaining metrics of interest available from get_gpu_metrics()
        for idx, device in enumerate(self.__devices):
            metrics, _, _, _ = self.get_gpu_metrics(device)
            for metric in metrics:
                metric_name = self.__prefix + metric
                # add Gauge metric only once
                if metric_name not in self.__GPUMetrics.keys():
                    self.__GPUMetrics[metric_name] = Gauge(metric_name, f"{metric}", labelnames=["card", "kfd_id"])

        # Register power capping setting
        if self.__power_cap_monitoring:
            self.__GPUMetrics["power_cap_watts"] = Gauge(
                self.__prefix + "power_cap_watts", "Max power cap of device (W)", labelnames=["card", "kfd_id"]
            )

        # Register energy metric if available
        self.__energy_monitoring = False
        try:
            smi.amdsmi_get_energy_count(self.__devices[0])
            self.__energy_monitoring = True
            self.__GPUMetrics["energy_joules"] = Gauge(
                self.__prefix + "energy_joules",
                "Cumulative energy consumption (J)",
                labelnames=["card", "kfd_id"],
            )
            logging.info("--> Energy accumulator available")
        except smi.AmdSmiLibraryException:
            logging.warning("--> Energy accumulator not supported on this hardware, skipping energy_joules metric")

        if self.__cu_occupancy_monitoring:
            # Measure the number CUs in each GPU node ID (KFD internal GPU index),
            # and map it to KFD GPU indices.
            counts = count_compute_units(nodeMapping.values())
            self.__num_compute_units = {i: counts[node] for i, node in nodeMapping.items()}
            self.__GPUMetrics["num_compute_units"] = Gauge(
                self.__prefix + "num_compute_units", "Number of compute units", labelnames=["card", "kfd_id"]
            )
            self.__GPUMetrics["compute_unit_occupancy"] = Gauge(
                self.__prefix + "compute_unit_occupancy",
                "Compute unit occupancy (# of CUs)",
                labelnames=["card", "kfd_id"],
            )

        return

    def updateMetrics(self):
        """Update registered metrics of interest"""

        self.collect_data_incremental()
        return

    def collect_data_incremental(self):
        for idx, device in enumerate(self.__devices):

            # map GPU index
            cardId = self.__indexMapping[idx]
            guid = self.__guidMapping[idx]

            #  stats available via get_gpu_metrics
            simple_metrics, source_metrics, sum_metrics, avg_metrics = self.get_gpu_metrics(device)

            for metricName, value in simple_metrics.items():
                metric = self.__GPUMetrics[self.__prefix + metricName]
                metric.labels(card=cardId, kfd_id=guid).set(value)

            for metricName, value in source_metrics.items():
                metric = self.__GPUMetrics[self.__prefix + metricName]
                source = self.__sourceMetricMapping[metricName]
                metric.labels(card=cardId, kfd_id=guid, source=source).set(value)

            for metricName, value in sum_metrics.items():
                metric = self.__GPUMetrics[self.__prefix + metricName]
                _, value_indices = self.__sumMetricMapping[metricName]
                values = [value[x] for x in value_indices]
                metric.labels(card=cardId, kfd_id=guid).set(sum(values))

            for metricName, value in avg_metrics.items():
                metric = self.__GPUMetrics[self.__prefix + metricName]
                _, value_indices = self.__avgMetricMapping[metricName]
                values = [value[x] for x in value_indices]
                average = sum(values) / len(values)
                metric.labels(card=cardId, kfd_id=guid).set(average)

            # additional gpu memory-related stats
            device_total_vram = smi.amdsmi_get_gpu_memory_total(device, smi.AmdSmiMemoryType.VRAM)
            self.__GPUMetrics["vram_total_bytes"].labels(card=cardId, kfd_id=guid).set(device_total_vram)
            vram_used_bytes = smi.amdsmi_get_gpu_memory_usage(device, smi.AmdSmiMemoryType.VRAM)
            percentage = round(100.0 * vram_used_bytes / device_total_vram, 4)
            self.__GPUMetrics["vram_used_percentage"].labels(card=cardId, kfd_id=guid).set(percentage)

            # additional temperature-related stats
            temperature = smi.amdsmi_get_temp_metric(
                device, self.__temp_location_index, smi.AmdSmiTemperatureMetric.CURRENT
            )
            self.__GPUMetrics["temperature_celsius"].labels(
                card=cardId, kfd_id=guid, location=self.__temp_location_name
            ).set(temperature)
            if self.__temp_memory_location_index:
                hbm_temperature = smi.amdsmi_get_temp_metric(
                    device, self.__temp_memory_location_index, smi.AmdSmiTemperatureMetric.CURRENT
                )
                self.__GPUMetrics["temperature_memory_celsius"].labels(
                    card=cardId, kfd_id=guid, location=self.__temp_memory_location_name
                ).set(hbm_temperature)

            # RAS counts
            if self.__ecc_ras_monitoring:
                for key, block in self.__eccBlocks.items():
                    ecc_error_counts = smi.amdsmi_get_gpu_ecc_count(device, block)
                    metric = "ras_%s_correctable_count" % key
                    self.__GPUMetrics["ras_%s_correctable_count" % key].labels(card=cardId, kfd_id=guid).set(
                        ecc_error_counts["correctable_count"]
                    )
                    self.__GPUMetrics["ras_%s_uncorrectable_count" % key].labels(card=cardId, kfd_id=guid).set(
                        ecc_error_counts["uncorrectable_count"]
                    )
                    self.__GPUMetrics["ras_%s_deferred_count" % key].labels(card=cardId, kfd_id=guid).set(
                        ecc_error_counts["deferred_count"]
                    )
            # power-capping
            if self.__power_cap_monitoring:
                power_info = smi.amdsmi_get_power_cap_info(device)
                self.__GPUMetrics["power_cap_watts"].labels(card=cardId, kfd_id=guid).set(
                    power_info["power_cap"] / 1000000
                )

            # cumulative energy [micro Joules, converted to Joules]
            if self.__energy_monitoring:
                energy_info = smi.amdsmi_get_energy_count(device)
                energy_uJ = energy_info["energy_accumulator"] * energy_info["counter_resolution"]
                self.__GPUMetrics["energy_joules"].labels(card=cardId, kfd_id=guid).set(energy_uJ / 1000000.0)

            # CU occupancy
            if self.__cu_occupancy_monitoring:
                self.__GPUMetrics["num_compute_units"].labels(card=cardId, kfd_id=guid).set(
                    self.__num_compute_units[idx]
                )

                cu_occupancy = get_occupancy(guid)
                self.__GPUMetrics["compute_unit_occupancy"].labels(card=cardId, kfd_id=guid).set(cu_occupancy)

        return
