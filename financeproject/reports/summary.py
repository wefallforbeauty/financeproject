"""A week or a month in a few figures (docs/METHOD.md §39).

What came in and what was spent; how the spending compares with that of the periods before it and what made the
difference; the regular payments, and those that were expected but are not in the ledger; the payments that stand out;
the budgets; what comes next, with the lowest the cash is likely to get; and what cash and net worth did.

- **Week or month.** Weeks run from Monday to Sunday. One that is not over yet counts its days so far, and is compared
  with the same days of the earlier ones.
- **Regular and everyday.** A payment of a series that comes less than once a week (``core.recurring``: a rent, a bill,
  a subscription) and a loan's payment are regular; the rest is everyday spending. A week is compared by its everyday
  spending, since the rent falls in one week out of four; a month by all of it.
- **The same prices.** What was spent earlier is put in the prices of the period's end with the CPI, held after its
  last month.
- **Reading back.** The summary of a past period uses what the ledger held by its end and nothing later, so the same
  week reads the same whenever it is looked at (but for entries changed since, and the CPI of its month).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from financeproject.core.compare import Comparison, compare
from financeproject.core.dates import add_months, days_in_month, month_end, month_start
from financeproject.core.decompose import Decomposition
from financeproject.core.kinds import ASSET, EXPENSE, INCOME
from financeproject.core.recurring import Series
from financeproject.errors import FinanceError
from financeproject.ingest.learn import simple_transactions
from financeproject.ledger.loans import all_loans
from financeproject.ledger.models import (
    Account,
    ImportBatch,
    ImportLink,
    Posting,
    Transaction,
)
from financeproject.ledger.queries import UNCATEGORIZED
from financeproject.reports import anomalies
from financeproject.reports import forecast as rf
from financeproject.reports.budgets import BudgetReport, budget_report
from financeproject.reports.change import cash_change, make_valuer, networth_change
from financeproject.reports.context import MarketData, load_market_data
from financeproject.reports.recurring import Upcoming, recurring, upcoming

WEEK, MONTH = "week", "month"
KINDS = (WEEK, MONTH)
MOST = {WEEK: 52, MONTH: 12}
"""How many earlier periods one is compared with, at most: a year of them, so that every season is in the average."""
LEAST = {WEEK: 8, MONTH: 3}
"""With fewer there is no comparison."""
AHEAD = {WEEK: 7, MONTH: 30}
"""The days ahead whose payments are listed."""
OUTLOOK_DAYS = 30
"""The days ahead in which the lowest point of the cash is looked for."""
OFTEN = 8
"""A series that comes at least once in this many days is part of every week, and so of the everyday spending."""
STALE_DAYS = 2
"""A ledger whose last entry is this many days before the period's end may not have all of it."""
LARGEST = 5
FEED_DAYS = 60
"""An account whose statements stopped longer ago than this is taken to be kept by hand now."""

NOTES = {
    "empty": "The ledger has no entry in these days.",
    "stale": "The ledger's last entry is of {last}: what was paid since then is not in this summary.",
    "week_open": "The week is not over: its days so far ({days}) are compared with the same days of earlier weeks.",
    "month_open": "The month is not over: its days so far ({days}) are compared with the same days of earlier months.",
    "week_few": "A comparison needs at least {least} earlier weeks; the ledger has {count}.",
    "month_few": "A comparison needs at least {least} earlier months; the ledger has {count}.",
    "week_skipped": "Earlier weeks without a single entry are left out of the comparison ({count}).",
    "month_skipped": "Earlier months without a single entry are left out of the comparison ({count}).",
    "no_cpi": "The ledger has no consumer price index: earlier spending is compared as it was, not in today's prices.",
    "unvalued": "Left out, for they had no price on their day: {codes}.",
}


@dataclass(frozen=True)
class Note:
    code: str
    args: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return NOTES[self.code].format(**self.args)


# --------------------------------------------------------------------------- the period


@dataclass(frozen=True)
class Period:
    kind: str
    start: date
    end: date
    """The last day counted."""
    last: date
    """The last day of the whole week or month: after ``end`` when it is not over yet."""

    @property
    def partial(self) -> bool:
        return self.end < self.last

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def ahead(self) -> date:
        """The first day still to come: today is one while the period is not over."""
        return self.end if self.partial else self.end + timedelta(days=1)


def period_of(kind: str, day: date, today: date) -> Period:
    """The week or month that ``day`` is in, up to ``today`` when it is not over."""
    if kind not in KINDS:
        raise FinanceError(f"A summary is of a {' or a '.join(KINDS)}.")
    if kind == WEEK:
        start = day - timedelta(days=day.weekday())
        last = start + timedelta(days=6)
    else:
        start, last = month_start(day), month_end(day)
    if start > today:
        raise FinanceError(f"The {kind} of {day} has not begun yet.")
    return Period(kind, start, min(last, today), last)


def last_whole(kind: str, today: date) -> Period:
    """The last week or month that is over."""
    start = today - timedelta(days=today.weekday()) if kind == WEEK else month_start(today)
    return period_of(kind, start - timedelta(days=1), today)


def earlier(period: Period, k: int) -> Period:
    """The ``k``-th period before; the same days of it, when ``period`` is not over."""
    if period.kind == WEEK:
        back = timedelta(days=7 * k)
        return Period(WEEK, period.start - back, period.end - back, period.last - back)
    start = add_months(period.start, -k)
    end = start + timedelta(days=min(period.days, days_in_month(start)) - 1) if period.partial else month_end(start)
    return Period(MONTH, start, end, month_end(start))


# --------------------------------------------------------------------------- reading the ledger


@dataclass(frozen=True, slots=True)
class Entry:
    """What a transaction added to one income or expense category, in lira of its day."""

    id: int
    on: date
    label: str
    category: str
    value: Decimal
    """Spending, or income, positive; a refund negative."""


@dataclass(frozen=True)
class Paid:
    """A payment as the summary lists it."""

    id: int
    on: date
    label: str
    category: str
    amount: Decimal
    """What was paid, in lira of its day."""
    cost: Decimal
    """The part of it that is spending (of a loan's installment, the interest and taxes)."""


@dataclass
class Summary:
    period: Period
    income: Decimal = Decimal(0)
    spending: Decimal = Decimal(0)
    everyday: Decimal = Decimal(0)
    """The spending without the regular payments."""
    income_by: list[tuple[str, Decimal]] = field(default_factory=list)
    spending_by: list[tuple[str, Decimal]] = field(default_factory=list)
    """Category → its amount, the largest first."""
    comparison: Comparison | None = None
    """Of a week its everyday spending, of a month all of it, in lira of the period's end."""
    prices_to: date | None = None
    """The last month of the CPI the comparison used."""
    behind: dict[str, list[tuple[str, Decimal, int]]] = field(default_factory=dict)
    """Category → who was paid in it (of what is compared): the payee, the amount and the number of payments."""
    regular: list[Paid] = field(default_factory=list)
    largest: list[Paid] = field(default_factory=list)
    """The largest of the everyday payments."""
    missing: list[Upcoming] = field(default_factory=list)
    """Expected by the period's end and not in the ledger."""
    coming: list[Upcoming] = field(default_factory=list)
    bills: list[rf.Known] = field(default_factory=list)
    """Card bills among what comes next, as the forecast has them."""
    unusual: anomalies.Report | None = None
    budgets: BudgetReport | None = None
    """The budgets of the month the period ends in, up to that day."""
    cash: Decomposition | None = None
    worth: Decomposition | None = None
    outlook: rf.Forecast | None = None
    """The forecast of the cash from the period's end; ``None`` when the ledger is too short for one."""
    uncategorized: tuple[int, Decimal] = (0, Decimal(0))
    """The payments and receipts of the period without a category: how many, and what they come to."""
    unread: list[tuple[str, date]] = field(default_factory=list)
    """Accounts kept from statements that end before the period does, with the last day read."""
    notes: list[Note] = field(default_factory=list)

    @property
    def saved(self) -> Decimal:
        return self.income - self.spending


def _label(payee: str | None, description: str) -> str:
    return " ".join((payee or description).split())


def _entries(session: Session, start: date, end: date, market: MarketData) -> tuple[list[Entry], list[Entry], set[str]]:
    """The spending and the income of the days, and the commodities that had no price on one of them."""
    value = make_valuer(market)
    spending, income, unvalued = [], [], set()
    rows = session.execute(
        select(
            Transaction.id, Transaction.date, Transaction.payee, Transaction.description, Account.path, Account.type,
            Posting.commodity_code, Posting.amount,
        )
        .join(Posting, Posting.transaction_id == Transaction.id)
        .join(Account, Posting.account_id == Account.id)
        .where(Transaction.date >= start, Transaction.date <= end, Account.type.in_((INCOME, EXPENSE)))
        .order_by(Transaction.date, Transaction.id, Posting.id)
    )
    for number, on, payee, description, path, account_type, commodity, amount in rows:
        price = value(commodity, on)
        if price is None:
            unvalued.add(commodity)
            continue
        worth = amount * price
        entry = Entry(number, on, _label(payee, description), path, worth if account_type == EXPENSE else -worth)
        (spending if account_type == EXPENSE else income).append(entry)
    return spending, income, unvalued


def _by_category(entries: list[Entry]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for e in entries:
        out[e.category] += e.value
    return dict(out)


def _sorted(table: dict[str, Decimal]) -> list[tuple[str, Decimal]]:
    return sorted(((k, v) for k, v in table.items() if v), key=lambda kv: (-kv[1], kv[0]))


def _loan_payments(session: Session, period: Period) -> tuple[set[int], dict[int, tuple[str, Decimal]]]:
    """The transactions that paid a loan, and of those of the period the loan's name and what was paid."""
    ids: set[int] = set()
    paid: dict[int, tuple[str, Decimal]] = {}
    for loan in all_loans(session):
        for p in loan.payments:
            tx = p.transaction
            ids.add(tx.id)
            if period.start <= tx.date <= period.end:
                out = sum((leg.amount for leg in tx.postings if leg.account.type == ASSET), Decimal(0))
                paid[tx.id] = (f"{loan.name}: installment {p.number}" if p.number else loan.name, -out)
    return ids, paid


def _unread(session: Session, end: date) -> list[tuple[str, date]]:
    """Accounts whose imported statements end before ``end``, with the last day read."""
    read: dict[int, date] = {}
    live = (ImportBatch.undone_at.is_(None), ImportBatch.account_id.is_not(None))
    printed = select(ImportBatch.account_id, func.max(ImportBatch.statement_end)).where(*live).group_by(ImportBatch.account_id)
    booked = (
        select(ImportBatch.account_id, func.max(Transaction.date))
        .join(ImportLink, ImportLink.import_id == ImportBatch.id)
        .join(Transaction, ImportLink.transaction_id == Transaction.id)
        .where(*live)
        .group_by(ImportBatch.account_id)
    )
    for account_id, last in [*session.execute(printed), *session.execute(booked)]:
        if last is not None:
            read[account_id] = max(last, read.get(account_id, last))
    names = dict(session.execute(select(Account.id, Account.path).where(Account.closed_on.is_(None))).all())
    return sorted(
        (names[a], last) for a, last in read.items() if a in names and end - timedelta(days=FEED_DAYS) <= last < end
    )


def _compared(
    session: Session, period: Period, entries: list[Entry], market: MarketData, notes: list[Note]
) -> Comparison | None:
    """The period's ``entries`` against those of the earlier periods, all in lira of the period's end."""
    first = session.scalar(
        select(func.min(Transaction.date))
        .join(Posting, Posting.transaction_id == Transaction.id)
        .join(Account, Posting.account_id == Account.id)
        .where(Account.type == EXPENSE)
    )
    if first is None:
        return None
    before = [p for k in range(1, MOST[period.kind] + 1) if (p := earlier(period, k)).start >= first]
    with_entries = set(session.scalars(select(Transaction.date).distinct().where(Transaction.date < period.start)))
    recorded = [p for p in before if any(p.start <= d <= p.last for d in with_entries)]
    if len(recorded) < LEAST[period.kind]:
        notes.append(Note(f"{period.kind}_few", {"count": len(recorded), "least": LEAST[period.kind]}))
        return None
    if len(recorded) < len(before):
        notes.append(Note(f"{period.kind}_skipped", {"count": len(before) - len(recorded)}))
    level = None if market.deflator is None else market.deflator.level
    if level is None:
        notes.append(Note("no_cpi"))
    now: dict[str, float] = defaultdict(float)
    past: list[dict[str, float]] = [defaultdict(float) for _ in recorded]
    place = {p.start + timedelta(days=d): i for i, p in enumerate(recorded) for d in range(p.days)}
    for e in entries:
        if e.on >= period.start:
            now[e.category] += float(e.value)
        elif (i := place.get(e.on)) is not None:
            past[i][e.category] += float(e.value) * (1.0 if level is None else level(period.end) / level(e.on))
    return compare(now, past)


def _regular(session: Session, series: list[Series], period: Period) -> tuple[set[int], dict[int, tuple[str, Decimal]]]:
    """The transactions of the regular payments, and what is known of the loan payments of the period."""
    ids, loans = _loan_payments(session, period)
    for s in series:
        if s.direction < 0 and s.period.days > OFTEN:
            ids |= {o.ref for o in s.occurrences}
    return ids, loans


def summary(session: Session, period: Period, *, market: MarketData | None = None) -> Summary:
    """The summary of ``period`` (:func:`period_of`, :func:`last_whole`)."""
    out = Summary(period)
    if not session.scalar(select(func.count()).select_from(Transaction).where(Transaction.date <= period.end)):
        raise FinanceError(f"The ledger has no transactions up to {period.end}.")
    market = market or load_market_data(session)
    known = [row for row in simple_transactions(session) if row[0].date <= period.end]
    series = recurring(session, simple=known)
    regular, loans = _regular(session, series, period)
    spending, income, unvalued = _entries(session, earlier(period, MOST[period.kind]).start, period.end, market)
    here = [e for e in spending if e.on >= period.start]
    received = [e for e in income if e.on >= period.start]

    if period.partial:
        out.notes.append(Note(f"{period.kind}_open", {"days": period.days}))
    last = session.scalar(select(func.max(Transaction.date)))
    empty = not session.scalar(
        select(func.count()).select_from(Transaction).where(Transaction.date >= period.start, Transaction.date <= period.end)
    )
    if (period.end - last).days >= STALE_DAYS:
        out.notes.append(Note("stale", {"last": last}))
    elif empty:
        out.notes.append(Note("empty"))
    if unvalued:
        out.notes.append(Note("unvalued", {"codes": ", ".join(sorted(unvalued))}))

    out.income, out.income_by = sum((e.value for e in received), Decimal(0)), _sorted(_by_category(received))
    out.spending, out.spending_by = sum((e.value for e in here), Decimal(0)), _sorted(_by_category(here))
    everyday = [e for e in here if e.id not in regular]
    out.everyday = sum((e.value for e in everyday), Decimal(0))
    loose = [e for e in here + received if e.category in UNCATEGORIZED]
    out.uncategorized = (len({e.id for e in loose}), sum((e.value for e in loose), Decimal(0)))

    # against the periods before
    weekly = period.kind == WEEK
    if not empty:
        out.comparison = _compared(
            session, period, [e for e in spending if e.id not in regular] if weekly else spending, market, out.notes
        )
    out.prices_to = market.deflator.last_month if out.comparison and market.deflator else None
    who: dict[str, dict[str, list[Decimal]]] = defaultdict(lambda: defaultdict(list))
    for e in everyday if weekly else here:
        who[e.category][e.label].append(e.value)
    out.behind = {
        category: sorted(((name, sum(v, Decimal(0)), len(v)) for name, v in by.items()), key=lambda x: (-x[1], x[0]))
        for category, by in who.items()
    }

    # single payments
    payments: dict[int, list[Entry]] = defaultdict(list)
    for e in here:
        payments[e.id].append(e)
    for number, parts in payments.items():
        cost = sum((e.value for e in parts), Decimal(0))
        top = max(parts, key=lambda e: abs(e.value))
        label, paid = loans.get(number, (top.label, cost))
        one = Paid(number, top.on, label, top.category, paid, cost)
        (out.regular if number in regular else out.largest).append(one)
    out.regular.sort(key=lambda p: (p.on, p.id))
    out.largest = sorted((p for p in out.largest if p.cost > 0), key=lambda p: (-p.cost, p.id))[:LARGEST]
    out.unusual = anomalies.scan(session, period.end, period.days, simple=known)

    # the budgets, and what comes next
    month = month_start(period.end)
    budgets = budget_report(session, month, today=period.end, until=period.end)
    out.budgets = budgets if budgets.lines else None
    days = AHEAD[period.kind]
    try:
        out.outlook = rf.forecast(session, period.end, OUTLOOK_DAYS, hist=rf.read_history(session, market))
    except FinanceError:
        out.outlook = None
    if out.outlook is not None:
        until = period.ahead + timedelta(days=days - 1)
        out.bills = [k for k in out.outlook.known if k.kind == "card" and k.on <= until]
    billed = {k.label for k in out.bills}  # a bill has the card's installments in it
    for item in upcoming(session, period.ahead, days - 1, series):
        if item.on >= period.ahead:
            if item.account not in billed:
                out.coming.append(item)
        elif item.kind != "installments":  # those are listed on the first of their month, for no day of it is known
            out.missing.append(item)

    eve = period.start - timedelta(days=1)
    out.cash = cash_change(session, eve, period.end, market=market)
    out.worth = networth_change(session, eve, period.end, market=market)
    out.unread = _unread(session, period.end)
    return out


__all__ = [
    "AHEAD",
    "KINDS",
    "LEAST",
    "MONTH",
    "MOST",
    "NOTES",
    "Note",
    "Paid",
    "Period",
    "Summary",
    "WEEK",
    "earlier",
    "last_whole",
    "period_of",
    "summary",
]
