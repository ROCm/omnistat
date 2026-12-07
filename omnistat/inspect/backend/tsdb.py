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

"""Prometheus/VictoriaMetrics backend for omnistat-inspect.

Range-queries a Prometheus-compatible endpoint. :meth:`job_query` accepts
``aggregate`` / ``start`` / ``end`` parameters for iteration detection.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from omnistat.inspect import compute
from omnistat.inspect.backend.base import DataSource
from omnistat.inspect.constants import SCAN_DAYS, SCAN_STEP, VM_MAX_POINTS
from omnistat.inspect.helpers import build_jobs_summary

# Seconds each request may take.
QUERY_TIMEOUT = 120

# Step of rollups' instant queries, in seconds: VictoriaMetrics looks this far
# back for the sample before their window.
_LOOKBEHIND = 300


def _escape_label_value(v: str) -> str:
    """Escape a value for use inside a double-quoted PromQL label matcher."""
    return v.replace("\\", "\\\\").replace('"', '\\"')


def _matchers(
    literal_filters: dict[str, str] | None = None,
    regex_filters: dict[str, str] | None = None,
) -> str:
    """Build a PromQL label-matcher list from explicit literal/regex filters.

    Literal values use ``=`` (exact match, escaped); regex values use ``=~``
    (Prometheus anchors ``=~`` to the full string, matching the CSV backend's
    ``^(?:...)$`` compile). The interpretation is caller-declared, so the two
    backends can no longer diverge on how a given value is treated.
    """
    parts = []
    for k, v in (literal_filters or {}).items():
        parts.append(f'{k}="{_escape_label_value(v)}"')
    for k, v in (regex_filters or {}).items():
        parts.append(f'{k}=~"{v}"')
    return ", ".join(parts)


class TsdbDataSource(DataSource):
    """Range-query a Prometheus/VictoriaMetrics endpoint."""

    supports_context_cache = True
    backend_kind = "tsdb"

    def __init__(self, url: str, sampling_interval: float | None = None) -> None:
        super().__init__(sampling_interval=sampling_interval)
        self.url = url.rstrip("/")
        # Retries as PrometheusConnect's, but none after a read timeout: that
        # would send a heavy query again.
        retry = Retry(total=3, read=0, backoff_factor=1, status_forcelist=(408, 429, 500, 502, 503, 504))
        self._session = requests.Session()
        self._session.mount(self.url, HTTPAdapter(max_retries=retry))

    # ------------------------------------------------------------------
    # Low-level query helpers
    # ------------------------------------------------------------------

    def _get(self, path: str, params, stream: bool = False):
        """The ``data`` of a TSDB API response, or the streamed response."""
        resp = self._session.get(self.url + path, params=params, timeout=QUERY_TIMEOUT, stream=stream)
        if not resp.ok:
            raise RuntimeError(f"{path}: HTTP {resp.status_code}: {resp.text[:500]}")
        return resp if stream else resp.json()["data"]

    def _query_range(self, promql: str, start, end, step) -> list[dict]:
        # To the millisecond: whole seconds drop a last sample whose fraction is
        # below .5. nocache=1 keeps a server's rollup cache from aligning the
        # window to the step.
        params = {
            "query": promql,
            "start": f"{start.timestamp():.3f}",
            "end": f"{end.timestamp():.3f}",
            "step": str(step),
            "nocache": "1",
        }
        t0 = time.monotonic()
        results = self._get("/api/v1/query_range", params)["result"]
        elapsed = time.monotonic() - t0
        points = sum(len(r.get("values", [])) for r in results)
        self.ledger.record(promql, str(step), elapsed, points)
        return results

    def _job_window(self, step) -> tuple[datetime, datetime]:
        """The job window of a range query at ``step``.

        A discovered window, at a step no coarser than the sampling interval,
        reaches the first grid point at or after the job's last sample, so that
        point reads it. At whole-second steps its grid starts on a whole second,
        as millisecond timestamps make large responses bigger and slower. Other
        windows are sent as given, so nothing after --end or the job's end is
        read.
        """
        start, end = self.start_time, self.end_time
        try:
            step = float(step)
        except ValueError:
            return start, end
        if self.end_is_last_sample and 0 < step <= (self.sampling_interval or 1.0):
            if step.is_integer():
                start = datetime.fromtimestamp(math.ceil(start.timestamp()), tz=timezone.utc)
            end += timedelta(seconds=step - 0.001)
        return start, end

    def raw_query_range(self, promql, step) -> list[dict]:
        return self._query_range(promql, *self._job_window(step), step)

    def _job_selector(self) -> str:
        return f'rmsjob_info{{jobid="{self.jobid}", jobstep=~".*"}}'

    def _scoped_selector(
        self,
        metric: str,
        literal_filters: dict[str, str] | None = None,
        regex_filters: dict[str, str] | None = None,
        join: bool = True,
        lookback: float | None = None,
    ) -> str:
        matchers = _matchers(literal_filters, regex_filters)
        selector = metric
        if matchers:
            selector = f"{metric}{{{matchers}}}"
        if join:
            if lookback:
                # Each grid point reads the last sample within ``lookback``; the join keeps its default.
                selector = f"default_rollup({selector}[{round(lookback * 1000)}ms])"
            join_expr = f"max by (instance) ({self._job_selector()})"
            return f"{selector} * on (instance) group_left() ({join_expr})"
        inner = f'jobid="{self.jobid}", jobstep=~".*"'
        if matchers:
            inner += f", {matchers}"
        return f"{metric}{{{inner}}}"

    # ------------------------------------------------------------------
    # DataSource API
    # ------------------------------------------------------------------

    def auto_step(self):
        """As the base step, coarser where a range query over the job would pass the server's points limit.

        A step given with --interval is used as is, e.g. for a server started with a higher limit.
        """
        step = super().auto_step()
        if self.interval_given or self.start_time is None or self.end_time is None:
            return step
        return max(step, math.ceil(self.job_duration / (VM_MAX_POINTS - 1)))

    def job_query(
        self, metric, step, literal_filters=None, regex_filters=None, join=True, aggregate=None, start=None, end=None
    ):
        promql = self._scoped_selector(metric, literal_filters, regex_filters, join)
        if aggregate:
            promql = f"{aggregate}({promql})"
        job_start, job_end = self._job_window(step)
        return self._query_range(promql, start or job_start, end or job_end, step)

    def stats_query(self, metric, step):
        """Each grid point reads the last sample within one step: gaps stay empty and each sample counts once."""
        return self._query_range(self._scoped_selector(metric, lookback=step), *self._job_window(step), step)

    def job_sample_times(self):
        """Exported (``/api/v1/export``): each ``rmsjob_info`` sample to the millisecond, with no grid.

        Jobs with more samples per node than a range query returns read the grid instead, as range queries do.
        """
        if self.job_duration / (self.sampling_interval or 1.0) > VM_MAX_POINTS:
            return super().job_sample_times()
        selector = self._job_selector()
        params = {
            "match[]": selector,
            "start": f"{self.start_time.timestamp():.3f}",
            "end": f"{self.end_time.timestamp():.3f}",
        }
        t0, points, times = time.monotonic(), 0, {}
        with self._get("/api/v1/export", params, stream=True) as resp:
            for line in resp.iter_lines(chunk_size=1 << 20):
                row = json.loads(line)
                values = np.array(row["values"], dtype=float)
                ms = np.array(row["timestamps"], dtype=float)[~np.isnan(values)]  # stale markers are NaN
                if ms.size:
                    points += ms.size
                    times.setdefault(row["metric"].get("instance", "unknown"), []).append(ms)
        self.ledger.record(f"export {selector}", "raw", time.monotonic() - t0, points)
        return {node: np.unique(np.concatenate(parts)) / 1000 for node, parts in times.items()}

    def label_values(self, label, metric=None, match_filters=None, start=None, end=None):
        params = []
        if metric or match_filters:
            parts = []
            if metric:
                if ".*" in metric:
                    parts.append(f'__name__=~"{metric}"')
                else:
                    parts.append(f'__name__="{metric}"')
            if match_filters:
                parts.extend(f'{k}="{v}"' for k, v in match_filters.items())
            params.append(("match[]", "{" + ", ".join(parts) + "}"))
        if start and end:
            params.append(("start", str(int(start.timestamp()))))
            params.append(("end", str(int(end.timestamp()))))
        elif self.start_time and self.end_time:
            ps, pe = self.padded_range()
            params.append(("start", str(int(ps.timestamp()))))
            params.append(("end", str(int(pe.timestamp()))))

        t0 = time.monotonic()
        data = self._get(f"/api/v1/label/{label}/values", params) or []
        elapsed = time.monotonic() - t0
        self.ledger.record(f"label_values({label})", "n/a", elapsed, len(data))
        return data

    def agg_by_label(self, metric, label, step, literal_filters=None, regex_filters=None):
        # For statistics, as stats_query.
        promql = f"avg by ({label}) ({self._scoped_selector(metric, literal_filters, regex_filters, lookback=step)})"
        results = self._query_range(promql, *self._job_window(step), step)
        out: dict[str, float] = {}
        for r in results:
            key = r.get("metric", {}).get(label, "unknown")
            values = [float(v[1]) for v in r.get("values", []) if v[1] != "NaN"]
            if values:
                out[str(key)] = sum(values) / len(values)
        return out

    def get_label_for_series(self, metric: str) -> str:
        return "instance"

    def series_rollups(self, metric, func, since=None, end_pad=0.0, join=True):
        """One instant ``func(metric[W])`` at the window's end, joined on the job's nodes.

        ``join=False`` puts the job's matchers on the metric (``rmsjob_info``).
        ``W`` is 1 ms longer than the window, as VictoriaMetrics windows are
        open on the left. It reads the samples of a range query over the window
        but returns one point per series.
        """
        at = self.end_time + timedelta(seconds=end_pad)
        window = f"[{round((at - (since or self.start_time)).total_seconds() * 1000) + 1}ms]"
        # VictoriaMetrics v1.109's increase_pure(m[W]) also counts the last value of a session ended before the window.
        rollup = f'aggr_over_time(("{func}"), ' if func == "increase_pure" else f"{func}("
        if join:
            scope = f"max by (instance) (last_over_time({self._job_selector()}{window}))"
            promql = f"{rollup}{metric}{window}) * on (instance) group_left() ({scope})"
        else:
            promql = f"{rollup}{self._scoped_selector(metric, join=False)}{window})"
        rows = self._query_range(promql, at, at, _LOOKBEHIND)
        return [(r["metric"], float(r["values"][-1][1])) for r in rows]

    # ------------------------------------------------------------------
    # Counter increase (server-side reset-aware totals)
    # ------------------------------------------------------------------

    def _counter_rollup(
        self,
        func: str,
        agg: str,
        metric: str,
        range_secs: int,
        literal_filters: dict[str, str] | None,
        regex_filters: dict[str, str] | None,
        group_by: str,
    ) -> str:
        """Build ``{agg} by ({group_by}) ({func}(metric[Ds]) <job-scope join>)``.

        The rollup (``increase`` / ``resets`` / ``tfirst_over_time`` /
        ``tlast_over_time``) applies directly to the raw metric selector so it
        reads raw samples (step-independent, no subquery resampling); the
        ``rmsjob_info`` identity multiply (value 1) then scopes the result to
        this job's instances, exactly as :meth:`_scoped_selector`.
        """
        matchers = _matchers(literal_filters, regex_filters)
        selector = metric
        if matchers:
            selector = f"{metric}{{{matchers}}}"
        # The rollup spans the whole window, so the job-scope join must too: a
        # plain instant ``rmsjob_info`` at ``eval_at`` would drop nodes whose job
        # record is no longer live at that single instant (staggered shutdown).
        # ``last_over_time(...[Ds])`` yields the identity (1) for every instance
        # that had any job sample anywhere in the window.
        join_expr = f"max by (instance) (last_over_time({self._job_selector()}[{range_secs}s]))"
        rolled = f"{func}({selector}[{range_secs}s])"
        scoped = f"{rolled} * on (instance) group_left() ({join_expr})"
        return f"{agg} by ({group_by}) ({scoped})"

    def _rollup_values(self, promql: str, eval_at: datetime, key_labels: tuple[str, ...]) -> dict[tuple, float]:
        """Evaluate an instant rollup at ``eval_at`` → ``{key: value}`` per series."""
        results = self._query_range(promql, eval_at, eval_at, 1)
        out: dict[tuple, float] = {}
        for r in results:
            m = r.get("metric", {})
            key = tuple(str(m.get(label, "unknown")) for label in key_labels)
            vals = r.get("values")
            if not vals or vals[-1][1] == "NaN":
                continue
            try:
                out[key] = float(vals[-1][1])
            except (ValueError, TypeError):
                continue
        return out

    def counter_increase(self, metric, key_labels, literal_filters=None, regex_filters=None):
        """Server-side reset-aware totals with a per-key client-side fallback.

        Fast path: three instant rollup queries over the padded job range,
        grouped by ``key_labels``, give per-key ``increase()`` total, observed
        span (``tlast - tfirst``), and ``resets()`` count in one shot. A series
        with no resets is exactly the case where despike is a no-op and
        ``reset_aware_delta == increase()``, so ``resets == 0`` keys are
        bit-for-bit equivalent to :func:`compute.per_key_increase`.

        Fallback: keys with ``resets > 0`` are ambiguous server-side (spurious
        zero, genuine reset, or time-mux), so they are recomputed via the full
        per-key fetch + :func:`compute.per_key_increase`, preserving today's
        exact behavior (including the ``monotonic`` flag).
        """
        group_by = ", ".join(key_labels)
        range_secs = int(math.ceil(self.job_duration)) + 120
        eval_at = self.end_time

        total_q = self._counter_rollup("increase", "sum", metric, range_secs, literal_filters, regex_filters, group_by)
        resets_q = self._counter_rollup("resets", "sum", metric, range_secs, literal_filters, regex_filters, group_by)
        tlast_q = self._counter_rollup(
            "tlast_over_time", "max", metric, range_secs, literal_filters, regex_filters, group_by
        )
        tfirst_q = self._counter_rollup(
            "tfirst_over_time", "min", metric, range_secs, literal_filters, regex_filters, group_by
        )
        span_q = f"{tlast_q} - {tfirst_q}"

        totals = self._rollup_values(total_q, eval_at, key_labels)
        spans = self._rollup_values(span_q, eval_at, key_labels)
        resets = self._rollup_values(resets_q, eval_at, key_labels)

        out: dict[tuple, tuple[float, float, bool]] = {}
        for key, delta in totals.items():
            span = max(0.0, spans.get(key, 0.0))
            out[key] = (delta, span, resets.get(key, 0.0) == 0)

        reset_keys = {key for key, (_, _, mono) in out.items() if not mono}
        if reset_keys:
            fb_regex = dict(regex_filters or {})
            if "name" in key_labels:
                ni = key_labels.index("name")
                names = sorted({key[ni] for key in reset_keys})
                fb_regex["name"] = "|".join(names)
            results = self.job_query(
                metric, self.auto_step(), literal_filters=literal_filters, regex_filters=fb_regex or None
            )
            refined = compute.per_key_increase(results, key_labels)
            for key in reset_keys:
                if key in refined:
                    out[key] = refined[key]
        return out

    # ------------------------------------------------------------------
    # Job discovery
    # ------------------------------------------------------------------

    def discover_job(self, jobid: str) -> bool:
        self.jobid = jobid
        now = datetime.now(timezone.utc) + timedelta(minutes=1)
        promql = f'max(rmsjob_info{{jobid="{jobid}", jobstep=~".*"}})'

        start_time = end_time = None
        for day in range(SCAN_DAYS):
            scan_end = now - timedelta(days=day)
            scan_start = scan_end - timedelta(days=1)
            results = self._query_range(promql, scan_start, scan_end, SCAN_STEP)
            if not end_time and results:
                end_time = datetime.fromtimestamp(results[0]["values"][-1][0], tz=timezone.utc)
                start_time = datetime.fromtimestamp(results[0]["values"][0][0], tz=timezone.utc)
                continue
            if end_time and results:
                start_time = datetime.fromtimestamp(results[0]["values"][0][0], tz=timezone.utc)
                continue
            if end_time and not results:
                break

        if start_time is None:
            return False

        self.start_time = start_time
        self.end_time = end_time
        self._discover_sampling_interval()
        # Always: the scan's grid points are not the job's first and last samples.
        self._refine_range(self.sampling_interval)
        self.end_is_last_sample = True
        self._populate_metadata()
        return True

    def _refine_range(self, interval: float) -> None:
        """Refine job start/end times to actual sample timestamps."""
        range_secs = int(SCAN_STEP * 4)
        selector = f'rmsjob_info{{jobid="{self.jobid}", jobstep=~".*"}}'

        eval_at = self.start_time + timedelta(seconds=SCAN_STEP)
        promql = f"min(tfirst_over_time({selector}[{range_secs}s]))"
        results = self._query_range(promql, eval_at, eval_at, 1)
        if results and results[0].get("values"):
            ts = float(results[0]["values"][0][1])
            self.start_time = datetime.fromtimestamp(ts, tz=timezone.utc)

        eval_at = self.end_time + timedelta(seconds=SCAN_STEP)
        promql = f"max(tlast_over_time({selector}[{range_secs}s]))"
        results = self._query_range(promql, eval_at, eval_at, 1)
        if results and results[0].get("values"):
            ts = float(results[0]["values"][0][1])
            self.end_time = datetime.fromtimestamp(ts, tz=timezone.utc)

    def _discover_sampling_interval(self) -> None:
        step = self.coarse_step()
        info = self._query_range(
            f"omnistat_info * on (instance) group_left() (max by (instance) ({self._job_selector()}))",
            self.start_time,
            self.end_time,
            step,
        )
        intervals = []
        for r in info:
            m = r.get("metric", {})
            self.omnistat_version = self.omnistat_version or m.get("version")
            try:
                if m.get("interval_secs") is not None:
                    intervals.append(float(m["interval_secs"]))
            except (ValueError, TypeError):
                pass
        if intervals and self.sampling_interval is None:
            self.sampling_interval = min(intervals)

    def ensure_metadata(self) -> None:
        """Lazily fetch descriptive metadata a rehydrated context lacks."""
        if not self.hosts:
            self._populate_metadata()

    def _populate_metadata(self) -> None:
        """The overview's metadata, from one rollup per metric over the window: every node in it counts."""
        if self.hosts:
            return
        hosts = set()
        for m, _ in self.series_rollups("rmsjob_info", "last_over_time", join=False):
            host = m.get("instance")
            if host:
                hosts.add(host)
            self.user = self.user or m.get("user")
            self.partition = self.partition or m.get("partition")
            self.nodes_label = self.nodes_label or m.get("nodes")
        self.hosts = sorted(hosts)

        gpus = [v for _, v in self.series_rollups("rocm_num_gpus", "max_over_time")]
        if gpus:
            self.gpus_per_node = int(max(gpus))

        for m, _ in self.series_rollups("rocm_version_info", "last_over_time"):
            gtype = m.get("type", "")
            if gtype:
                self.gpu_types.add(gtype)
            vbios = m.get("vbios")
            if vbios:
                self.vbios_versions.add(vbios)
            driver = m.get("driver_ver")
            if driver:
                self.driver_versions.add(driver)

    def get_db_info(self):
        return {"type": "tsdb", "url": self.url}

    def db_summary(self):
        """List the database's jobs and Omnistat metrics (no job context needed).

        One rollup gives the first and last sample of each job's ``rmsjob_info``
        series over the job lookup horizon. Nodes without a job publish it
        without a jobid and are left out.
        """
        now = datetime.now(timezone.utc) + timedelta(minutes=1)
        promql = f'aggr_over_time(("tfirst_over_time", "tlast_over_time"), rmsjob_info{{jobid!=""}}[{SCAN_DAYS}d])'
        samples = [(r["metric"], float(r["values"][-1][1])) for r in self._query_range(promql, now, now, 1)]
        jobs = build_jobs_summary(samples)
        hosts = sorted({m["instance"] for m, _ in samples if m.get("instance")})

        # Scope the metric listing to the span covered by the jobs found above,
        # so it reflects what those jobs actually collected rather than the
        # full retention window.
        relevant: list[str] = []
        if jobs:
            span_start = min(datetime.fromisoformat(j["start_time"]) for j in jobs)
            span_end = max(datetime.fromisoformat(j["end_time"]) for j in jobs)
            all_metrics = self.label_values("__name__", start=span_start, end=span_end)
            relevant = sorted(n for n in all_metrics if n.startswith(("rocm_", "omnistat_", "rmsjob_")))

        return {
            "num_jobs": len(jobs),
            "jobs": jobs,
            "num_hosts": len(hosts),
            "hosts": hosts,
            "num_metrics": len(relevant),
            "metrics": relevant,
        }
