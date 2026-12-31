"""Minimal Prometheus text-exposition registry (no external dependency).

Thread-safe counters/gauges/histograms with labeled series, rendered in
the Prometheus 0.0.4 text format. Deliberately small: the API process
instruments HTTP + process metrics in-process, and queue/business gauges
are derived from the DB-backed operational metrics store at scrape time
(see ``routers/metrics.py``), so workers need no HTTP listener.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Iterable


_LABEL_ESCAPE = str.maketrans({"\\": "\\\\", '"': '\\"', "\n": "\\n"})


def _format_labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    parts = ",".join(f'{k}="{str(v).translate(_LABEL_ESCAPE)}"' for k, v in sorted(labels.items()))
    return "{" + parts + "}"


class _LabeledValue:
    """Shared labeled-series storage for scalar families (counter/gauge)."""

    _metric_type = ""

    def __init__(self, name: str, help: str) -> None:
        self.name = name
        self.help = help
        self._values: dict[tuple[tuple[str, str], ...], float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(labels: dict[str, str]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(labels.items()))

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        with self._lock:
            key = self._key(labels)
            self._values[key] = self._values.get(key, 0.0) + amount

    def render_lines(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} {self._metric_type}"]
        with self._lock:
            items = sorted(self._values.items())
        for key, value in items:
            lines.append(f"{self.name}{_format_labels(dict(key))} {value:g}")
        return lines


class _Counter(_LabeledValue):
    _metric_type = "counter"


class _Gauge(_LabeledValue):
    _metric_type = "gauge"

    def set(self, value: float, **labels: str) -> None:
        with self._lock:
            self._values[self._key(labels)] = float(value)


class _Histogram:
    def __init__(self, name: str, help: str, buckets: Iterable[float]) -> None:
        self.name = name
        self.help = help
        self.buckets = sorted(buckets)
        self._counts: dict[tuple[tuple[str, str], ...], list[float]] = {}
        self._sums: dict[tuple[tuple[str, str], ...], float] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: str) -> None:
        key = tuple(sorted(labels.items()))
        with self._lock:
            counts = self._counts.setdefault(key, [0.0] * len(self.buckets))
            for i, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[i] += 1.0
            self._sums[key] = self._sums.get(key, 0.0) + value

    def render_lines(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} histogram"]
        with self._lock:
            items = sorted(self._counts.items())
            sums = dict(self._sums)
        for key, counts in items:
            base = dict(key)
            for bound, count in zip(self.buckets, counts, strict=True):
                labels = {**base, "le": f"{bound:g}"}
                lines.append(f"{self.name}_bucket{_format_labels(labels)} {count:g}")
            labels = {**base, "le": "+Inf"}
            total = counts[-1] if counts else 0.0
            lines.append(f"{self.name}_bucket{_format_labels(labels)} {total:g}")
            lines.append(f"{self.name}_sum{_format_labels(base)} {sums.get(key, 0.0):g}")
            lines.append(f"{self.name}_count{_format_labels(base)} {total:g}")
        return lines


class PrometheusRegistry:
    """Owns all series families; render() produces the exposition payload."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._families: list[_Counter | _Gauge | _Histogram] = []

    def _family(self, name: str, kind: type, make) -> object:
        with self._lock:
            for fam in self._families:
                if fam.name == name:
                    assert isinstance(fam, kind)
                    return fam
            fam = make()
            self._families.append(fam)
            return fam

    def counter(self, name: str, help: str) -> _Counter:
        return self._family(name, _Counter, lambda: _Counter(name, help))  # type: ignore[return-value]

    def gauge(self, name: str, help: str) -> _Gauge:
        return self._family(name, _Gauge, lambda: _Gauge(name, help))  # type: ignore[return-value]

    def histogram(self, name: str, help: str, buckets: Iterable[float]) -> _Histogram:
        return self._family(name, _Histogram, lambda: _Histogram(name, help, buckets))  # type: ignore[return-value]

    def render(self, extra_lines: Iterable[str] = ()) -> str:
        lines: list[str] = []
        for fam in list(self._families):
            lines.extend(fam.render_lines())
        lines.extend(extra_lines)
        return "\n".join(lines) + "\n"


# Process-wide registry for API-process instrumentation.
REGISTRY = PrometheusRegistry()

HTTP_REQUESTS = REGISTRY.counter(
    "http_requests_total", "Total HTTP requests by method, route and status class."
)
HTTP_DURATION = REGISTRY.histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds.",
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
)
PROCESS_CPU = REGISTRY.counter("process_cpu_seconds_total", "Total user+system CPU time consumed.")
PROCESS_MEMORY = REGISTRY.gauge("process_resident_memory_bytes", "Resident memory usage in bytes.")
PROCESS_UPTIME = REGISTRY.gauge("process_uptime_seconds", "Process uptime in seconds.")
