"""Unusual payments: the mathematics that needs no ledger.

A payment is unusual when it lies further from what to expect of it than payments of its kind lie from what was
expected of them before. Four questions are asked of it, each against its own yardstick, and each answered from
what was known on its day and nothing later:

- **A fixed amount that changed** (:func:`judge_fixed`): a subscription or a rent that was the same the last times.
  A change of five per cent or more is far; nothing else is needed to see it.
- **A varying amount far from its level** (:func:`judge_level`, :func:`judge_season`): an electricity bill, a
  salary, a phone bill. The amount to expect is the usual one of the forecast of 06 (the last amount, or the median
  of the last three, whichever has been the better guess; or the same month a year before, for a bill with a
  season), and how far an amount may lie from it is learnt from how far the earlier amounts lay from the usual
  ones before them.
- **A large amount at a payee** (:func:`judge_payee`): a shop that is not a series. The usual is the median of the
  last payments there, and only a larger amount counts.
- **A large amount to a payee seen for the first time, or hardly ever** (:func:`same_payee`, :func:`usual_one_off`):
  not a statistic but a share of the household's month: a payment that is a tenth of a month's spending, and three
  times the usual one-off payment, to somebody never paid before; or to somebody paid a few times, when it is also
  three times the most that was paid there.

The second and the third work on the logarithm of the amounts, as bills and purchases vary by factors, not by sums:
a bill twice the usual and a bill half the usual are equally far, and the answer does not depend on the unit. The
spread of the logarithms is estimated after leaving out what lies far from the rest (:func:`spread`), so that a step
or a one-off in the past does not make the next one look usual. A new amount is then far when an amount at least so
far would be rare if nothing were unusual (:func:`tail`): the distance over ``sqrt(1 + 1/m)`` spreads follows
Student's t with ``m - 1`` degrees of freedom, which is the prediction interval of a new observation turned round.
With few earlier amounts its tails are heavy, as they should be: five amounts cannot tell a modest change from noise.

How rare is rare is not a chance per payment but a budget: a household with a hundred purchases a month would see a
false alarm a month at one per cent each, so the chance given to each payment is the number of false alarms a year
that is acceptable divided by the number of payments judged in a year (:data:`SENSITIVITY`, :func:`level_for`).

:func:`twins` finds the charges that were made twice, and :func:`same_payee` tells whether a payee is one seen
before. Methods and references: docs/METHOD.md.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median

from financeproject.core.forecast import RATIO_SCALE, level_base
from financeproject.core.recurring import FIXED_TOLERANCE

MIN_RATIOS = 4
"""The fewest ratios (of an amount to the usual one before it) a varying series is judged on: five amounts."""
FIXED_MIN = 3
"""The fewest equal amounts before a change of a fixed amount counts, when there was no other amount before them."""
FIXED_RUN = 6
"""The same when there was: a rent that rises every year is fixed again after it rose. Six, as three bills in a row
may be equal by chance."""
CHANGE_MIN = 0.05
"""How much a fixed amount must change to be far (a change of 2 % is the tolerance of "fixed" and is not one)."""
MIN_PAYEE = 6
"""The fewest earlier payments at a payee that its amounts are judged on."""
MAX_PAYEE = 16
"""The most earlier payments at a payee that make its usual amount."""
SERIES_FLOOR = 0.10
"""The least spread (of logarithms) of a varying series: bills do not vary by less than a tenth, a smaller one in
the past is luck and would make the next small change look far."""
PAYEE_FLOOR = 0.25
"""The same for the payments at one payee, which vary more: a shop is visited for different things."""
PAYEE_LEAST = 2.0
"""A payment at a shop is far only if it is at least this many times the usual one there, whatever the statistics
say: a purchase half as big again as usual is not news in a ledger where every shop varies."""
NEW_LEAST = 3.0
"""The same for a payment to a payee without a history: against the household's usual one-off payment, and, when the
payee was paid before, against the largest payment made there."""
TRIM = 3.5
"""Earlier values further than this many robust standard deviations from their median are left out of the spread.
The forecast cleans its ratios at 3; a looser rule is better calibrated here (at 3 the false alarms came 1.7 times
as often as asked for, at 3.5 1.4 times), and still keeps one earlier outlier from hiding the next."""
DUP_DAYS = 3
"""Two equal charges at one payee this many days apart or less are twins."""
HABIT_PAIRS = 2
"""A payee that has made twins this many times before is one that charges like that: more are not news."""
NEW_MIN_ITEMS = 30
"""The fewest one-off payments in the past year that the usual one is taken from."""
NEW_MIN_DAYS = 90
"""The fewest days of ledger before a first-time payee means anything: every payee is new on the first day."""
SIMILAR = 0.5
"""Two payees are the same when at least this share of the words of both is shared (branch and city may differ)."""


@dataclass(frozen=True)
class Sensitivity:
    budget: float
    """The false alarms a year that are acceptable for each kind of judgment, if the amounts behave as modelled."""
    cap: float
    """The most chance of a false alarm that one payment is given, however few are judged: with a few dozen payments
    a year the budget alone would call one in twenty far."""
    share: float
    """The part of a month's spending that a payment must differ by (or be, for a twin) to matter."""
    new: float
    """The part of a month's spending that a payment to a payee without a history must be to count."""


SENSITIVITY = {
    "low": Sensitivity(1.0, 0.005, 0.002, 0.20),
    "normal": Sensitivity(3.0, 0.01, 0.001, 0.10),
    "high": Sensitivity(10.0, 0.05, 0.0005, 0.05),
}
"""What "low", "normal" and "high" mean."""


def level_for(sensitivity: Sensitivity, judged: int, days: int) -> float:
    """The chance of a false alarm to give a payment when ``judged`` payments were judged in ``days`` days.

    The count is scaled to a year (at least a month is taken, so that the first week of a ledger does not give a
    payment the whole budget), and the budget is shared among that many: the expected number of false alarms in a year
    is then the budget (the per-family error rate of Tukey 1953; the division is Dunn's, 1961). It is never more than
    the sensitivity's cap."""
    if judged <= 0:
        return sensitivity.cap
    per_year = judged * 365.25 / max(days, 30)
    return min(sensitivity.cap, sensitivity.budget / per_year)


# --------------------------------------------------------------------------- the Student distribution


def _beta_fraction(a: float, b: float, x: float) -> float:
    """The continued fraction of the incomplete beta function (modified Lentz, Press et al. 1992 §6.4)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        step = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + step * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + step / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        step = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + step * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + step / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def _beta_incomplete(a: float, b: float, x: float) -> float:
    """The regularized incomplete beta function I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1.0 - front * _beta_fraction(b, a, 1 - x) / b


def t_tail(t: float, df: float) -> float:
    """The chance that Student's t with ``df`` degrees of freedom is above ``t``."""
    if df <= 0:
        raise ValueError("The degrees of freedom must be positive.")
    half = 0.5 * _beta_incomplete(df / 2, 0.5, df / (df + t * t))
    return half if t >= 0 else 1.0 - half


def tail(z: float, m: int, sides: int = 2) -> float:
    """The chance of a new amount at least ``z`` spreads from the usual, judged on ``m`` earlier ones.

    A new observation less the mean of ``m`` normal ones, over their standard deviation and ``sqrt(1 + 1/m)``, is
    Student's t with ``m - 1`` degrees of freedom. ``sides`` is 2 for a distance either way and 1 for one above."""
    distance = z if sides == 1 else abs(z)
    return sides * t_tail(distance / math.sqrt(1.0 + 1.0 / m), m - 1)


# --------------------------------------------------------------------------- the verdicts


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the history says of one amount."""

    basis: str
    """``fixed``, ``level``, ``season`` or ``payee``: what the amount was judged against."""
    usual: float
    """The amount that was expected."""
    ratio: float
    """The amount over the usual one."""
    z: float
    """How far the amount lies from what to expect, in spreads (positive: above); of a fixed amount, in steps of
    :data:`CHANGE_MIN`."""
    count: int
    """How many earlier amounts the judgment rests on."""
    upward: bool = False
    """Only an amount above the usual one can be far."""
    least: float = 1.0
    """For an amount above only: the smallest ratio to the usual amount that counts, however rare."""

    @property
    def chance(self) -> float:
        """The chance of an amount at least so far if nothing were unusual; a fixed amount either changed (0) or
        did not (1)."""
        if self.basis == "fixed":
            return 0.0 if abs(self.z) >= 1 else 1.0
        return tail(self.z, self.count, 1 if self.upward else 2)

    def far(self, alpha: float) -> bool:
        """Whether an amount so far is rarer than ``alpha``, the chance of a false alarm this payment is given."""
        if self.upward and self.ratio < self.least:
            return False
        return self.chance < alpha


def spread(logs: Sequence[float], floor: float) -> tuple[float, float, int]:
    """The centre and the spread of some logarithms, and how many were kept.

    Those further than :data:`TRIM` robust standard deviations (1.4826 times the median absolute deviation, at
    least the forecast's :data:`RATIO_SCALE`) from the median are left out first: a step or a one-off of the past is
    not noise, and the next one would look usual beside it. The centre is the median of what is kept and the spread
    their standard deviation, at least ``floor``."""
    middle = median(logs)
    wide = max(1.4826 * median(abs(x - middle) for x in logs), RATIO_SCALE)
    kept = [x for x in logs if abs(x - middle) <= TRIM * wide]
    if len(kept) < 2:
        return middle, floor, len(kept)
    mean = math.fsum(kept) / len(kept)
    size = math.sqrt(math.fsum((x - mean) ** 2 for x in kept) / (len(kept) - 1))
    return median(kept), max(size, floor), len(kept)


def _positive(amounts: Sequence[float]) -> list[float]:
    return [float(a) for a in amounts if a > 0]


def judge_fixed(prior: Sequence[float], amount: float) -> Verdict | None:
    """A change of an amount that was the same the last times, or ``None`` if it was not.

    The same is within the tolerance of :class:`core.recurring.Series` (2 %) of the last amount. All the earlier
    amounts must be the same (at least :data:`FIXED_MIN`), or the last :data:`FIXED_RUN`. The usual amount is the last
    one, and the change is far from :data:`CHANGE_MIN` (5 %) up or down."""
    prior = [float(a) for a in prior]
    if not prior or amount <= 0 or min(prior) <= 0:
        return None
    usual = prior[-1]
    run = 0
    for earlier in reversed(prior):
        if abs(earlier - usual) > float(FIXED_TOLERANCE) * usual:
            break
        run += 1
    if run < (FIXED_MIN if run == len(prior) else FIXED_RUN):
        return None
    ratio = amount / usual
    return Verdict("fixed", usual, ratio, math.log(ratio) / math.log1p(CHANGE_MIN), run)


def judge_level(prior: Sequence[float], amount: float) -> Verdict | None:
    """An amount against the level of a varying series, from the amounts before it.

    The usual amount is the last one or the median of the last three (:func:`core.forecast.level_base`, the choice the
    forecast makes). Each earlier amount has a ratio to the usual one before it; their logarithms give the centre (the
    drift: prices rise, a salary rises) and the spread (:func:`spread`); the new amount's logarithmic ratio, less the
    centre, over the spread, is its distance. ``None`` with fewer than :data:`MIN_RATIOS` ratios."""
    prior = _positive(prior)
    if amount <= 0 or len(prior) <= MIN_RATIOS:
        return None
    base = level_base(prior)
    logs = [math.log(prior[i] / median(prior[max(0, i - base) : i])) for i in range(1, len(prior))]
    centre, scale, kept = spread(logs, SERIES_FLOOR)
    if kept < MIN_RATIOS:
        return None
    usual = median(prior[-base:])
    z = (math.log(amount / usual) - centre) / scale
    return Verdict("level", usual * math.exp(centre), amount / (usual * math.exp(centre)), z, kept)


def judge_season(ratios: Sequence[float], before: float, amount: float) -> Verdict | None:
    """An amount against what it was in the same month a year before, for a bill with a season.

    ``ratios`` are the earlier months' amounts over their own year-before amounts (:func:`core.forecast.
    seasonal_ratios`), ``before`` the year-before amount of this month, all in the same prices. The usual amount is
    ``before`` times the typical ratio (the drift), and the spread that of the ratios."""
    if before <= 0 or amount <= 0 or len(ratios) < MIN_RATIOS:
        return None
    centre, scale, kept = spread([math.log(r) for r in ratios if r > 0], SERIES_FLOOR)
    if kept < MIN_RATIOS:
        return None
    usual = before * math.exp(centre)
    z = (math.log(amount / before) - centre) / scale
    return Verdict("season", usual, amount / usual, z, kept)


def judge_payee(prior: Sequence[float], amount: float) -> Verdict | None:
    """A payment at a payee against the last :data:`MAX_PAYEE` payments there; only a larger one can be far."""
    prior = _positive(prior)[-MAX_PAYEE:]
    if amount <= 0 or len(prior) < MIN_PAYEE:
        return None
    centre, scale, kept = spread([math.log(a) for a in prior], PAYEE_FLOOR)
    if kept < 3:
        return None
    usual = math.exp(centre)
    return Verdict("payee", usual, amount / usual, (math.log(amount) - centre) / scale, kept, True, least=PAYEE_LEAST)


def usual_one_off(reference: Sequence[float]) -> float | None:
    """The usual one-off payment of a household: the median of ``reference``, or ``None`` with too few."""
    reference = _positive(reference)
    if len(reference) < NEW_MIN_ITEMS:
        return None
    return median(reference)


# --------------------------------------------------------------------------- twins and first-time payees


@dataclass(frozen=True, slots=True)
class Twin:
    """A charge that repeats the one before it."""

    first: int
    """The reference of the earlier charge."""
    second: int
    on: date
    """The day of the later one."""
    first_on: date
    amount: Decimal


def twins(entries: Sequence[tuple[int, date, Hashable, Decimal]], days: int = DUP_DAYS) -> list[Twin]:
    """The charges that repeat an earlier one: the same payee and amount within ``days`` of each other.

    ``entries`` are (reference, day, payee key, amount); the key holds whatever must be the same for two charges to
    be twins (the account, the direction). Three equal charges in a row give two twins: the second is a twin of the
    first, and the third of the second. The pairs come in the order of their later charge."""
    groups: dict[tuple[Hashable, Decimal], list[tuple[date, int]]] = defaultdict(list)
    for ref, on, key, amount in entries:
        groups[(key, amount)].append((on, ref))
    out = []
    for (_, amount), group in groups.items():
        group.sort()
        for (first_on, first), (on, second) in zip(group, group[1:]):
            if (on - first_on).days <= days:
                out.append(Twin(first, second, on, first_on, amount))
    return sorted(out, key=lambda t: (t.on, t.second))


def habitual(earlier: Sequence[date], on: date) -> bool:
    """Whether a payee had made twins at least :data:`HABIT_PAIRS` times before ``on``."""
    return sum(1 for d in earlier if d < on) >= HABIT_PAIRS


def same_payee(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether two payees, as sets of words, are one: they share at least :data:`SIMILAR` of their words."""
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= SIMILAR
