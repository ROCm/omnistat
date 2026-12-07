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

import configparser
from pathlib import Path
from unittest.mock import Mock, patch

import orjson
import pytest
import requests
from flask import Flask

from .generate_kernels import KernelGenerator
from omnistat.collector_trace_kernel import KernelTrace
from omnistat.inspect.backend.tsdb import TsdbDataSource
from omnistat.inspect.job.stats import Stats
from omnistat.standalone import push_to_victoria_metrics
from omnistat.utils import readConfig

test_path = Path(__file__).resolve().parent
CONFIG_FILE = f"{test_path}/docker/victoriametrics/omnistat-query.config"

config = readConfig(CONFIG_FILE)
try:
    URL = config["omnistat.query"]["prometheus_url"]
except KeyError:
    pytest.skip("TSDB config not available", allow_module_level=True)

METRIC_COUNT = "omnistat_kernel_dispatch_count"
METRIC_DURATION = "omnistat_kernel_total_duration_ns"
METRIC_LATE = "omnistat_kernel_late_records"


def make_collector(trace):
    """Create a KernelTrace collector for the trace's interval and start time.

    Both clocks are aligned at the trace's base bin so that offset_ns is 0.
    """
    init_time_ns = trace.base_bin_ms * 1_000_000
    with patch("time.time_ns", return_value=init_time_ns), patch("time.clock_gettime_ns", return_value=init_time_ns):
        return KernelTrace(configparser.ConfigParser(), Mock(), trace.interval_ms / 1000.0)


def run_kernel_trace_pipeline(trace, advance_ms=None, deliver_ms=0, collector=None):
    """Simulate a complete kernel-trace collection cycle and push results.

    Feeds a KernelTrace collector every batch of dispatch records from the
    trace, processes each batch at the correct simulated time, then formats
    remaining bins and pushes to VictoriaMetrics.

    Args:
        trace: A KernelGenerator with dispatches already added.
        advance_ms: Milliseconds to advance the simulated clock before the
                    final format, which is what ages bins past the hold
                    window so they are published. Defaults to 1s beyond the
                    collector's buffer window.
        deliver_ms: Milliseconds after a bin ends to deliver that bin's
                    records. Must stay under the hold window; past it the
                    collector correctly rejects them as late.
        collector: A collector from make_collector(trace), for tests that
                   need its settings before running. Created if omitted.
    """
    if collector is None:
        collector = make_collector(trace)

    if advance_ms is None:
        advance_ms = collector._window_ms + 1000

    # Inject each batch via a Flask request context, then process dispatches
    # at the batch's simulated wall-clock time. Delivery time is independent
    # of advance_ms: bins are closed on every poll, so a batch delivered more
    # than the hold window after its bin ended is rejected as late. Ageing the
    # bins out is the job of the final format below, not of delivery.
    flask_app = Flask(__name__)
    for i, process_time_ns, records in trace.generate_batches(advance_ms=deliver_ms):
        json_data = orjson.dumps(records)
        with flask_app.test_request_context(data=json_data, content_type="application/json"):
            collector.handleRequest()
        with patch("time.time_ns", return_value=process_time_ns):
            collector.updateMetrics()

    # Format remaining bins at advance_ms past the last bin (no flush=True).
    flush_time_ns = (trace.base_bin_ms + (trace.num_intervals * trace.interval_ms) + advance_ms) * 1_000_000
    with patch("time.time_ns", return_value=flush_time_ns):
        stream = collector.formatMetrics(trace.label_defaults)
    push_to_victoria_metrics([], [stream], URL)


def query_at(metric, labels_str, timestamp_ms):
    """Query VictoriaMetrics for a single metric value at an exact timestamp.

    Returns the int value if a result exists, or None if the query matched
    no time series.
    """
    resp = requests.get(
        URL + "/api/v1/query",
        params={
            "query": f"{metric}{{{labels_str}}}",
            "time": timestamp_ms / 1000.0,
        },
    )
    results = resp.json()["data"]["result"]
    return int(float(results[0]["value"][1])) if results else None


@pytest.mark.tsdb
class TestKernelTrace:
    def test_buffer_hold(self):
        trace = KernelGenerator(duration_s=1, interval_s=1.0)

        dispatch_start_ns = 0
        dispatch_duration_ns = 1
        trace.add_dispatch(0, "kernel_a", dispatch_start_ns, dispatch_duration_ns)

        # advance_ms=0: clock stays at the last bin, all bins are within the buffer
        run_kernel_trace_pipeline(trace, advance_ms=0)

        labels = trace.query_labels(0, "kernel_a")
        timestamp = trace.bin_timestamp_ms(interval_index=0)
        assert query_at(METRIC_COUNT, labels, timestamp) is None
        assert query_at(METRIC_DURATION, labels, timestamp) is None

    def test_buffer_release(self):
        trace = KernelGenerator(duration_s=1, interval_s=1.0)

        dispatch_start_ns = 0
        dispatch_duration_ns = 1
        trace.add_dispatch(0, "kernel_a", dispatch_start_ns, dispatch_duration_ns)

        run_kernel_trace_pipeline(trace)

        labels = trace.query_labels(0, "kernel_a")
        timestamp = trace.bin_timestamp_ms(interval_index=0)
        assert query_at(METRIC_COUNT, labels, timestamp) == 1
        assert query_at(METRIC_DURATION, labels, timestamp) == 1

    def test_late_delivery_within_the_window_is_counted(self):
        """Records are held for the window, so a slow tracer flush still lands.

        Delivery is fixed at the tracer's flush interval plus HTTP timeout
        (10s + 2s), so a shorter window fails. Needs two intervals: only a
        bin closed by an earlier poll can reject the record.
        """
        trace = KernelGenerator(duration_s=2, interval_s=1.0)
        trace.add_dispatch(0, "kernel_a", 999_000_000, 1_000_000)  # ends in interval 1

        run_kernel_trace_pipeline(trace, deliver_ms=12_000)

        labels = trace.query_labels(0, "kernel_a")
        timestamp = trace.bin_timestamp_ms(interval_index=1)
        assert query_at(METRIC_COUNT, labels, timestamp) == 1
        assert query_at(METRIC_DURATION, labels, timestamp) == 1_000_000
        assert query_at(METRIC_LATE, trace.label_defaults, timestamp) == 0

    def test_delivery_past_the_window_is_rejected_as_late(self):
        """Past the window the bin has closed, so the record cannot be counted.

        Bins close on every poll, which fixes the tolerated lateness at the
        hold window. Dropping is deliberate: counting it would raise a bin
        already published, which is the counter reset this change exists to
        prevent. The loss is reported, not silent.

        Needs two intervals: a record is always placed before bins close
        within the same poll, so the bin has to have been closed by an
        earlier poll for the rejection to happen at all.
        """
        trace = KernelGenerator(duration_s=2, interval_s=1.0)
        trace.add_dispatch(0, "kernel_a", 999_000_000, 1_000_000)  # ends in interval 1

        # Keep delivery clear of the window's edge (2x interval).
        collector = make_collector(trace)
        deliver_ms = collector._window_ms + 2 * trace.interval_ms
        run_kernel_trace_pipeline(trace, deliver_ms=deliver_ms, collector=collector)

        labels = trace.query_labels(0, "kernel_a")
        timestamp = trace.bin_timestamp_ms(interval_index=1)
        assert query_at(METRIC_COUNT, labels, timestamp) is None
        assert query_at(METRIC_LATE, trace.label_defaults, timestamp) == 1

    @pytest.mark.parametrize(
        "dispatch_start_ns, dispatch_duration_ns, expected_bin",
        [
            # dispatch at the very start of the first interval
            (0, 1, 0),
            # dispatch in the middle of the first interval
            (500_000_000, 1_000_000, 0),
            # dispatch at the end of the first interval, ending in the second
            (999_000_000, 1_000_000, 1),
            # dispatch spanning most of the first interval
            (0, 999_000_000, 0),
            # dispatch filling the entire first interval, end lands in second
            (0, 1_000_000_000, 1),
            # dispatch longer than one interval (1.5s), end in second bin
            (0, 1_500_000_000, 1),
        ],
        ids=[
            "start_of_interval",
            "middle_of_interval",
            "end_of_interval",
            "nearly_full_interval",
            "exact_interval",
            "spans_two_intervals",
        ],
    )
    def test_single_dispatch(self, dispatch_start_ns, dispatch_duration_ns, expected_bin):
        """Single dispatch placed at various positions relative to the interval."""
        trace = KernelGenerator(duration_s=2, interval_s=1.0)
        trace.add_dispatch(0, "kernel_a", dispatch_start_ns, dispatch_duration_ns)

        run_kernel_trace_pipeline(trace)

        labels = trace.query_labels(0, "kernel_a")
        # Start at -1: the edge before the first bin, where a series that
        # counts in bin 0 opens at zero.
        for i in range(-1, trace.num_intervals):
            timestamp = trace.bin_timestamp_ms(i)
            if i < expected_bin - 1:
                assert query_at(METRIC_COUNT, labels, timestamp) is None
                assert query_at(METRIC_DURATION, labels, timestamp) is None
            elif i == expected_bin - 1:
                # The series opens at zero one interval before its first count.
                assert query_at(METRIC_COUNT, labels, timestamp) == 0
                assert query_at(METRIC_DURATION, labels, timestamp) == 0
            else:
                # Cumulative counters: value persists at and after expected_bin
                assert query_at(METRIC_COUNT, labels, timestamp) == 1
                assert query_at(METRIC_DURATION, labels, timestamp) == dispatch_duration_ns

    @pytest.mark.parametrize(
        "duration_s, interval_s, dispatch_duration_ms, dispatch_period_ms",
        [
            (1, 1.0, 1, 1000),
            (1, 1.0, 1, 100),
            (1, 1.0, 1, 10),
            (1, 1.0, 1, 1),
            (1, 0.1, 1, 1000),
            (1, 0.1, 1, 100),
            (1, 0.1, 1, 10),
            (1, 0.1, 1, 1),
            (1, 1.0, 100, 100),
            (1, 1.0, 10, 10),
            (1, 0.1, 10, 10),
            (2, 0.5, 1, 100),
            (4, 0.5, 1, 100),
            (1, 0.1, 99, 100),
            (1, 0.1, 999, 1000),
            (1, 1.0, 999, 1000),
            (2, 1.0, 1000, 1000),  # 2s needed for 1s dispatches
            (30, 1.0, 500, 1000),
            (60, 1.0, 500, 1000),
            (90, 1.0, 500, 1000),
        ],
    )
    def test_single_kernel(self, duration_s, interval_s, dispatch_duration_ms, dispatch_period_ms):
        """Single kernel on one GPU with varying durations, intervals, and periods."""
        trace = KernelGenerator(duration_s, interval_s)

        dispatch_duration_ns = dispatch_duration_ms * 1_000_000
        dispatch_period_ns = dispatch_period_ms * 1_000_000
        trace.add_periodic_kernel(0, "kernel_a", dispatch_duration_ns, dispatch_period_ns)

        run_kernel_trace_pipeline(trace)

        labels = trace.query_labels(0, "kernel_a")
        counts = trace.expected_counts(0, "kernel_a")
        cumulative_count = 0
        cumulative_duration = 0
        for i, n in enumerate(counts):
            timestamp = trace.bin_timestamp_ms(i)
            cumulative_count += n
            cumulative_duration += n * dispatch_duration_ns
            if cumulative_count > 0:
                assert query_at(METRIC_COUNT, labels, timestamp) == cumulative_count
                assert query_at(METRIC_DURATION, labels, timestamp) == cumulative_duration

        assert cumulative_count > 0
        assert cumulative_duration > 0

    def test_inspect_totals(self):
        """omnistat-inspect's kernel totals for the job equal the dispatches traced in it."""
        trace = KernelGenerator(duration_s=30, interval_s=1.0)
        trace.add_periodic_kernel(0, "kernel_a", 1_000_000, 100_000_000)
        trace.add_periodic_kernel(1, "kernel_a", 3_000_000, 250_000_000)
        trace.add_dispatch(1, "kernel_b", 5_500_000_000, 2_000_000)

        run_kernel_trace_pipeline(trace)
        # The job record at every bin edge but the last: the last bin comes with the exporter's final flush.
        jobid = str(trace.job_id)
        record = f'rmsjob_info{{{trace.label_defaults},jobid="{jobid}",jobstep="-1"}} 1'
        lines = [f"{record} {trace.bin_timestamp_ms(i)}" for i in range(-1, trace.num_intervals - 1)]
        response = requests.post(URL + "/api/v1/import/prometheus", data="\n".join(lines) + "\n")
        assert response.status_code == 204, response.text
        requests.post(URL + "/internal/force_flush")

        expected = {}
        for _, _, records in trace.generate_batches():
            for _gpu_id, name, start_ns, end_ns in records:
                count, duration = expected.get(name, (0, 0))
                expected[name] = (count + 1, duration + end_ns - start_ns)

        ds = TsdbDataSource(URL)
        assert ds.discover_job(jobid)
        kernels = Stats(ds)._kernels()
        assert {r["kernel"]: (r["dispatches"], r["total_duration_ns"]) for r in kernels["top"]} == expected
        assert kernels["late_records"] == 0
