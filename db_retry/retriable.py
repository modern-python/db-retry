import asyncpg
from sqlalchemy.exc import DBAPIError


_RETRY_REASONS = {
    asyncpg.SerializationError: "serialization_failure",
    asyncpg.DeadlockDetectedError: "deadlock",
    asyncpg.PostgresConnectionError: "connection_lost",
}
RETRIABLE_ASYNCPG_ERRORS = tuple(_RETRY_REASONS)


def _retriable_link_reason(exception: BaseException) -> str | None:
    if isinstance(exception, DBAPIError) and exception.connection_invalidated:
        return "connection_lost"
    candidate = (
        exception.orig.__cause__ if isinstance(exception, DBAPIError) and exception.orig is not None else exception
    )
    for error_type, reason in _RETRY_REASONS.items():
        if isinstance(candidate, error_type):
            return reason
    return None


def _retriable_reason(exception: BaseException) -> str | None:
    current: BaseException | None = exception
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        reason = _retriable_link_reason(current)
        if reason is not None:
            return reason
        current = current.__cause__ or current.__context__
    return None


def is_retriable(exception: BaseException) -> bool:
    """Walk __cause__/__context__; True if any link is a retriable asyncpg error or a disconnect SQLAlchemy detected."""
    return _retriable_reason(exception) is not None
