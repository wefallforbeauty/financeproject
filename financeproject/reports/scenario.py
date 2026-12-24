"""Scenarios on the household's own numbers: what if, the range of what could come, past crises, what matters most.

The cash-flow forecast's plan (``reports.forecast.build_plan``) is stretched to a horizon of months, and the
household's holdings and debts on the origin are carried along paths of the markets (``core.scenario``):

- ``scenario``: Monte Carlo. Past years of the markets drawn in blocks, and for each the household's flows drawn
  as the forecast draws them; with what-if events (income stops, spending grows, the dollar jumps, a loan is taken),
  next to the same draws without them;
- ``stress``: the household through the past crises, each as if it began now, and through every past period of the
  same length;
- ``sensitivity``: which uncertain assumption the outcome depends on most (Sobol indices).

Amounts are in lira of each month's end; "real" ones in lira of the origin's prices.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject.core import forecast as fc
from financeproject.core import scenario as sc
from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.inflation import monthly_pct
from financeproject.core.kinds import ASSET, LIABILITY
from financeproject.core.loans import LoanTerms, same_day_months_later, schedule
from financeproject.core.prices import TROY_OUNCE_GRAMS
from financeproject.errors import FinanceError
from financeproject.ledger.loans import DEFAULT_TAXES, loan_state
from financeproject.ledger.models import Commodity
from financeproject.ledger.queries import positions_at
from financeproject.prices.store import bundled_market, load_rates
from financeproject.reports.forecast import (
    LINES,
    Built,
    History,
    Prices,
    build_plan,
    read_history,
)
from financeproject.reports.forecast import note_text as forecast_note

MONTHS = 24
"""The horizon: whole months after the origin's."""
MAX_MONTHS = 60
DRAWS = 1000
MIN_DRAWS, MAX_DRAWS = 100, 5000
CHUNK = 250
"""Draws simulated at once: a horizon of five years is 1,830 days of every line."""
ROWS = 512
"""Rows of the expected flows worked out at once."""
QUOTE_DAYS = 5
"""How long before a month's end its last quote may be to stand for the month's end."""
LEVELS = (0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)
EPISODES = (
    (date(2006, 5, 1), "episode_2006"),
    (date(2008, 9, 1), "episode_2008"),
    (date(2013, 5, 1), "episode_2013"),
    (date(2016, 7, 1), "episode_2016"),
    (date(2018, 5, 1), "episode_2018"),
    (date(2020, 3, 1), "episode_2020"),
    (date(2021, 9, 1), "episode_2021"),
    (date(2023, 6, 1), "episode_2023"),
)
"""The first months of past crises, and the keys of their names."""
EPISODE_NAMES = {
    "episode_2006": "May 2006: the sell-off of emerging markets",
    "episode_2008": "September 2008: the global financial crisis",
    "episode_2013": "May 2013: the taper tantrum",
    "episode_2016": "July 2016: the coup attempt",
    "episode_2018": "May 2018: the currency crisis",
    "episode_2020": "March 2020: the pandemic",
    "episode_2021": "September 2021: the rate cuts",
    "episode_2023": "June 2023: the turn of policy",
}
FACTORS = ("inflation", "lira", "gold", "rate", "raises", "spending")
"""The uncertain assumptions of a sensitivity analysis."""
OUTCOMES = ("worth", "lowest")
"""Net worth at the horizon and the lowest cash on the way, both in the origin's prices."""
STEADY = 0.01
"""An outcome whose spread is under this share of the net worth on the origin (or of itself) hardly depends on the
assumptions: its shares are noise and are not shown."""
EVENTS = ("stop", "income", "spending", "raise", "payment", "loan", "inflation", "lira", "gold", "rate")
INTEREST = "interest"
"""The line of the interest on lira cash: earned at the policy rate while it is above zero, paid while below."""
LOAN_KIND = "consumer_loan"
"""The taxes of a new loan: those of a consumer loan."""

NOTES = {
    "other_fx": "{codes}: held as if it moved with the dollar.",
    "unpriced_holdings": "{codes}: no price on {origin}, left out.",
    "kept_real": "Funds, shares, pensions, property and vehicles keep their value in today's prices: their own ups and "
    "downs are not modeled.",
    "fx_loan": "{loan}: its installments are in lira at today's rate; what is left of it follows the {unit}.",
    "short_history": "The markets' history has {months} months: a horizon of {horizon} months has {starts} past "
    "periods to compare with.",
    "deposit_interest": "Time deposits earn the policy rate here, before tax. If the ledger books their interest into a "
    "cash account, that interest is in the flows as well and is counted twice.",
}


LEFT_OUT = ("fx", "unpriced", "no_cpi")
"""The forecast's notes that a scenario has no use for: it moves foreign currency with its path and values all holdings."""


def note_text(code: str, args: dict) -> str:
    return NOTES[code].format(**args) if code in NOTES else forecast_note(code, args)


@dataclass(frozen=True)
class Note:
    code: str
    args: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return note_text(self.code, self.args)


# --------------------------------------------------------------------------- the markets


def market_history(session: Session, hist: History) -> sc.MarketHistory:
    """The markets month by month: the prices shipped with the package and, after them, the month-end quotes in the
    ledger; the CPI and the policy rate as the ledger and the package have them."""
    bundled = bundled_market()
    usd, eur, ounce = dict(bundled["usd_try"]), dict(bundled["eur_try"]), dict(bundled["xau_usd"])
    book = hist.market.book
    month = add_months(max(usd), 1)
    while True:
        end = month_end(month)
        quotes = [book.latest(c, q, end) for c, q in (("USD", "TRY"), ("EUR", "TRY"), ("XAU_G", "USD"))]
        if any(q is None or (end - q.on).days > QUOTE_DAYS for q in quotes):
            break
        usd[month], eur[month] = float(quotes[0].value), float(quotes[1].value)
        ounce[month] = float(quotes[2].value * TROY_OUNCE_GRAMS)
        month = add_months(month, 1)
    rates, _ = load_rates(session)
    return sc.MarketHistory.of(hist.index, usd, eur, ounce, rates.at)


# --------------------------------------------------------------------------- the household on the origin


@dataclass
class Setup:
    """What every scenario of an origin and a horizon starts from."""

    origin: date
    months: int
    grid: sc.Grid
    built: Built
    household: sc.Household
    history: sc.MarketHistory
    central: sc.Central
    inflation: float
    """The central path's, a year."""
    rate: float
    """The policy rate on the origin, a year."""
    notes: list[Note]
    incomes: list[str]
    """The labels of the income that comes on a schedule."""
    raisable: list[str]
    """The labels of the amounts that stay the same but for a raise."""
    bounds: tuple[float, float] | None = None
    """The lowest and the highest real policy rate of the history (:func:`core.scenario.real_rates`)."""
    past: tuple[float, ...] = ()
    """The monthly log changes of the CPI up to the last month known, the last eleven."""

    @property
    def plan(self) -> fc.Plan:
        return self.built.plan

    @property
    def days(self) -> int:
        return self.grid.days


def _left(balances: Sequence[tuple[date, float]], owed: float, ends: Sequence[date]) -> tuple[float, ...]:
    """What is left at each month's end of what is ``owed`` now, from the balance after each payment to come."""
    out = []
    for end in ends:
        left = owed
        for on, balance in balances:
            if on <= end:
                left = balance
        out.append(max(left, 0.0))
    return tuple(out)


def household_of(session: Session, hist: History, built: Built, grid: sc.Grid) -> tuple[sc.Household, list[Note]]:
    """The holdings and debts on the origin, each with the way its value moves."""
    origin, ends = grid.origin, grid.ends
    notes: list[Note] = []
    cash = 0.0
    holdings: list[sc.Holding] = []
    loans: list[sc.LoanPath] = []
    other_fx: set[str] = set()
    unpriced: set[str] = set()
    kept_real = False
    planned = {loan.account_id: loan for loan in hist.loans if loan.disbursed <= origin}
    repaid = {s.account: s for s in built.plan.streams if s.account is not None and s.direction < 0}
    rises = [built.prices.rise(max(d, 1)) for d in range(1, grid.days + 1)]
    kinds = dict(session.execute(select(Commodity.code, Commodity.kind)).all())
    for p in positions_at(session, origin):
        price = hist.price(p.commodity, origin)
        if price is None:
            if p.quantity:
                unpriced.add(p.commodity)
            continue
        value = float(p.quantity * price)
        if abs(value) < 0.005:
            continue
        code = p.commodity
        kind = kinds.get(code, "currency" if code == "TRY" else "other")
        if p.account_type == ASSET:
            liquid = p.tier == 0
            if code == "TRY":
                if liquid:
                    cash += value
                    continue
                moves = {"time_deposit": "rate", "receivable": "lira"}.get(p.kind or "", "real")
            elif code in ("USD", "EUR"):
                moves = code
            elif kind == "gold":
                moves = "gold"
            elif kind == "currency":
                moves = "USD"
                other_fx.add(code)
            else:
                moves = "real"
            kept_real |= moves == "real"
            holdings.append(sc.Holding(value, moves, liquid, p.account, ready=p.tier is not None and p.tier <= 1))
        elif p.account_type == LIABILITY:
            owed = -value
            loan = planned.get(p.account_id)
            unit = code if code in ("USD", "EUR") else "TRY"
            rate = float(price) if unit != "TRY" else 1.0
            if loan is not None:
                state = loan_state(session, loan, origin)
                balances = [(i.due, float(i.balance)) for i in state.remaining]
                loans.append(sc.LoanPath(loan.name, owed / rate, _left(balances, owed / rate, ends), unit, rate))
                if unit != "TRY":
                    notes.append(Note("fx_loan", {"loan": loan.name, "unit": unit}))
            elif p.kind in ("credit_card", "overdraft"):
                holdings.append(sc.Holding(value, "real", False, p.account, ready=True))
            elif p.account_id in repaid:
                s = repaid[p.account_id]
                sizes = s.expected([rises[min(max(d, 1), grid.days) - 1] for d in s.days])
                paid, balances = 0.0, []
                for d, size in zip(s.days, sizes):
                    paid += -size
                    balances.append((origin + timedelta(days=max(d, 1)), owed - paid))
                loans.append(sc.LoanPath(p.account, owed, _left(balances, owed, ends)))
            else:
                holdings.append(sc.Holding(value, "lira", False, p.account))
    if other_fx:
        notes.append(Note("other_fx", {"codes": ", ".join(sorted(other_fx))}))
    if unpriced:
        notes.append(Note("unpriced_holdings", {"codes": ", ".join(sorted(unpriced)), "origin": origin}))
    if kept_real:
        notes.append(Note("kept_real"))
    if any(h.moves == "rate" for h in holdings):
        notes.append(Note("deposit_interest"))
    return sc.Household(cash, tuple(holdings), tuple(loans)), notes


def prepare(
    session: Session,
    origin: date,
    months: int = MONTHS,
    *,
    inflation: float | None = None,
    hist: History | None = None,
) -> Setup:
    """The plan of the forecast over ``months`` whole months after the origin's, the household on the origin and the
    markets' history."""
    if not 1 <= months <= MAX_MONTHS:
        raise FinanceError(f"The horizon is between 1 and {MAX_MONTHS} months.")
    hist = hist or read_history(session)
    known = [m for m in hist.index if m < month_start(origin - timedelta(days=Prices.PUBLISHED))]
    if not known:
        raise FinanceError("Scenarios need the consumer price index: run finance price update.")
    base = max(known)
    grid = sc.Grid.of(origin, base, months)
    built = build_plan(session, hist, origin, grid.days, inflation)
    history = market_history(session, hist).until(add_months(base, 1))  # what was known on the origin
    rates, _ = load_rates(session)
    rate = (rates.at(origin) or 0.0) / 100.0
    central = sc.Central.of(built.prices.monthly, rate)
    household, notes = household_of(session, hist, built, grid)
    possible = len(sc.starts(history, months))
    if possible < 60:
        notes.append(Note("short_history", {"months": len(history), "horizon": months, "starts": possible}))
    incomes = sorted({s.label for s in built.plan.streams if s.line == "income" and s.direction > 0 and s.label})
    raisable = sorted({s.label for s in built.plan.streams if isinstance(s.amounts, fc.Fixed) and s.label})
    reals = sc.real_rates(history)
    bounds = (float(reals.min()), float(reals.max())) if len(reals) else None
    changes = monthly_pct({m: v for m, v in hist.index.items() if m <= base})
    past = tuple(math.log1p(v / 100.0) for _, v in sorted(changes.items())[-(sc.TREND - 1) :])
    return Setup(
        origin, months, grid, built, household, history, central, built.prices.annual, rate,
        [Note(n.code, n.args) for n in built.notes if n.code not in LEFT_OUT] + notes, incomes, raisable, bounds, past,
    )


# --------------------------------------------------------------------------- what if


@dataclass(frozen=True)
class Event:
    """Something a scenario says will happen.

    ``stop``: the income stops for ``count`` months (0: for good), all of it or the series ``label``; ``income``,
    ``spending``: it changes by ``value`` (a fraction) from then on; ``raise``: the amount ``label`` is raised by
    ``value`` then, and not otherwise in the year before or after; ``payment``: ``value`` lira of today's prices is paid,
    for something that keeps its value if ``keep``; ``loan``: ``value`` lira is borrowed, to be paid back in ``count``
    monthly installments at the monthly interest ``rate``; ``inflation``: prices rise by ``value`` a year (the central
    path); ``lira``: the dollar and the euro cost ``value`` more in the month; ``gold``: gold, in dollars, changes by
    ``value`` in the month; ``rate``: the policy rate is ``value`` a year from then on."""

    kind: str
    on: date | None = None
    """The day, or the month; ``None``: the first whole month after the origin."""
    value: float = 0.0
    count: int = 0
    rate: float = 0.0
    label: str = ""
    keep: bool = False

    def __post_init__(self):
        if self.kind not in EVENTS:
            raise FinanceError(f"Unknown event {self.kind!r}; use one of: {', '.join(EVENTS)}")
        if self.kind == "loan" and (self.value <= 0 or self.count < 1 or self.rate < 0):
            raise FinanceError("A loan needs an amount, the number of installments and a rate that is not negative.")
        if self.kind in ("income", "spending", "lira", "gold") and self.value <= -1:
            raise FinanceError("A change cannot take away more than all of it.")
        if self.kind == "inflation" and not -0.5 < self.value < 10:
            raise FinanceError("The inflation is between -50 % and 1,000 % a year.")
        if self.kind == "rate" and not 0 <= self.value < 10:
            raise FinanceError("The policy rate is between 0 and 1,000 % a year.")
        if self.kind == "stop" and self.count < 0:
            raise FinanceError("The months of a stop cannot be negative.")


@dataclass
class Applied:
    """A scenario's events turned into a plan, loans and the markets' shocks."""

    plan: fc.Plan
    central: sc.Central
    shocks: np.ndarray
    """(1, months of the grid, 5)."""
    loans: tuple[sc.LoanPath, ...] = ()


def _month_index(setup: Setup, on: date | None) -> int:
    grid = setup.grid
    if on is None:
        return min(grid.first + 1, len(grid.months) - 1)
    m = month_start(on)
    if m < grid.months[grid.first] or m > grid.months[-1]:
        raise FinanceError(f"{on:%Y-%m} is not in the scenario's months.")
    return grid.months.index(m)


def _start_day(setup: Setup, on: date | None) -> int:
    """The first day (1 = the day after the origin) of what starts ``on`` (a month, or a day)."""
    k = _month_index(setup, on)
    day = setup.grid.months[k] if on is None or on.day == 1 else on
    return max((day - setup.origin).days, 1)


def _named(what: str, names: Sequence[str]) -> str:
    return f"{what}: {', '.join(names)}." if names else f"{what}: none found."


def apply(setup: Setup, events: Sequence[Event]) -> Applied:
    """The plan, the central path and the shocks of the markets with ``events``."""
    plan = setup.plan
    origin, days = setup.origin, setup.days
    streams = list(plan.streams)
    changes = list(plan.changes)
    central = setup.central
    shocks = np.zeros((1, len(setup.grid.months), 5))
    loans: list[sc.LoanPath] = []
    rate_level = setup.rate
    rise0 = setup.built.prices.rise(0)
    for event in sorted(events, key=lambda e: (e.on or date.min, EVENTS.index(e.kind))):
        kind = event.kind
        if kind == "inflation":
            central = sc.Central.of((1.0 + event.value) ** (1 / 12) - 1, setup.rate)
            continue
        if kind in ("lira", "gold", "rate"):
            k = _month_index(setup, event.on)
            if kind == "lira":
                shocks[0, k, sc.USD] += math.log1p(event.value)
                shocks[0, k, sc.EUR] += math.log1p(event.value)
            elif kind == "gold":
                shocks[0, k, sc.GOLD] += math.log1p(event.value)
            else:
                shocks[0, k, sc.RATE] += event.value - rate_level
                rate_level = event.value
            continue
        first = _start_day(setup, event.on)
        if kind in ("stop", "income"):
            last = None
            if kind == "stop" and event.count:
                k = _month_index(setup, event.on)
                end = add_months(setup.grid.months[k], event.count)
                last = (end - origin).days - 1
            factor = 0.0 if kind == "stop" else 1.0 + event.value
            if event.label and event.label not in setup.incomes:
                raise FinanceError(f"There is no regular income {event.label!r}. {_named('The regular incomes', setup.incomes)}")
            for i, s in enumerate(streams):
                if s.line != "income" or s.direction < 0 or (event.label and s.label != event.label):
                    continue
                old = s.factors or (1.0,) * len(s.days)
                new = tuple(
                    f * factor if d >= first and (last is None or d <= last) else f for f, d in zip(old, s.days)
                )
                streams[i] = replace(s, factors=new)
            if not event.label:
                changes.append(fc.Change("income", first, factor, last))
        elif kind == "spending":
            changes.append(fc.Change("spending", first, 1.0 + event.value))
        elif kind == "raise":
            found = False
            for i, s in enumerate(streams):
                if s.label == event.label and isinstance(s.amounts, fc.Fixed):
                    j = next((j for j, d in enumerate(s.days) if d >= first), None)
                    if j is not None:
                        streams[i] = replace(s, amounts=s.amounts.with_raise(j, 1.0 + event.value))
                        found = True
            if not found:
                after = origin + timedelta(days=first)
                raise FinanceError(
                    f"No amount {event.label!r} that stays the same comes on or after {after}. "
                    f"{_named('Those that stay the same', setup.raisable)}"
                )
        elif kind == "payment":
            line = "investing" if event.keep else "expenses"
            streams.append(
                fc.Stream((first,), line, fc.Varying((abs(event.value) / rise0,), 1, (1.0,)),
                          -1 if event.value > 0 else 1, event.label or kind)
            )
        elif kind == "loan":
            day = origin + timedelta(days=first)
            kkdf, bsmv = DEFAULT_TAXES[LOAN_KIND]
            terms = LoanTerms(
                Decimal(str(round(event.value, 2))), Decimal(str(event.rate)), event.count,
                same_day_months_later(day, 1), kkdf=kkdf, bsmv=bsmv,
            )
            plan_ = schedule(terms)
            label = event.label or "loan"
            streams.append(fc.Stream((first,), "loans", fc.Exact((event.value,)), 1, label))
            streams.append(
                fc.Stream(tuple((i.due - origin).days for i in plan_), "loans",
                          fc.Exact(tuple(float(i.payment) for i in plan_)), -1, label)
            )
            balances = [(day, event.value)] + [(i.due, float(i.balance)) for i in plan_]
            left = tuple(
                0.0 if end < day else value
                for end, value in zip(setup.grid.ends, _left(balances, event.value, setup.grid.ends))
            )
            loans.append(sc.LoanPath(label, 0.0, left))
    plan = replace(plan, streams=tuple(s for s in streams if any(1 <= d <= days for d in s.days) or min(s.days) < 1),
                   changes=tuple(changes))
    return Applied(plan, central, shocks, tuple(loans))


# --------------------------------------------------------------------------- the household along paths


@dataclass
class Run:
    """The household along draws of the markets: (draws, months from the origin's) each."""

    projection: sc.Projection
    lowest: np.ndarray
    """(draws,): the lowest cash on any day, in the origin's prices."""
    lowest_day: np.ndarray
    """(draws,): the day it is lowest (1 = the day after the origin)."""


def _monthly(flows: dict[str, np.ndarray], grid: sc.Grid) -> dict[str, np.ndarray]:
    cuts = [last for _, last in grid.periods()]
    out = {}
    for line, daily in flows.items():
        total = np.concatenate([np.zeros((daily.shape[0], 1)), np.cumsum(daily, axis=1)], axis=1)
        at = total[:, cuts]
        out[line] = np.diff(np.concatenate([np.zeros((daily.shape[0], 1)), at], axis=1), axis=1)
    return out


def _days_of(grid: sc.Grid) -> np.ndarray:
    """For each day of the horizon, the index of its month among those from the origin's."""
    lengths = [last - first + 1 for first, last in grid.periods()]
    return np.repeat(np.arange(len(lengths)), lengths)


def _lira(start: float, daily: np.ndarray, paths: sc.Paths, rows: slice) -> tuple[np.ndarray, np.ndarray]:
    """The lira cash at the end of every day, with interest at the policy rate on what it held the day before, earned
    while above zero and paid while below, and that interest: (rows, days) each.

    With growth G_t = (1 + r_1/365) … (1 + r_t/365), the cash is G_t (L_0 + Σ_s f_s / G_s)."""
    rate = paths.rate[rows, paths.grid.first :][:, _days_of(paths.grid)]
    growth = np.cumprod(1.0 + rate / 365.0, axis=1)
    lira = growth * (start + np.cumsum(daily / growth, axis=1))
    before = np.concatenate([np.full((lira.shape[0], 1), start), lira[:, :-1]], axis=1)
    return lira, lira - before - daily


def _lowest(setup: Setup, lira: np.ndarray, paths: sc.Paths, levels: np.ndarray, rows: slice,
            household: sc.Household) -> tuple[np.ndarray, np.ndarray]:
    """The lowest cash on any day of each row, in the origin's prices, and its day."""
    month_of_day = _days_of(setup.grid)
    cash = lira
    for h in household.holdings:
        if h.liquid:
            ratio = paths.fx(h.moves, rows) if h.moves in ("USD", "EUR") else np.ones((lira.shape[0], len(setup.grid.ends)))
            cash = cash + h.value * ratio[:, month_of_day]
    level0 = paths.level(np.zeros(1), rows)
    real = cash / (levels / level0)
    return real.min(axis=1), real.argmin(axis=1) + 1


def run_draws(setup: Setup, applied: Applied, draws: int, seed: int = sc.SEED) -> Run:
    """Monte Carlo: the markets drawn in blocks of past years, the household's flows drawn on them."""
    if not MIN_DRAWS <= draws <= MAX_DRAWS:
        raise FinanceError(f"The number of draws is between {MIN_DRAWS:,} and {MAX_DRAWS:,}.")
    grid, days = setup.grid, setup.days
    rng = np.random.default_rng(seed)
    surprises = sc.chain(sc.bootstrap(setup.history, len(grid.months), draws, rng))
    paths = sc.make_paths(grid, applied.central, surprises, setup.built.prices.lead, applied.shocks, setup.bounds, setup.past)
    household = replace(setup.household, loans=(*setup.household.loans, *applied.loans))
    flows = {line: np.zeros((draws, len(grid.ends))) for line in (*LINES, INTEREST)}
    lowest, lowest_day = np.empty(draws), np.empty(draws, dtype=int)
    for k, first in enumerate(range(0, draws, CHUNK)):
        rows = slice(first, min(first + CHUNK, draws))
        n = rows.stop - rows.start
        levels = paths.level(np.arange(1, days + 1), rows)
        sim = fc.simulate(applied.plan, n, seed + 7919 * (k + 1), levels=levels)
        lira, interest = _lira(household.cash, sim.daily, paths, rows)
        for line, monthly in _monthly({**sim.flows, INTEREST: interest}, grid).items():
            flows.setdefault(line, np.zeros((draws, len(grid.ends))))[rows] = monthly
        lowest[rows], lowest_day[rows] = _lowest(setup, lira, paths, levels, rows, household)
    flows = {line: f for line, f in flows.items() if np.any(f)}
    investing = -flows["investing"] if "investing" in flows else None
    projection = sc.project(household, paths, flows, investing)
    return Run(projection, lowest, lowest_day)


def run_expected(
    setup: Setup,
    applied: Applied,
    surprises: np.ndarray,
    raises: np.ndarray | None = None,
    spending: np.ndarray | None = None,
) -> Run:
    """The household's expected flows (``core.forecast.expected_flows``) along given surprises of the markets
    (rows, months of the grid, 5): no draw of the household's own."""
    grid, days = setup.grid, setup.days
    rows_n = surprises.shape[0]
    paths = sc.make_paths(grid, applied.central, surprises, setup.built.prices.lead, applied.shocks, setup.bounds, setup.past)
    household = replace(setup.household, loans=(*setup.household.loans, *applied.loans))
    flows: dict[str, np.ndarray] = {}
    lowest, lowest_day = np.empty(rows_n), np.empty(rows_n, dtype=int)
    for first in range(0, rows_n, ROWS):
        rows = slice(first, min(first + ROWS, rows_n))
        levels = paths.level(np.arange(1, days + 1), rows)
        daily = fc.expected_flows(
            applied.plan, levels, None if raises is None else raises[rows], None if spending is None else spending[rows]
        )
        total = sum(daily.values()) if daily else np.zeros(levels.shape)
        lira, interest = _lira(household.cash, total, paths, rows)
        for line, monthly in _monthly({**daily, INTEREST: interest}, grid).items():
            flows.setdefault(line, np.zeros((rows_n, len(grid.ends))))[rows] = monthly
        lowest[rows], lowest_day[rows] = _lowest(setup, lira, paths, levels, rows, household)
    investing = -flows["investing"] if "investing" in flows else None
    projection = sc.project(household, paths, flows, investing)
    return Run(projection, lowest, lowest_day)


# --------------------------------------------------------------------------- summaries


@dataclass(frozen=True)
class MonthFigures:
    month: date
    """The first day of the month."""
    end: date
    flows: dict[str, float]
    """Line → the median of what flowed in it."""
    cash: dict[float, float]
    """Level → the cash at the month's end, in the origin's prices."""
    worth: dict[float, float]
    """Level → the net worth, in the origin's prices."""
    worth_nominal: float
    worth_usd: float
    worth_gold: float
    """The medians of the net worth in lira of the month's end, in dollars and in grams of gold."""


@dataclass
class Outcome:
    """A summary of a run."""

    months: list[MonthFigures]
    start_cash: float
    start_worth: float
    lowest: dict[float, float]
    """Level → the lowest cash on the way, in the origin's prices."""
    below: float
    """The chance that cash falls below the buffer on some day."""
    end_worth: dict[float, float]
    end_worth_usd: float
    end_worth_gold: float
    draws: int


def _q(values: np.ndarray, levels: Sequence[float] = LEVELS) -> dict[float, float]:
    qs = np.quantile(values, levels) if len(values) > 1 else np.repeat(values, len(levels))
    return {level: float(v) for level, v in zip(levels, qs)}


def summarize(setup: Setup, r: Run, buffer: float = 0.0, usd0: float = 1.0, gram0: float = 1.0) -> Outcome:
    """The figures of a run; ``usd0`` and ``gram0``: the lira price of a dollar and of a gram of gold on the origin."""
    p = r.projection
    grid = setup.grid
    rows = []
    for k, (month, end) in enumerate(zip(grid.months[grid.first :], grid.ends)):
        rows.append(
            MonthFigures(
                month, end,
                {line: float(np.median(f[:, k])) for line, f in p.flows.items()},
                _q(p.real_cash[:, k]), _q(p.real_worth[:, k]),
                float(np.median(p.worth[:, k])),
                float(np.median(p.worth[:, k] / (p.usd[:, k] * usd0))),
                float(np.median(p.worth[:, k] / (p.gold[:, k] * gram0))),
            )
        )
    below = float(np.mean(r.lowest < buffer))
    return Outcome(
        rows, p.start_cash, p.start_worth, _q(r.lowest), below, _q(p.real_worth[:, -1]),
        float(np.median(p.worth[:, -1] / (p.usd[:, -1] * usd0))),
        float(np.median(p.worth[:, -1] / (p.gold[:, -1] * gram0))), p.cash.shape[0],
    )


@dataclass
class ScenarioResult:
    setup: Setup
    events: tuple[Event, ...]
    outcome: Outcome
    baseline: Outcome | None
    """The same draws without the events."""
    central: Outcome
    """The central path of the markets and the expected flows: no surprise at all."""
    buffer: float
    usd: float
    """The lira price of a dollar on the origin."""
    gram: float
    """The lira price of a gram of gold on the origin."""
    notes: list[Note] = field(default_factory=list)


def _prices_on(hist: History, origin: date) -> tuple[float, float]:
    usd = hist.price("USD", origin)
    gram = hist.price("XAU_G", origin)
    return float(usd) if usd else math.nan, float(gram) if gram else math.nan


def scenario(
    session: Session,
    origin: date,
    months: int = MONTHS,
    events: Sequence[Event] = (),
    *,
    draws: int = DRAWS,
    buffer: float = 0.0,
    seed: int = sc.SEED,
    hist: History | None = None,
) -> ScenarioResult:
    """Monte Carlo of the household over ``months`` whole months after the origin's, with ``events`` and without."""
    hist = hist or read_history(session)
    setup = prepare(session, origin, months, hist=hist)
    usd, gram = _prices_on(hist, origin)
    applied = apply(setup, events)
    out = summarize(setup, run_draws(setup, applied, draws, seed), buffer, usd, gram)
    base = None
    if events:
        base = summarize(setup, run_draws(setup, apply(setup, ()), draws, seed), buffer, usd, gram)
    zero = np.zeros((1, len(setup.grid.months), 5))
    central = summarize(setup, run_expected(setup, applied, zero), buffer, usd, gram)
    return ScenarioResult(setup, tuple(events), out, base, central, buffer, usd, gram, list(setup.notes))


# --------------------------------------------------------------------------- past crises


@dataclass(frozen=True)
class Episode:
    key: str
    first: date
    """Its first month."""
    known: int
    """How many of its months the history has: those after them are the central path."""
    months: list[MonthFigures]
    lowest: float
    lowest_day: date
    end_worth: float
    dollar: float
    """How much more a dollar cost at its end than at its start, in lira."""
    prices: float
    """How much prices rose over it."""


@dataclass
class StressResult:
    setup: Setup
    central: Episode
    episodes: list[Episode]
    starts: list[date]
    """The first months of every past period of the horizon's length."""
    every_worth: np.ndarray
    """(periods,): the net worth at the horizon, in the origin's prices, after each."""
    every_lowest: np.ndarray
    usd: float
    gram: float
    notes: list[Note] = field(default_factory=list)


def _placed(setup: Setup, surprises: np.ndarray) -> np.ndarray:
    """Surprises of whole months placed from the first whole month after the origin's: (rows, months of the grid, 5)."""
    grid = setup.grid
    out = np.zeros((surprises.shape[0], len(grid.months), 5))
    k = min(surprises.shape[1], len(grid.months) - grid.first - 1)
    out[:, grid.first + 1 : grid.first + 1 + k] = surprises[:, :k]
    return out


def _episode(setup: Setup, r: Run, row: int, key: str, first: date, known: int, usd0: float, gram0: float) -> Episode:
    p = r.projection
    grid = setup.grid
    months = []
    for k, (month, end) in enumerate(zip(grid.months[grid.first :], grid.ends)):
        months.append(
            MonthFigures(
                month, end, {line: float(f[row, k]) for line, f in p.flows.items()},
                {0.5: float(p.real_cash[row, k])}, {0.5: float(p.real_worth[row, k])}, float(p.worth[row, k]),
                float(p.worth[row, k] / (p.usd[row, k] * usd0)), float(p.worth[row, k] / (p.gold[row, k] * gram0)),
            )
        )
    return Episode(
        key, first, known, months, float(r.lowest[row]), setup.origin + timedelta(days=int(r.lowest_day[row])),
        float(p.real_worth[row, -1]), float(p.usd[row, -1] - 1.0), float(p.prices[row, -1] - 1.0),
    )


def stress(
    session: Session,
    origin: date,
    months: int = MONTHS,
    events: Sequence[Event] = (),
    *,
    hist: History | None = None,
) -> StressResult:
    """The household's expected flows through every past crisis of :data:`EPISODES`, each as if it began in the first
    whole month after the origin's, and through every past period of the same length."""
    hist = hist or read_history(session)
    setup = prepare(session, origin, months, hist=hist)
    usd, gram = _prices_on(hist, origin)
    applied = apply(setup, events)
    history = setup.history
    rows, names = [np.zeros((1, months, 5))], [("central", setup.grid.months[setup.grid.first], months)]
    for first, key in EPISODES:
        if first not in history.months or history.index(first) < sc.TREND:
            continue
        surprises, known = sc.replay(history, first, months)
        rows.append(surprises)
        names.append((key, first, known))
    r = run_expected(setup, applied, _placed(setup, np.concatenate(rows)))
    episodes = [_episode(setup, r, i, key, first, known, usd, gram) for i, (key, first, known) in enumerate(names)]
    starts, every = sc.every_start(history, months)
    if len(starts):
        e = run_expected(setup, applied, _placed(setup, every))
        worth, lowest = e.projection.real_worth[:, -1], e.lowest
    else:
        worth, lowest = np.zeros(0), np.zeros(0)
    return StressResult(setup, episodes[0], episodes[1:], starts, worth, lowest, usd, gram, list(setup.notes))


# --------------------------------------------------------------------------- what matters most


@dataclass
class SensitivityResult:
    setup: Setup
    indices: dict[str, sc.Indices]
    """Outcome → its indices."""
    ranges: dict[str, tuple[float, float]]
    """Factor → what its lowest and highest values mean, a year or as a factor."""
    samples: int
    notes: list[Note] = field(default_factory=list)

    @property
    def runs(self) -> int:
        return self.samples * (len(FACTORS) + 2)

    def steady(self, outcome: str) -> bool:
        """Whether an outcome hardly moves with the assumptions: its spread is under :data:`STEADY` of the net worth on
        the origin (or of itself, when that is larger), and the shares of so little are noise."""
        ix = self.indices[outcome]
        return ix.std < STEADY * max(abs(ix.mean), abs(self.setup.household.worth), 1.0)


def window_means(history: sc.MarketHistory, months: int) -> np.ndarray:
    """(periods, 5): the mean monthly surprise of every past period of ``months`` months (fewer if the history is
    short)."""
    length = min(months, max(len(history) - sc.TREND - 12, 1))
    _, every = sc.every_start(history, length)
    return every.mean(axis=1)


def sensitivity(
    session: Session,
    origin: date,
    months: int = MONTHS,
    events: Sequence[Event] = (),
    *,
    samples: int = sc.SAMPLES,
    seed: int = sc.SEED,
    hist: History | None = None,
) -> SensitivityResult:
    """Sobol indices of the net worth at the horizon and of the lowest cash on the way for six uncertain assumptions,
    each drawn on its own: how fast prices rise, how much more the dollar and the euro cost beyond that, gold in
    dollars, the policy rate (each a constant surprise a month, as large as those of past periods of the same
    length), how generous the raises are and how much is spent with no schedule.

    The lira is taken beyond prices because the indices need inputs that are independent of each other: over past
    periods of two years the mean surprises of prices and of the dollar went together (a correlation of about a
    half), those of prices and of the dollar beyond them did not (about zero)."""
    hist = hist or read_history(session)
    setup = prepare(session, origin, months, hist=hist)
    applied = apply(setup, events)
    means = window_means(setup.history, months)
    spread = fc.spending_spread(applied.plan, seed=seed)
    grid_months = len(setup.grid.months)

    def model(u: np.ndarray) -> np.ndarray:
        rows = u.shape[0]
        s = np.zeros((rows, grid_months, 5))
        cpi = fc.quantile_of(means[:, sc.CPI], u[:, 0])[:, None]
        s[:, :, sc.CPI] = cpi
        s[:, :, sc.USD] = cpi + fc.quantile_of(means[:, sc.USD] - means[:, sc.CPI], u[:, 1])[:, None]
        s[:, :, sc.EUR] = cpi + fc.quantile_of(means[:, sc.EUR] - means[:, sc.CPI], u[:, 1])[:, None]
        s[:, :, sc.GOLD] = fc.quantile_of(means[:, sc.GOLD], u[:, 2])[:, None]
        s[:, :, sc.RATE] = fc.quantile_of(means[:, sc.RATE], u[:, 3])[:, None]
        r = run_expected(setup, applied, s, raises=u[:, 4], spending=fc.quantile_of(spread, u[:, 5]))
        return np.stack([r.projection.real_worth[:, -1], r.lowest], axis=1)

    found = sc.sobol(model, FACTORS, samples, seed)
    lo, hi = (0.05, 0.95)

    def yearly(values: np.ndarray) -> tuple[float, float]:
        q = fc.quantile_of(values, np.array([lo, hi]))
        return float(np.expm1(12 * q[0])), float(np.expm1(12 * q[1]))

    q_rate = fc.quantile_of(means[:, sc.RATE], np.array([lo, hi])) * months
    q_spend = fc.quantile_of(spread, np.array([lo, hi]))
    ranges = {
        "inflation": yearly(means[:, sc.CPI]),
        "lira": yearly(means[:, sc.USD] - means[:, sc.CPI]),
        "gold": yearly(means[:, sc.GOLD]),
        "rate": (float(q_rate[0]), float(q_rate[1])),
        "raises": (lo, hi),
        "spending": (float(q_spend[0]) - 1.0, float(q_spend[1]) - 1.0),
    }
    return SensitivityResult(setup, dict(zip(OUTCOMES, found)), ranges, samples, list(setup.notes))
