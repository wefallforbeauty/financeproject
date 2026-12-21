"""Cash-flow forecast: what the cash accounts will hold on each of the next days, and how sure that is.

The cash is the asset accounts usable the same day (liquidity tier 0: cash, checking, foreign currency), all the
household's, in lira at the prices of the origin; foreign currency is held at today's rate. The ledger up to the
origin is read once (``read_history``): every transaction that changes cash becomes a flow, told apart by its
largest counterpart (income, expenses, investing, card payments, loan payments, other), and every card keeps its
payments and its purchases. ``build_plan`` turns what was known by an origin into the plan that
``core.forecast.simulate`` draws from:

- the installments of the loans, as the loan's own plan has them;
- the recurring flows of ``core.recurring`` (the same rule as the recurring payments page): a salary, a rent, a
  bill, a fund bought every month. An amount that stays the same is expected to stay, but for a raise when one is
  due (``core.forecast.Fixed``); one that differs every time is drawn around the last ones (``core.forecast.
  Varying``) or around the same month a year before (``core.forecast.Seasonal``). The day is the usual day of the
  month, moved by an offset drawn from the offsets seen;
- the bills of the credit cards whose payments follow their purchases (the statement day is found by
  ``core.forecast.fit_statement``): what was bought in the statement period, the part still to come drawn from the
  card's own spending, and the installments billed with it, of purchases made and of purchases still to be made.
  Other cards are treated like other flows;
- everything else, the past 52 weeks at most of each line, drawn again in blocks.

Prices rise from the last month the CPI is known for as they did in the last twelve months, month by month (or at the
rate given), for every amount that is not fixed, and a raise makes up for them.
Nothing after the origin is looked at to build a plan, so ``backtest`` can stand at any past origin and compare
the forecast with what happened: against the balance that followed, and against the forecast that knows nothing of
the calendar, the net flow of any ``h`` days of the past.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from financeproject.core import forecast as fc
from financeproject.core.dates import (
    add_months,
    days_in_month,
    month_end,
    month_start,
    months_between,
    usual_day,
)
from financeproject.core.decompose import Valuer
from financeproject.core.inflation import Deflator, monthly_pct
from financeproject.core.kinds import ASSET, LIABILITY
from financeproject.core.recurring import STOPPED, Occurrence, Series, find_series
from financeproject.errors import FinanceError
from financeproject.ingest.learn import words
from financeproject.ledger.db import TRADING_ROOT
from financeproject.ledger.installments import Installment, installments
from financeproject.ledger.loans import all_loans, loan_state
from financeproject.ledger.models import Account, Loan, Transaction
from financeproject.prices.store import load_index
from financeproject.reports.change import cash, cash_category, make_valuer
from financeproject.reports.context import MarketData, load_market_data

LINES = ("income", "expenses", "investing", "cards", "loans", "other")
"""The kinds of flow, as in the cash flow statement; exchange results and equity adjustments are ``other``."""
MIN_WEEKS = 8
"""Fewest weeks of transactions a forecast is made from."""
MAX_WEEKS = 52
"""The longest past the pools are drawn from."""
SHORT_WEEKS = 26
"""Less than this and the ranges are called rough."""
CARD_FIT_LIMIT = 0.30
"""A card's statement day counts as found when this share of what was paid, or less, is left unexplained."""
STALE_DAYS = 14
BASELINE_DAYS = 180
"""How far back the forecast with no structure looks."""
MIN_BACKTEST_DAYS = 112
"""History needed before the first origin of a backtest."""
MIN_DRAWS, MAX_DRAWS = 100, 10_000
"""Futures simulated: fewer give ranges too ragged to read, more take more memory than they are worth."""
LABELS = {
    "income": "Income received",
    "expenses": "Expenses paid",
    "investing": "Investing (other assets)",
    "cards": "Card payments",
    "loans": "Loans",
    "other": "Other",
}
"""The lines of the forecast, named as in the cash flow statement."""
HORIZONS = (7, 14, 30, 60, 90, 180)
INTERVALS = {0.5: (0.25, 0.75), 0.8: (0.10, 0.90), 0.9: (0.05, 0.95), 0.95: (0.025, 0.975)}
"""The central intervals whose coverage a backtest reports, by their share, with the quantile levels at their ends."""

NOTES = {
    "stale": "The last transaction is dated {last}, {days} days before {origin}: record what has happened since for a better forecast.",
    "unpriced": "There is no price on {origin} for {codes}: those holdings are left out of the cash.",
    "fx": "{codes} is held at today's rate.",
    "no_cpi": "The ledger has no consumer price index, so prices are held constant (load it with 'finance price update --only cpi', or give the inflation).",
    "short": "Only {weeks} weeks of transactions: the ranges are rough.",
    "card_few": "{card}: fewer than four payments, so its statement day could not be found; its payments are treated like other flows.",
    "card_poor": "{card}: its payments do not follow its purchases closely ({error} of what was paid is unexplained); its payments are treated like other flows.",
    "card_foreign": "{card} is not in lira; its payments are treated like other flows.",
    "loan_outside": "{loan} is paid from outside the cash accounts; its installments are left out.",
}


PRICE_SOURCES = {
    "cpi": "CPI, {months} months to {last}",
    "given": "as given",
    "none": "no CPI",
}
"""Where the rate of price rise came from: the consumer price index of the last months, the rate asked for, or nothing."""


def note_text(code: str, args: dict) -> str:
    return NOTES[code].format(**args)


@dataclass(frozen=True)
class Note:
    code: str
    args: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return note_text(self.code, self.args)


# --------------------------------------------------------------------------- reading the ledger


@dataclass(frozen=True, slots=True)
class Flow:
    """A transaction that moved cash: what it was worth in lira on its day (+ into cash)."""

    on: date
    value: float
    line: str
    account_id: int
    account: str
    """Its largest counterpart."""
    label: str
    kind: str = "plain"
    """``loan``: a payment of a loan's installment; ``card``: a payment to a credit card; otherwise ``plain``."""
    card_id: int | None = None


@dataclass
class CardRecord:
    """What a credit card has done: payments from cash, purchases (installment purchases are billed in parts)."""

    account_id: int
    account: str
    commodity: str
    payments: list[tuple[date, float]] = field(default_factory=list)
    purchases: list[tuple[date, float]] = field(default_factory=list)
    """Spent, positive (a refund is negative), without the installment purchases and the opening balance."""


@dataclass
class Cash:
    start: float
    """The cash on the origin."""
    path: np.ndarray
    """The cash at the end of each of the days after it."""
    left_out: list[str]
    """Commodities held that have no price on the origin."""
    foreign: list[str]
    """Commodities held other than lira, valued at the origin's rate."""


@dataclass
class History:
    """The ledger as the forecast reads it, in one pass."""

    market: MarketData
    index: dict[date, float]
    tx_dates: list[date] = field(default_factory=list)
    flows: list[Flow] = field(default_factory=list)
    cash_log: list[tuple[date, dict[str, Decimal]]] = field(default_factory=list)
    cash_tx: set[int] = field(default_factory=set)
    cards: dict[int, CardRecord] = field(default_factory=dict)
    debts: dict[int, list[tuple[date, float]]] = field(default_factory=lambda: defaultdict(list))
    """Per liability account, the changes of what is owed, positive when it grows."""
    installments: list[Installment] = field(default_factory=list)
    loans: list[Loan] = field(default_factory=list)
    unvalued: set[str] = field(default_factory=set)
    _cumulative: dict[str, np.ndarray] | None = field(default=None, repr=False)
    _dates: list[date] | None = field(default=None, repr=False)
    _valuer: Valuer | None = field(default=None, repr=False)

    @property
    def first(self) -> date | None:
        return self.tx_dates[0] if self.tx_dates else None

    @property
    def last(self) -> date | None:
        return self.tx_dates[-1] if self.tx_dates else None

    def owed(self, account_id: int, on: date) -> float:
        """What a liability account owed at the end of ``on``."""
        return sum(v for d, v in self.debts.get(account_id, ()) if d <= on)

    def last_on(self, origin: date) -> date | None:
        """The date of the last transaction on or before ``origin``."""
        i = bisect_right(self.tx_dates, origin)
        return self.tx_dates[i - 1] if i else None

    def flows_until(self, origin: date) -> list[Flow]:
        if self._dates is None:
            self._dates = [f.on for f in self.flows]
        return self.flows[: bisect_right(self._dates, origin)]

    def price(self, commodity: str, on: date) -> Decimal | None:
        if self._valuer is None:
            self._valuer = make_valuer(self.market, "try")
        return self._valuer(commodity, on)

    def cash_path(self, origin: date, days: int) -> Cash:
        """The cash on ``origin`` and at the end of each of the ``days`` after it, at the prices of ``origin``."""
        if self.first is None:
            raise FinanceError("The ledger has no transactions yet.")
        if self._cumulative is None:
            n = (self.tx_dates[-1] - self.first).days + 1
            raw: dict[str, np.ndarray] = {}
            for on, moved in self.cash_log:
                for c, q in moved.items():
                    raw.setdefault(c, np.zeros(n))[(on - self.first).days] += float(q)
            self._cumulative = {c: np.cumsum(a) for c, a in raw.items()}
        idx = (origin - self.first).days
        out = Cash(0.0, np.zeros(days), [], [])
        for c, cum in self._cumulative.items():
            n = len(cum)
            held = float(cum[min(idx, n - 1)]) if idx >= 0 else 0.0
            price = self.price(c, origin)
            if price is None:
                if abs(held) > 1e-9:
                    out.left_out.append(c)
                continue
            p = float(price)
            out.start += p * held
            ahead = idx + 1 + np.arange(days)
            out.path += p * np.where(ahead < 0, 0.0, cum[np.clip(ahead, 0, n - 1)])
            if c != "TRY" and abs(held) > 1e-9:
                out.foreign.append(c)
        out.left_out.sort()
        out.foreign.sort()
        return out


def read_history(session: Session, market: MarketData | None = None) -> History:
    """Every transaction once: the cash it moved, its largest counterpart, the cards' payments and purchases."""
    market = market or load_market_data(session)
    hist = History(market, load_index(session))
    price = make_valuer(market, "try")
    accounts = {a.id: a for a in session.scalars(select(Account))}
    txs = session.scalars(
        select(Transaction)
        .options(
            selectinload(Transaction.postings),
            selectinload(Transaction.installment_plan),
            selectinload(Transaction.loan_payment),
        )
        .order_by(Transaction.date, Transaction.id)
    )

    def worth(commodity: str, quantity: Decimal, on: date) -> float | None:
        p = price(commodity, on)
        return None if p is None else float(quantity * p)

    for tx in txs:
        hist.tx_dates.append(tx.date)
        cash_q: dict[str, Decimal] = defaultdict(Decimal)
        rest = []
        for p in tx.postings:
            a = accounts[p.account_id]
            if cash(a):
                cash_q[p.commodity_code] += p.amount
            else:
                rest.append((a, p))
        moved = {c: q for c, q in cash_q.items() if q}
        if moved:
            hist.cash_log.append((tx.date, moved))
            hist.cash_tx.add(tx.id)
        for a, p in rest:
            if a.type != LIABILITY:
                continue
            v = worth(p.commodity_code, p.amount, tx.date)
            if v is None:
                hist.unvalued.add(p.commodity_code)
                continue
            hist.debts[a.id].append((tx.date, -v))
            if a.kind != "credit_card":
                continue
            card = hist.cards.setdefault(a.id, CardRecord(a.id, a.path, a.commodity_code or "TRY"))
            others = [b for b, _ in rest if b.id != a.id]
            if v < 0:
                # an installment purchase is billed in parts, an opening balance was bought before the ledger
                if tx.installment_plan is None and not all(cash_category(b)[0] == "opening" for b in others):
                    card.purchases.append((tx.date, -v))
            elif moved:
                card.payments.append((tx.date, v))
            elif not any(b.type == ASSET for b in others):
                card.purchases.append((tx.date, -v))  # a refund
        if not moved or not rest:
            continue
        value, valued = 0.0, True
        for c, q in moved.items():
            w = worth(c, q, tx.date)
            if w is None:
                hist.unvalued.add(c)
                valued = False
                break
            value += w
        if not valued or abs(value) < 0.005:
            continue

        def size(item) -> float:
            a, p = item
            w = worth(p.commodity_code, p.amount, tx.date)
            return abs(float(p.amount) if w is None else w)

        # the trading accounts only balance conversions between commodities: the real counterpart is the other leg
        real = [item for item in rest if not item[0].path.startswith(TRADING_ROOT + ":")] or rest
        best, _ = max(real, key=size)
        category, _ = cash_category(best)
        if category == "opening":
            continue
        kind, card_id = "plain", None
        if tx.loan_payment is not None:
            kind = "loan"
        elif category == "cards" and best.kind == "credit_card":
            kind, card_id = "card", best.id
        label = " ".join((tx.payee or tx.description or "").split())
        hist.flows.append(
            Flow(tx.date, value, category if category in LINES else "other", best.id, best.path, label, kind, card_id)
        )
    hist.installments = installments(session)
    hist.loans = all_loans(session)
    return hist


# --------------------------------------------------------------------------- prices


class Prices:
    """The price level as of an origin: the CPI published by then, held constant after its last month; from the
    origin on, every month's inflation is one of the last twelve months' (or the rate given)."""

    LOOKBACK = 12
    MIN_MONTHS = 6
    PUBLISHED = 4
    """The index of a month is out by the fifth day of the next (the statistics office publishes it on the third, or
    on the first working day after it)."""

    def __init__(self, index: dict[date, float], origin: date, annual: float | None = None):
        known = {m: v for m, v in index.items() if m < month_start(origin - timedelta(days=self.PUBLISHED))}
        self.deflator = Deflator(known) if known else None
        monthly = [v / 100 for _, v in sorted(monthly_pct(known).items())][-self.LOOKBACK :]
        if annual is not None:
            self.rates = ((1.0 + annual) ** (1.0 / 12.0) - 1.0,)
            self.annual, self.basis = annual, ("given", {})
        elif len(monthly) >= self.MIN_MONTHS:
            self.rates = tuple(monthly)
            self.annual = float(np.prod(1.0 + np.array(monthly)) ** (12 / len(monthly)) - 1.0)
            last = max(known)
            self.basis = ("cpi", {"months": len(monthly), "last": f"{last:%Y-%m}"})
        else:
            self.rates, self.annual, self.basis = (0.0,), 0.0, ("none", {})
        self.monthly = float(np.exp(np.mean(np.log1p(self.rates))) - 1.0)
        self.middle = float(origin.toordinal())
        if self.deflator is not None:
            last = self.deflator.last_month  # its index is the price level of its middle
            self.middle = min(last.toordinal() + (days_in_month(last) - 1) / 2, self.middle)
        self.lead = origin.toordinal() - self.middle

    @property
    def source(self) -> str:
        code, args = self.basis
        return PRICE_SOURCES[code].format(**args)

    def real(self, amount: float, on: date) -> float:
        """An amount of day ``on`` in the prices of the last month the CPI is known for. Since then they are taken to
        have risen as they are expected to go on: what was paid yesterday is not last month's money."""
        if self.deflator is None:
            return amount
        since = on.toordinal() - self.middle
        return amount / float(fc.growth(since, self.monthly)) if since > 0 else amount * self.deflator.factor(on)

    def level(self, on: date) -> float:
        """The price level of day ``on`` relative to that of the last month the CPI is known for."""
        return 1.0 / self.real(1.0, on)

    def rise(self, days: float) -> float:
        """How much prices are expected to rise from those of the last known month to ``days`` days after the origin."""
        return float(fc.growth(days + self.lead, self.monthly))


# --------------------------------------------------------------------------- the plan


@dataclass(frozen=True)
class Known:
    """A payment or receipt the plan expects on a day."""

    on: date
    label: str
    amount: float
    """+ into cash, − out of it; for a variable amount the usual one, with prices risen."""
    kind: str
    """``recurring``, ``loan`` or ``card``."""
    line: str
    exact: bool = False
    """The amount is known: a loan's installment, a fixed amount that no raise is expected for."""
    raised: bool = False
    """A fixed amount that is likely to have been raised by then."""
    late: bool = False
    more: bool = False
    """A card bill: purchases still to be made will add to it."""
    parts: float = 0.0
    """A card bill: the installments in it."""


@dataclass(frozen=True)
class CardNote:
    account: str
    owed: float
    modeled: bool
    cut_day: int | None = None
    pay_day: int | None = None
    error: float | None = None
    payments: int = 0


@dataclass
class Built:
    plan: fc.Plan
    start: float
    origin: date
    known: list[Known]
    cards: list[CardNote]
    notes: list[Note]
    prices: Prices
    weeks: int
    last_entry: date


def _flow_key(f: Flow) -> tuple | None:
    """What makes flows one series: the direction, the counterpart and the payee (or description)."""
    key_words = words(f.label)
    return (1 if f.value > 0 else -1, f.account_id, " ".join(key_words)) if key_words else None


def _series_of(flows: list[tuple[Flow, tuple | None]]) -> tuple[dict[tuple, Series], dict[tuple, str]]:
    """Recurring series among flows (with their keys), and the line of each."""
    groups: dict[tuple, tuple[str, str, int, str, list[Occurrence]]] = {}
    line_of: dict[tuple, str] = {}
    for f, key in flows:
        if key is None:
            continue
        if key not in groups:
            groups[key] = (f.label, f.account, key[0], "TRY", [])
        groups[key][4].append(Occurrence(f.on, Decimal(f"{abs(f.value):.2f}")))
        line_of[key] = f.line
    found = {}
    for key, group in groups.items():
        series = find_series({key: group})
        if series:
            found[key] = series[0]
    return found, line_of


def _amounts(s: Series, line: str, prices: Prices, due: list[date]) -> fc.Amounts:
    """How the payments of a series will be on the dates ``due``."""
    dates = [o.on for o in s.occurrences]
    if s.fixed and line == "loans":  # a debt paid back in equal parts: nobody raises them
        return fc.Fixed(float(s.typical), (0.0,) * len(due))
    if s.fixed:
        levels = [prices.level(d) for d in dates] if prices.deflator is not None else None
        return fc.Fixed.of(float(s.typical), s.steps, dates, levels, due, s.period.days)
    real = [prices.real(float(o.amount), o.on) for o in s.occurrences]
    varying = fc.Varying.of(real[-13:])
    if s.period.months == 1:
        by_month: dict[tuple[int, int], float] = defaultdict(float)
        for d, amount in zip(dates, real):
            by_month[(d.year, d.month)] += amount
        ratios = fc.seasonal_ratios(by_month)
        if ratios is not None:
            # the same month a year before, or of the last year that had it when that is still to come
            def before(d: date) -> float:
                return next((by_month[y, d.month] for y in range(d.year - 1, d.year - 6, -1) if (y, d.month) in by_month), varying.usual)

            return fc.Seasonal(tuple(before(d) for d in due), ratios)
    return varying


def build_plan(
    session: Session, hist: History, origin: date, days: int, inflation: float | None = None
) -> Built:
    """The plan for the ``days`` after ``origin``, from what the ledger held by then and nothing later."""
    if inflation is not None and not -0.5 < inflation < 10:
        raise FinanceError("The inflation is between -50 % and 1,000 % a year.")
    last_entry = hist.last_on(origin)
    if last_entry is None or hist.first is None:
        raise FinanceError(f"The ledger has no transactions up to {origin}.")
    weeks = min(MAX_WEEKS, (last_entry - hist.first).days // 7)
    if weeks < MIN_WEEKS:
        raise FinanceError(
            f"A forecast needs at least {MIN_WEEKS} weeks of transactions; the ledger has {weeks} up to {origin}."
        )
    end = origin + timedelta(days=days)
    notes: list[Note] = []
    cash_now = hist.cash_path(origin, 1)
    if cash_now.left_out:
        notes.append(Note("unpriced", {"origin": origin, "codes": ", ".join(cash_now.left_out)}))
    if cash_now.foreign:
        notes.append(Note("fx", {"codes": ", ".join(cash_now.foreign)}))
    if (origin - last_entry).days > STALE_DAYS:
        notes.append(Note("stale", {"last": last_entry, "days": (origin - last_entry).days, "origin": origin}))
    if weeks < SHORT_WEEKS:
        notes.append(Note("short", {"weeks": weeks}))
    prices = Prices(hist.index, origin, inflation)
    if prices.deflator is None and inflation is None:
        notes.append(Note("no_cpi"))

    known: list[Known] = []
    streams: list[fc.Stream] = []
    flows = hist.flows_until(origin)

    # the loans: the installments the loan's own plan still has
    for loan in hist.loans:
        if loan.disbursed > origin:
            continue
        paid = [p for p in loan.payments if p.transaction.date <= origin]
        if paid and not any(p.transaction_id in hist.cash_tx for p in paid):
            notes.append(Note("loan_outside", {"loan": loan.name}))
            continue
        unit = loan.account.commodity_code or "TRY"
        rate = hist.price(unit, origin)
        if rate is None:
            continue
        left = [i for i in loan_state(session, loan, origin).remaining if i.due <= end]
        if not left:
            continue
        payments = tuple(float(i.payment * rate) for i in left)
        streams.append(
            fc.Stream(tuple(max((i.due - origin).days, 1) for i in left), "loans", fc.Exact(payments), label=loan.name)
        )
        known += [
            Known(max(i.due, origin + timedelta(days=1)), loan.name, -payment, "loan", "loans", exact=True, late=i.due < origin)
            for i, payment in zip(left, payments)
        ]

    # the credit cards: what was bought in the statement period, and the installments billed with it
    parts_of: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    bought_in_parts: dict[str, dict[int, list[tuple[date, float]]]] = defaultdict(lambda: defaultdict(list))
    for i in hist.installments:
        if i.purchased_on <= origin:
            parts_of[i.account][i.month] += float(i.amount)
            lag = months_between(i.purchased_on, i.month)
            bought_in_parts[i.account][lag].append((i.purchased_on, float(i.amount)))
    bills: list[fc.CardBill] = []
    purchases: list[fc.Pool] = []
    card_notes: list[CardNote] = []
    modeled: set[int] = set()
    cutoff = last_entry - timedelta(days=fc.WEEK * weeks)
    for card in sorted(hist.cards.values(), key=lambda c: c.account):
        pays = [(d, a) for d, a in card.payments if d <= origin]
        buys = [(d, a) for d, a in card.purchases if d <= origin]
        owed = hist.owed(card.account_id, origin)
        if not pays and not buys and abs(owed) < 0.005:
            continue
        name = card.account.split(":")[-1]
        if card.commodity != "TRY":
            notes.append(Note("card_foreign", {"card": name}))
            card_notes.append(CardNote(card.account, owed, False))
            continue
        fit = fc.fit_statement(pays, buys, parts_of.get(card.account))
        if fit is None:
            notes.append(Note("card_few", {"card": name}))
            card_notes.append(CardNote(card.account, owed, False, payments=len(pays)))
            continue
        if fit.error > CARD_FIT_LIMIT:
            notes.append(Note("card_poor", {"card": name, "error": f"{fit.error:.0%}"}))
            card_notes.append(CardNote(card.account, owed, False, fit.cut_day, fit.pay_day, fit.error, fit.payments))
            continue
        modeled.add(card.account_id)
        card_notes.append(CardNote(card.account, owed, True, fit.cut_day, fit.pay_day, fit.error, fit.payments))
        # what was bought at once, and for every number of months the parts of installment purchases billed that much later
        pool = f"card:{card.account_id}"
        spent = {pool: buys, **{f"{pool}+{lag}": items for lag, items in bought_in_parts[card.account].items()}}
        misses = tuple(prices.real(missed, d) for d, missed in fit.misses)
        parts = parts_of.get(card.account, {})
        used: set[str] = set()
        for cycle in fc.cycles(fit.cut_day, fit.pay_day, origin, end):
            if cycle.pay > end or (cycle.cut <= origin and any(cycle.cut < d <= origin for d, _ in pays)):
                continue  # not paid in this horizon, or paid already
            before = fc.cut_before(fit.cut_day, cycle.cut)
            bought = sum(a for d, a in buys if before < d <= min(cycle.cut, origin))
            billed = parts.get(month_start(cycle.pay), 0.0)
            windows = []
            if cycle.cut > origin:  # a statement that has closed is known
                windows.append(fc.Window(pool, (before - origin).days + 1, (cycle.cut - origin).days))
                for lag in bought_in_parts[card.account]:
                    month = add_months(cycle.pay, -lag)
                    last = min(month_end(month), cycle.pay)
                    windows.append(fc.Window(f"{pool}+{lag}", (month - origin).days, (last - origin).days))
            windows = [w for w in windows if w.last >= max(w.first, 1)]
            used.update(w.pool for w in windows)
            bills.append(
                fc.CardBill((cycle.pay - origin).days, bought, billed, tuple(windows), fit.offsets, misses, name)
            )
            known.append(
                Known(max(cycle.pay, origin + timedelta(days=1)), name, -(bought + billed), "card", "cards",
                      exact=not windows, late=cycle.pay <= origin, more=bool(windows), parts=billed)
            )
        for code in sorted(used):
            items = [(d, prices.real(a, d)) for d, a in spent[code] if d > cutoff]
            purchases.append(fc.Pool(code, "cards", fc.week_sums(items, last_entry, weeks)))

    # the recurring flows
    rest = [(f, _flow_key(f)) for f in flows if f.kind != "loan" and f.card_id not in modeled]
    found, line_of = _series_of(rest)
    for key, s in found.items():
        if s.status(origin) == STOPPED:
            continue
        overdue = (origin - s.next_due).days
        if overdue > max(s.period.tolerance, s.period.days / 3):
            continue  # so late that it has more likely stopped than not
        line = line_of[key]
        offsets = (0,)
        if s.period.months is not None:
            dates = [o.on for o in s.occurrences]
            offsets = fc.offsets_from(dates[-12:], usual_day(dates))
        # those due shortly after the horizon are in it when they come early; the overdue one is still to come
        early = max(-min(offsets), 0)
        due = s.due_dates(min(s.next_due, origin + timedelta(days=1)), end + timedelta(days=early))
        if not due:
            continue
        stream = fc.Stream(
            tuple((d - origin).days for d in due), line, _amounts(s, line, prices, due), s.direction, s.label, offsets,
            # what is still owed ends a repayment
            hist.owed(key[1], origin) if line == "loans" and s.direction < 0 else None,
            account=key[1] if line == "loans" else None,
        )
        streams.append(stream)
        sizes = stream.expected([prices.rise(max((d - origin).days, 1)) for d in due])
        for d, size in zip(due, sizes):
            if d > end or abs(size) < 0.5:
                break
            same = abs(size) == float(s.typical)
            known.append(
                Known(max(d, origin + timedelta(days=1)), s.label, size, "recurring", line, exact=s.fixed and same,
                      raised=s.fixed and abs(size) > float(s.typical), late=overdue > s.period.tolerance and d == s.next_due)
            )

    # everything else
    pools = []
    for line in LINES:
        if line == "loans":  # what is left is borrowing, not a stream that comes again
            continue
        items = [
            (f.on, prices.real(f.value, f.on))
            for f, key in rest
            if f.line == line and f.on > cutoff and key not in found
        ]
        weeks_of = fc.week_sums(items, last_entry, weeks)
        if np.any(weeks_of):
            pools.append(fc.Pool(f"flow:{line}", line, weeks_of))
    plan = fc.Plan(days, streams, pools, purchases, bills, prices.rates, prices.lead)
    known.sort(key=lambda k: (k.on, k.amount))
    return Built(plan, cash_now.start, origin, known, card_notes, notes, prices, weeks, last_entry)


# --------------------------------------------------------------------------- the forecast


@dataclass(frozen=True)
class MonthRow:
    month: date
    first: date
    last: date
    flows: dict[str, float]
    """Line → what is expected to flow in it (the mean of the draws)."""
    net: float
    closing: float
    """The median balance at the end of the month."""
    low: float
    high: float
    """The 10 % and 90 % points of it."""


@dataclass(frozen=True)
class Lowest:
    """The lowest the balance gets on the way, as the draws have it."""

    low: float
    median: float
    high: float
    """The 10 %, 50 % and 90 % points of the lowest balance."""
    day: date
    """The day the median path is lowest."""


@dataclass
class Forecast:
    origin: date
    days: int
    start: float
    dates: list[date]
    paths: dict[float, np.ndarray]
    """Quantile level → balance at the end of each day."""
    months: list[MonthRow]
    lowest: Lowest
    below: dict[float, float]
    """Threshold → the chance that the balance is under it on some day."""
    known: list[Known]
    cards: list[CardNote]
    notes: list[Note]
    inflation: float
    """A year, as a fraction."""
    inflation_source: str
    inflation_basis: tuple[str, dict]
    """The same as a key of ``PRICE_SOURCES`` and the fields it needs."""
    weeks: int
    last_entry: date
    draws: int
    totals: dict[str, float] = field(default_factory=dict)
    """Line → what is expected to flow over the whole horizon."""

    @property
    def median(self) -> np.ndarray:
        return self.paths[0.5]


def forecast(
    session: Session,
    origin: date,
    days: int = 90,
    *,
    inflation: float | None = None,
    thresholds: tuple[float, ...] = (0.0,),
    draws: int = 2000,
    seed: int = fc.SEED,
    hist: History | None = None,
) -> Forecast:
    """The cash on each of the ``days`` after ``origin``, with prediction intervals."""
    if not 1 <= days <= 366:
        raise FinanceError("The horizon is between 1 and 366 days.")
    if not MIN_DRAWS <= draws <= MAX_DRAWS:
        raise FinanceError(f"The number of draws is between {MIN_DRAWS:,} and {MAX_DRAWS:,}.")
    hist = hist or read_history(session)
    built = build_plan(session, hist, origin, days, inflation)
    sim = fc.simulate(built.plan, draws, seed)
    balance = sim.balance(built.start)
    paths = fc.quantile_paths(balance)
    dates = [origin + timedelta(days=k) for k in range(1, days + 1)]
    minimum = balance.min(axis=1)
    k, _ = fc.lowest_day(paths[0.5])
    lowest = Lowest(
        float(np.quantile(minimum, 0.10)), float(np.median(minimum)), float(np.quantile(minimum, 0.90)), dates[k - 1]
    )
    months = []
    first_day = 1
    while first_day <= days:
        month = month_start(dates[first_day - 1])
        last_day = first_day
        while last_day < days and month_start(dates[last_day]) == month:
            last_day += 1
        flows = {line: float(sim.line_total(line, first_day, last_day).mean()) for line in sim.flows}
        closing = balance[:, last_day - 1]
        months.append(
            MonthRow(
                month, dates[first_day - 1], dates[last_day - 1],
                {line: flows.get(line, 0.0) for line in LINES if line in flows},
                sum(flows.values()), float(np.median(closing)),
                float(np.quantile(closing, 0.10)), float(np.quantile(closing, 0.90)),
            )
        )
        first_day = last_day + 1
    below = {t: fc.chance_below(balance, t) for t in sorted(set(thresholds))}
    totals = {line: float(sim.line_total(line, 1, days).mean()) for line in LINES if line in sim.flows}
    return Forecast(
        origin, days, built.start, dates, paths, months, lowest, below, built.known, built.cards, built.notes,
        built.prices.annual, built.prices.source, built.prices.basis, built.weeks, built.last_entry, draws, totals,
    )


# --------------------------------------------------------------------------- the backtest


@dataclass(frozen=True)
class Score:
    n: int
    """Forecasts compared."""
    coverage: dict[float, float]
    """Central interval → the share of the actual balances inside it."""
    mae: float
    """Mean absolute error of the median."""
    interval: float
    """Mean interval score of the 80 % interval; lower is better."""


@dataclass(frozen=True)
class BacktestRow:
    horizon: int | None
    """Days ahead; ``None``: every day of the horizon."""
    plan: Score
    baseline: Score | None
    naive_mae: float
    """Mean absolute error of 'the balance stays as it is'."""


@dataclass
class Backtest:
    origins: list[date]
    days: int
    step: int
    rows: list[BacktestRow]
    draws: int


def _score(
    lower: dict[float, np.ndarray], upper: dict[float, np.ndarray], median: np.ndarray, actual: np.ndarray
) -> Score:
    ok = np.isfinite(median) & np.isfinite(actual)
    for share in lower:
        ok &= np.isfinite(lower[share]) & np.isfinite(upper[share])
    if not ok.any():
        return Score(0, {}, float("nan"), float("nan"))
    cover = {share: fc.coverage(lower[share][ok], upper[share][ok], actual[ok]) for share in lower}
    return Score(
        int(ok.sum()),
        cover,
        float(np.mean(np.abs(actual[ok] - median[ok]))),
        fc.interval_score(lower[0.8][ok], upper[0.8][ok], actual[ok], 0.2),
    )


def backtest(
    session: Session,
    *,
    days: int = 60,
    step: int = 14,
    draws: int = 1000,
    seed: int = fc.SEED,
    inflation: float | None = None,
    end: date | None = None,
    hist: History | None = None,
) -> Backtest:
    """Stand at past origins, forecast ``days`` ahead from what the ledger held then, and compare."""
    if not 1 <= days <= 366:
        raise FinanceError("The horizon is between 1 and 366 days.")
    if step < 1:
        raise FinanceError("The step is at least one day.")
    if not MIN_DRAWS <= draws <= MAX_DRAWS:
        raise FinanceError(f"The number of draws is between {MIN_DRAWS:,} and {MAX_DRAWS:,}.")
    hist = hist or read_history(session)
    if hist.first is None or hist.last is None:
        raise FinanceError("The ledger has no transactions yet.")
    end = min(end or hist.last, hist.last)
    latest = end - timedelta(days=days)
    earliest = hist.first + timedelta(days=MIN_BACKTEST_DAYS)
    origins: list[date] = []
    d = latest
    while d >= earliest:
        origins.append(d)
        d -= timedelta(days=step)
    origins.reverse()
    if len(origins) < 3:
        raise FinanceError(
            f"The ledger is too short for a backtest of {days} days: it spans {(end - hist.first).days} days, "
            f"and the first origin needs {MIN_BACKTEST_DAYS} days of history. Try a shorter horizon."
        )
    levels = fc.LEVELS
    plan_q: list[dict[float, np.ndarray]] = []
    base_q: list[dict[float, np.ndarray]] = []
    actual: list[np.ndarray] = []
    starts: list[float] = []
    for origin in origins:
        built = build_plan(session, hist, origin, days, inflation)
        sim = fc.simulate(built.plan, draws, seed)
        plan_q.append(fc.quantile_paths(sim.balance(built.start), levels))
        # what happened, on the same footing as the forecast: the cash at the origin's prices
        now = hist.cash_path(origin, days)
        starts.append(now.start)
        actual.append(now.path)
        lookback = min(BASELINE_DAYS, (origin - hist.first).days)
        daily = np.zeros(lookback)
        for f in hist.flows_until(origin):
            back = (origin - f.on).days
            if 0 <= back < lookback:
                daily[lookback - 1 - back] += f.value
        changes = fc.empirical_paths(daily, days, levels)
        base_q.append({level: now.start + changes[level] for level in levels})
    rows = []
    for horizon in [*[h for h in HORIZONS if h <= days], None]:
        cols = slice(None) if horizon is None else slice(horizon - 1, horizon)
        truth = np.array([a[cols] for a in actual])
        before = np.repeat(starts, truth.shape[1])
        truth = truth.ravel()

        def score(qs: list[dict[float, np.ndarray]]) -> Score:
            def at(level: float) -> np.ndarray:
                return np.array([q[level][cols] for q in qs]).ravel()

            return _score(
                {share: at(lo) for share, (lo, hi) in INTERVALS.items()},
                {share: at(hi) for share, (lo, hi) in INTERVALS.items()},
                at(0.5),
                truth,
            )

        base = score(base_q)
        rows.append(BacktestRow(horizon, score(plan_q), base if base.n else None, float(np.mean(np.abs(truth - before)))))
    return Backtest(origins, days, step, rows, draws)
