"""Dates in Brasília time, written out so the model copies them instead of calculating."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

BRAZIL = ZoneInfo("America/Sao_Paulo")
WEEKDAYS = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)
DAYS_AHEAD = 14
_UTC_MOMENT = re.compile(r"\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?Z")


def brazil_today() -> date:
    """The business's date: the server's clock may be in another time zone."""
    return datetime.now(BRAZIL).date()


def day_text(day: date) -> str:
    """``sábado 2027-01-02``: the date in the format the tools take."""
    return f"{WEEKDAYS[day.weekday()]} {day.isoformat()}"


def next_days(today: date) -> list[str]:
    return [day_text(today + timedelta(days=n)) for n in range(1, DAYS_AHEAD + 1)]


def in_brazil_time(text: str) -> str:
    """The API writes moments in UTC: ``2027-01-02T13:00:00Z`` → ``sábado 2027-01-02 10:00``."""

    def local(match: re.Match[str]) -> str:
        try:
            moment = datetime.fromisoformat(match[1]).replace(tzinfo=UTC).astimezone(BRAZIL)
        except ValueError:  # looks like a moment, but is not one
            return match[0]
        return f"{day_text(moment.date())} {moment:%H:%M}"

    return _UTC_MOMENT.sub(local, text)
