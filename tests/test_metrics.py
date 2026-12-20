import asyncio
import typing
from unittest.mock import AsyncMock, Mock, call

import asyncpg
import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, NumberDataPoint
from prometheus_client import CollectorRegistry
from sqlalchemy.exc import DBAPIError

from db_retry import postgres_retry
from db_retry.metrics.opentelemetry import OpenTelemetryRecorder
from db_retry.metrics.prometheus import PrometheusRecorder


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (asyncpg.SerializationError(), "serialization_failure"),
        (asyncpg.DeadlockDetectedError(), "deadlock"),
        (asyncpg.ConnectionDoesNotExistError(), "connection_lost"),
    ],
)
async def test_retry_metrics_classify_wrapped_errors(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, reason: str
) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    original = Exception("db error")
    original.__cause__ = error
    wrapped = DBAPIError("SELECT 1", None, original)
    recorder = Mock()
    body = AsyncMock(side_effect=[wrapped, wrapped])
    operation = postgres_retry(body, retries=2, metrics_recorder=recorder)
    with pytest.raises(DBAPIError) as raised:
        await operation()
    assert raised.value is wrapped
    assert body.await_count == 2  # noqa: PLR2004
    assert recorder.call_args_list == [call("retry", {"reason": reason}), call("exhausted", {"reason": reason})]


async def test_successful_retry_and_invalidated_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    error = DBAPIError("SELECT 1", None, Exception("connection closed"), connection_invalidated=True)
    recorder = Mock()

    @postgres_retry(retries=2, metrics_recorder=recorder)
    async def operation() -> int:
        return await body()

    body = AsyncMock(side_effect=[error, 42])
    assert await operation() == 42  # noqa: PLR2004
    recorder.assert_called_once_with("retry", {"reason": "connection_lost"})


async def test_exhausted_without_an_additional_attempt() -> None:
    recorder = Mock()
    body = AsyncMock(side_effect=asyncpg.DeadlockDetectedError())
    operation = postgres_retry(body, retries=1, metrics_recorder=recorder)
    with pytest.raises(asyncpg.DeadlockDetectedError):
        await operation()
    body.assert_awaited_once()
    recorder.assert_called_once_with("exhausted", {"reason": "deadlock"})


async def test_non_retriable_failure_emits_no_metrics() -> None:
    recorder = Mock()
    body = AsyncMock(side_effect=asyncpg.StatementCompletionUnknownError())
    operation = postgres_retry(body, metrics_recorder=recorder)
    with pytest.raises(asyncpg.StatementCompletionUnknownError):
        await operation()
    body.assert_awaited_once()
    recorder.assert_not_called()


async def test_cancelled_backoff_emits_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))
    recorder = Mock()
    body = AsyncMock(side_effect=asyncpg.SerializationError())
    operation = postgres_retry(body, retries=2, metrics_recorder=recorder)
    with pytest.raises(asyncio.CancelledError):
        await operation()
    body.assert_awaited_once()
    recorder.assert_not_called()


async def test_broken_recorder_preserves_retry_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    recorder = Mock(side_effect=RuntimeError)
    body = AsyncMock(side_effect=[asyncpg.SerializationError(), "ok"])
    operation = postgres_retry(body, retries=2, metrics_recorder=recorder)
    assert await operation() == "ok"


def test_recorders() -> None:
    registry = CollectorRegistry()
    prometheus = PrometheusRecorder(registry=registry, app_name="worker")
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    otel = OpenTelemetryRecorder(meter_provider=provider)
    try:
        for recorder in (prometheus, otel):
            recorder("retry", {"reason": "deadlock"})
            recorder("retry", {"reason": "deadlock"})
            recorder("exhausted", {"reason": "serialization_failure"})
            recorder("unknown", {})
        assert registry.get_sample_value("db_retry_retries_total", {"app_name": "worker", "reason": "deadlock"}) == 2  # noqa: PLR2004
        assert (
            registry.get_sample_value(
                "db_retry_exhausted_total", {"app_name": "worker", "reason": "serialization_failure"}
            )
            == 1
        )
        data = reader.get_metrics_data()
        assert data is not None
        exported = {
            metric.name: typing.cast("NumberDataPoint", metric.data.data_points[0])
            for resource in data.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
        }
        assert exported["db.retry.attempts"].value == 2  # noqa: PLR2004
        assert exported["db.retry.attempts"].attributes == {"reason": "deadlock"}
        assert exported["db.retry.exhausted"].value == 1
        assert exported["db.retry.exhausted"].attributes == {"reason": "serialization_failure"}
    finally:
        provider.shutdown()
