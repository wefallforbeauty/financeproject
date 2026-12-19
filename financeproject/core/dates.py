"""Dates and calendar months. A month is represented by its first day."""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from functools import lru_cache

from financeproject.core.text import fold
from financeproject.errors import DateError

MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
MONTHS_SHORT = tuple(m[:3] for m in MONTHS)
FREQUENCIES = ("month", "week", "day")

EARLY_DAYS = 10
"""A monthly payment made up to this many days before its day is that day's, paid early (a salary before a holiday);
one made before that is the month before's, paid late."""

_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_DAY_FIRST = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})")


def parse_date(text: str | date, today: date | None = None) -> date:
    """Accept ``2026-10-09``, ``09.10.2026``, ``9/10/2026`` (day first), ``today`` and ``yesterday``."""
    if isinstance(text, date):
        return text
    today = today or date.today()
    key = fold(text)
    if key == "today":
        return today
    if key == "yesterday":
        return today - timedelta(days=1)
    try:
        if m := _ISO.fullmatch(key):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _DAY_FIRST.fullmatch(key):
            return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError as exc:
        raise DateError(f"Invalid date: {text!r} ({exc})") from exc
    raise DateError(f"Cannot read the date {text!r} (examples: 2026-10-09, 09.10.2026)")


def month_start(d: date) -> date:
    return d.replace(day=1)


@lru_cache(maxsize=None)
def _month_length(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def days_in_month(m: date) -> int:
    return _month_length(m.year, m.month)


def month_end(d: date) -> date:
    return d.replace(day=days_in_month(d))


def add_months(m: date, k: int) -> date:
    """First day of the month ``k`` months after the month of ``m``."""
    index = m.year * 12 + (m.month - 1) + k
    return date(index // 12, index % 12 + 1, 1)


def months_between(a: date, b: date) -> int:
    """Whole months from the month of ``a`` to the month of ``b``."""
    return (b.year - a.year) * 12 + (b.month - a.month)


def on_day(month: date, day: int) -> date:
    """Day ``day`` of ``month`` (its last day, if the month is shorter)."""
    return month.replace(day=min(day, days_in_month(month)))


@lru_cache(maxsize=1 << 14)  # usual_day asks for every day of the month, for the same dates again and again
def nearest_on_day(day: int, on: date) -> date:
    """The day ``day`` of a month that is nearest to ``on``; the earlier of two as near."""
    return min((on_day(add_months(on, k), day) for k in (-1, 0, 1)), key=lambda d: (abs((on - d).days), d))


def usual_day(dates: Sequence[date], last: int = 3) -> int:
    """The day of the month that monthly payments fall on: the one the last few are nearest to (31: the last day).

    Days are counted across the end of the month: a rent paid on 1 February, 1 March and 31 March is due on the 1st,
    one paid on 31 January, 28 February and 1 April on the last day. When several days are as near, it is the one
    with no date far from it, then the one nearest to the last date."""
    recent = sorted(dates)[-last:]

    def distance(day: int) -> tuple[int, int, int, int]:
        away = [abs((d - nearest_on_day(day, d)).days) for d in recent]
        return sum(away), sum(a * a for a in away), away[-1], day

    return min(range(1, 32), key=distance)


def paid_for(day: int, on: date) -> date:
    """The due day that a payment made on ``on`` is for, when it is due on day ``day`` of the month: the last one that
    is no more than :data:`EARLY_DAYS` after it."""
    limit = on + timedelta(days=EARLY_DAYS)
    here = on_day(limit, day)
    return here if here <= limit else on_day(add_months(limit, -1), day)


def parse_month(text: str) -> date:
    """Accept ``2026-09``, ``2026-9`` and ``09-2026``; return the first day of that month."""
    s = text.strip()
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})", s):
        year, month = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"(\d{1,2})[-./](\d{4})", s):
        year, month = int(m[2]), int(m[1])
    else:
        raise DateError(f"Cannot read the month {text!r} (example: 2026-09)")
    if not 1 <= month <= 12:
        raise DateError(f"Invalid month: {text!r}")
    return date(year, month, 1)


def format_month(m: date) -> str:
    return f"{m.year:04d}-{m.month:02d}"


def month_label(m: date) -> str:
    """``date(2026, 9, 1)`` → ``"September 2026"``."""
    return f"{MONTHS[m.month - 1]} {m.year}"


def business_days(start: date, end: date) -> Iterator[date]:
    """Monday to Friday between ``start`` and ``end`` inclusive (holidays not removed)."""
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def sample_dates(start: date, end: date, frequency: str = "month") -> list[date]:
    """Reporting dates from ``start`` to ``end``: month ends (``month``), Sundays
    (``week``) or every day (``day``); ``end`` is always the last date."""
    if end < start:
        return []
    out: list[date] = []
    if frequency == "month":
        d = month_end(start)
        while d < end:
            out.append(d)
            d = month_end(add_months(d, 1))
    elif frequency == "week":
        d = start + timedelta(days=(6 - start.weekday()) % 7)
        while d < end:
            out.append(d)
            d += timedelta(days=7)
    elif frequency == "day":
        d = start
        while d < end:
            out.append(d)
            d += timedelta(days=1)
    else:
        raise DateError(f"Unknown frequency {frequency!r} (month, week or day)")
    out.append(end)
    return out
