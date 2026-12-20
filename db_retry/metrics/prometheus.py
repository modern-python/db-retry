import typing
from collections.abc import Mapping

from prometheus_client import CollectorRegistry, Counter


class PrometheusRecorder:
    def __init__(self, *, registry: CollectorRegistry, app_name: str = "", metrics_prefix: str = "db_retry") -> None:
        self._app_name = app_name
        labels = ("app_name", "reason")
        self._retries = Counter(
            f"{metrics_prefix}_retries_total", "Additional attempts of database operations", labels, registry=registry
        )
        self._exhausted = Counter(
            f"{metrics_prefix}_exhausted_total",
            "Database operations that exhausted their attempts",
            labels,
            registry=registry,
        )

    def __call__(self, event: str, tags: Mapping[str, typing.Any]) -> None:
        if event == "retry":
            self._retries.labels(self._app_name, tags["reason"]).inc()
        elif event == "exhausted":
            self._exhausted.labels(self._app_name, tags["reason"]).inc()
