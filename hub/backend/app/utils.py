from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    """Naive UTC timestamp; SQLite does not preserve tzinfo."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def seconds_from_now(seconds: int) -> datetime:
    return utcnow() + timedelta(seconds=seconds)
