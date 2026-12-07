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

"""Health module: data-collection quality and health indicators."""

from __future__ import annotations

import numpy as np

from omnistat.inspect import compute
from omnistat.inspect.job.core import Module


class Health(Module):
    name = "health"

    def build(self) -> dict:
        # A rehydrated context carries no descriptive metadata (hosts,
        # nodes_label); fetch it lazily so ``expected_nodes`` is accurate.
        self.ds.ensure_metadata()
        return {
            "data_collection": self._data_collection(),
            "health": self._health(),
        }

    # ------------------------------------------------------------------
    # Data collection
    # ------------------------------------------------------------------

    def _data_collection(self) -> dict:
        """Per-node first and last raw sample, and gaps.

        A gap is a spacing above three times the expected one: the step, or the
        median spacing across nodes when longer (data without an interval
        label, or ``--interval`` below the real one).
        """
        times = self._try(self.ds.job_sample_times)

        if not times:
            return {
                "reporting_nodes": 0,
                "expected_nodes": self._expected_nodes(),
                "activation_stagger_seconds": None,
                "deactivation_stagger_seconds": None,
                "reporting_duration_per_node_seconds": None,
                "nodes_with_gaps": 0,
                "total_gaps": 0,
            }

        first_ts = [float(ts[0]) for ts in times.values()]
        last_ts = [float(ts[-1]) for ts in times.values()]
        diffs = [np.diff(ts) for ts in times.values()]
        spacings = np.concatenate(diffs)
        expected = max(self.ds.auto_step(), float(np.median(spacings)) if spacings.size else 0.0)
        gaps = [int(np.count_nonzero(d > 3 * expected)) for d in diffs]

        return {
            "reporting_nodes": len(times),
            "expected_nodes": self._expected_nodes(),
            "activation_stagger_seconds": round(max(first_ts) - min(first_ts), 2),
            "deactivation_stagger_seconds": round(max(last_ts) - min(last_ts), 2),
            "reporting_duration_per_node_seconds": self._stats([b - a for a, b in zip(first_ts, last_ts)]),
            "nodes_with_gaps": int(np.count_nonzero(gaps)),
            "total_gaps": sum(gaps),
        }

    def _expected_nodes(self) -> int | None:
        if self.ds.nodes_label:
            try:
                return int(self.ds.nodes_label)
            except (ValueError, TypeError):
                pass
        return len(self.ds.hosts) or None

    @staticmethod
    def _stats(values: list[float]) -> dict:
        arr = np.asarray(values, dtype=float)
        return {
            "mean": round(float(arr.mean()), 2),
            "min": round(float(arr.min()), 2),
            "max": round(float(arr.max()), 2),
        }

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    def _health(self) -> dict:
        step = self._health_step()
        indicators: list[dict] = []
        indicators.extend(self._check_ras())
        indicators.extend(self._check_thermal(step))
        indicators.extend(self._check_push(step))
        return {"indicators": indicators}

    def _health_step(self) -> float:
        duration = self.ds.job_duration
        step = max(float(self.ds.sampling_interval or 5.0), 5.0)
        if duration > 21600:
            return max(step, 60.0)
        if duration > 3600:
            return max(step, 15.0)
        return step

    def _check_ras(self) -> list[dict]:
        """RAS counters that rose in the window: last minus first raw sample, per card.

        Not ``increase()``: a constant count from before the job is no new
        error, and a drop (driver reload) is ignored.
        """
        out: list[dict] = []
        names = self._try(self.ds.label_values, "__name__", metric="rocm_ras_.*")
        for name in names:
            for m, delta in self._try(self.ds.series_rollups, name, "delta_prometheus"):
                if delta <= 0:
                    continue
                out.append(
                    {
                        "category": "ras",
                        "name": name,
                        "instance": m.get("instance"),
                        "card": m.get("card"),
                        "delta": int(delta),
                    }
                )
        return out

    def _check_thermal(self, step: float) -> list[dict]:
        results = self._try(self.ds.job_query, "rocm_temperature_celsius", step)
        out: list[dict] = []
        for m, values in self._iter_series(results):
            max_value = max(values)
            # Emit only "worth noticing" entries; rendering layer decides severity.
            if max_value < 90:
                continue
            out.append(
                {
                    "category": "thermal",
                    "instance": m.get("instance"),
                    "card": m.get("card"),
                    "max": round(max_value, 2),
                }
            )
        return out

    def _check_push(self, step: float) -> list[dict]:
        push_interval = self._discover_push_interval()
        if push_interval is None:
            return []
        results = self._try(self.ds.job_query, "omnistat_perf_push_background_seconds", step)
        if not results:
            return []

        deduped_by_node = [
            (m.get("instance", "unknown"), compute.dedup_consecutive(values))
            for m, values in self._iter_series(results)
        ]
        out: list[dict] = []
        for indicator in (
            self._push_exceeded_indicator(deduped_by_node, push_interval),
            self._push_trend_indicator(deduped_by_node),
        ):
            if indicator is not None:
                out.append(indicator)
        return out

    @staticmethod
    def _push_exceeded_indicator(deduped_by_node, push_interval) -> dict | None:
        """Per-node "push duration exceeded interval" indicator, or ``None``."""
        exceeded = [
            {"instance": instance, "max_push": round(max(d), 2)}
            for instance, d in deduped_by_node
            if max(d) > push_interval
        ]
        if not exceeded:
            return None
        worst = max(exceeded, key=lambda x: x["max_push"])
        return {
            "category": "push_exceeded",
            "push_interval": float(push_interval),
            "nodes_exceeded": len(exceeded),
            "worst_instance": worst["instance"],
            "worst_max_push": round(worst["max_push"], 2),
        }

    @staticmethod
    def _push_trend_indicator(deduped_by_node) -> dict | None:
        """Drift "push duration increasing" indicator from the longest series, or ``None``."""
        if not deduped_by_node:
            return None
        rep = max((d for _instance, d in deduped_by_node), key=len)
        if len(rep) < 3:
            return None
        mid = len(rep) // 2
        first = sum(rep[:mid]) / mid
        second = sum(rep[mid:]) / (len(rep) - mid)
        increase = ((second - first) / first * 100) if first > 0 else 0.0
        if increase <= 25:
            return None
        return {
            "category": "push_trend",
            "first_half_mean": round(first, 2),
            "second_half_mean": round(second, 2),
        }

    def _discover_push_interval(self) -> float | None:
        results = self._try(self.ds.label_values, "push_interval_secs", metric="omnistat_info")
        for v in results:
            try:
                return float(v)
            except (ValueError, TypeError):
                pass
        return None
