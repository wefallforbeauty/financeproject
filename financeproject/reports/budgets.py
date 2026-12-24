"""Budgets: what each category may spend in a month, what it spent, what is left (docs/METHOD.md §37).

A budget belongs to a category, or to a name above categories (``Expenses:Food`` for groceries and restaurants), from
a month on; a later row of the same category changes it from its month. Spending counts toward the budget of its
deepest category that has one in that month, and only toward it. A budget that follows prices grows with the prices
of its category's group of the CPI (the one its inflation uses, §36), held at the last month published; with
carry-over, what is left at a month's end, or overspent, is added to the next month's.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from financeproject.core import coicop
from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.recurring import LATE, STOPPED
from financeproject.errors import FinanceError
from financeproject.ingest.learn import simple_transactions
from financeproject.ledger.db import UNCATEGORIZED_EXPENSE
from financeproject.ledger.models import Budget
from financeproject.prices.store import load_group_prices
from financeproject.reports.basket import chosen_groups, expense_category, whole_months
from financeproject.reports.income import income_statement

PRICES, FIXED = "prices", "fixed"
FOLLOWS = (PRICES, FIXED)
OK, TIGHT, OVER = "ok", "tight", "over"
CENT = Decimal("0.01")
LUMPY = 0.5
"""Spending whose typical month (the median) is under this share of the average comes in lumps: its budget is best
kept with carry-over, so that the months without spending save for the month with it."""


def _money(value: Decimal | float) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


# --------------------------------------------------------------------------- the budgets kept


def set_budget(
    session: Session,
    category: str,
    amount: Decimal,
    start: date,
    follows: str = PRICES,
    carry: bool = False,
    note: str | None = None,
) -> tuple[str, Budget]:
    """A budget of ``amount`` a month for ``category`` from ``start``'s month on (replacing the one of that month)."""
    path = expense_category(session, category)
    if amount < 0:
        raise FinanceError("A budget cannot be negative.")
    if follows not in FOLLOWS:
        raise FinanceError(f"A budget follows {' or '.join(FOLLOWS)}.")
    start = month_start(start)
    row = session.scalar(select(Budget).where(Budget.path == path, Budget.start == start))
    if row is None:
        row = Budget(path=path, start=start, amount=amount, follows=follows, carry=carry, note=note)
        session.add(row)
    else:
        row.amount, row.follows, row.carry, row.note = amount, follows, carry, note
    session.flush()
    return path, row


def remove_budget(session: Session, category: str) -> tuple[str, int]:
    """Remove the budget of ``category``, all its months. Returns the category and the rows removed."""
    rows = budget_rows(session)
    path = category if category in rows else expense_category(session, category)
    if path not in rows:
        raise FinanceError(f"{path} has no budget.")
    session.execute(delete(Budget).where(Budget.path == path))
    session.flush()
    return path, len(rows[path])


def budget_rows(session: Session) -> dict[str, list[Budget]]:
    """Category → its budget's rows, oldest first."""
    out: dict[str, list[Budget]] = defaultdict(list)
    for row in session.scalars(select(Budget).order_by(Budget.path, Budget.start)):
        out[row.path].append(row)
    return dict(out)


def _in_effect(rows: list[Budget], month: date) -> Budget | None:
    found = None
    for row in rows:
        if row.start <= month:
            found = row
    return found


def _deepest(path: str, paths) -> str | None:
    """The deepest of ``paths`` that is ``path`` or a name above it."""
    parts = path.split(":")
    for depth in range(len(parts), 0, -1):
        prefix = ":".join(parts[:depth])
        if prefix in paths:
            return prefix
    return None


def _held(index: dict[date, float], month: date) -> float:
    """The level of a month, held at the last one published after it (and at the first one before it)."""
    if month in index:
        return index[month]
    last, first = max(index), min(index)
    return index[last] if month > last else index[first]


def price_group(path: str, chosen: dict[str, str]) -> str:
    """The key of the index a category's prices follow: its group's, or the CPI's when it has none."""
    code, _ = coicop.group_of(path, chosen)
    return code if code in coicop.CODES else coicop.CPI


# --------------------------------------------------------------------------- a month


@dataclass(frozen=True)
class Coming:
    on: date
    label: str
    amount: Decimal


@dataclass
class BudgetLine:
    path: str
    budget: Decimal
    """This month's, in its lira."""
    carried: Decimal
    """Left over (or overspent, below zero) from the months before, when the budget carries."""
    spent: Decimal
    row: Budget
    """The row in effect this month."""
    group: str
    """The key of the index its prices follow."""
    coming: list[Coming] = field(default_factory=list)
    """Recurring payments still expected this month (the current month only)."""

    @property
    def available(self) -> Decimal:
        return self.budget + self.carried

    @property
    def left(self) -> Decimal:
        return self.available - self.spent

    @property
    def still_to_come(self) -> Decimal:
        return sum((c.amount for c in self.coming), Decimal(0))

    @property
    def status(self) -> str:
        if self.spent > self.available:
            return OVER
        if self.spent + self.still_to_come > self.available:
            return TIGHT
        return OK

    @property
    def share(self) -> float:
        """What is spent of what is available (1 = all of it)."""
        return float(self.spent / self.available) if self.available > 0 else (1.0 if self.spent > 0 else 0.0)


@dataclass
class BudgetReport:
    month: date
    today: date
    lines: list[BudgetLine]
    unbudgeted: list[tuple[str, Decimal]]
    """The categories that spent this month without a budget, and what they spent."""
    prices_last: date
    """The last month of the groups' prices: budgets that follow prices are held at it after."""

    @property
    def current(self) -> bool:
        return self.month == month_start(self.today)

    @property
    def budgeted(self) -> Decimal:
        return sum((line.available for line in self.lines), Decimal(0))

    @property
    def spent(self) -> Decimal:
        return sum((line.spent for line in self.lines), Decimal(0))

    @property
    def left(self) -> Decimal:
        return sum((line.left for line in self.lines), Decimal(0))

    @property
    def outside(self) -> Decimal:
        return sum((v for _, v in self.unbudgeted), Decimal(0))

    @property
    def days_left(self) -> int:
        """The days of the month after today (the current month), counting today."""
        if not self.current:
            return 0
        return (month_end(self.month) - self.today).days + 1


def _coming(session: Session, today: date, paths, until: date | None = None) -> dict[str, list[Coming]]:
    """Recurring payments still expected from ``today`` to the month's end, by the budget they count toward."""
    from financeproject.reports.recurring import recurring

    simple = None
    if until is not None:
        simple = [row for row in simple_transactions(session) if row[0].date <= until]
    end = month_end(today)
    out: dict[str, list[Coming]] = defaultdict(list)
    for s in recurring(session, simple=simple):
        if s.direction > 0 or s.status(today) == STOPPED:
            continue
        budget = _deepest(s.category, paths)
        if budget is None:
            continue
        dates = s.due_dates(today, end)
        if month_start(today) <= s.next_due < today and s.status(today) != LATE:
            dates = [s.next_due, *dates]  # its day has passed this month and it is not in the ledger yet
        for d in dates:
            out[budget].append(Coming(d, s.label, s.typical))
    return out


def budget_report(
    session: Session, month: date | None = None, today: date | None = None, until: date | None = None
) -> BudgetReport:
    """The budgets of ``month`` (default: this one, to ``today``): each one's amount, carry-over, spending, what is
    left and what is still expected; and the spending without a budget. With ``until``, as they stood on that day: what
    the ledger holds after it is not looked at."""
    today = today or date.today()
    month = month_start(month or today)
    rows = budget_rows(session)
    prices = load_group_prices(session)
    chosen = chosen_groups(session)
    if not rows:
        statement = income_statement(session, month, month, depth=None, end=until)
        unbudgeted = sorted(
            ((p, by[month]) for p, by in statement.expenses.items() if by.get(month)), key=lambda x: (-x[1], x[0])
        )
        return BudgetReport(month, today, [], unbudgeted, prices.last)
    first = min(min(r.start for r in rs) for rs in rows.values())
    statement = income_statement(session, min(first, month), month, depth=None, end=until)
    carried: dict[str, Decimal] = defaultdict(Decimal)
    lines: list[BudgetLine] = []
    unbudgeted: dict[str, Decimal] = defaultdict(Decimal)
    m = min(first, month)
    while m <= month:
        active = {path: row for path, rs in rows.items() if (row := _in_effect(rs, m)) is not None}
        spent: dict[str, Decimal] = defaultdict(Decimal)
        outside: dict[str, Decimal] = defaultdict(Decimal)
        for path, by in statement.expenses.items():
            value = by.get(m)
            if not value:
                continue
            budget = _deepest(path, active)
            if budget is None:
                outside[path] += value
            else:
                spent[budget] += value
        for path, row in sorted(active.items()):
            group = price_group(path, chosen)
            amount = row.amount
            if row.follows == PRICES:
                index = prices.levels[group]
                amount = _money(row.amount * Decimal(str(_held(index, m) / _held(index, row.start))))
            carry_in = carried[path]
            left = amount + carry_in - spent[path]
            carried[path] = left if row.carry else Decimal(0)
            if m == month:
                lines.append(BudgetLine(path, amount, carry_in, spent[path], row, group))
        if m == month:
            unbudgeted = outside
        m = add_months(m, 1)
    if month == month_start(today):
        coming = _coming(session, today, {line.path for line in lines}, until)
        for line in lines:
            line.coming = sorted(coming.get(line.path, []), key=lambda c: c.on)
    lines.sort(key=lambda line: (-line.available, line.path))
    return BudgetReport(
        month, today, lines, sorted(unbudgeted.items(), key=lambda x: (-x[1], x[0])), prices.last,
    )


# --------------------------------------------------------------------------- suggestions


@dataclass(frozen=True)
class Suggestion:
    path: str
    mean: Decimal
    median: Decimal
    """A month's spending over the months looked at, in the prices of the last month published of its group."""
    months: int
    """The months looked at."""
    spent_in: int
    """Of them, the months with spending."""
    suggested: Decimal
    carry: bool
    """It comes in lumps (the typical month is under half the average): best kept with carry-over."""
    budget: Budget | None
    """The budget it has this month, if any."""
    now: Decimal | None = None
    """That budget's amount this month: grown with the prices of its group since it began, unless it is fixed."""


def nice(value: Decimal) -> Decimal:
    """Rounded up to two significant digits: 2,347 → 2,400; 347 → 350."""
    if value <= 0:
        return Decimal(0)
    step = Decimal(10) ** (math.floor(math.log10(float(value))) - 1)
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def suggestions(session: Session, today: date | None = None, months: int = 12, depth: int | None = 2) -> list[Suggestion]:
    """A budget for each category (to ``depth``) that spent in the last ``months`` whole months: what it spent a month
    on average in today's prices of its group, rounded up."""
    today = today or date.today()
    whole = whole_months(session, today)[-months:]
    if not whole:
        return []
    prices = load_group_prices(session)
    chosen = chosen_groups(session)
    rows = budget_rows(session)
    statement = income_statement(session, whole[0], whole[-1], depth=depth)
    now = month_start(today)
    out = []
    for path, by in statement.expenses.items():
        if path == UNCATEGORIZED_EXPENSE or not any(by.values()):
            continue
        index = prices.levels[price_group(path, chosen)]
        reference = _held(index, now)
        real = [float(by.get(m, Decimal(0))) * reference / _held(index, m) for m in whole]
        mean, median = statistics.fmean(real), statistics.median(real)
        if mean <= 0:
            continue
        current = _in_effect(rows.get(path, []), now)
        amount = None
        if current is not None:
            amount = current.amount
            if current.follows == PRICES:
                amount = _money(current.amount * Decimal(str(reference / _held(index, current.start))))
        out.append(
            Suggestion(
                path, _money(mean), _money(median), len(whole), sum(1 for v in real if v > 0), nice(_money(mean)),
                median < LUMPY * mean, current, amount,
            )
        )
    return sorted(out, key=lambda s: (-s.mean, s.path))

