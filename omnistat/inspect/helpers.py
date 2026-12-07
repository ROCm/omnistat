# -------------------------------------------------------------------------------
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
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

"""Stateless step-selection helpers.

:func:`compute_step` (finest safe step for an arbitrary window),
:func:`auto_step` (backend-aware finest step for the whole job), and
:func:`build_jobs_summary` (per-job rollup of ``rmsjob_info`` sample times, used by the
``db info`` command).
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from omnistat.inspect.constants import VM_MAX_POINTS


def compute_step(duration: float, sampling_interval: float | None, max_points: int = VM_MAX_POINTS) -> float:
    """Compute the finest safe query step for a given window duration.

    Uses the sampling interval when known, otherwise falls back to
    ``max(vm_limit, 1.0)``. ``vm_limit`` keeps a range query under the
    VictoriaMetrics point cap.
    """
    # VictoriaMetrics returns (end - start) / step + 1 points and keeps the step to the millisecond.
    vm_limit = math.ceil(duration * 1000 / (max_points - 1)) / 1000
    if sampling_interval is not None:
        return max(sampling_interval, vm_limit)
    return max(vm_limit, 1.0)


def auto_step(duration: float, sampling_interval: float | None, backend: str = "tsdb") -> float:
    """Return the finest safe query step in seconds.

    For TSDB, respects VictoriaMetrics point limits. For CSV, uses the
    sampling interval directly (no point limits).
    """
    if backend == "csv":
        if sampling_interval is not None:
            return sampling_interval
        return 1.0
    return compute_step(duration, sampling_interval)


def build_jobs_summary(samples: list[tuple[dict, float]]) -> list[dict]:
    """Roll up ``rmsjob_info`` sample times into per-job summary dicts.

    ``samples`` are ``(labels, epoch seconds)`` pairs, including each series'
    first and last sample. Each entry carries the job id, its first and last
    sample, duration, node count, user, and partition. Returned sorted by job id.
    """
    jobs_data: dict = {}
    for m, ts in samples:
        jobid = m.get("jobid", "unknown")
        if jobid not in jobs_data:
            jobs_data[jobid] = {"labels": m, "hosts": set(), "times": []}
        jobs_data[jobid]["hosts"].add(m.get("instance", "unknown"))
        jobs_data[jobid]["times"].append(ts)

    jobs = []
    for jobid in sorted(jobs_data):
        jd = jobs_data[jobid]
        first, last = min(jd["times"]), max(jd["times"])
        jobs.append(
            {
                "jobid": jobid,
                "start_time": datetime.fromtimestamp(first, tz=timezone.utc).isoformat(),
                "end_time": datetime.fromtimestamp(last, tz=timezone.utc).isoformat(),
                "duration_seconds": round(last - first, 3),
                "approximate_duration_hours": round((last - first) / 3600, 1),
                "num_nodes": len(jd["hosts"]),
                "user": jd["labels"].get("user", ""),
                "partition": jd["labels"].get("partition", ""),
            }
        )
    return jobs
