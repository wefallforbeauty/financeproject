"""Cash-flow forecasting: the mathematics that needs no ledger.

The question is "how much money will the cash accounts hold on each of the next days?", answered not by one
number but by a range that says how sure the figure is. The cash held on a day is what is held now plus
everything that flows in and out until then, and the flows are of three kinds:

- **scheduled flows** (:class:`Stream`): a salary, a rent, a bill, a loan installment. They fall on a known day
  of the month, nearly. The amount is the usual one times a ratio drawn from the ratios seen before (1 for a
  fixed amount) and the day is moved by an offset drawn from the offsets seen before (0 for an exact date);
- **card bills** (:class:`CardBill`): spending on a card leaves cash only when the card is paid. One bill is
  what was bought in the statement period, part of which is known already and part still to be bought, and the
  installments billed with it. The part still to be bought is drawn from the card's own spending;
- **everything else** (:class:`Pool`): groceries paid in cash, irregular transfers, windfalls. They have no
  schedule. The totals of the past weeks are drawn again with replacement, in blocks of consecutive weeks
  (the circular block bootstrap of Politis and Romano, 1992, which keeps what follows what), so that a future
  week looks like a past one.

:func:`simulate` draws the future many times, all pools and card purchases from the same weeks of the past so
that they stay related, and the balance paths it returns are the forecast: their quantiles are the prediction
intervals. Amounts that follow prices are multiplied by the price level of the day: each month's inflation is
drawn from the monthly rates seen lately, so that what prices will do is as uncertain as it was
(:func:`price_levels`). Whether the intervals can be trusted is a question for a backtest: :func:`coverage`,
:func:`interval_score` and :func:`pinball_loss` score forecasts against what happened (Gneiting and Raftery
2007), and :func:`empirical_paths` is the forecast with no structure at all, to compare with.

:func:`fit_statement` finds, from a card's past payments and purchases, the day of the month its statement
closes; :func:`cycles` lays out the statements and payments to come. Methods and references: docs/METHOD.md.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

import numpy as np

from financeproject.core.dates import add_months, days_in_month, month_start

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


def rate_between(first: float, last: float, months: float) -> float:
    """The constant monthly rate that takes a price level from ``first`` to ``last`` in ``months`` months."""
    if first <= 0 or last <= 0 or months <= 0:
        return 0.0
    return math.exp(math.log(last / first) / months) - 1.0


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
    usual."""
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
        out = [float(r) for r in np.exp(kept - np.median(kept))]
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


def next_amount(amounts: Sequence[float]) -> tuple[float, tuple[float, ...]]:
    """The amount to expect next of a bill that varies, and the ratios to draw it from.

    The usual amount is the median of the last three: steady against the noise of one month. A bill that moves in
    steps (the heating starts, a raise) is better told by the last one, which has caught up with the step when
    the median of three has not: the last one is taken when, over the amounts so far, it would have been nearer
    to the next by a fifth than the median of three (:data:`LEVEL_GAIN`; it takes three amounts to tell). The
    ratios are those of the amount to that usual, :func:`amount_ratios` made robust."""
    amounts = [float(a) for a in amounts]
    if not amounts:
        return 0.0, (1.0,)
    base = level_base(amounts)
    return float(np.median(amounts[-base:])), amount_ratios(amounts, robust=True, base=base) or (1.0,)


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


def usual_day(dates: Sequence[date], last: int = 3) -> int:
    """The day of the month a monthly payment usually falls on: the median day of the last few."""
    return int(round(float(np.median([d.day for d in sorted(dates)[-last:]]))))


def on_day(month: date, day: int) -> date:
    """Day ``day`` of ``month`` (its last day, if the month is shorter)."""
    return month_start(month).replace(day=min(day, days_in_month(month)))


def monthly_dates(day: int, after: date, end: date) -> list[date]:
    """The dates of a payment on day ``day`` of every month that fall after ``after`` and up to ``end``."""
    out: list[date] = []
    month = month_start(after)
    while month <= end:
        d = on_day(month, day)
        if after < d <= end:
            out.append(d)
        month = add_months(month, 1)
    return out


def offsets_from(dates: Sequence[date], day: int) -> tuple[int, ...]:
    """How many days each date was from the nearest day ``day`` of a month (early: negative)."""
    out = []
    for d in dates:
        near = [on_day(add_months(month_start(d), k), day) for k in (-1, 0, 1)]
        out.append(min(((d - n).days for n in near), key=abs))
    return tuple(out)


# --------------------------------------------------------------------------- the parts of a plan


@dataclass(frozen=True)
class Stream:
    """A flow on a known day (1 = the day after the origin), + into cash and − out of it.

    The amount drawn is ``amount * ratio``, times the price level of the day when it ``follows`` prices, and
    the day ``day + offset``, with the ratio and the offset drawn from the past ones. A day before the first one
    is moved to the first and a day after the last is out of the forecast."""

    day: int
    amount: float
    line: str
    label: str = ""
    ratios: tuple[float, ...] = (1.0,)
    offsets: tuple[int, ...] = (0,)
    follows: bool = False


@dataclass(frozen=True, eq=False)
class Pool:
    """A stream of flows with no schedule, drawn again from its past weeks.

    ``weeks`` are the totals of the past weeks (+ into cash) in the prices of the origin, oldest first. Every
    pool of a plan covers as many weeks as the others, so that they can be drawn together."""

    name: str
    line: str
    weeks: np.ndarray


@dataclass(frozen=True)
class CardBill:
    """The payment of a card on day ``day``: the purchases of the statement period plus the installments.

    ``known`` was bought by the origin; the purchases of the days ``first`` … ``last`` are still to be bought
    and drawn from the card's pool of purchases (``pool``, amounts spent as positive numbers)."""

    day: int
    known: float
    parts: float
    first: int
    last: int
    pool: str
    offsets: tuple[int, ...] = (0,)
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
    """The monthly rates of inflation that every month's is drawn from, for what follows prices: the pools, the
    purchases and the streams that ``follow`` them."""
    lead: float = 0.0
    """Days from the prices those amounts are expressed in to the origin; inflation in them is drawn too."""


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


def simulate(plan: Plan, draws: int = 2000, seed: int = SEED, block: int | None = None) -> Simulation:
    """Draw the future ``draws`` times.

    The pools and the card purchases are drawn from the same weeks of the past, in blocks, so that a week of
    heavy spending in one is a week of heavy spending in the others as well; the ratios and the offsets of the
    scheduled flows are drawn independently of those and of each other. A given ``seed`` gives the same figures
    every time."""
    rng = np.random.default_rng(seed)
    days = plan.days
    rows = np.arange(draws)
    levels = price_levels(plan.rates, days, draws, rng, plan.lead)
    flows: dict[str, np.ndarray] = {}

    def line(name: str) -> np.ndarray:
        if name not in flows:
            flows[name] = np.zeros((draws, days))
        return flows[name]

    def place(name: str, day: np.ndarray, amount: np.ndarray) -> None:
        ok = day <= days
        line(name)[rows[ok], day[ok] - 1] += amount[ok]

    for s in plan.streams:
        ratio = _draw(s.ratios, draws, rng)
        day = np.maximum(s.day + _draw(s.offsets, draws, rng).astype(int), 1)
        rise = levels[rows, np.minimum(day, days) - 1] if s.follows else 1.0
        place(s.line, day, s.amount * ratio * rise)

    everyone = [*plan.pools, *plan.purchases]
    daily: dict[str, np.ndarray] = {}
    if everyone:
        n = len(everyone[0].weeks)
        if any(len(p.weeks) != n for p in everyone):
            raise ValueError("The pools of a plan must all cover the same number of weeks.")
        index = block_indices(n, -(-days // WEEK), block or block_length(n), draws, rng)
        for pool in everyone:
            daily[pool.name] = np.repeat(pool.weeks[index] / WEEK, WEEK, axis=1)[:, :days] * levels
        for pool in plan.pools:
            line(pool.line)[:] += daily[pool.name]

    for bill in plan.bills:
        spent = daily.get(bill.pool)
        first, last = max(bill.first, 1), min(bill.last, days)
        later = spent[:, first - 1 : last].sum(axis=1) if spent is not None and last >= first else 0.0
        amount = np.maximum(bill.known + bill.parts + later, 0.0) * np.ones(draws)
        day = np.maximum(bill.day + _draw(bill.offsets, draws, rng).astype(int), 1)
        place(CARD_LINE, day, -amount)
    return Simulation(days, draws, flows)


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


def pinball_loss(quantile: np.ndarray, actual: np.ndarray, level: float) -> float:
    """The mean pinball loss of a forecast quantile at ``level``: the loss that the true quantile minimizes."""
    quantile, actual = np.broadcast_arrays(np.asarray(quantile), np.asarray(actual))
    diff = actual - quantile
    return float(np.mean(np.maximum(level * diff, (level - 1.0) * diff)))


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
    payments: int
    """The payments it was fitted to."""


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
    errors = []
    for cut_day in range(1, 32):
        error = 0.0
        for (before, _), (on, amount) in zip(pays, pays[1:]):
            lo, hi = cut_before(cut_day, before), cut_before(cut_day, on)
            window = sum(a for d, a in sales if lo < d <= hi)
            error += abs(amount - window - parts.get(month_start(on), 0.0))
        errors.append(error)
    low = min(errors)
    cut_day = max(c for c, e in enumerate(errors, start=1) if e <= low + 1e-9)
    days = [d for d, _ in pays]
    pay_day = usual_day(days)
    return Statement(cut_day, pay_day, offsets_from(days[1:], pay_day), low / paid, len(pays) - 1)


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
