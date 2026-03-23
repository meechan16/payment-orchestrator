from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def compute_backoff_seconds(attempt_number: int, base_seconds: int, max_seconds: int = 300) -> int:
    return min(base_seconds * (2 ** max(attempt_number - 1, 0)), max_seconds)
