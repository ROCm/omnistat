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

"""DataSource abstraction + query ledger for omnistat-inspect backends.

A ``DataSource`` hides the difference between a Prometheus-compatible TSDB and a
directory of CSV exports. The orchestrator (``Job``) only ever sees this
interface — it never builds PromQL itself.

The ``iterations`` analysis command relies on two extras here: :meth:`job_query`
accepts optional ``aggregate`` / ``start`` / ``end`` parameters, and
:meth:`iteration_auto_step` exposes the backend-aware step used for sub-window
iteration queries.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from omnistat.inspect import compute
from omnistat.inspect.helpers import auto_step as _auto_step_helper

# ---------------------------------------------------------------------------
# Query ledger
# ---------------------------------------------------------------------------


@dataclass
class QueryRecord:
    promql: str
    step: str
    time_seconds: float
    datapoints: int


@dataclass
class QueryLedger:
    queries: list[QueryRecord] = field(default_factory=list)
    _t_start: float = field(default_factory=time.monotonic)

    def record(self, promql: str, step: str, elapsed: float, datapoints: int) -> None:
        self.queries.append(QueryRecord(promql, step, round(elapsed, 4), datapoints))

    def total_queries(self) -> int:
        return len(self.queries)

    def total_query_seconds(self) -> float:
        return round(sum(q.time_seconds for q in self.queries), 4)

    def elapsed_seconds(self) -> float:
        return round(time.monotonic() - self._t_start, 4)

    def summary(self) -> dict:
        return {
            "total_queries": self.total_queries(),
            "total_query_time_seconds": self.total_query_seconds(),
            "elapsed_seconds": self.elapsed_seconds(),
        }


# ---------------------------------------------------------------------------
# DataSource ABC
# ---------------------------------------------------------------------------


class DataSource(ABC):
    """Common state and helpers shared by concrete backends."""

    # Whether a cached ``JobContext`` lets this backend skip expensive job
    # discovery. Only ``True`` for backends with a costly discovery scan
    # (TSDB's day-by-day ``rmsjob_info`` walk).
    supports_context_cache: bool = False

    # Backend kind, used for the iteration step heuristic.
    backend_kind: str = "tsdb"

    jobid: str | None
    start_time: datetime | None
    end_time: datetime | None
    sampling_interval: float | None
    hosts: list[str]
    gpu_types: set[str]
    vbios_versions: set[str]
    driver_versions: set[str]
    omnistat_version: str | None
    user: str | None
    partition: str | None
    nodes_label: str | None
    gpus_per_node: int | None

    def __init__(self, sampling_interval: float | None = None) -> None:
        self.ledger = QueryLedger()
        self.jobid = None
        self.start_time = None
        self.end_time = None
        # Whether end_time is the job's last sample (discovery) rather than the
        # end of an explicit --start/--end window.
        self.end_is_last_sample = False
        self.sampling_interval = sampling_interval
        # Whether --interval set it, rather than discovery.
        self.interval_given = sampling_interval is not None
        self.hosts = []
        self.gpu_types: set[str] = set()
        self.vbios_versions: set[str] = set()
        self.driver_versions: set[str] = set()
        self.omnistat_version = None
        self.user = None
        self.partition = None
        self.nodes_label = None
        self.gpus_per_node = None

    # -- Properties ---------------------------------------------------------

    @property
    def job_duration(self) -> float:
        if self.start_time is None or self.end_time is None:
            raise RuntimeError("job_duration requires discover_job() to have succeeded first")
        return (self.end_time - self.start_time).total_seconds()

    def padded_range(self, seconds: int = 60) -> tuple[datetime, datetime]:
        if self.start_time is None or self.end_time is None:
            raise RuntimeError("padded_range requires discover_job() to have succeeded first")
        pad = timedelta(seconds=seconds)
        return self.start_time - pad, self.end_time + pad

    # -- Step selection -----------------------------------------------------

    def auto_step(self) -> float:
        """Finest safe query step (report-section convention)."""
        si = self.sampling_interval or 1.0
        return max(si, 1.0)

    def coarse_step(self) -> float:
        duration = self.job_duration
        if duration > 3600:
            return 3600.0
        if duration > 600:
            return 300.0
        return 60.0

    def iteration_auto_step(self) -> float:
        """Backend-aware finest step for iteration detection (inspect convention)."""
        return _auto_step_helper(self.job_duration, self.sampling_interval, backend=self.backend_kind)

    # -- Query stats --------------------------------------------------------

    def get_query_stats(self) -> dict:
        return self.ledger.summary()

    # -- Context (serializable discovery snapshot) --------------------------

    def to_context(self):
        """Capture the minimal discovery snapshot needed to re-query the job."""
        from omnistat.inspect.job.context import JobContext

        assert (
            self.jobid is not None and self.start_time is not None and self.end_time is not None
        ), "to_context() requires a discovered job"
        return JobContext(
            jobid=self.jobid,
            start_time=self.start_time,
            end_time=self.end_time,
            sampling_interval=self.sampling_interval,
            end_is_last_sample=self.end_is_last_sample,
        )

    def bind_context(self, ctx) -> None:
        """Rehydrate identity/query state from a ``JobContext`` (no rediscovery).

        Only identity and time range are restored; descriptive metadata is
        re-fetched on demand via :meth:`ensure_metadata`.
        """
        self.jobid = ctx.jobid
        self.start_time = ctx.start_time
        self.end_time = ctx.end_time
        self.end_is_last_sample = ctx.end_is_last_sample
        # An interval set explicitly (--interval) wins over the one recorded at
        # discovery.
        if self.sampling_interval is None:
            self.sampling_interval = ctx.sampling_interval

    def ensure_metadata(self) -> None:
        """Populate descriptive metadata if missing (idempotent, may query)."""
        return

    def source_id(self) -> str:
        """Stable identifier for the underlying data source."""
        info = self.get_db_info()
        kind = info.get("type", "unknown")
        loc = info.get("url") or info.get("dir") or ""
        return f"{kind}:{loc}"

    # -- Counter increase (reset-aware totals) ------------------------------

    def counter_increase(
        self,
        metric: str,
        key_labels: tuple[str, ...],
        literal_filters: dict[str, str] | None = None,
        regex_filters: dict[str, str] | None = None,
    ) -> dict[tuple, tuple[float, float, bool]]:
        """Per-key ``(delta, observed_span_seconds, monotonic)`` for a counter.

        Default (client-side) implementation: fetch the full per-key series at
        :meth:`auto_step` and run despike + reset-aware
        :func:`compute.per_key_increase`. This is what CSV uses unchanged and is
        also the TSDB per-key fallback. Backends with a server-side reset-aware
        ``increase()`` (TSDB) override this with a cheaper fast path that is
        bit-for-bit equivalent on monotonic series.
        """
        results = self.job_query(metric, self.auto_step(), literal_filters=literal_filters, regex_filters=regex_filters)
        return compute.per_key_increase(results, key_labels)

    def counter_series(self, metric: str, step: float) -> list[dict]:
        """Series of a counter whose ``last - first`` per series are its totals in the window."""
        return self.job_query(metric, step)

    def stats_query(self, metric: str, step: float) -> list[dict]:
        """:meth:`job_query` for statistics, which must read each sample once and leave gaps empty."""
        return self.job_query(metric, step)

    def job_sample_times(self) -> dict[str, np.ndarray]:
        """Each node's raw sample times in the window (epoch seconds), its series (job steps) merged.

        Of the job's ``rmsjob_info``, else of a GPU or CPU utilization gauge.
        """
        for metric in ("rmsjob_info", "rocm_utilization_percentage", "omnistat_host_cpu_aggregate_core_utilization"):
            times: dict[str, list[float]] = {}
            for r in self.job_query(metric, self.auto_step()):
                times.setdefault(r["metric"].get("instance", "unknown"), []).extend(float(t) for t, _ in r["values"])
            if times:
                return {node: np.unique(ts) for node, ts in times.items()}
        return {}

    # -- Trace counters (kernel and RCCL tracing) ---------------------------

    def end_tail(self) -> float:
        """Seconds to read past a discovered window's end, for samples of the collectors' final flush.

        Zero for a --start/--end window: later samples belong to the next one.
        """
        return 2.0 * max(self.sampling_interval or 1.0, 1.0) if self.end_is_last_sample else 0.0

    def trace_increase(self, metric: str, key_labels: tuple[str, ...]) -> dict[tuple, float]:
        """Per-key increase of a trace counter in the window, summed over series.

        A discovered window counts each series from zero with ``increase_pure``,
        up to two intervals past the end for the exporter's final flush. A
        --start/--end window uses ``increase()`` over ``(start, end]``, so
        adjacent phases add up; it needs series that open at zero, which
        collectors up to 1.16 do not write, so their phases may be undercounted.
        Keys with nothing counted are left out.
        """
        since = None if self.end_is_last_sample else self.start_time + timedelta(milliseconds=1)
        func = "increase" if since else "increase_pure"
        out: dict[tuple, float] = {}
        for labels, value in self.series_rollups(metric, func, since=since, end_pad=self.end_tail()):
            if value > 0:
                key = tuple(labels.get(label, "unknown") for label in key_labels)
                out[key] = out.get(key, 0.0) + value
        return out

    # -- Abstract API -------------------------------------------------------

    @abstractmethod
    def series_rollups(
        self, metric: str, func: str, since: datetime | None = None, end_pad: float = 0.0
    ) -> list[tuple[dict[str, str], float]]:
        """Per-series ``(labels, value)`` of the rollup ``func`` over ``[since or start_time, end_time + end_pad]``."""

    @abstractmethod
    def discover_job(self, jobid: str) -> bool: ...

    @abstractmethod
    def _refine_range(self, interval: float) -> None: ...

    @abstractmethod
    def get_db_info(self) -> dict[str, str]: ...

    @abstractmethod
    def db_summary(self) -> dict[str, object]: ...

    @abstractmethod
    def job_query(
        self,
        metric: str,
        step: float,
        literal_filters: dict[str, str] | None = None,
        regex_filters: dict[str, str] | None = None,
        join: bool = True,
        aggregate: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[dict]: ...

    @abstractmethod
    def label_values(
        self,
        label: str,
        metric: str | None = None,
        match_filters: dict[str, str] | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[str]: ...

    @abstractmethod
    def agg_by_label(
        self,
        metric: str,
        label: str,
        step: float,
        literal_filters: dict[str, str] | None = None,
        regex_filters: dict[str, str] | None = None,
    ) -> dict[str, float]: ...

    @abstractmethod
    def get_label_for_series(self, metric: str) -> str: ...
