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
    requests.get(URL + "/internal/force_flush")


def node_series(jobid, host, times, interval=1):
    """One node's job record and collector info, a GPU gauge, a network and a hardware counter, at ``times``."""
    job = {"instance": host, "jobid": jobid, "jobstep": "-1", "user": "u", "partition": "p"}
    ones, counts = [(t, 1) for t in times], [(t, i) for i, t in enumerate(times)]
    return [
        ("rmsjob_info", job, ones),
        ("omnistat_info", {"instance": host, "interval_secs": str(interval), "version": "t"}, ones),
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
