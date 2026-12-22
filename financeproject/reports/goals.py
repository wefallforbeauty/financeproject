"""Goals: an amount to have by a month, what is there for it now, what it needs a month, and the chance of reaching
it in the futures of the scenarios (docs/METHOD.md §38).

Goals are taken in the order of their months, then of their names: the money of an earlier goal, spent or kept, is
not counted again for a later one, so a goal is reached when what it counts covers its own amount and those of the
goals before it. An amount is in the prices of the day it was set and grows with the CPI. The futures are those of
``finance scenario`` (core/scenario.py) without any event; savings are the cash, what is within reach in days
(liquidity tiers 0 and 1: foreign currency, deposits, gold, funds, shares) less the debt of cards and overdrafts, and
what the plan invests.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject.core import scenario as sc
from financeproject.core.dates import add_months, month_start
from financeproject.errors import FinanceError
from financeproject.ledger.models import Goal

SAVINGS, WORTH = "savings", "worth"
COUNTS = (SAVINGS, WORTH)
AFTER = 12
"""Months the futures run past the last goal's month, to see when a goal is reached late."""
LIKELY, EVEN = 0.8, 0.5
"""A goal reached in at least this share of the futures is likely; under the second, unlikely."""
REACHED, MISSED, COVERED = "reached", "missed", "covered"
LIKELY_NAME, POSSIBLE, UNLIKELY = "likely", "possible", "unlikely"
MONTH_DAYS = 365.25 / 12
NAME_LENGTH = 100
WARNINGS = ("stale", "short")
"""The forecast's notes a goal's chance depends on."""


def months_between(first: date, last: date) -> int:
    """Whole months from ``first``'s month to ``last``'s."""
    return (last.year - first.year) * 12 + last.month - first.month


# --------------------------------------------------------------------------- the goals kept


def goal_rows(session: Session) -> list[Goal]:
    """Every goal, in the order they are reached: by month, then by name."""
    return sorted(session.scalars(select(Goal)), key=lambda g: (g.due, g.name.casefold()))


def find_goal(session: Session, name: str) -> Goal:
    """The goal named ``name`` (case does not matter), or the only one whose name holds it."""
    rows = goal_rows(session)
    key = " ".join(name.split()).casefold()
    exact = [g for g in rows if g.name.casefold() == key]
    if exact:
        return exact[0]
    some = [g for g in rows if key and key in g.name.casefold()]
    if len(some) == 1:
        return some[0]
    if some:
        raise FinanceError(f"{name!r} is in the name of more than one goal: {', '.join(g.name for g in some)}.")
    raise FinanceError(f"No goal is named {name!r}. List them with: finance goal list")


def set_goal(
    session: Session,
    name: str,
    amount: Decimal,
    due: date,
    counts: str = SAVINGS,
    note: str | None = None,
    today: date | None = None,
) -> tuple[Goal, bool]:
    """A goal of ``amount`` in today's prices by the end of ``due``'s month; a goal of the same name is changed.
    Returns the goal and whether it is new."""
    today = today or date.today()
    name = " ".join(name.split())
    if not name:
        raise FinanceError("A goal needs a name.")
    if len(name) > NAME_LENGTH:
        raise FinanceError(f"A goal's name is at most {NAME_LENGTH} characters.")
    if amount <= 0:
        raise FinanceError("A goal's amount must be more than zero.")
    if counts not in COUNTS:
        raise FinanceError(f"A goal counts {' or '.join(COUNTS)}.")
    due = month_start(due)
    if due < month_start(today):
        raise FinanceError(f"{due:%Y-%m} has passed: a goal is for this month or a later one.")
    row = next((g for g in goal_rows(session) if g.name.casefold() == name.casefold()), None)
    new = row is None
    if row is None:
        row = Goal(name=name, amount=amount, due=due, priced=today, counts=counts, note=note)
        session.add(row)
    else:
        row.name, row.amount, row.due, row.priced, row.counts, row.note = name, amount, due, today, counts, note
    session.flush()
    return row, new


def remove_goal(session: Session, name: str) -> str:
    """Remove a goal; returns its name."""
    goal = find_goal(session, name)
    session.delete(goal)
    session.flush()
    return goal.name


# --------------------------------------------------------------------------- the report


@dataclass
class GoalLine:
    goal: Goal
    amount: float
    """In today's prices."""
    before: float
    """What the goals before it take, in today's prices."""
    have: float
    """What is there for it now, of what it counts, after the goals before it."""
    short: float
    """What it and the goals before it still need, of what it counts."""
    months: int
    """Whole months after this one to its month: 0 when it is due this month, below 0 when its month has passed."""
    chance: float | None = None
    """The share of the futures that reach it by its month's end (None: its month is past or beyond the futures)."""
    when: date | None = None
    """The month by which half the futures reach it (None: not in the months the futures run)."""

    @property
    def share(self) -> float:
        return min(self.have / self.amount, 1.0) if self.amount > 0 else 1.0

    @property
    def needed(self) -> float:
        """A month, in today's prices, from now to its month, to reach it and the goals before it."""
        if self.months < 0:
            return 0.0
        return self.short / max(self.months, 1)

    @property
    def status(self) -> str:
        if self.months < 0:
            return REACHED if self.have >= self.amount - 0.005 else MISSED
        if self.chance is None:
            return COVERED if self.have >= self.amount - 0.005 else ""
        if self.chance >= LIKELY:
            return LIKELY_NAME
        return POSSIBLE if self.chance >= EVEN else UNLIKELY


@dataclass
class GoalReport:
    today: date
    lines: list[GoalLine]
    now: dict[str, float] = field(default_factory=dict)
    """What each measure is on the day: savings and net worth."""
    growth: dict[str, float] = field(default_factory=dict)
    """Measure → what it grows a month in today's prices in half the futures, to the last month they run."""
    months: int = 0
    """The whole months after this one the futures run."""
    draws: int = 0
    notes: list[str] = field(default_factory=list)
    warnings: list = field(default_factory=list)
    """The forecast's notes on the ledger itself (``reports.forecast.Note``): its last transaction is old, or it is
    short."""
    error: str | None = None
    """Why there are no futures."""

    @property
    def steady(self) -> float:
        """A month, in today's prices, from now on, that reaches every goal still to come by its month."""
        return max((line.needed for line in self.lines), default=0.0)

    @property
    def last(self) -> date:
        return add_months(month_start(self.today), self.months)


def _first_reached(have: np.ndarray, target: np.ndarray, start: int) -> np.ndarray:
    """For each future, the first column from ``start`` on where ``have`` covers ``target`` (inf: none does)."""
    ok = have[:, start:] >= target[:, start:]
    first = np.argmax(ok, axis=1).astype(float) + start
    first[~ok.any(axis=1)] = math.inf
    return first


def goal_report(
    session: Session, today: date | None = None, draws: int = 1000, seed: int = sc.SEED
) -> GoalReport:
    """The goals on ``today``: what is there for each now, what each needs a month, and the chance of reaching each
    in the futures of the scenarios."""
    from financeproject.reports import scenario as scn
    from financeproject.reports.context import load_market_data

    today = today or date.today()
    rows = goal_rows(session)
    if not rows:
        return GoalReport(today, [])
    this = month_start(today)
    deflator = load_market_data(session).deflator
    notes: list[str] = []
    if deflator is None:
        notes.append("no_cpi")
    amounts = [
        float(g.amount) * (1.0 if deflator is None else deflator.level(today) / deflator.level(g.priced)) for g in rows
    ]
    months = [months_between(this, g.due) for g in rows]
    coming = [m for m in months if 0 <= m <= scn.MAX_MONTHS]
    if any(m > scn.MAX_MONTHS for m in months):
        notes.append("beyond")
    if any(m < 0 for m in months):
        notes.append("passed")
    horizon = max(1, min(scn.MAX_MONTHS, max(coming, default=0) + AFTER))
    error, run, setup = None, None, None
    try:
        setup = scn.prepare(session, today, horizon)
        if coming:
            run = scn.run_draws(setup, scn.apply(setup, ()), draws, seed)
    except FinanceError as exc:
        error = str(exc)
    now = {SAVINGS: setup.household.savings, WORTH: setup.household.worth} if setup else {SAVINGS: 0.0, WORTH: 0.0}
    lines: list[GoalLine] = []
    before = 0.0
    for g, amount, m in zip(rows, amounts, months):
        have = now[g.counts]
        lines.append(
            GoalLine(g, amount, before, min(max(have - before, 0.0), amount), max(before + amount - have, 0.0), m)
        )
        before += amount
    warnings = [n for n in setup.notes if n.code in WARNINGS] if setup else []
    report = GoalReport(
        today, lines, now, months=horizon, draws=draws if run else 0, notes=notes, warnings=warnings, error=error
    )
    if run is None:
        return report
    p = run.projection
    measures = {SAVINGS: p.savings, WORTH: p.worth}
    # each goal's amount in lira of every month of every future; the goals before it are added to it
    target = np.zeros_like(p.prices)
    for line in lines:
        g = line.goal
        target = target + line.amount * p.prices
        if not 0 <= line.months <= scn.MAX_MONTHS:
            continue
        have = measures[g.counts]
        line.chance = float(np.mean(have[:, line.months] >= target[:, line.months]))
        half = float(np.quantile(_first_reached(have, target, line.months), 0.5, method="inverted_cdf"))
        line.when = add_months(this, int(half)) if math.isfinite(half) else None
    elapsed = setup.grid.days / MONTH_DAYS
    report.growth = {
        SAVINGS: float(np.median(p.real_savings[:, -1] - p.start_savings)) / elapsed,
        WORTH: float(np.median(p.real_worth[:, -1] - p.start_worth)) / elapsed,
    }
    return report


NOTES = {
    "no_cpi": "No CPI is stored: the amounts do not grow with prices (finance price update).",
    "beyond": "The futures run {months} months: a goal due later has no chance given.",
    "passed": "A goal whose month has passed still comes first: remove it once it is done.",
}
