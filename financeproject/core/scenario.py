"""Scenarios: the household's money month by month under paths of the markets, and what it depends on most.

The money is followed on calendar months. What the household earns and spends comes from the plan of the cash-flow
forecast (:mod:`core.forecast`); what its holdings are worth, and what lira deposits earn, from paths of five market
variables, month by month:

- the consumer price index (its change in the month),
- the lira against the dollar and against the euro (the change of what one costs),
- gold in dollars (the change of the ounce's price),
- the policy rate (its level), which lira deposits earn.

A path is the **central** one, what is expected when the months to come are like the last ones (:class:`Central`),
plus **surprises**. A surprise is what a month of the past did beyond what was to be expected then: for a change, the
change over the median of the twelve months before; for the rate, its change in the month, of which nothing is
expected. There are three ways to take them from the past:

- **Monte Carlo** (:func:`bootstrap`): blocks of twelve consecutive months, each starting anywhere in the past, laid
  one after another (the moving block bootstrap of Künsch, 1989). The months of a crisis come together, and so do the
  variables of a month: when the lira fell, prices rose after it;
- **a stress test** (:func:`replay`): the months of one past period, in their order, as if it began now;
- **every start** (:func:`every_start`): every past period of the same length, one after another, which is a
  history of what each start would have brought (Bengen, 1994, did this for withdrawals in retirement).

:func:`project` takes a household's holdings and flows along paths: lira cash takes the flows, deposits earn the rate,
dollars, euros and gold follow their paths, what keeps its value (a house, a fund) follows prices, loans fall as their
plans have it.

Which assumption matters most is measured with Sobol's indices (Sobol' 1993, 2001): the share of the variance of an
outcome that each uncertain input explains alone (first order) and with all it interacts with (total). They are
estimated from two independent samples of the inputs and the samples that mix them (:func:`sobol`; Saltelli et al.
2010 for the first order, Jansen 1999 for the total), with bootstrap ranges (Archer, Saltelli and Sobol 1997).
Methods and references: docs/METHOD.md.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from financeproject.core.dates import add_months, days_in_month, month_end, month_start

CPI, USD, EUR, GOLD, RATE = range(5)
VARIABLES = ("cpi", "usd", "eur", "gold", "rate")
CHANGES = 4
"""The first four variables are monthly log changes; the last is a level."""
BLOCK = 12
"""Months per block of the bootstrap: a year, so that the months of a crisis come together."""
TREND = 12
"""The months before a block whose median change is what was to be expected then."""
FOREIGN_INFLATION = 0.02
"""A year: how fast prices rise where the dollar and the euro are spent (the central banks' target). The lira keeps its
real value against them on the central path, and gold its value in dollars."""
SEED = 20261221
SAMPLES = 1024
"""Rows of each of the two samples of a Sobol analysis: with d inputs the model is run n (d + 2) times."""
BOOT = 200
"""Bootstrap samples for the ranges of the indices."""


# --------------------------------------------------------------------------- the history


@dataclass(frozen=True)
class MarketHistory:
    """The markets month by month, oldest first."""

    months: tuple[date, ...]
    """First days of consecutive months."""
    values: np.ndarray
    """(months, 5): the log change in the month of the CPI, of the lira price of a dollar and of a euro, and of the
    dollar price of an ounce of gold; the policy rate at the month's end, as a fraction a year."""

    def __len__(self) -> int:
        return len(self.months)

    @classmethod
    def of(
        cls,
        cpi: Mapping[date, float],
        usd: Mapping[date, float],
        eur: Mapping[date, float],
        gold: Mapping[date, float],
        rate: Callable[[date], float | None],
    ) -> MarketHistory:
        """From levels by month (the CPI of the month, the other prices at its end) and the rate on a day, in per cent:
        the longest run of consecutive months that has all of them, ending with the last such month."""
        def ok(m: date) -> bool:
            before = add_months(m, -1)
            return all(before in s and m in s for s in (cpi, usd, eur, gold)) and rate(month_end(m)) is not None

        candidates = sorted(set(cpi) & set(usd) & set(eur) & set(gold))
        run: list[date] = []
        for m in reversed(candidates):
            if run and add_months(m, 1) != run[-1]:
                break
            if ok(m):
                run.append(m)
            elif run:
                break
        run.reverse()
        if not run:
            return cls((), np.zeros((0, 5)))
        rows = []
        for m in run:
            before = add_months(m, -1)
            rows.append(
                [math.log(s[m] / s[before]) for s in (cpi, usd, eur, gold)] + [float(rate(month_end(m))) / 100.0]
            )
        return cls(tuple(run), np.array(rows))

    def until(self, month: date) -> MarketHistory:
        """The months before ``month``: what was known when it began."""
        k = sum(1 for m in self.months if m < month)
        return MarketHistory(self.months[:k], self.values[:k])

    def index(self, month: date) -> int:
        return self.months.index(month_start(month))


def block_surprises(history: MarketHistory, start: int, length: int) -> np.ndarray:
    """(length, 5): what the ``length`` months from ``start`` did beyond what the twelve before suggested: each change
    over their median, and the rate's change in the month."""
    if start < TREND or start + length > len(history):
        raise ValueError("The block needs twelve months before it and must end within the history.")
    x = history.values
    out = np.empty((length, 5))
    out[:, :CHANGES] = x[start : start + length, :CHANGES] - np.median(x[start - TREND : start, :CHANGES], axis=0)
    out[:, RATE] = np.diff(x[start - 1 : start + length, RATE])
    return out


def real_rates(history: MarketHistory) -> np.ndarray:
    """The policy rate of every month over the rise of prices in the twelve months to it (``0.05``: 5 % a year more
    than prices), from the twelfth month of the history on."""
    x = history.values
    if len(x) < TREND:
        return np.zeros(0)
    rise = np.exp(np.convolve(x[:, CPI], np.ones(TREND), "valid"))
    return (1.0 + x[TREND - 1 :, RATE]) / rise - 1.0


def starts(history: MarketHistory, length: int) -> range:
    """Where a period of ``length`` months can start: after twelve months to compare with, and ending in the history."""
    return range(TREND, max(TREND, len(history) - length + 1))


def bootstrap(
    history: MarketHistory, months: int, draws: int, rng: np.random.Generator, block: int = BLOCK
) -> np.ndarray:
    """(draws, months, 5) surprises: blocks of ``block`` consecutive past months, each from a start drawn at random."""
    possible = starts(history, block)
    if not len(possible):
        raise ValueError(f"The history is too short: it needs {TREND + block} months.")
    table = np.stack([block_surprises(history, s, block) for s in possible])
    count = -(-months // block)
    pick = rng.integers(0, len(possible), size=(draws, count))
    return table[pick].reshape(draws, count * block, 5)[:, :months]


def chain(surprises: np.ndarray, block: int = BLOCK) -> np.ndarray:
    """Blocks drawn one after another, each over the inflation its path has come to.

    In the past a block's surprises are measured against the median of the twelve months before it, so in a path the
    prices of a block rise by the median of the path's own twelve months before it (for the first block, the central
    path's) plus the block's surprises: an inflation that rose in one block goes on from there in the next, as it did
    in the past. The dollar and the euro move with that inflation, keeping their value in today's prices but for their
    own surprises; gold, in dollars, and the rate are left as they are."""
    out = np.array(surprises, dtype=float, copy=True)
    for first in range(block, out.shape[1], block):
        trend = np.median(out[:, max(first - TREND, 0) : first, CPI], axis=1)[:, None]
        for column in (CPI, USD, EUR):
            out[:, first : first + block, column] += trend
    return out


def every_start(history: MarketHistory, months: int) -> tuple[list[date], np.ndarray]:
    """The first month of every past period of ``months`` months, and its surprises: (periods, months, 5)."""
    possible = starts(history, months)
    if not len(possible):
        return [], np.zeros((0, months, 5))
    return [history.months[s] for s in possible], np.stack([block_surprises(history, s, months) for s in possible])


def replay(history: MarketHistory, first: date, months: int) -> tuple[np.ndarray, int]:
    """The surprises of the past period that began in month ``first``, (1, months, 5), and how many of its months the
    history has: those after its end are none (the central path)."""
    start = history.index(first)
    if start < TREND:
        raise ValueError(f"{first:%Y-%m} has fewer than {TREND} months before it to compare with.")
    known = min(months, len(history) - start)
    out = np.zeros((1, months, 5))
    out[0, :known] = block_surprises(history, start, known)
    return out, known


# --------------------------------------------------------------------------- paths


@dataclass(frozen=True)
class Central:
    """The path that has no surprises: the monthly log changes, and the rate (a fraction a year)."""

    cpi: float
    usd: float
    eur: float
    gold: float
    rate: float

    @classmethod
    def of(cls, inflation: float, rate: float, foreign: float = FOREIGN_INFLATION) -> Central:
        """Prices rise by ``inflation`` a month (a fraction); the dollar and the euro cost as much more as prices rise
        here beyond where they are spent, so the lira keeps its real value against them; gold keeps its value in
        dollars; the rate stays."""
        cpi = math.log1p(inflation)
        abroad = math.log1p(foreign) / 12.0
        return cls(cpi, cpi - abroad, cpi - abroad, abroad, rate)

    @property
    def changes(self) -> np.ndarray:
        return np.array([self.cpi, self.usd, self.eur, self.gold])


@dataclass(frozen=True)
class Grid:
    """The calendar months a projection runs on, from an origin.

    The first months are those whose CPI was not known on the origin (it is published early in the next month); the
    month of the origin is ``first``; balances are taken at the end of every month from it on."""

    origin: date
    months: tuple[date, ...]
    first: int
    """The index of the origin's month."""

    @classmethod
    def of(cls, origin: date, base: date | None, months: int) -> Grid:
        """``base``: the last month whose CPI is known (``None``: none is); ``months``: whole months after the
        origin's."""
        own = month_start(origin)
        if base is not None and base >= own:
            raise ValueError("The CPI of the origin's month is not known on the origin.")
        begin = add_months(base, 1) if base is not None else own
        count = (own.year - begin.year) * 12 + own.month - begin.month + months + 1
        return cls(origin, tuple(add_months(begin, k) for k in range(count)), (own.year - begin.year) * 12 + own.month - begin.month)

    @property
    def ends(self) -> list[date]:
        """The days a balance is taken: the end of the origin's month and of every month after it."""
        return [month_end(m) for m in self.months[self.first :]]

    @property
    def days(self) -> int:
        """Days from the origin to the last of them."""
        return (self.ends[-1] - self.origin).days

    def periods(self) -> list[tuple[int, int]]:
        """The days (1 = the day after the origin) each month's flows fall on: from ``first`` to ``last``, inclusive.
        The first may be empty when the origin is the last day of its month."""
        out, before = [], 0
        for end in self.ends:
            last = (end - self.origin).days
            out.append((before + 1, last))
            before = last
        return out

    def middles(self) -> np.ndarray:
        """Days from the origin to the middle of each month of the grid (negative before it)."""
        return np.array(
            [(m - self.origin).days + (days_in_month(m) - 1) / 2.0 for m in self.months], dtype=float
        )


@dataclass
class Paths:
    """Draws of the markets on a grid."""

    grid: Grid
    changes: np.ndarray
    """(draws, months, 4): the log changes of the CPI, of the dollar and the euro in lira, of gold in dollars. For the
    months before the origin's only the CPI counts: the prices on the origin are known."""
    rate: np.ndarray
    """(draws, months): the policy rate in each month, a fraction a year."""
    base_lead: float = 0.0
    """Days from the middle of the last month whose CPI is known to the origin."""

    @property
    def draws(self) -> int:
        return self.changes.shape[0]

    def level(self, days: np.ndarray | Sequence[float], rows: slice | None = None) -> np.ndarray:
        """The price level ``days`` after the origin relative to that of the last month whose CPI is known:
        (draws, len(days)), or of the draws ``rows`` only. Between the middles of two months it moves at a constant
        rate; before the first and after the last it goes on at the rate of the nearest."""
        days = np.asarray(days, dtype=float)
        changes = self.changes[:, :, CPI] if rows is None else self.changes[rows, :, CPI]
        middles = np.concatenate([[-self.base_lead], self.grid.middles()])
        logs = np.concatenate([np.zeros((changes.shape[0], 1)), np.cumsum(changes, axis=1)], axis=1)
        k = np.clip(np.searchsorted(middles, days, side="right") - 1, 0, len(middles) - 2)
        left, right = middles[k], middles[k + 1]
        share = (days - left) / (right - left)
        return np.exp(logs[:, k] + share * (logs[:, k + 1] - logs[:, k]))

    def _ratios(self, column: int, rows: slice | None = None) -> np.ndarray:
        """(draws, months from the origin's): the price at each month's end over the price on the origin."""
        g = self.grid
        steps = (self.changes if rows is None else self.changes[rows])[:, g.first :, column].copy()
        share = (g.ends[0] - g.origin).days / days_in_month(g.months[g.first])
        steps[:, 0] *= share
        return np.exp(np.cumsum(steps, axis=1))

    def fx(self, unit: str, rows: slice | None = None) -> np.ndarray:
        """The lira price of a dollar or a euro at each month's end over that on the origin: (draws, months)."""
        return self._ratios(USD if unit == "USD" else EUR, rows)

    def gold(self) -> np.ndarray:
        """The lira price of gold at each month's end over that on the origin: its dollar price times the dollar's."""
        return self._ratios(GOLD) * self._ratios(USD)

    def deposits(self) -> np.ndarray:
        """What a lira deposited on the origin has grown to by each month's end at the rate of each month (interest
        counted daily on 365 days and added): (draws, months)."""
        g = self.grid
        days = np.array([last - first + 1 for first, last in g.periods()], dtype=float)
        return np.cumprod((1.0 + self.rate[:, g.first :] / 365.0) ** days, axis=1)

    def prices(self) -> np.ndarray:
        """The price level at each month's end over that on the origin: (draws, months)."""
        ends = np.array([(e - self.grid.origin).days for e in self.grid.ends], dtype=float)
        return self.level(ends) / self.level(np.zeros(1))


def make_paths(
    grid: Grid,
    central: Central,
    surprises: np.ndarray,
    base_lead: float = 0.0,
    shocks: np.ndarray | None = None,
    bounds: tuple[float, float] | None = None,
    past: Sequence[float] = (),
) -> Paths:
    """The central path plus ``surprises`` (draws, months of the grid, 5) and ``shocks`` (the same, added once, for
    what a scenario says will happen). Surprises of the markets before the origin's month are dropped: their prices
    are known.

    The rate goes on from where it is, never below zero; with ``bounds`` (the lowest and the highest :func:`real_rates`
    of the past) it also stays within them over the rise of prices in the twelve months to each month, along the path
    itself: ``past`` holds the monthly changes of the CPI before the grid (the last eleven known). The bounds widen to
    take in the path without surprises, so that what a scenario says is never cut."""
    s = np.array(surprises, dtype=float, copy=True)
    if shocks is not None:
        s = s + shocks
    s[:, : grid.first, CHANGES:] = 0.0
    s[:, : grid.first, USD:CHANGES] = 0.0
    changes = central.changes + s[:, :, :CHANGES]
    draws, months = s.shape[:2]
    rate = np.empty((draws, months))
    if bounds is None:
        level = np.full(draws, central.rate)
        for k in range(months):
            level = np.maximum(level + s[:, k, RATE], 0.0)  # a rate does not go below zero, and goes on from there
            rate[:, k] = level
        return Paths(grid, changes, rate, base_lead)
    before = np.asarray(past, dtype=float)[-(TREND - 1) :] if len(past) else np.zeros(0)
    before = np.concatenate([np.full(TREND - 1 - len(before), central.cpi), before])

    def rises(cpi: np.ndarray) -> np.ndarray:
        """(rows, months): the rise of prices in the twelve months to each month of the grid."""
        logs = np.concatenate([np.broadcast_to(before, (cpi.shape[0], TREND - 1)), cpi], axis=1)
        total = np.concatenate([np.zeros((cpi.shape[0], 1)), np.cumsum(logs, axis=1)], axis=1)
        return np.exp(total[:, TREND:] - total[:, :months])

    # the path without surprises: what is expected and what the scenario says
    steps = np.zeros(months) if shocks is None else np.array(shocks[0, :, RATE], dtype=float)
    steps[: grid.first] = 0.0
    plain = np.maximum(central.rate + np.cumsum(steps), 0.0)
    real = (1.0 + plain[grid.first :]) / rises(np.full((1, months), central.cpi))[0, grid.first :] - 1.0
    low, high = min(bounds[0], float(real.min())), max(bounds[1], float(real.max()))
    rise = rises(changes[:, :, CPI])
    floor = np.maximum((1.0 + low) * rise - 1.0, 0.0)
    ceiling = np.maximum((1.0 + high) * rise - 1.0, floor)
    level = np.full(draws, central.rate)
    for k in range(months):
        level = level + s[:, k, RATE]
        if k >= grid.first:  # the rate of the months before is known
            level = np.clip(level, floor[:, k], ceiling[:, k])
        level = np.maximum(level, 0.0)
        rate[:, k] = level
    return Paths(grid, changes, rate, base_lead)


# --------------------------------------------------------------------------- the household along a path


@dataclass(frozen=True)
class Holding:
    """What an account holds on the origin, in lira at the origin's prices (negative for what is owed)."""

    value: float
    moves: str
    """How its value moves: ``lira`` (stays), ``rate`` (earns the policy rate), ``USD``, ``EUR`` (follow them),
    ``gold``, ``real`` (keeps its value in today's prices)."""
    liquid: bool = False
    """Usable the same day: it counts as cash."""
    label: str = ""
    ready: bool = False
    """Within reach in days (liquidity tier 0 or 1, or the debt of a card or an overdraft): it counts toward savings
    with the cash."""


@dataclass(frozen=True)
class LoanPath:
    """A loan: what is left of its principal at the end of every month of the grid from the origin's, in its unit."""

    label: str
    owed: float
    """The principal left on the origin, in its unit."""
    left: tuple[float, ...]
    unit: str = "TRY"
    rate_on_origin: float = 1.0
    """The lira price of its unit on the origin."""


@dataclass(frozen=True)
class Household:
    """The household on the origin: its holdings and its debts."""

    cash: float
    """Lira usable the same day: what the flows go in and out of."""
    holdings: tuple[Holding, ...] = ()
    loans: tuple[LoanPath, ...] = ()

    @property
    def savings(self) -> float:
        """The cash and the holdings within reach in days on the origin."""
        return self.cash + sum(h.value for h in self.holdings if h.liquid or h.ready)

    @property
    def worth(self) -> float:
        """Net worth on the origin."""
        owed = sum(loan.owed * loan.rate_on_origin for loan in self.loans)
        return self.cash + sum(h.value for h in self.holdings) - owed


@dataclass
class Projection:
    """The household at the end of every month from the origin's: (draws, months) each, in lira of each month's end."""

    grid: Grid
    cash: np.ndarray
    worth: np.ndarray
    prices: np.ndarray
    """The price level over that on the origin: divide by it for today's prices."""
    usd: np.ndarray
    """The lira price of a dollar over that on the origin."""
    gold: np.ndarray
    flows: dict[str, np.ndarray] = field(default_factory=dict)
    """Line → what flowed in each month: (draws, months)."""
    start_cash: float = 0.0
    start_worth: float = 0.0
    savings: np.ndarray | None = None
    """The cash, the holdings within reach in days and what was invested: what goals count."""
    start_savings: float = 0.0

    @property
    def real_worth(self) -> np.ndarray:
        return self.worth / self.prices

    @property
    def real_cash(self) -> np.ndarray:
        return self.cash / self.prices

    @property
    def real_savings(self) -> np.ndarray:
        return (self.cash if self.savings is None else self.savings) / self.prices


def project(
    household: Household,
    paths: Paths,
    flows: Mapping[str, np.ndarray],
    investing: np.ndarray | None = None,
) -> Projection:
    """The household along ``paths``.

    ``flows``: line → what flowed into lira cash in each month (draws or 1, months from the origin's), + in and − out,
    the scenario's own included. ``investing``: what went from cash into other holdings (positive), which then keeps
    its value in today's prices. A loan's debt is what its plan leaves of it."""
    g = paths.grid
    n, months = paths.draws, len(g.ends)
    total = np.zeros((n, months))
    for f in flows.values():
        total = total + f
    cash_lira = household.cash + np.cumsum(total, axis=1)
    prices = paths.prices()
    usd = paths.fx("USD")
    moves = {
        "lira": np.ones((n, months)),
        "rate": paths.deposits(),
        "USD": usd,
        "EUR": paths.fx("EUR"),
        "gold": paths.gold(),
        "real": prices,
    }
    cash = cash_lira.copy()
    worth = cash_lira.copy()
    savings = cash_lira.copy()
    for h in household.holdings:
        value = h.value * moves[h.moves]
        worth = worth + value
        if h.liquid:
            cash = cash + value
        if h.liquid or h.ready:
            savings = savings + value
    if investing is not None:
        # every month's purchases keep their value in today's prices from that month on
        bought = prices * np.cumsum(investing / prices, axis=1)
        worth = worth + bought
        savings = savings + bought
    for loan in household.loans:
        left = np.broadcast_to(np.array(loan.left, dtype=float), (n, months)) * loan.rate_on_origin
        if loan.unit in ("USD", "EUR"):
            left = left * moves[loan.unit]
        worth = worth - left
    return Projection(
        g, cash, worth, prices, usd, moves["gold"], {k: np.broadcast_to(v, (n, months)) for k, v in flows.items()},
        household.cash + sum(h.value for h in household.holdings if h.liquid), household.worth, savings,
        household.savings,
    )


# --------------------------------------------------------------------------- what matters most


@dataclass(frozen=True)
class Indices:
    """Sobol indices of one outcome: the share of its variance each input explains."""

    names: tuple[str, ...]
    first: np.ndarray
    """Alone: how much the variance would shrink on average if the input were known."""
    total: np.ndarray
    """With all it interacts with: how much would be left if all the others were known."""
    first_range: np.ndarray
    """(inputs, 2): the bootstrap range of each first-order index."""
    total_range: np.ndarray
    mean: float
    std: float
    n: int


BITS = 30
SOBOL_DIRECTIONS = (
    (1, 0, (1,)), (2, 1, (1, 3)), (3, 1, (1, 3, 1)), (3, 2, (1, 1, 1)), (4, 1, (1, 1, 3, 3)), (4, 4, (1, 3, 5, 13)),
    (5, 2, (1, 1, 5, 5, 17)), (5, 4, (1, 1, 5, 5, 5)), (5, 7, (1, 1, 7, 11, 19)), (5, 11, (1, 1, 5, 1, 1)),
    (5, 13, (1, 1, 1, 3, 11)), (5, 14, (1, 3, 5, 5, 31)),
)
"""For the dimensions after the first of a Sobol sequence: the degree s of a primitive polynomial over GF(2), its
coefficients between the first and the last (as the bits of a number), and the first s direction numbers (Joe and Kuo
2008)."""


def _directions(d: int) -> np.ndarray:
    v = np.zeros((d, BITS), dtype=np.int64)
    v[0] = [1 << (BITS - 1 - k) for k in range(BITS)]
    for j in range(1, d):
        s, a, m = SOBOL_DIRECTIONS[j - 1]
        row = [0] * BITS
        for k in range(s):
            row[k] = m[k] << (BITS - 1 - k)
        for k in range(s, BITS):
            x = row[k - s] ^ (row[k - s] >> s)
            for i in range(1, s):
                if (a >> (s - 1 - i)) & 1:
                    x ^= row[k - i]
            row[k] = x
        v[j] = row
    return v


def sobol_points(n: int, d: int, rng: np.random.Generator | None = None) -> np.ndarray:
    """The first ``n`` points of a Sobol sequence in ``d`` dimensions (at most 13), in Gray-code order (Antonov and
    Saleev 1979), each coordinate shifted by a random string of bits when ``rng`` is given (a digital shift keeps how
    evenly they are spread): (n, d) in [0, 1)."""
    if d > len(SOBOL_DIRECTIONS) + 1:
        raise ValueError(f"A Sobol sequence here has at most {len(SOBOL_DIRECTIONS) + 1} dimensions.")
    v = _directions(d)
    shift = rng.integers(0, 1 << BITS, size=d) if rng is not None else np.zeros(d, dtype=np.int64)
    out = np.empty((n, d))
    x = np.zeros(d, dtype=np.int64)
    for i in range(n):
        out[i] = (x ^ shift) / float(1 << BITS)
        x ^= v[:, (~i & (i + 1)).bit_length() - 1]
    return out


def saltelli(n: int, d: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Two independent samples A and B of ``n`` rows of ``d`` uniform inputs, and the d samples that take column i
    from B and the rest from A: (n, d), (n, d), (d, n, d).

    A and B are the two halves of a quasi-random Sobol sequence of 2d dimensions, as Saltelli (2002) proposes: spread
    more evenly than random points, with a thousand rows they give the first-order indices about twice as closely and
    the total ones ten to twenty times, and the more so with more. With more than six inputs they are random."""
    if 2 * d <= len(SOBOL_DIRECTIONS) + 1:
        both = sobol_points(n, 2 * d, rng)
        a, b = both[:, :d], both[:, d:]
    else:
        a, b = rng.random((n, d)), rng.random((n, d))
    ab = np.repeat(a[None, :, :], d, axis=0)
    for i in range(d):
        ab[i, :, i] = b[:, i]
    return a, b, ab


def indices(
    names: Sequence[str],
    fa: np.ndarray,
    fb: np.ndarray,
    fab: np.ndarray,
    rng: np.random.Generator,
    boot: int = BOOT,
    level: float = 0.9,
) -> Indices:
    """The indices from the outcomes on A, B and the mixed samples (``fab``: (d, n)).

    First order (Saltelli et al. 2010, their estimator b): V_i = mean(f(B) (f(A_B^i) − f(A))). Total (Jansen 1999):
    V_Ti = mean((f(A) − f(A_B^i))²) / 2. Both are divided by the variance of all of f(A) and f(B). The outcomes are
    taken from their mean first: the first estimator is not shifted by it, but its noise grows with it. An outcome
    that does not vary has no shares: all are zero."""
    fa, fb, fab = np.asarray(fa, float), np.asarray(fb, float), np.asarray(fab, float)
    n = len(fa)
    centre = float(np.mean(np.concatenate([fa, fb])))
    fa, fb, fab = fa - centre, fb - centre, fab - centre

    def estimate(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        a, b, m = fa[rows], fb[rows], fab[:, rows]
        var = np.var(np.concatenate([a, b]), ddof=1)
        if not var > 1e-12 * max(1.0, centre**2):
            return np.zeros(len(names)), np.zeros(len(names))
        first = np.mean(b * (m - a), axis=1) / var
        total = 0.5 * np.mean((a - m) ** 2, axis=1) / var
        return first, total

    first, total = estimate(np.arange(n))
    samples = [estimate(rng.integers(0, n, size=n)) for _ in range(boot)]
    f_boot = np.array([s[0] for s in samples])
    t_boot = np.array([s[1] for s in samples])
    q = ((1 - level) / 2, 1 - (1 - level) / 2)
    both = np.concatenate([fa, fb])
    return Indices(
        tuple(names), first, total, np.quantile(f_boot, q, axis=0).T, np.quantile(t_boot, q, axis=0).T,
        centre, float(np.std(both, ddof=1)), n,
    )


def sobol(
    model: Callable[[np.ndarray], np.ndarray],
    names: Sequence[str],
    n: int = SAMPLES,
    seed: int = SEED,
    boot: int = BOOT,
) -> list[Indices]:
    """Sobol indices of the outcomes of ``model``, which takes rows of inputs in [0, 1) and returns, for every row,
    one or more outcomes: (rows,) or (rows, outcomes). Each input is independent of the others and maps its uniform
    to its own distribution inside the model. ``n`` is best a power of two. The bootstrap ranges treat the rows as
    random: for quasi-random ones they are wider than the error is, a safe bound."""
    rng = np.random.default_rng(seed)
    d = len(names)
    a, b, ab = saltelli(n, d, rng)
    out = np.asarray(model(np.concatenate([a, b, ab.reshape(d * n, d)])), dtype=float)
    if out.ndim == 1:
        out = out[:, None]
    fa, fb, fab = out[:n], out[n : 2 * n], out[2 * n :].reshape(d, n, -1)
    return [indices(names, fa[:, k], fb[:, k], fab[:, :, k], rng, boot) for k in range(out.shape[1])]
