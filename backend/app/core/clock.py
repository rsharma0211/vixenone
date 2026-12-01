from datetime import datetime, timezone


def get_utc_now() -> datetime:
    """Single injectable source of current UTC time."""
    return datetime.now(timezone.utc)
