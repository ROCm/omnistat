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

"""Stats module: gauges, counters, hardware counters, and variance."""

from __future__ import annotations

from typing import Any

import numpy as np

from omnistat.inspect import compute, constants
from omnistat.inspect.job.core import Module


class Stats(Module):
    name = "stats_v2"
    param_defaults = {"cv_threshold": constants.DEFAULT_CV_THRESHOLD, "verbose": False}

    def build(self) -> dict:
        gauges, gauge_cvs = self._collect_gauges()
        counters = self._gpu_energy() + self._collect_counters()
        hw_counters = self._hardware_counters()
        kernels = self._kernels()
        rccl = self._rccl()
        variance = self._variance(gauge_cvs)
        return {
            "gauges": gauges,
            "counters": counters,
            "hardware_counters": hw_counters,
            "kernels": kernels,
            "rccl": rccl,
            "variance": variance,
        }

    # ------------------------------------------------------------------
    # Gauges + counters
    # ------------------------------------------------------------------

    def _collect_gauges(self) -> tuple[list[dict], dict[str, float]]:
        step = self.ds.auto_step()
        out: list[dict] = []
        gauge_cvs: dict[str, float] = {}
        for row in constants.GAUGE_LIST:
            results = self._fetch_series(row.name, step)
            if not results:
                continue
            if row.name in constants.COUNTER_METRICS:
                per_node = compute.per_node_counter_deltas(results)
                if not per_node:
                    continue
                _total, mean, min_value, max_value, cv, percentiles, n = compute.rate_summary(
                    per_node, min_duration=self._counter_min_duration(), qs=constants.PERCENTILES
                )
            else:
                arr = compute.pool_values(results)
                mean, min_value, max_value, cv, percentiles, n = compute.gauge_stats(arr, qs=constants.PERCENTILES)
                if mean is None:
                    continue
            gauge_cvs[row.name] = cv
            out.append(
                {
                    "source": row.source,
                    "label": row.label,
                    "name": row.name,
                    "mean": round(mean, 4),
                    "min": round(min_value, 4),
                    "max": round(max_value, 4),
                    "unit": row.unit,
                    "n": n,
                    "cv": round(cv, 4),
                    "percentiles": percentiles,
                }
            )
        return out, gauge_cvs

    def _gpu_energy(self) -> list[dict]:
        """The GPU energy row: the energy counters' rise, a reset counted on from zero; else the power integral.

        ``integrate`` holds each power value to the next sample and the last to
        the window's end, so a node that stops early is credited to the end.
        """
        for name, func in (
            ("rocm_energy_joules", "increase_prometheus"),
            ("rocm_average_socket_power_watts", "integrate"),
        ):
            total = sum(v for _, v in self.ds.series_rollups(name, func))
            if total:
                return [dict(source="GPU", label="Energy", name=name, total=round(total, 6), unit="J")]
        return []

    def _collect_counters(self) -> list[dict]:
        step = self.ds.auto_step()
        out: list[dict] = []
        for row in constants.COUNTER_LIST:
            results = self.ds.counter_series(row.name, step)
            deltas = compute.counter_deltas(results)
            if not deltas:
                continue
            out.append(
                {
                    "source": row.source,
                    "label": row.label,
                    "name": row.name,
                    "total": round(sum(deltas), 6),
                    "unit": row.unit,
                }
            )
        return out

    # ------------------------------------------------------------------
    # Hardware counters + FLOPS
    # ------------------------------------------------------------------

    # Hardware counters are keyed per GCD (one Omnistat "card" on one host).
    _HW_KEY_LABELS = ("instance", "card")

    def _hardware_counters(self) -> dict | None:
        ds = self.ds
        # Reset-aware totals are computed by the backend (server-side
        # increase()/resets() on the TSDB, full-series despike + per_key_increase
        # on CSV). The fine step matters only for the client-side/fallback path:
        # coarse truncation would drop the first ~300 s plus a trailing partial
        # window of accumulation (a job-dependent 30-100% undercount), and the
        # full range also captures GCDs that only report mid-job (activation
        # stagger) where a boundary-window query would miss them.
        effective_duration = ds.job_duration
        # Group per GCD *and* counter name in one call; the backend returns one
        # (delta, span, monotonic) tuple per (instance, card, name) key.
        per_key = ds.counter_increase("omnistat_hardware_counter", self._HW_KEY_LABELS + ("name",))
        if not per_key:
            return None

        by_name: dict[str, list[tuple[float, float, bool]]] = {}
        for key, value in per_key.items():
            by_name.setdefault(key[-1], []).append(value)

        rows: list[dict] = []
        totals: dict[str, float] = {}
        all_spans: list[float] = []
        for name in sorted(by_name):
            entries = by_name[name]
            total = float(sum(d for d, _, _ in entries))
            spans = [s for _, s, _ in entries]
            active_duration = float(np.mean(spans)) if spans else 0.0
            monotonic = all(m for _, _, m in entries)
            active_rate = total / active_duration if active_duration > 0 else 0.0
            effective_rate = total / effective_duration if effective_duration > 0 else 0.0
            rows.append(
                {
                    "counter": name,
                    "total": round(total, 6),
                    "unit": constants.HARDWARE_COUNTER_UNITS.get(name, "count"),
                    "active_rate": round(active_rate, 6),
                    "effective_rate": round(effective_rate, 6),
                    "observed_span_seconds": round(active_duration, 4),
                    "monotonic": monotonic,
                    "num_series": len(entries),
                }
            )
            totals[name] = total
            all_spans.extend(spans)

        active_duration = float(np.mean(all_spans)) if all_spans else 0.0
        flops_dicts = compute.flops(totals, active_duration, effective_duration)
        flops = [dict(**f) for f in flops_dicts] if flops_dicts else None
        variance = self._hw_counter_variance(per_key)
        return {"rows": rows, "flops": flops, "variance": variance}

    def _hw_counter_variance(self, per_key: dict[tuple, tuple]) -> dict:
        """Per-counter-name spatial variance of per-GCD counter totals.

        Mirrors :meth:`_kernel_variance`: the compared quantity is each GCD's
        cumulative counter delta (``reduction="total"``), a direct FLOPS-imbalance
        proxy since FLOPS scale with the hardware-counter total. ``per_key`` is
        ``{(instance, card, name): (delta, span, monotonic)}``.
        """
        by_counter: dict[str, dict[tuple, float]] = {}
        for (inst, card, name), (delta, _span, _monotonic) in per_key.items():
            by_counter.setdefault(name, {})[(inst, card)] = delta

        by_node, by_gpu_id, by_gpu = [], [], []
        for name in sorted(by_counter):
            per_gpu = by_counter[name]
            unit = constants.HARDWARE_COUNTER_UNITS.get(name, "count")
            meta = {"source": "GPU", "label": name, "name": name, "unit": unit}
            extra = {"counter": name}

            entry = self._variance_entry(name, ("instance", "card"), per_gpu, meta=meta, extra=extra, reduction="total")
            if entry:
                by_gpu.append(entry)

            node_totals: dict[str, float] = {}
            for (inst, _card), d in per_gpu.items():
                node_totals[inst] = node_totals.get(inst, 0.0) + d
            entry = self._variance_entry(name, ("instance",), node_totals, meta=meta, extra=extra, reduction="total")
            if entry:
                by_node.append(entry)

            by_card: dict[str, list[float]] = {}
            for (_inst, card), d in per_gpu.items():
                by_card.setdefault(card, []).append(d)
            slot = {card: float(np.mean(by_card[card])) for card in sorted(by_card)}
            entry = self._variance_entry(name, ("card",), slot, meta=meta, extra=extra, reduction="total")
            if entry:
                by_gpu_id.append(entry)

        return {
            "cv_threshold": self.p.cv_threshold,
            "metric": "counter_total",
            "by_node": by_node,
            "by_gpu_id": by_gpu_id,
            "by_gpu": by_gpu,
        }

    # ------------------------------------------------------------------
    # Kernel tracing (optional collector)
    # ------------------------------------------------------------------

    # Meta block reused for every kernel variance entry — the comparison
    # quantity is per-dispatch mean duration (Δduration_ns / Δdispatch_count).
    _KERNEL_VAR_META = {
        "source": "GPU",
        "label": "Mean dispatch duration",
        "name": "mean_dispatch_duration_ns",
        "unit": "ns",
    }
    _KERNEL_KEY_LABELS = ("instance", "card", "kernel")

    def _kernels(self) -> dict | None:
        """Kernel-trace rollup, or ``None`` when no kernel ran in the window."""
        ds = self.ds
        dur_deltas = ds.trace_increase(constants.KERNEL_DURATION_METRIC, self._KERNEL_KEY_LABELS)
        if not dur_deltas:
            return None
        cnt_deltas = ds.trace_increase(constants.KERNEL_COUNT_METRIC, self._KERNEL_KEY_LABELS)

        per_kernel_dur: dict[str, float] = {}
        per_kernel_cnt: dict[str, float] = {}
        for (_inst, _card, kernel), d in dur_deltas.items():
            per_kernel_dur[kernel] = per_kernel_dur.get(kernel, 0.0) + d
        for (_inst, _card, kernel), c in cnt_deltas.items():
            per_kernel_cnt[kernel] = per_kernel_cnt.get(kernel, 0.0) + c

        total_duration_ns = float(sum(per_kernel_dur.values()))
        total_dispatches = int(round(sum(per_kernel_cnt.values())))

        late = 0
        for metric in constants.KERNEL_LATE_METRICS:
            late += int(round(sum(ds.trace_increase(metric, ("instance",)).values())))

        rows: list[dict] = []
        for kernel, d in per_kernel_dur.items():
            disp = per_kernel_cnt.get(kernel, 0.0)
            mean = d / disp if disp > 0 else 0.0
            rows.append(
                {
                    "kernel": kernel,
                    "total_duration_ns": round(d, 4),
                    "dispatches": int(round(disp)),
                    "mean_duration_ns": round(mean, 4),
                }
            )
        rows.sort(key=lambda r: r["total_duration_ns"], reverse=True)
        top = rows if self.p.verbose else rows[: constants.TOP_KERNELS_LIMIT]

        top_names = [r["kernel"] for r in top]
        variance = self._kernel_variance(top_names, dur_deltas, cnt_deltas)

        return {
            "num_kernels": len(per_kernel_dur),
            "total_dispatches": total_dispatches,
            "total_duration_ns": round(total_duration_ns, 4),
            "late_records": late,
            "top": top,
            "variance": variance,
        }

    def _append_spatial_axes(self, per_gpu, node_values, meta, reduction, buckets, extra=None) -> None:
        """Append the three CV-gated spatial views of one per-GCD map.

        ``buckets`` is ``(by_node, by_gpu_id, by_gpu)``; each axis is appended
        to only when it clears ``cv_threshold``. ``node_values`` is the
        caller's because collapsing cards to a node is metric-specific: a sum
        for a count, a ratio of sums for a mean.
        """
        if not per_gpu:
            return
        by_node, by_gpu_id, by_gpu = buckets
        name = meta["name"]

        by_card: dict[str, list[float]] = {}
        for (_inst, card), v in per_gpu.items():
            by_card.setdefault(card, []).append(v)
        slot = {card: float(np.mean(by_card[card])) for card in sorted(by_card)}

        for key_fields, values, bucket in (
            (("instance",), node_values, by_node),
            (("card",), slot, by_gpu_id),
            (("instance", "card"), per_gpu, by_gpu),
        ):
            entry = self._variance_entry(name, key_fields, values, meta=meta, extra=extra, reduction=reduction)
            if entry:
                bucket.append(entry)

    def _kernel_variance(self, top, dur_deltas, cnt_deltas) -> dict:
        meta = self._KERNEL_VAR_META
        by_node, by_gpu_id, by_gpu = [], [], []
        # Each listed kernel's (instance, card, duration), in one pass over the keys.
        per_kernel: dict[str, list[tuple]] = {kernel: [] for kernel in top}
        for (inst, card, kernel), d in dur_deltas.items():
            if kernel in per_kernel:
                per_kernel[kernel].append((inst, card, d))
        for kernel in top:
            per_gpu: dict[tuple, float] = {}
            node_dur: dict[str, float] = {}
            node_cnt: dict[str, float] = {}
            for inst, card, d in per_kernel[kernel]:
                c = cnt_deltas.get((inst, card, kernel), 0.0)
                if c <= 0:
                    continue
                per_gpu[(inst, card)] = d / c
                node_dur[inst] = node_dur.get(inst, 0.0) + d
                node_cnt[inst] = node_cnt.get(inst, 0.0) + c

            # Ratio of sums, not a mean of per-GCD ratios: a node's mean
            # dispatch duration is its total time over its total dispatches.
            node_means = {inst: node_dur[inst] / node_cnt[inst] for inst in node_dur if node_cnt[inst] > 0}
            self._append_spatial_axes(
                per_gpu, node_means, meta, "ratio", (by_node, by_gpu_id, by_gpu), extra={"kernel": kernel}
            )

        return {
            "cv_threshold": self.p.cv_threshold,
            "metric": meta["name"],
            "by_node": by_node,
            "by_gpu_id": by_gpu_id,
            "by_gpu": by_gpu,
        }

    # ------------------------------------------------------------------
    # RCCL tracing (optional collector)
    # ------------------------------------------------------------------

    # Each RCCL metric family carries its own label set.
    _RCCL_COLLECTIVE_KEY_LABELS = ("instance", "card", "collective", "datatype", "size_bucket", "comm_size")
    _RCCL_COMM_CREATED_KEY_LABELS = ("instance", "card", "nranks")

    _RCCL_CALLS_VAR_META = {
        "source": "GPU",
        "label": "RCCL collective calls",
        "name": "collective_calls",
        "unit": "count",
    }
    # Labelled "wait" rather than "cost" because of what the metric measures
    # (see docs/metrics.md); the label is rendered verbatim into variance rows.
    _RCCL_INIT_VAR_META = {
        "source": "GPU",
        "label": "Communicator init wait",
        "name": "comm_init_total_duration_ns",
        "unit": "ns",
    }

    def _rccl(self) -> dict | None:
        """RCCL communication rollup, or ``None`` when the collector was off.

        Label and metric semantics are documented in ``docs/metrics.md``; byte
        fields carry ``_logical_`` because the underlying metric is message
        size rather than wire volume.
        """
        ds = self.ds
        calls = ds.trace_increase(constants.RCCL_COLLECTIVE_COUNT_METRIC, self._RCCL_COLLECTIVE_KEY_LABELS)
        comm_created = ds.trace_increase(constants.RCCL_COMM_CREATED_METRIC, self._RCCL_COMM_CREATED_KEY_LABELS)

        # Gate on both: a job that created communicators and then died before
        # any collective is exactly the rank-skew failure worth seeing.
        if not calls and not comm_created:
            return None

        nbytes = (
            ds.trace_increase(constants.RCCL_COLLECTIVE_BYTES_METRIC, self._RCCL_COLLECTIVE_KEY_LABELS) if calls else {}
        )
        init = ds.trace_increase(constants.RCCL_COMM_INIT_DURATION_METRIC, ("instance", "card"))
        late = int(round(sum(ds.trace_increase(constants.RCCL_LATE_METRIC, ("instance",)).values())))

        # Project the six-part key onto each axis independently; no cross
        # product is emitted.
        per_collective: dict[str, list[float]] = {}
        comm_sizes: dict[str, set[str]] = {}
        per_bucket: dict[str, list[float]] = {}
        per_datatype: dict[str, list[float]] = {}
        gpus: set[tuple] = set()
        for key, value in calls.items():
            inst, card, collective, datatype, bucket, comm_size = key
            nb = nbytes.get(key, 0.0)
            gpus.add((inst, card))
            for table, label in ((per_collective, collective), (per_bucket, bucket), (per_datatype, datatype)):
                row = table.setdefault(label, [0.0, 0.0])
                row[0] += value
                row[1] += nb
            comm_sizes.setdefault(collective, set()).add(comm_size)
        gpus.update(init.keys())

        collectives = [
            {
                "collective": name,
                "calls": int(round(c)),
                "total_logical_bytes": int(round(b)),
                "mean_logical_bytes": round(b / c, 4) if c else 0.0,
                "comm_sizes": sorted(comm_sizes.get(name, set())),
            }
            for name, (c, b) in per_collective.items()
        ]
        collectives.sort(key=lambda r: (-r["total_logical_bytes"], -r["calls"], r["collective"]))

        by_size_bucket = self._rccl_size_buckets(per_bucket)

        by_datatype = [
            {
                "datatype": name,
                "calls": int(round(c)),
                "total_logical_bytes": int(round(b)),
            }
            for name, (c, b) in per_datatype.items()
        ]
        by_datatype.sort(key=lambda r: (-r["calls"], r["datatype"]))

        return {
            "total_calls": sum(r["calls"] for r in collectives),
            "total_logical_bytes": sum(r["total_logical_bytes"] for r in collectives),
            "num_gpus_reporting": len(gpus),
            "late_records": late,
            "collectives": collectives,
            "by_size_bucket": by_size_bucket,
            "by_datatype": by_datatype,
            "communicators": self._rccl_communicators(comm_created, init),
            "variance": self._rccl_variance(calls, init),
        }

    @staticmethod
    def _rccl_size_buckets(per_bucket: dict) -> list[dict]:
        """Size buckets ordered by the size each label names, not by label text."""
        units = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}

        def size(label: str) -> float:
            return float("inf") if label == "inf" else int(label[:-1]) * units[label[-1]]

        return [
            {"size_bucket": name, "calls": int(round(c)), "total_logical_bytes": int(round(b))}
            for name, (c, b) in sorted(per_bucket.items(), key=lambda kv: size(kv[0]))
        ]

    @staticmethod
    def _rccl_communicators(comm_created: dict, init: dict) -> dict | None:
        """Communicator-creation rollup, or ``None`` when nothing was traced.

        With no creations counted the mean is ``None`` rather than 0.0, which
        would read as instantaneous creation.
        """
        if not comm_created and not init:
            return None
        per_nranks: dict[str, float] = {}
        for (_inst, _card, nranks), value in comm_created.items():
            per_nranks[nranks] = per_nranks.get(nranks, 0.0) + value
        # Numeric order; non-numeric labels such as "unknown" sort last.
        by_nranks = [
            {"nranks": n, "created": int(round(c))}
            for n, c in sorted(
                per_nranks.items(),
                key=lambda kv: (not kv[0].isdigit(), int(kv[0]) if kv[0].isdigit() else 0),
            )
        ]
        created = sum(r["created"] for r in by_nranks)
        init_total = sum(init.values())
        return {
            "created": created,
            "by_nranks": by_nranks,
            "init_total_duration_ns": round(init_total, 4),
            "mean_init_duration_ns": round(init_total / created, 4) if created else None,
        }

    def _rccl_variance(self, calls: dict, init: dict) -> dict:
        """Spread of call counts per collective across GCDs, plus init wait.

        ``metric`` is the block id ``"rccl"`` rather than a metric name: this
        block mixes two quantities. Each entry carries its own ``name``,
        ``label``, ``unit`` and ``reduction``, which is what renderers read.
        """
        by_node: list[dict] = []
        by_gpu_id: list[dict] = []
        by_gpu: list[dict] = []
        calls_meta = self._RCCL_CALLS_VAR_META

        per_collective_gpu: dict[str, dict[tuple, float]] = {}
        for (inst, card, collective, _dt, _bucket, _cs), value in calls.items():
            gpu = per_collective_gpu.setdefault(collective, {})
            gpu[(inst, card)] = gpu.get((inst, card), 0.0) + value

        for collective in sorted(per_collective_gpu):
            per_gpu = per_collective_gpu[collective]
            node_totals: dict[str, float] = {}
            for (inst, _card), v in per_gpu.items():
                node_totals[inst] = node_totals.get(inst, 0.0) + v
            self._append_spatial_axes(
                per_gpu,
                node_totals,
                calls_meta,
                "total",
                (by_node, by_gpu_id, by_gpu),
                extra={"collective": collective},
            )

        # Init wait is compared per GCD only: summing or averaging wait time
        # over a node or card slot misattributes a single late rank.
        meta = self._RCCL_INIT_VAR_META
        entry = self._variance_entry(meta["name"], ("instance", "card"), init, meta=meta, reduction="total")
        if entry:
            by_gpu.append(entry)

        return {
            "cv_threshold": self.p.cv_threshold,
            "metric": "rccl",
            "by_node": by_node,
            "by_gpu_id": by_gpu_id,
            "by_gpu": by_gpu,
        }

    # ------------------------------------------------------------------
    # Variance
    # ------------------------------------------------------------------

    def _variance(self, gauge_cvs: dict[str, float]) -> dict:
        step = self.ds.auto_step()
        gpu_raw: dict[str, list[dict]] = {}
        for name in constants.GPU_VARIANCE_METRICS:
            if gauge_cvs.get(name, 0.0) <= self.p.cv_threshold:
                continue
            gpu_raw[name] = self._fetch_series(name, step)
        by_id, by_gpu = self._gpu_variance(gpu_raw)
        c_by_node, c_by_id, c_by_gpu = self._counter_variance(step)
        return {
            "cv_threshold": self.p.cv_threshold,
            "verbose": self.p.verbose,
            "by_node": self._per_node_variance(step, gauge_cvs) + c_by_node,
            "by_gpu_id": by_id + c_by_id,
            "by_gpu": by_gpu + c_by_gpu,
        }

    def _counter_variance(self, step: float) -> tuple[list[dict], list[dict], list[dict]]:
        """Per-counter spatial variance of cumulative-counter totals.

        Returns ``(by_node, by_gpu_id, by_gpu)``. Every ``COUNTER_LIST`` metric
        gets a per-node ``by_node`` entry; GPU-source counters (xGMI) also get
        per-(instance,card) ``by_gpu`` and per-card-slot ``by_gpu_id`` entries.
        All entries carry ``reduction="total"`` (per-key cumulative delta) and
        are CV-gated by :meth:`_variance_entry`.
        """
        by_node, by_gpu_id, by_gpu = [], [], []
        for row in constants.COUNTER_LIST:
            results = self.ds.counter_series(row.name, step)
            if not results:
                continue
            meta = {"source": row.source, "label": row.label, "name": row.name, "unit": row.unit}

            per_node = compute.per_node_counter_deltas(results)
            means = {inst: delta for inst, (delta, _dur) in per_node.items()}
            entry = self._variance_entry(row.name, ("instance",), means, meta=meta, reduction="total")
            if entry:
                by_node.append(entry)

            if row.source != "GPU":
                continue
            per_gpu = compute.per_key_counter_deltas(results, ("instance", "card"))
            entry = self._variance_entry(row.name, ("instance", "card"), per_gpu, meta=meta, reduction="total")
            if entry:
                by_gpu.append(entry)

            by_card: dict[str, list[float]] = {}
            for (_inst, card), d in per_gpu.items():
                by_card.setdefault(card, []).append(d)
            slot = {card: float(np.mean(by_card[card])) for card in sorted(by_card)}
            entry = self._variance_entry(row.name, ("card",), slot, meta=meta, reduction="total")
            if entry:
                by_gpu_id.append(entry)
        return by_node, by_gpu_id, by_gpu

    @staticmethod
    def _extreme(key_fields: tuple, k: Any, v: float) -> dict:
        """Build an extreme entry dict from the key fields, key, and value."""
        kw: dict[str, Any] = {"value": round(float(v), 4)}
        if len(key_fields) == 1:
            kw[key_fields[0]] = str(k)
        else:
            for field, part in zip(key_fields, k):
                kw[field] = str(part)
        return kw

    def _metric_entry_extremes_of_means(
        self,
        name: str,
        key_fields: tuple,
        key_to_value: dict[Any, float],
        meta: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
        reduction: str = "temporal_mean",
    ) -> dict:
        """Wrap a ``{key: value}`` dict in the unified variance-entry shape.

        ``meta`` (``{"source","label","name","unit"}``) overrides the default
        ``constants.GAUGE_BY_METRIC[name]`` lookup so non-gauge entries (e.g.
        kernels) can reuse this shape without a ``GAUGE_BY_METRIC`` row.
        ``extra`` is merged into the entry (e.g. ``{"kernel": <full name>}``).
        ``reduction`` names how each key's whole-job series was collapsed to the
        scalar being compared (``temporal_mean`` | ``rate`` | ``ratio``); ``min``
        and ``max`` are the extremes of those per-key reduced values.
        """
        items = list(key_to_value.items())
        items.sort(key=lambda kv: kv[1])
        min_k, min_v = items[0]
        max_k, max_v = items[-1]
        n = len(key_to_value)

        if meta is None:
            metric = constants.GAUGE_BY_METRIC[name]
            meta = {"source": metric.source, "label": metric.label, "name": name, "unit": metric.unit}

        entry: dict[str, Any] = dict(extra or {})
        entry.update(
            {
                "source": meta["source"],
                "label": meta["label"],
                "name": meta["name"],
                "unit": meta["unit"],
                "reduction": reduction,
                "n": n,
                "cv": round(compute.cv_of(key_to_value.values()), 4),
                "min": self._extreme(key_fields, min_k, min_v),
                "max": self._extreme(key_fields, max_k, max_v),
            }
        )

        def all_block():
            if len(key_fields) == 1:
                return {str(k): round(float(v), 4) for k, v in key_to_value.items()}
            return [self._extreme(key_fields, k, v) for k, v in key_to_value.items()]

        if n <= constants.INLINE_ALL_THRESHOLD:
            entry["all"] = all_block()
        else:
            entry["percentiles"] = compute.percentiles_of(key_to_value.values(), constants.PERCENTILES)
            if self.p.verbose:
                entry["all"] = all_block()
        return entry

    def _variance_entry(self, name, key_fields, means, meta=None, extra=None, reduction="temporal_mean") -> dict | None:
        """Gate a {key: value} dict on between-key CV; wrap it, or None if absent/uniform."""
        if not means or compute.cv_of(means.values()) <= self.p.cv_threshold:
            return None
        return self._metric_entry_extremes_of_means(
            name, key_fields, means, meta=meta, extra=extra, reduction=reduction
        )

    def _counter_min_duration(self) -> float:
        return float(self.ds.sampling_interval or 0.0)

    def _per_node_variance(self, step: float, gauge_cvs: dict[str, float]) -> list[dict]:
        out: list[dict] = []
        for name, cv in gauge_cvs.items():
            if cv <= self.p.cv_threshold:
                continue
            if name not in constants.GAUGE_BY_METRIC:
                continue
            if name in constants.COUNTER_METRICS:
                results = self._fetch_series(name, step)
                per_node_totals = compute.per_node_counter_deltas(results)
                min_dur = self._counter_min_duration()
                means = {n: d / dur for n, (d, dur) in per_node_totals.items() if d > 0 and dur >= min_dur and dur > 0}
                reduction = "rate"
            elif name in constants.DROP_ZERO_SERIES_METRICS:
                results = self._fetch_series(name, step)
                means = compute.per_label_means(results, "instance")
                reduction = "temporal_mean"
            else:
                means = dict(self.ds.agg_by_label(name, "instance", step))
                reduction = "temporal_mean"
            entry = self._variance_entry(name, ("instance",), means, reduction=reduction)
            if entry:
                out.append(entry)
        return out

    def _gpu_variance(self, gpu_raw):
        """Per-(instance,card) temporal means → (by_gpu_id, by_gpu) in one pass."""
        by_id, by_gpu = [], []
        for name, results in gpu_raw.items():
            assert name not in constants.COUNTER_METRICS, (
                f"GPU_VARIANCE_METRICS contains counter {name!r}; per-card aggregation "
                "of cumulative counters is meaningless."
            )
            means = {}
            for m, values in self._iter_series(results):
                means[(m.get("instance", "unknown"), m.get("card", "?"))] = float(np.mean(values))
            if not means:
                continue
            by_card = {}
            for (_inst, card), v in means.items():
                by_card.setdefault(card, []).append(v)
            slot = {card: float(np.mean(by_card[card])) for card in sorted(by_card)}

            gpu_entry = self._variance_entry(name, ("instance", "card"), means)
            if gpu_entry:
                by_gpu.append(gpu_entry)
            id_entry = self._variance_entry(name, ("card",), slot)
            if id_entry:
                by_id.append(id_entry)
        return by_id, by_gpu
