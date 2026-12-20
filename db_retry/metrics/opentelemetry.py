import typing
from collections.abc import Mapping

from opentelemetry import metrics
from opentelemetry.metrics import Meter, MeterProvider


class OpenTelemetryRecorder:
    def __init__(self, *, meter_provider: MeterProvider | None = None, meter: Meter | None = None) -> None:
        provider = meter_provider if meter_provider is not None else metrics.get_meter_provider()
        meter = meter if meter is not None else provider.get_meter(__name__)
        self._retries = meter.create_counter(
            "db.retry.attempts", description="Additional attempts of database operations"
        )
        self._exhausted = meter.create_counter(
            "db.retry.exhausted", description="Database operations that exhausted their attempts"
        )

    def __call__(self, event: str, tags: Mapping[str, typing.Any]) -> None:
        if event == "retry":
            self._retries.add(1, {"reason": tags["reason"]})
        elif event == "exhausted":
            self._exhausted.add(1, {"reason": tags["reason"]})
