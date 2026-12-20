"""Finding recurring payments (subscriptions, bills, rent, salary) in a history.

The transactions of one payee and category form a candidate series. It counts
as recurring when its typical gap fits a calendar period and most single gaps
stay close to it:

1. The median gap between consecutive dates picks the period (weekly, monthly,
   …, yearly); medians are not thrown off by one late or doubled payment.
2. At least ``min_regularity`` of the gaps must lie within the period's
   tolerance (for monthly: 30.4 ± 6 days).
3. Weekly to quarterly series need three occurrences. Half-yearly and yearly
   ones need two, whose amounts must then lie within 10 % of each other, so
   that two visits to a shop half a year apart do not count.

The amount is "fixed" when it stays the same (within 2 %) from one payment to the
next, apart from a step now and then: a subscription, a rent or a salary between
two raises. It is expected to stay where it is now. Otherwise it is "variable"
(utility bills) and the median of the last three is expected.

The next payment is expected one period after the last; for calendar-month
periods on the day of the month that the last three payments are nearest to,
counted across the end of the month (a rent paid on the 31st and the 1st). A
series is "late" once that date has passed by more than the tolerance, and
"stopped" once a whole period has passed without it.

This is a transparent rule, in the spirit of the recurring-payment and
subscription views of apps such as Monarch and Firefly III, not a fitted model.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from itertools import takewhile

from financeproject.core.dates import add_months, on_day, paid_for, usual_day


@dataclass(frozen=True)
class Period:
    name: str
    days: float
    """Nominal length in days."""
    months: int | None
    """Length in calendar months, for the periods that follow the calendar."""
    low: float
    high: float
    """Range of the median gap that selects this period."""
    tolerance: int
    """How far a single gap may stray from the nominal length, in days."""
    min_count: int


PERIODS = (
    Period("weekly", 7, None, 5, 9, 2, 3),
    Period("every 2 weeks", 14, None, 12, 16, 3, 3),
    Period("monthly", 30.44, 1, 26, 35, 6, 3),
    Period("every 2 months", 60.88, 2, 55, 66, 8, 3),
    Period("quarterly", 91.31, 3, 84, 98, 10, 3),
    Period("every 6 months", 182.62, 6, 170, 196, 15, 2),
    Period("yearly", 365.25, 12, 350, 380, 20, 2),
)
FIXED_TOLERANCE = Decimal("0.02")
PAIR_TOLERANCE = Decimal("0.10")
ACTIVE, LATE, STOPPED = "active", "late", "stopped"


@dataclass(frozen=True, slots=True)
class Occurrence:
    on: date
    amount: Decimal
    """Size of the payment (positive)."""
    ref: int | None = None
    """What the caller needs to find the payment again (the transaction's number)."""


@dataclass(frozen=True, slots=True)
class Step:
    """A change of an amount that otherwise stays the same."""

    at: int
    """Which payment it came with (0: the first)."""
    ratio: float
    """The new amount over the one that held before."""
    holds: bool
    """Whether it stayed (a raise); if not, the payment after it was back at the amount before (a bonus)."""


def same_amount(a: Decimal, b: Decimal) -> bool:
    """Equal but for :data:`FIXED_TOLERANCE`."""
    return abs(a - b) <= FIXED_TOLERANCE * max(a, b)


def steps_of(amounts: Sequence[Decimal]) -> tuple[Decimal, list[Step]]:
    """The amount that holds now, and the changes on the way to it.

    Whether a change that came with the last payment will hold is not known yet: it is taken to, unless more of the
    earlier ones did not than did."""
    level, steps, at = amounts[0], [], 1
    while at < len(amounts):
        amount = amounts[at]
        if same_amount(amount, level) or level <= 0:
            at += 1
            continue
        ratio = float(amount / level)
        if at + 1 == len(amounts):
            holds = sum(1 if s.holds else -1 for s in steps) >= 0
        else:
            holds = not same_amount(amounts[at + 1], level)
        steps.append(Step(at, ratio, holds))
        if holds:
            level = amount
            at += 1
        else:
            at += 2  # the payment after it is back at the amount before
    return level, steps


@dataclass(frozen=True)
class Series:
    label: str
    category: str
    direction: int
    """−1 for money out, +1 for money in."""
    commodity: str
    period: Period
    occurrences: tuple[Occurrence, ...]
    regularity: float
    """Share of gaps within the period's tolerance."""

    @property
    def last(self) -> Occurrence:
        return self.occurrences[-1]

    @property
    def amounts(self) -> list[Decimal]:
        return [o.amount for o in self.occurrences]

    @cached_property
    def _level(self) -> tuple[Decimal, list[Step]]:
        return steps_of(self.amounts)

    @property
    def steps(self) -> list[Step]:
        """The changes of the amount from one payment to the next (many, when it varies)."""
        return self._level[1]

    @property
    def fixed(self) -> bool:
        """The amount stays the same, apart from at most one change in three payments."""
        return min(self.amounts) > 0 and 3 * len(self.steps) <= len(self.amounts) - 1

    @property
    def typical(self) -> Decimal:
        """The amount to expect next: the one that holds now if it is fixed, else the median of the last three."""
        return self._level[0] if self.fixed else Decimal(statistics.median(self.amounts[-3:]))

    @cached_property
    def next_due(self) -> date:
        return next(self.coming())

    def coming(self) -> Iterator[date]:
        """The expected dates after the last payment, without end."""
        return dates_after(self.period, [o.on for o in self.occurrences])

    def status(self, today: date) -> str:
        overdue = (today - self.next_due).days
        if overdue > self.period.days:
            return STOPPED
        if overdue > self.period.tolerance:
            return LATE
        return ACTIVE

    def due_dates(self, start: date, end: date) -> list[date]:
        """Expected dates in [start, end], continuing the series from its last payment."""
        return [d for d in takewhile(lambda d: d <= end, self.coming()) if d >= start]


def dates_after(period: Period, dates: list[date]) -> Iterator[date]:
    """The dates that continue a series, without end.

    A series that follows the calendar keeps its day of the month (:func:`core.dates.usual_day`): the last payment is
    taken to be for the due day it was made for, early or late, and the next ones are whole periods after that day."""
    last, k = dates[-1], 0
    if period.months is None:
        while True:
            k += 1
            yield last + timedelta(days=k * round(period.days))
    day = usual_day(dates)
    due = paid_for(day, last)
    while True:
        k += period.months
        yield on_day(add_months(due, k), day)


def next_date(period: Period, dates: list[date]) -> date:
    return next(dates_after(period, dates))


def classify(dates: list[date]) -> tuple[Period, float] | None:
    """The period of a sorted list of dates and the share of regular gaps, or ``None``."""
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    if not gaps:
        return None
    median = statistics.median(gaps)
    for period in PERIODS:
        if period.low <= median <= period.high:
            if len(dates) < period.min_count:
                return None
            regular = sum(1 for g in gaps if abs(g - period.days) <= period.tolerance) / len(gaps)
            return period, regular
    return None


def _similar(amounts: list[Decimal]) -> bool:
    low, high = min(amounts), max(amounts)
    return low > 0 and high - low <= PAIR_TOLERANCE * high


def find_series(
    candidates: dict[object, tuple[str, str, int, str, list[Occurrence]]],
    min_regularity: float = 0.75,
) -> list[Series]:
    """Recurring series among ``candidates`` (key → label, category, direction, commodity, occurrences)."""
    out: list[Series] = []
    for label, category, direction, commodity, occurrences in candidates.values():
        occurrences = sorted(occurrences, key=lambda o: o.on)
        found = classify([o.on for o in occurrences])
        if found is None:
            continue
        period, regularity = found
        if len(occurrences) < 3 and not _similar([o.amount for o in occurrences]):
            continue
        if regularity >= min_regularity:
            out.append(Series(label, category, direction, commodity, period, tuple(occurrences), regularity))
    return sorted(out, key=lambda s: (s.direction, -s.typical, s.label))
