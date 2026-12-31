"""Small shared date helpers for collectors (weekday lookback)."""

from __future__ import annotations

from datetime import date, timedelta


def recent_weekdays(today: date, days: int = 5) -> list[date]:
    """Return the last ``days`` weekdays up to and including ``today`` (oldest first)."""
    result: list[date] = []
    cursor = today
    while len(result) < days:
        if cursor.weekday() < 5:
            result.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(result))
