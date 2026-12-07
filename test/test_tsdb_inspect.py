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

"""omnistat-inspect against a live VictoriaMetrics."""

import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

from omnistat.inspect.backend.tsdb import TsdbDataSource
from omnistat.inspect.job.context import JobContext
from omnistat.inspect.job.core import Job
from omnistat.inspect.job.health import Health
from omnistat.inspect.job.info import Info
from omnistat.inspect.job.stats import Stats
from omnistat.utils import readConfig

test_path = Path(__file__).resolve().parent
config = readConfig(f"{test_path}/docker/victoriametrics/omnistat-query.config")
try:
    URL = config["omnistat.query"]["prometheus_url"]
except KeyError:
    pytest.skip("TSDB config not available", allow_module_level=True)

pytestmark = pytest.mark.tsdb


def import_series(series):
    """Import ``(metric, labels, [(seconds, value), ...])`` series with millisecond timestamps."""
    lines = []
    for name, labels, points in series:
        matchers = ",".join(f'{k}="{v}"' for k, v in labels.items())
        lines.extend(f"{name}{{{matchers}}} {v} {round(t * 1000)}" for t, v in points)
    response = requests.post(URL + "/api/v1/import/prometheus", data="\n".join(lines) + "\n")
    assert response.status_code == 204, response.text
    requests.post(URL + "/internal/force_flush")


def node_series(jobid, host, times, interval=1):
    """One node's job record and collector info, a GPU gauge, a network and a hardware counter, at ``times``.

    ``interval=None`` leaves out the interval label, as system-mode collectors do.
    """
    job = {"instance": host, "jobid": jobid, "jobstep": "-1", "user": "u", "partition": "p"}
    ones, counts = [(t, 1) for t in times], [(t, i) for i, t in enumerate(times)]
    info = {"instance": host, "version": "t", **({"interval_secs": str(interval)} if interval else {})}
    return [
        ("rmsjob_info", job, ones),
        ("omnistat_info", info, ones),
        ("rocm_utilization_percentage", {"instance": host, "card": "0"}, [(t, 90) for t in times]),
        ("omnistat_network_rx_bytes", {"instance": host, "device_class": "net", "interface": "eth0"}, counts),
        ("omnistat_hardware_counter", {"instance": host, "card": "0", "name": "GRBM_COUNT"}, counts),
    ]


def new_jobid():
    return f"inspect-{uuid.uuid4().hex[:12]}"


def explicit(jobid, start, end):
    """A data source for the --start/--end window ``[start, end]``, in epoch seconds."""
    start, end = (datetime.fromtimestamp(t, tz=timezone.utc) for t in (start, end))
    return Job.from_context(TsdbDataSource(URL), JobContext(jobid, start, end, None)).ds


def test_window_reads_the_last_sample():
    """A discovered window reads the last sample of the node that ends last; an explicit one reads nothing outside it."""
    jobid, t0 = new_jobid(), int(time.time()) - 7200
    # Node a starts first at .75 s, node b ends last at .25 s.
    a, b = ([t0 + offset + i for i in range(600)] for offset in (0.75, 2.25))
    import_series(node_series(jobid, f"a-{jobid}", a) + node_series(jobid, f"b-{jobid}", b))

    def totals(ds):
        stats = Stats(ds).get()
        gauge = next(g["n"] for g in stats["gauges"] if g["name"] == "rocm_utilization_percentage")
        net = next(c["total"] for c in stats["counters"] if c["name"] == "omnistat_network_rx_bytes")
        hw = next(r["total"] for r in stats["hardware_counters"]["rows"] if r["counter"] == "GRBM_COUNT")
        return gauge, net, hw

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    assert totals(ds)[1:] == (1198, 1198)
    assert totals(explicit(jobid, a[100], a[200] + 0.9))[:2] == (202, 200)


def trace_points(edge, interval, bins):
    """A trace counter session that opens at zero, one interval before its first bin, then the running total of ``{bin: n}``.

    Bin ``j`` is stamped at the end of its interval, ``edge + j * interval``.
    """
    points, total = [(edge + (min(bins) - 1) * interval, 0)], 0
    for j in sorted(bins):
        total += bins[j]
        points.append((edge + j * interval, total))
    return points


@pytest.mark.parametrize("interval", [1, 10])
def test_trace_totals(interval):
    """Kernel and RCCL totals: whole job with its final flush, and a phase from a bin stamp."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    edge = (int(time.time()) - 7200) // 60 * 60
    # Job samples 0.725 intervals after each bin edge. At 10 s the one-shot's opening zero is 7.25 s before the job:
    # VictoriaMetrics before v1.140 reads it only with the 300 s rollup step, so check that step on v1.109.
    times = [edge + (j + 0.725) * interval for j in range(61)]
    kernels = {
        "steady": {j: 100 for j in range(1, 61)},
        "oneshot": {1: 5000},  # in the job's first bin
        "phase": {j: 7 for j in range(41, 46)},  # opened inside the phase
        "flush": {62: 9},  # final flush, after the last job sample
    }
    series = node_series(jobid, host, times, interval)
    for kernel, bins in kernels.items():
        labels = {"instance": host, "card": "0", "kernel": kernel}
        points = trace_points(edge, interval, bins)
        series.append(("omnistat_kernel_dispatch_count", labels, points))
        series.append(("omnistat_kernel_total_duration_ns", labels, [(t, 1000 * v) for t, v in points]))
    series.append(("omnistat_kernel_late_records", {"instance": host}, trace_points(edge, interval, {1: 2, 62: 1})))
    labels = {"instance": host, "card": "0", "collective": "AllReduce", "datatype": "f32", "size_bucket": "4K"}
    calls = trace_points(edge, interval, {j: 10 for j in range(1, 31)})
    calls += trace_points(edge, interval, {j: 20 for j in range(33, 63)})  # after a restart
    series.append(("omnistat_rccl_collective_count", {**labels, "comm_size": "8"}, calls))
    import_series(series)

    def totals(ds):
        stats = Stats(ds)
        kernels = stats._kernels()
        out = {r["kernel"]: r["dispatches"] for r in kernels["top"]}
        return {**out, "late": kernels["late_records"], "rccl": stats._rccl()["total_calls"]}

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    assert totals(ds) == {"steady": 6000, "oneshot": 5000, "phase": 35, "flush": 9, "late": 3, "rccl": 900}
    phase = explicit(jobid, edge + 36 * interval, times[60])
    assert totals(phase) == {"steady": 2400, "phase": 35, "late": 0, "rccl": 480}


def test_trace_totals_without_opening_zero():
    """A whole job counts series that begin at their first bin, as collectors up to 1.16 write them, from zero."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    edge = (int(time.time()) - 7200) // 60 * 60
    series = node_series(jobid, host, [edge + (j + 0.725) * 10 for j in range(61)], 10)
    # The steady kernel's series also holds an earlier job's session, ended a minute before this one. With a window
    # longer than the 300 s rollup step, VictoriaMetrics v1.109's increase_pure(m[W]) counts that session too.
    earlier = {"steady": [(edge - 120 + 10 * j, 500 * j) for j in range(7)], "oneshot": []}
    for kernel, bins in (("steady", {j: 100 for j in range(1, 61)}), ("oneshot", {1: 5000})):
        points = earlier[kernel] + trace_points(edge, 10, bins)[1:]
        for metric in ("omnistat_kernel_dispatch_count", "omnistat_kernel_total_duration_ns"):
            series.append((metric, {"instance": host, "card": "0", "kernel": kernel}, points))
    labels = {"instance": host, "card": "0", "collective": "AllReduce", "datatype": "f32", "size_bucket": "4K"}
    calls = trace_points(edge, 10, {3: 1564})[1:]  # one burst
    series.append(("omnistat_rccl_collective_count", {**labels, "comm_size": "8"}, calls))
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    stats = Stats(ds)
    assert {r["kernel"]: r["dispatches"] for r in stats._kernels()["top"]} == {"steady": 6000, "oneshot": 5000}
    assert stats._rccl()["total_calls"] == 1564


def test_ras_errors_in_the_window():
    """RAS indicators count errors near the job's end, but not a count from before the job."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    t0 = int(time.time()) - 7200 + 0.25
    times = [t0 + 10 * i for i in range(60)]  # 590 s: the last 60 s grid point is at 540 s
    ras = {"0": [(t, 2 * (t > t0 + 575)) for t in times], "1": [(t, 5) for t in times]}  # card 1 had 5 before the job
    series = node_series(jobid, host, times, 10)
    series += [("rocm_ras_umc_correctable_count", {"instance": host, "card": c}, p) for c, p in ras.items()]
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    assert {i["card"]: i["delta"] for i in Health(ds)._check_ras()} == {"0": 2}


def test_short_job_overview():
    """A 20 s job's overview lists both nodes, the larger GPU count and the GPU versions."""
    jobid, t0 = new_jobid(), int(time.time()) - 7200
    series = []
    for host, offset, gpus in ((f"a-{jobid}", 0.25, 4), (f"b-{jobid}", 0.53, 8)):
        times = [t0 + offset + i for i in range(21)]
        version = {"instance": host, "type": "MI300X", "driver_ver": "6.1", "vbios": "v1"}
        series += node_series(jobid, host, times) + [
            ("rocm_num_gpus", {"instance": host}, [(t, gpus) for t in times]),
            ("rocm_version_info", version, [(t, 1) for t in times]),
        ]
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    info = Info(ds).build()
    assert (info["num_nodes"], info["num_gpus"], info["user"], info["partition"]) == (2, 16, "u", "p")
    assert (info["gpu_type"], info["driver_version"], info["vbios_version"]) == (["MI300X"], ["6.1"], ["v1"])


def test_annotations_and_fom():
    """Markers in the order they began; FOM statistics over every point, one stamped after the last job sample."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    t0 = int(time.time()) - 7200 - 4440 + 0.25
    times = [t0 + 10 * i for i in range(445)]  # 74 minutes: the coarse grid point is at 3600 s
    fom = [(t0 + 5 + 70 * k, 100 + k) for k in range(63)] + [(times[-1] + 5, 50)]
    marker = {"instance": host, "jobid": jobid}
    series = node_series(jobid, host, times, 10) + [
        ("rmsjob_annotations", {**marker, "marker": "b-early"}, [(t0 + s, 1) for s in range(100, 201, 10)]),
        ("rmsjob_annotations", {**marker, "marker": "a-late"}, [(t0 + s, 1) for s in range(3700, 3801, 10)]),
        ("omnistat_fom", {"instance": host, "name": "tput"}, fom),
    ]
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    info = Info(ds).build()
    assert info["annotations"] == ["b-early", "a-late"]
    entry = {"name": "tput", "instance": host, "min": 50, "max": 162, "last": 50, "num_points": 64}
    assert info["figure_of_merit"] == [entry]


def test_db_info():
    """db info gives a job's first and last sample, lists the metrics of a job ending before 00:00 UTC, no idle node."""
    jobid = new_jobid()
    t0 = (int(time.time()) // 86400 - 3) * 86400 - 240  # the job ends at 23:59:53.5
    a, b = ([t0 + offset + 10 * i for i in range(24)] for offset in (0.25, 3.5))
    metric = f"omnistat_inspect_test_{jobid[-12:]}"
    series = node_series(jobid, f"a-{jobid}", a) + node_series(jobid, f"b-{jobid}", b)
    series += [
        (metric, {"instance": f"a-{jobid}"}, [(t, 1) for t in a]),
        ("rmsjob_info", {"instance": f"idle-{jobid}"}, [(t, 1) for t in a]),
    ]
    import_series(series)

    summary = TsdbDataSource(URL).db_summary()
    (job,) = [j for j in summary["jobs"] if j["jobid"] == jobid]
    iso = [datetime.fromtimestamp(t, tz=timezone.utc).isoformat() for t in (a[0], b[-1])]
    assert [job["start_time"], job["end_time"], job["duration_seconds"], job["num_nodes"]] == [*iso, 233.25, 2]
    assert metric in summary["metrics"]
    assert f"idle-{jobid}" not in summary["hosts"]


@pytest.mark.parametrize("interval, label", [(1, 1), (10, None)])
def test_data_collection(interval, label):
    """Staggers and gaps come from the raw sample times; a job step change is no gap and no second node."""
    jobid, t0 = new_jobid(), int(time.time()) - 7200 + 0.25
    a = [t0 + i * interval for i in range(97)]
    # Node b samples 1.3 s after node a and three samples longer, with holes: spacings of 3, 5 and 9 intervals.
    b = [t0 + 1.3 + i * interval for i in range(100) if not (19 < i < 22 or 39 < i < 44 or 59 < i < 68)]
    series = node_series(jobid, f"a-{jobid}", a, label) + node_series(jobid, f"b-{jobid}", b, label)
    name, job, ones = series[0]  # node a's job step changes halfway
    series[0:1] = [(name, job, ones[:50]), (name, {**job, "jobstep": "1"}, ones[50:])]
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    dc = Health(ds)._data_collection()
    assert (dc["activation_stagger_seconds"], dc["deactivation_stagger_seconds"]) == (1.3, 3 * interval + 1.3)
    assert (dc["reporting_nodes"], dc["nodes_with_gaps"], dc["total_gaps"]) == (2, 1, 2)


def test_gauge_each_sample_once():
    """Gauge statistics read each sample once, stamped apart from the job record, and leave an 8 s hole empty."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    times = [int(time.time()) - 7200 + 0.25 + i for i in range(121) if not 50 < i < 59]
    series = node_series(jobid, host, times, None)
    name, labels, _ = series[2]  # the GPU gauge: 100 % at the sample before the hole, 0 % otherwise
    series[2] = (name, labels, [(t + 0.6, 100 * (t == times[50])) for t in times])
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    gauge = next(g for g in Stats(ds).get()["gauges"] if g["name"] == name)
    assert (gauge["n"], gauge["mean"]) == (len(times), round(100 / len(times), 4))
    assert ds.agg_by_label(name, "instance", ds.auto_step()) == {host: pytest.approx(100 / len(times))}


@pytest.mark.parametrize("name", ["rocm_energy_joules", "rocm_average_socket_power_watts"])
def test_gpu_energy(name):
    """GPU energy: the energy counter's rise, a reset counted on from zero; without it, the power integral."""
    jobid, host = new_jobid(), f"node-{new_jobid()}"
    times = [int(time.time()) - 7200 + 0.25 + 10 * i for i in range(61)]
    gpu = {"instance": host, "card": "0"}
    series = node_series(jobid, host, times, 10) + [("rocm_average_socket_power_watts", gpu, [(t, 600) for t in times])]
    if name == "rocm_energy_joules":  # 600 W, from 10 s before the job; the counter resets after 300 s
        joules = [(t, 6000 * (i + 1e4 if i <= 30 else i - 30)) for i, t in enumerate([times[0] - 10] + times, -1)]
        series.append((name, gpu, joules))
    import_series(series)

    ds = TsdbDataSource(URL)
    assert ds.discover_job(jobid)
    row = Stats(ds).get()["counters"][0]
    assert row == dict(source="GPU", label="Energy", name=name, total=600 * 600, unit="J")
