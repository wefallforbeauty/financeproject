"""Cash-flow forecasting: the mathematics that needs no ledger.

The question is "how much money will the cash accounts hold on each of the next days?", answered not by one
number but by a range that says how sure the figure is. The cash held on a day is what is held now plus
everything that flows in and out until then, and the flows are of three kinds:

- **scheduled flows** (:class:`Stream`): a salary, a rent, a bill, a loan installment. They fall on a known day
  of the month, nearly: the day is moved by an offset drawn from the offsets seen before (0 for an exact date).
  The amounts are known (:class:`Exact`), or stay the same but for a step now and then (:class:`Fixed`: a rent, a
  salary between two raises), or differ every time (:class:`Varying`: a bill), in which case each is drawn around
  the ones before it, those drawn already included, so that what is further away is less certain;
- **card bills** (:class:`CardBill`): spending on a card leaves cash only when the card is paid. One bill is
  what was bought in the statement period, part of which is known already and part still to be bought, and the
  installments billed with it, of purchases made already and of purchases still to be made. What is still to be
  bought is drawn from the card's own spending;
- **everything else** (:class:`Pool`): groceries paid in cash, irregular transfers, windfalls. They have no
  schedule. The totals of the past weeks are drawn again with replacement, in blocks of consecutive weeks
  (the circular block bootstrap of Politis and Romano, 1992, which keeps what follows what), so that a future
  week looks like a past one. What a week costs on average is not known exactly either: the past is drawn once
  more, whole, to see how far its mean could have been from the one it had.

:func:`simulate` draws the future many times, all pools and card purchases from the same weeks of the past so
that they stay related, and the balance paths it returns are the forecast: their quantiles are the prediction
intervals. Amounts that follow prices are multiplied by the price level of the day: each month's inflation is
drawn from the monthly rates seen lately, so that what prices will do is as uncertain as it was
(:func:`price_levels`). Whether the intervals can be trusted is a question for a backtest: :func:`coverage` and
:func:`interval_score` score forecasts against what happened (Gneiting and Raftery 2007), and
:func:`empirical_paths` is the forecast with no structure at all, to compare with.

:func:`fit_statement` finds, from a card's past payments and purchases, the day of the month its statement
closes; :func:`cycles` lays out the statements and payments to come. Methods and references: docs/METHOD.md.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from statistics import median
from typing import NamedTuple, Protocol

import numpy as np

from financeproject.core.dates import (
    add_months,
    month_start,
    nearest_on_day,
    on_day,
    usual_day,
)
from financeproject.core.recurring import Step

WEEK = 7
DAYS_IN_MONTH = 30.4375
LEVELS = (0.025, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.975)
"""The quantile levels of the balance paths that are kept: the central 50, 80, 90 and 95 % intervals."""
SEED = 20260619
CARD_LINE = "cards"
MAX_PAYMENTS = 12
"""The most payments of a card that a statement day is fitted to."""
MIN_PAYMENTS = 4
"""The fewest: with three statements to compare several days of the month tie too easily."""
SEASON_MONTHS = 12
"""How many past months a bill's seasonality is judged on."""
SEASON_MIN = 6
"""The fewest past months that have the same month a year before them."""
RATIO_SCALE = 0.2
"""The least robust standard deviation, of the logarithms of a bill's ratios, from which a ratio counts as far."""
LEVEL_GAIN = 0.8
"""How much smaller than the median of three's the error of "the last amount" must be for it to be the usual one."""
SEASON_GAIN = 0.7
"""How much smaller than the other's the error of "the same as a year before" must be to be believed."""
YEAR = 365.25
RAISE_AGAIN = (3.0, 4.0)
"""A guess to start from: of four payments a year after one that came with a raise, three come with one again."""
RAISE_ELSE = (0.5, YEAR / 2)
"""And of the others, one every year (half a raise in half a year, in days)."""
RAISE_SPREAD = (0.85, 1.0, 1.15)
"""What a raise is, over the rise of prices since the one before: drawn along with what the past ones were."""


# --------------------------------------------------------------------------- prices


def growth(days: np.ndarray | Sequence[float] | float, monthly_rate: float) -> np.ndarray:
    """The price level ``days`` after the origin relative to the origin, at a constant monthly rate of inflation."""
    return (1.0 + monthly_rate) ** (np.asarray(days, dtype=float) / DAYS_IN_MONTH)


def price_levels(
    rates: Sequence[float], days: int, draws: int, rng: np.random.Generator, lead: float = 0.0
) -> np.ndarray:
    """The price level on each of the next ``days`` days relative to the level that amounts are expressed in,
    ``draws`` times: (draws, days).

    That level is ``lead`` days before the origin (the last month the CPI is known for, say). Every month from
    there has the inflation of a month drawn from ``rates``, the monthly rates seen lately, and prices move at a
    constant rate within it. One rate means no draw and a smooth path, :func:`growth`."""
    rates = np.asarray(rates, dtype=float)
    position = (np.arange(1, days + 1) + lead) / DAYS_IN_MONTH
    if len(rates) == 1:
        return np.broadcast_to((1.0 + rates[0]) ** position, (draws, days))
    month = np.floor(position).astype(int)
    steps = np.log1p(rates[rng.integers(0, len(rates), size=(draws, int(month[-1]) + 1))])
    before = np.concatenate([np.zeros((draws, 1)), np.cumsum(steps, axis=1)], axis=1)
    return np.exp(before[:, month] + (position - month) * steps[:, month])


# --------------------------------------------------------------------------- the weeks of the past


def week_sums(items: Iterable[tuple[date, float]], origin: date, weeks: int) -> np.ndarray:
    """Totals of the ``weeks`` weeks that end on ``origin``, oldest first: the last one covers the 7 days up
    to and including the origin, the one before it the 7 days before those, and so on."""
    out = np.zeros(weeks)
    for on, amount in items:
        back = (origin - on).days
        if 0 <= back < WEEK * weeks:
            out[weeks - 1 - back // WEEK] += amount
    return out


def block_length(n: int) -> int:
    """Weeks per block of the bootstrap: four (a month, the household's own cycle), fewer for a short past."""
    return max(1, min(4, n // 3))


def block_indices(n: int, length: int, block: int, draws: int, rng: np.random.Generator) -> np.ndarray:
    """``draws`` rows of ``length`` indices into ``range(n)``: blocks of ``block`` consecutive ones, each starting
    anywhere and wrapping round at the end (the circular block bootstrap)."""
    block = max(1, min(block, n))
    blocks = -(-length // block)
    starts = rng.integers(0, n, size=(draws, blocks))
    index = (starts[:, :, None] + np.arange(block)) % n
    return index.reshape(draws, blocks * block)[:, :length]


def amount_ratios(amounts: Sequence[float], robust: bool = False, base: int = 3) -> tuple[float, ...]:
    """How each amount compared with the median of the up to ``base`` before it (the first has none).

    With ``robust`` the ratios are made fit to be drawn from again. A bill that steps up when the heating starts
    has two ratios of five or more (the median of three takes two months to catch up) and the rest near one:
    drawing from those would send one future bill in three up by the whole step once more. The ratios that lie
    further than three robust standard deviations from their median (:data:`RATIO_SCALE`, at least) are a level
    shift or a one-off, not noise, and are left out; what is left is divided by its median, so that a climb
    through the autumn is not drawn as a ratio either, and what is drawn is how far the amounts lie from their
    usual. Being measured from their own middle, n ratios look closer together than they are: they are spread out
    again by the square root of n / (n − 1), on the logarithms."""
    out = []
    for i in range(1, len(amounts)):
        usual = float(np.median(amounts[max(0, i - base) : i]))
        if usual > 0 and amounts[i] > 0:
            out.append(float(amounts[i]) / usual)
    if robust and out:
        logs = np.log(out)
        middle = float(np.median(logs))
        scale = max(1.4826 * float(np.median(np.abs(logs - middle))), RATIO_SCALE)
        kept = logs[np.abs(logs - middle) <= 3 * scale]
        wider = math.sqrt(len(kept) / (len(kept) - 1)) if len(kept) > 1 else 1.0
        out = [float(r) for r in np.exp((kept - np.median(kept)) * wider)]
    return tuple(out)


def level_base(amounts: Sequence[float]) -> int:
    """How many of the last amounts make the usual one: 1 (the last) or 3 (their median).

    A bill that moves in steps is better told by the last amount, which has caught up with the step when the
    median of three has not: the last is taken when, over the amounts so far, it would have been nearer to the next
    by a fifth than the median of three (:data:`LEVEL_GAIN`; it takes three comparisons to tell, until then 3)."""

    def miss(base: int) -> float:
        errors = []
        for i in range(1, len(amounts)):
            usual = median(amounts[max(0, i - base) : i])
            if usual > 0 and amounts[i] > 0:
                errors.append(abs(math.log(amounts[i] / usual)))
        return math.fsum(errors) / len(errors) if len(errors) >= 3 else math.inf

    return 1 if miss(1) < LEVEL_GAIN * miss(3) else 3


def seasonal_ratios(by_month: Mapping[tuple[int, int], float]) -> tuple[float, ...] | None:
    """Whether a monthly bill is better forecast as what it was a year before than as what it usually is.

    ``by_month`` has the amount of each month, keyed by (year, month), all in the same prices. For the last up
    to twelve months that have the same month a year before them, the error of "the same as a year before" is
    compared with that of "the median of the three months before" (mean absolute error of the logarithm, so
    that a bill twice as big and a bill half as big count the same). A heating bill is the case: the usual
    amount of the autumn is no guide to the winter. The year before wins only when it is clearly better
    (:data:`SEASON_GAIN`), which a bill without a season never manages; its ratios are then returned, and
    ``None`` otherwise, or when fewer than :data:`SEASON_MIN` months can be compared."""
    months = sorted(by_month)
    pairs = []
    for k, (year, month) in enumerate(months):
        amount, before = by_month[(year, month)], by_month.get((year - 1, month))
        recent = [by_month[m] for m in months[max(0, k - 3) : k]]
        if before and before > 0 and amount > 0 and recent and min(recent) > 0:
            pairs.append((amount, before, float(np.median(recent))))
    pairs = pairs[-SEASON_MONTHS:]
    if len(pairs) < SEASON_MIN:
        return None
    level = np.mean([abs(math.log(a / base)) for a, _, base in pairs])
    season = np.mean([abs(math.log(a / before)) for a, before, _ in pairs])
    return tuple(a / before for a, before, _ in pairs) if season < SEASON_GAIN * level else None


# --------------------------------------------------------------------------- the calendar


def offsets_from(dates: Sequence[date], day: int) -> tuple[int, ...]:
    """How many days each date was from the nearest day ``day`` of a month (early: negative)."""
    return tuple((d - nearest_on_day(day, d)).days for d in dates)


# --------------------------------------------------------------------------- the size of a payment


def quantile_of(values: Sequence[float] | np.ndarray, u: np.ndarray | float) -> np.ndarray:
    """The ``u`` quantiles of a sample (``u`` in [0, 1]): its inverse distribution, read between the sorted values."""
    v = np.sort(np.asarray(values, dtype=float))
    if len(v) == 1:
        return np.full(np.shape(u), v[0])
    return np.interp(np.asarray(u, dtype=float) * (len(v) - 1), np.arange(len(v)), v)


_quantile = quantile_of


class Amounts(Protocol):
    """The sizes of the payments of one stream, one after another (positive, in the money of their day)."""

    def expected(self, rises: Sequence[float]) -> list[float]:
        """What each is most likely to be; ``rises`` has the price level expected on the day of each."""
        ...

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """What each is in every draw: (draws, payments), as ``levels`` is, the price level drawn for its day."""
        ...

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        """What each is most likely to be for every row of price levels (rows, payments); ``u``: how generous a raise
        is, as a quantile of the past ones, per row."""
        ...


@dataclass(frozen=True)
class Exact:
    """Amounts that are certain: the installments of a loan."""

    amounts: tuple[float, ...]

    def expected(self, rises: Sequence[float]) -> list[float]:
        return list(self.amounts)

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        return np.broadcast_to(np.array(self.amounts), levels.shape)

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        return np.broadcast_to(np.array(self.amounts, dtype=float), levels.shape)


@dataclass(frozen=True)
class Fixed:
    """An amount that stays the same but for a raise now and then: a rent, a subscription, a salary.

    Between raises it does not follow prices; a raise makes up for them. It brings the amount up by what prices have
    risen since the last one, times one of ``raises``, and never down. Now and then a payment is out of line (a
    bonus), and the one after it is not."""

    level: float
    """The amount that holds now."""
    chances: tuple[float, ...]
    """For each payment to come, the chance that it comes with a raise."""
    since: float = 1.0
    """The price level when the amount was last raised, relative to the one that amounts are expressed in."""
    raises: tuple[float, ...] = (1.0,)
    odd_chance: float = 0.0
    odd: tuple[float, ...] = (1.0,)
    """The payments out of line, over the amount that held."""
    year_before: tuple[int, ...] = ()
    """For each payment, the one due a year before it if that is still to come (:func:`raise_chain`), else −1."""
    again: float = 0.0
    otherwise: float = 0.0
    """The chance of a raise a year after one, and otherwise: for the payments that have one a year before them."""
    given: tuple[int, float] | None = None
    """A raise that is known: the payment it comes with, and what it is over the amount before. No other raise comes in
    the year before it or the year after."""

    def chance(self, j: int, raised: np.ndarray | Sequence[bool]) -> np.ndarray | float:
        """The chance that payment ``j`` comes with a raise, given which of those before it did (per draw or not)."""
        if self.given is not None:
            g = self.given[0]
            if j == g:
                return 1.0
            k = self.year_before[g] if self.year_before else -1
            if (j < g and j > k) or (j > g and (self.year_before[j] if self.year_before else -1) < g):
                return 0.0
        k = self.year_before[j] if self.year_before else -1
        if k < 0:
            return self.chances[j]
        hit = raised[..., k] if isinstance(raised, np.ndarray) else raised[k]
        return np.where(hit, self.again, self.otherwise) if isinstance(raised, np.ndarray) else (self.again if hit else self.otherwise)

    def with_raise(self, payment: int, ratio: float) -> Fixed:
        """The same amount with a raise of ``ratio`` known to come with ``payment``."""
        return replace(self, given=(payment, ratio))

    @classmethod
    def of(
        cls, level: float, steps: Sequence[Step], dates: Sequence[date], prices: Sequence[float] | None,
        due: Sequence[date], gap: float,
    ) -> Fixed:
        """From the payments made on ``dates``: the amount that holds, its past changes (:func:`core.recurring.
        steps_of`), the price level on each date (``None``: not known), the dates to come and the days between two."""
        raised = [s for s in steps if s.holds]
        odd = [s for s in steps if not s.holds]
        chances, year_before, again, otherwise = raise_chain(dates, {s.at for s in raised}, due, gap)
        last = raised[-1].at if raised else 0
        if prices is None:
            # with no prices to compare with, a raise is what the past ones were
            since, raises = 1.0, tuple(s.ratio for s in raised) or (1.0,)
        else:
            since = prices[last]
            over = [b.ratio / (prices[b.at] / prices[a.at]) for a, b in zip(raised, raised[1:])]
            raises = (*over, *RAISE_SPREAD)
        share = len(odd) / (len(dates) - 1) if len(dates) > 1 else 0.0
        return cls(
            level, chances, since, raises, share, tuple(s.ratio for s in odd) or (1.0,), year_before, again, otherwise
        )

    def raised_when(self) -> list[bool]:
        """Which payments come with a raise when each likely one does (a chance of a half or more)."""
        raised: list[bool] = []
        for j in range(len(self.chances)):
            raised.append(bool(self.chance(j, raised) >= 0.5))
        return raised

    def expected(self, rises: Sequence[float]) -> list[float]:
        return [float(v) for v in self.expected_rows(np.asarray(rises, dtype=float)[None, :])[0]]

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        """What each payment is most likely to be for every row of price levels (rows, payments): a likely raise
        comes, and is the median of ``raises``, or their ``u`` quantile in each row."""
        rows, payments = levels.shape
        usual = np.full(rows, median(self.raises)) if u is None else _quantile(self.raises, u)
        level, since = np.full(rows, self.level), np.full(rows, self.since)
        out = np.empty((rows, payments))
        for j, hit in enumerate(self.raised_when()):
            if self.given is not None and j == self.given[0]:
                level, since = level * self.given[1], levels[:, j]
            elif hit:
                level, since = level * np.maximum(levels[:, j] / since * usual, 1.0), levels[:, j]
            out[:, j] = level
        return out

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        out = np.empty(levels.shape)
        draws, payments = levels.shape
        level, since = np.full(draws, self.level), np.full(draws, self.since)
        raised = np.zeros((draws, payments), dtype=bool)
        for j in range(payments):
            hit = rng.random(draws) < self.chance(j, raised)
            if self.given is not None and j == self.given[0]:
                risen = np.full(draws, self.given[1])
                _draw(self.raises, draws, rng)
            else:
                risen = np.maximum(levels[:, j] / since * _draw(self.raises, draws, rng), 1.0)
            level = np.where(hit, level * risen, level)
            since = np.where(hit, levels[:, j], since)
            raised[:, j] = hit
            is_odd = rng.random(draws) < self.odd_chance
            out[:, j] = np.where(is_odd, level * _draw(self.odd, draws, rng), level)
        return out


@dataclass(frozen=True)
class Varying:
    """An amount that differs every time: a bill.

    The usual amount is the median of the last three: steady against the noise of one month. A bill that moves in
    steps (the heating starts) is better told by the last one alone (:func:`level_base`). Each amount to come is the
    usual one times a ratio drawn from the past ones, and it counts as a past amount for those after it: the first
    is drawn around what is known, the third around amounts that were themselves drawn."""

    past: tuple[float, ...]
    """The last amounts, oldest first, in the prices that amounts are expressed in."""
    base: int
    ratios: tuple[float, ...]

    @classmethod
    def of(cls, amounts: Sequence[float]) -> Varying:
        amounts = [float(a) for a in amounts]
        base = level_base(amounts)
        return cls(tuple(amounts[-base:]), base, amount_ratios(amounts, robust=True, base=base) or (1.0,))

    @property
    def usual(self) -> float:
        return median(self.past)

    def expected(self, rises: Sequence[float]) -> list[float]:
        return [self.usual * rise for rise in rises]

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        return self.usual * levels

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        draws, payments = levels.shape
        n = len(self.past)
        seen = np.empty((draws, n + payments))
        seen[:, :n] = self.past
        for j in range(n, n + payments):
            seen[:, j] = np.median(seen[:, max(j - self.base, 0) : j], axis=1) * _draw(self.ratios, draws, rng)
        return seen[:, n:] * levels


@dataclass(frozen=True)
class Seasonal:
    """A bill that is told best by the same month a year before (:func:`seasonal_ratios`): the heating.

    The ratios of amounts to those a year before are drawn as they followed each other, from a month drawn at
    random on: a winter colder than the last is so for more than a month."""

    before: tuple[float, ...]
    """For each payment to come, the amount a year before it, in the prices that amounts are expressed in."""
    ratios: tuple[float, ...]
    """Of the past amounts to those a year before them, in order."""

    def expected(self, rises: Sequence[float]) -> list[float]:
        usual = median(self.ratios)
        return [amount * usual * rise for amount, rise in zip(self.before, rises, strict=True)]

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        return np.array(self.before) * median(self.ratios) * levels

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        draws, payments = levels.shape
        start = rng.integers(0, len(self.ratios), size=draws)
        index = (start[:, None] + np.arange(payments)) % len(self.ratios)
        return np.array(self.before) * np.array(self.ratios)[index] * levels


def _year_before(day: date) -> date:
    return on_day(add_months(day, -12), day.day)


def _raise_rates(dates: Sequence[date], raised: set[int], gap: float) -> tuple[dict[bool, float], Callable[[date], bool]]:
    """The chance of a raise a year after one (``True``) and otherwise (``False``), and whether a day is a year after
    a past payment that came with a raise."""

    def after_one(on: date) -> bool:
        day = _year_before(on)
        k = min(range(len(dates)), key=lambda i: abs((dates[i] - day).days))
        return k in raised and abs((dates[k] - day).days) <= gap / 2

    hits = {True: RAISE_AGAIN[0], False: RAISE_ELSE[0]}
    trials = {True: RAISE_AGAIN[1], False: RAISE_ELSE[1] / gap}
    for i, on in enumerate(dates):
        if i:
            again = after_one(on)
            hits[again] += i in raised
            trials[again] += 1
    return {k: hits[k] / trials[k] for k in (True, False)}, after_one


def raise_chances(dates: Sequence[date], raised: set[int], due: Sequence[date], gap: float) -> tuple[float, ...]:
    """The chance that each of the payments ``due`` comes with a raise, from which of the past ones (``dates``) did.

    An amount that holds for months changes on dates of its own: a rent in the month of the contract, a salary in
    January. So the payment of the year before tells most: when it came with a raise, another is likely. The chance is
    the share of the past payments that came with one, counted apart for those a year after a raise and for all the
    others, and started from a guess (:data:`RAISE_AGAIN`, :data:`RAISE_ELSE`) that a few payments outweigh."""
    rates, after_one = _raise_rates(dates, raised, gap)
    return tuple(rates[after_one(on)] for on in due)


def raise_chain(
    dates: Sequence[date], raised: set[int], due: Sequence[date], gap: float
) -> tuple[tuple[float, ...], tuple[int, ...], float, float]:
    """:func:`raise_chances`, and for a payment due a year after another payment still to come, the index of that one
    (−1 for the others): its chance is the chance after a raise if that one came with a raise, and the other chance if
    not. Without it a forecast of more than a year would see no raise in its second year. Also the two chances."""
    rates, after_one = _raise_rates(dates, raised, gap)
    last = dates[-1] if dates else None
    chances, before = [], []
    for j, on in enumerate(due):
        day = _year_before(on)
        k = -1
        if last is not None and (day - last).days > gap / 2:
            near = [i for i in range(j) if abs((due[i] - day).days) <= gap / 2]
            k = min(near, key=lambda i: abs((due[i] - day).days)) if near else -1
        before.append(k)
        chances.append(rates[after_one(on)])
    return tuple(chances), tuple(before), rates[True], rates[False]


# --------------------------------------------------------------------------- the parts of a plan


@dataclass(frozen=True)
class Stream:
    """Payments on known days (1 = the day after the origin), one after another.

    Each is moved by an offset drawn from the past ones, of those that leave it after the origin: what has not come
    by then is not early any more. One that no offset leaves there comes on the first day, and one moved past the
    last day is out of the forecast."""

    days: tuple[int, ...]
    line: str
    amounts: Amounts
    direction: int = -1
    """+1 into cash, −1 out of it."""
    label: str = ""
    offsets: tuple[int, ...] = (0,)
    left: float | None = None
    """What is still owed: the payments end with it, the last one being what is left."""
    factors: tuple[float, ...] | None = None
    """What a scenario makes of each payment: 0 for one that does not come, 1.1 for one ten per cent larger."""
    account: int | None = None
    """The account the payments go to or come from, for a debt that they pay back."""

    def _sized(self, sizes: np.ndarray) -> np.ndarray:
        if self.factors is not None:
            sizes = sizes * np.array(self.factors)
        if self.left is not None:
            paid = np.cumsum(sizes, axis=1)
            sizes = np.clip(self.left - (paid - sizes), 0.0, sizes)
        return self.direction * sizes

    def expected_rows(self, levels: np.ndarray, u: np.ndarray | None = None) -> np.ndarray:
        """:meth:`expected` for every row of price levels at the payments' days: (rows, payments)."""
        return self._sized(np.asarray(self.amounts.expected_rows(levels, u), dtype=float))

    def expected(self, rises: Sequence[float]) -> list[float]:
        """What each payment is most likely to be, + into cash and − out of it."""
        sizes = self.amounts.expected(rises)
        if self.factors is not None:
            sizes = [size * factor for size, factor in zip(sizes, self.factors, strict=True)]
        if self.left is not None:
            left = self.left
            for k, size in enumerate(sizes):
                sizes[k] = min(size, left)
                left -= sizes[k]
        return [self.direction * size for size in sizes]

    def draw(self, levels: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        return self._sized(self.amounts.draw(levels, rng))


@dataclass(frozen=True, eq=False)
class Pool:
    """A stream of flows with no schedule, drawn again from its past weeks.

    ``weeks`` are the totals of the past weeks (+ into cash) in the prices of the origin, oldest first. Every
    pool of a plan covers as many weeks as the others, so that they can be drawn together."""

    name: str
    line: str
    weeks: np.ndarray


class Window(NamedTuple):
    """The days ``first`` … ``last`` of a pool of purchases (amounts spent, as positive numbers)."""

    pool: str
    first: int
    last: int


@dataclass(frozen=True)
class CardBill:
    """The payment of a card on day ``day``: the purchases of the statement period plus the installments.

    ``known`` was bought by the origin; what is bought in the ``windows`` is still to come and drawn from the pools
    of the card's purchases. ``misses`` is what past payments were over what their statements explain, in the prices
    that amounts are expressed in: one is drawn for each bill (nothing but zeros when they follow the purchases)."""

    day: int
    known: float
    parts: float = 0.0
    windows: tuple[Window, ...] = ()
    offsets: tuple[int, ...] = (0,)
    misses: tuple[float, ...] = (0.0,)
    label: str = ""


@dataclass
class Plan:
    """Everything the simulation needs to draw a future."""

    days: int
    streams: list[Stream] = field(default_factory=list)
    pools: list[Pool] = field(default_factory=list)
    purchases: list[Pool] = field(default_factory=list)
    """Card purchases by week, drawn together with the pools; a pool's ``line`` is of no use here."""
    bills: list[CardBill] = field(default_factory=list)
    rates: tuple[float, ...] = (0.0,)
    """The monthly rates of inflation that every month's is drawn from."""
    lead: float = 0.0
    """Days from the prices that amounts are expressed in to the origin; inflation in them is drawn too."""
    changes: tuple[Change, ...] = ()
    """A scenario's changes of what flows with no schedule."""

    def spends(self, pool: Pool) -> bool:
        """Whether a pool is spending: what is paid without a schedule, and what the cards buy."""
        return pool.line == "expenses" or pool in self.purchases

    def touches(self, change: Change, pool: Pool) -> bool:
        return self.spends(pool) if change.what == "spending" else pool.line == change.what


@dataclass(frozen=True)
class Change:
    """What flows with no schedule on a line (``spending``: what is spent so, and what the cards buy), times
    ``factor`` from day ``first`` to day ``last`` (``None``: to the end)."""

    what: str
    first: int
    factor: float
    last: int | None = None


@dataclass
class Simulation:
    days: int
    draws: int
    flows: dict[str, np.ndarray]
    """Line → the flow of every day of every draw, shape (draws, days)."""

    @property
    def daily(self) -> np.ndarray:
        """The net flow of every day of every draw: (draws, days)."""
        total = np.zeros((self.draws, self.days))
        for flow in self.flows.values():
            total += flow
        return total

    def balance(self, start: float) -> np.ndarray:
        """The balance at the end of each day: (draws, days)."""
        return start + np.cumsum(self.daily, axis=1)

    def line_total(self, line: str, first: int, last: int) -> np.ndarray:
        """Per draw, the sum of a line over the days ``first`` … ``last`` (1 = the day after the origin)."""
        flow = self.flows.get(line)
        if flow is None or last < first:
            return np.zeros(self.draws)
        return flow[:, max(first, 1) - 1 : min(last, self.days)].sum(axis=1)


def _draw(values: Sequence[float] | Sequence[int], draws: int, rng: np.random.Generator) -> np.ndarray:
    values = np.asarray(values)
    if len(values) == 1:
        return np.full(draws, values[0])
    return values[rng.integers(0, len(values), size=draws)]


def _days(due: int, offsets: Sequence[int], draws: int, rng: np.random.Generator) -> np.ndarray:
    """The day a payment due on day ``due`` is made in every draw: after the origin, however early it has been."""
    possible = [due + o for o in offsets if due + o >= 1]
    return _draw(possible or [1], draws, rng).astype(int)


def draw_weeks(
    pools: Sequence[Pool], weeks: int, draws: int, rng: np.random.Generator, block: int | None = None
) -> dict[str, np.ndarray]:
    """The totals of the next ``weeks`` weeks of every pool: name → (draws, weeks).

    All are drawn from the same weeks of the past, in blocks, so that a week of heavy spending in one is a week of
    heavy spending in the others as well. Drawing from the past alone would take its mean for the true one, and over
    a quarter or more that is the larger part of what is not known: a household spends more or less than it did. So
    the whole past is drawn once more in every draw, and the weeks are moved by what that changes their mean. A
    sample also lies closer to its own mean than to the true one: the distances are made larger by the square root
    of n / (n − the length of a block)."""
    if not pools:
        return {}
    n = len(pools[0].weeks)
    if any(len(p.weeks) != n for p in pools):
        raise ValueError("The pools of a plan must all cover the same number of weeks.")
    block = block or block_length(n)
    index = block_indices(n, weeks, block, draws, rng)
    again = block_indices(n, n, block, draws, rng)
    wider = math.sqrt(n / (n - block)) if n > block else 1.0
    out = {}
    for pool in pools:
        mean = pool.weeks.mean()
        away = pool.weeks - mean
        out[pool.name] = mean + wider * (away[index] + away[again].mean(axis=1, keepdims=True))
    return out


def simulate(
    plan: Plan, draws: int = 2000, seed: int = SEED, block: int | None = None, levels: np.ndarray | None = None
) -> Simulation:
    """Draw the future ``draws`` times.

    The pools and the card purchases are drawn together (:func:`draw_weeks`); the amounts and the days of the
    scheduled flows independently of those and of each other, but for the prices, which are the same for all in a
    draw. A given ``seed`` gives the same figures every time. ``levels`` (draws, days) are the price levels to use
    instead of drawing them (a scenario's)."""
    rng = np.random.default_rng(seed)
    days = plan.days
    rows = np.arange(draws)
    if levels is None:
        levels = price_levels(plan.rates, days, draws, rng, plan.lead)
    elif levels.shape != (draws, days):
        raise ValueError("The price levels must be given for every draw and day.")
    flows: dict[str, np.ndarray] = {}

    def line(name: str) -> np.ndarray:
        if name not in flows:
            flows[name] = np.zeros((draws, days))
        return flows[name]

    def place(name: str, day: np.ndarray, amount: np.ndarray) -> None:
        ok = day <= days
        line(name)[rows[ok], day[ok] - 1] += amount[ok]

    for s in plan.streams:
        amounts = s.draw(levels[:, np.clip(s.days, 1, days) - 1], rng)
        for j, due in enumerate(s.days):
            place(s.line, _days(due, s.offsets, draws, rng), amounts[:, j])

    daily = {
        name: np.repeat(weekly / WEEK, WEEK, axis=1)[:, :days] * levels
        for name, weekly in draw_weeks([*plan.pools, *plan.purchases], -(-days // WEEK), draws, rng, block).items()
    }
    _change(plan, daily)
    for pool in plan.pools:
        line(pool.line)[:] += daily[pool.name]

    for bill in plan.bills:
        amount = np.full(draws, bill.known + bill.parts)
        for pool, first, last in bill.windows:
            if pool in daily:
                amount += daily[pool][:, max(first, 1) - 1 : max(last, 0)].sum(axis=1)
        day = _days(bill.day, bill.offsets, draws, rng)
        amount += _draw(bill.misses, draws, rng) * levels[rows, np.minimum(day, days) - 1]
        place(CARD_LINE, day, -np.maximum(amount, 0.0))
    return Simulation(days, draws, flows)


def _change(plan: Plan, daily: dict[str, np.ndarray]) -> None:
    for change in plan.changes:
        first, last = max(change.first, 1) - 1, change.last
        for pool in [*plan.pools, *plan.purchases]:
            if plan.touches(change, pool) and pool.name in daily:
                daily[pool.name][:, first:last] *= change.factor


def expected_flows(
    plan: Plan, levels: np.ndarray, raises: np.ndarray | None = None, spending: np.ndarray | None = None
) -> dict[str, np.ndarray]:
    """What is most likely to flow on each day, line by line, for every row of price levels (rows, days): no draw.

    A scheduled payment comes on its day with its expected amount (:meth:`Stream.expected_rows`); a pool brings its
    mean week, spread over the days, in the prices of each day; a card bill is what is known of it, the mean of what is
    still to be bought and the mean of what payments were over their statements. ``raises`` (rows,): how generous the
    raises are, as a quantile of the past ones; ``spending`` (rows,): what is spent with no schedule, over the mean of
    the past weeks."""
    rows, days = levels.shape
    flows: dict[str, np.ndarray] = {}

    def line(name: str) -> np.ndarray:
        if name not in flows:
            flows[name] = np.zeros((rows, days))
        return flows[name]

    for s in plan.streams:
        due = np.array(s.days)
        sizes = s.expected_rows(levels[:, np.clip(due, 1, days) - 1], raises)
        for j, day in enumerate(due):
            if 1 <= day <= days:
                line(s.line)[:, day - 1] += sizes[:, j]
            elif day < 1:
                line(s.line)[:, 0] += sizes[:, j]
    daily: dict[str, np.ndarray] = {}
    for pool in [*plan.pools, *plan.purchases]:
        mean = float(np.mean(pool.weeks)) / WEEK if len(pool.weeks) else 0.0
        scale = 1.0 if spending is None or not plan.spends(pool) else spending[:, None]
        daily[pool.name] = mean * levels * scale
    _change(plan, daily)
    for pool in plan.pools:
        line(pool.line)[:] += daily[pool.name]
    for bill in plan.bills:
        amount = np.full(rows, bill.known + bill.parts)
        for pool, first, last in bill.windows:
            if pool in daily:
                amount = amount + daily[pool][:, max(first, 1) - 1 : max(last, 0)].sum(axis=1)
        day = min(max(bill.day, 1), days)
        amount = amount + float(np.mean(bill.misses)) * levels[:, day - 1]
        if bill.day <= days:
            line(CARD_LINE)[:, day - 1] -= np.maximum(amount, 0.0)
    return flows


def spending_spread(plan: Plan, draws: int = 1000, seed: int = SEED, block: int | None = None) -> np.ndarray:
    """How far what is spent with no schedule could be from the mean of the past weeks: the means of the past drawn
    again in blocks (:func:`draw_weeks`), over the mean itself, ``draws`` of them, sorted."""
    pools = [p for p in [*plan.pools, *plan.purchases] if plan.spends(p)]
    if not pools:
        return np.ones(1)
    total = np.sum([p.weeks for p in pools], axis=0)
    mean = float(np.mean(total))
    if abs(mean) < 1e-9:
        return np.ones(1)
    n = len(total)
    block = block or block_length(n)
    rng = np.random.default_rng(seed)
    again = block_indices(n, n, block, draws, rng)
    wider = math.sqrt(n / (n - block)) if n > block else 1.0
    return np.sort(1.0 + wider * (total[again].mean(axis=1) - mean) / mean)


# --------------------------------------------------------------------------- reading a simulation


def quantile_paths(balance: np.ndarray, levels: Sequence[float] = LEVELS) -> dict[float, np.ndarray]:
    """The quantiles of the balance on every day: level → array of ``days`` values."""
    q = np.quantile(balance, list(levels), axis=0)
    return {level: q[i] for i, level in enumerate(levels)}


def chance_below(balance: np.ndarray, threshold: float) -> float:
    """The share of the draws in which the balance is under ``threshold`` on some day of the horizon."""
    return float(np.mean(balance.min(axis=1) < threshold))


def lowest_day(median: np.ndarray) -> tuple[int, float]:
    """The day (1 = the day after the origin) on which the median path is lowest, and its value."""
    k = int(np.argmin(median))
    return k + 1, float(median[k])


def empirical_paths(
    daily: np.ndarray, horizon: int, levels: Sequence[float] = LEVELS, min_windows: int = 20
) -> dict[float, np.ndarray]:
    """The forecast that knows nothing of the calendar: the net flow over ``h`` days is whatever it was over
    ``h`` days at any time in the past.

    ``daily`` is the net flow of each past day. For every ``h`` up to the horizon the quantiles are those of
    the sums of all runs of ``h`` consecutive days, as changes from the origin; where fewer than
    ``min_windows`` runs exist the value is ``nan``."""
    cumulative = np.concatenate([[0.0], np.cumsum(daily)])
    out = {level: np.full(horizon, np.nan) for level in levels}
    for h in range(1, horizon + 1):
        changes = cumulative[h:] - cumulative[:-h]
        if len(changes) >= min_windows:
            for level, value in zip(levels, np.quantile(changes, list(levels))):
                out[level][h - 1] = value
    return out


# --------------------------------------------------------------------------- scores


def coverage(lower: np.ndarray, upper: np.ndarray, actual: np.ndarray) -> float:
    """The share of the actual values inside ``[lower, upper]``."""
    lower, upper, actual = np.broadcast_arrays(*map(np.asarray, (lower, upper, actual)))
    return float(np.mean((actual >= lower) & (actual <= upper)))


def interval_score(lower: np.ndarray, upper: np.ndarray, actual: np.ndarray, alpha: float) -> float:
    """The mean interval score of the ``1 − alpha`` central interval (Gneiting and Raftery 2007, eq. 43): its
    width plus ``2/alpha`` times how far an actual value fell outside it. Lower is better: narrow intervals
    score well, missing is punished."""
    lower, upper, actual = np.broadcast_arrays(*map(np.asarray, (lower, upper, actual)))
    width = upper - lower
    outside = np.maximum(lower - actual, 0.0) + np.maximum(actual - upper, 0.0)
    return float(np.mean(width + 2.0 / alpha * outside))


# --------------------------------------------------------------------------- credit cards


def cut_before(day: int, on: date) -> date:
    """The latest statement closing before ``on``, for a card whose statement closes on day ``day`` of the month."""
    here = on_day(on, day)
    return here if here < on else on_day(add_months(month_start(on), -1), day)


def cut_after(day: int, on: date) -> date:
    """The first statement closing after ``on``."""
    here = on_day(on, day)
    return here if here > on else on_day(add_months(month_start(on), 1), day)


def pay_after(cut: date, pay_day: int) -> date:
    """The payment of the statement closed on ``cut``: the first day after it that is day ``pay_day`` of a month.

    A payment due later in the month than the statement closes, in a month too short to have that day (the 30th
    of February), falls on the day after the statement instead."""
    here = on_day(cut, pay_day)
    if here > cut:
        return here
    if pay_day > cut.day:
        return cut + timedelta(days=1)
    return on_day(add_months(month_start(cut), 1), pay_day)


@dataclass(frozen=True)
class Statement:
    cut_day: int
    """The day of the month the statement closes on (the last day of a shorter month)."""
    pay_day: int
    """The day of the month it is usually paid on."""
    offsets: tuple[int, ...]
    """How many days earlier or later than that the payments were."""
    error: float
    """What the statement day leaves unexplained, as a share of what was paid."""
    misses: tuple[tuple[date, float], ...]
    """Of every payment it was fitted to, the date and what it was over the purchases and installments it paid."""

    @property
    def payments(self) -> int:
        """The payments it was fitted to."""
        return len(self.misses)


@dataclass(frozen=True)
class Cycle:
    cut: date
    """The statement closes."""
    pay: date
    """It is paid, nominally."""


def fit_statement(
    payments: Sequence[tuple[date, float]],
    purchases: Sequence[tuple[date, float]],
    parts: Mapping[date, float] | None = None,
    max_payments: int = MAX_PAYMENTS,
) -> Statement | None:
    """The day of the month a card's statement closes on, from its payments and purchases.

    A payment pays the statement that closed last before it, that is, what was bought since the statement
    before, plus the installments billed that month (``parts``, by the first day of the month; the whole of an
    installment purchase is not among the ``purchases``, only its parts are billed). For every day of the month
    the purchases of those windows are added up and compared with the payments made; the day with the smallest
    total error wins (the latest when several do). The first payment only opens the first window, since it may
    contain a balance carried over. ``None`` when fewer than four payments are known."""
    pays = sorted(payments)[-(max_payments + 1) :]
    paid = sum(a for _, a in pays[1:])
    if len(pays) < MIN_PAYMENTS or paid <= 0:
        return None
    parts = parts or {}
    sales = sorted(purchases)

    def misses(cut_day: int) -> list[float]:
        out = []
        for (before, _), (on, amount) in zip(pays, pays[1:]):
            lo, hi = cut_before(cut_day, before), cut_before(cut_day, on)
            window = sum(a for d, a in sales if lo < d <= hi)
            out.append(amount - window - parts.get(month_start(on), 0.0))
        return out

    tried = {cut_day: misses(cut_day) for cut_day in range(1, 32)}
    errors = {cut_day: sum(map(abs, missed)) for cut_day, missed in tried.items()}
    low = min(errors.values())
    cut_day = max(c for c, e in errors.items() if e <= low + 1e-9)
    days = [d for d, _ in pays]
    pay_day = usual_day(days)
    return Statement(
        cut_day, pay_day, offsets_from(days[1:], pay_day), low / paid, tuple(zip(days[1:], tried[cut_day], strict=True))
    )


def cycles(cut_day: int, pay_day: int, origin: date, end: date) -> list[Cycle]:
    """The statements from the one that closed last on or before ``origin`` to the last whose payment falls by
    ``end``, with the day each is paid."""
    cut = cut_before(cut_day, origin + timedelta(days=1))
    out: list[Cycle] = []
    while True:
        pay = pay_after(cut, pay_day)
        if pay > end and cut > origin:
            break
        out.append(Cycle(cut, pay))
        cut = cut_after(cut_day, cut)
    return out
