"""Unusual payments in the ledger: a payment far from what it usually is, a charge made twice, a large amount to
a payee not seen before.

Every simple transaction (one balance-sheet leg, one income or expense leg) is a payment, and every payment is
compared only with the ones before it: what is usual, how far is far and how much matters on a day are worked out
from the days before. Looking back later gives the same answer, with two exceptions: whether the payments of a payee
form a series is decided from all of them up to the day of the look, and the price index of a month comes out after
the month. The mathematics is in ``core.anomaly``; this module reads the ledger and asks it the questions:

- ``amount``: the payment is far from what to expect of it. For a payment of a recurring series (``core.recurring``)
  the yardstick is the series' own history: a fixed amount that changed (``fixed``), a varying one far from its level
  (``level``), a monthly bill with a season far from the same month a year before (``season``: the forecast's test,
  in real terms; it needs a year and a half). For any other payment out it is the last payments at the payee, above
  only (``payee``), and only an amount well above the most paid there in the year before (a shop with small baskets and
  a big one every month is no news); with fewer than six of them, the largest payment made to that payee, or to one of
  nearly the same name, before (``few``: a small first charge does not make the large one after it known).
- ``duplicate``: the same amount out again to the same payee from the same account within three days, unless the
  payee has done so before (a card top-up of the same sum, a canteen).
- ``new_payee``: a payment to a payee unlike any paid before that is large for the household: a share of a month's
  spending, and a multiple of its usual one-off payment (which a ``few`` must be, too).

Purchases of different days are compared in the same prices (the CPI, when the ledger has it), so that a year of
rising prices does not make the last purchase at a shop look far from the ones before.

A difference must also matter: at least a share of a month's spending (:data:`core.anomaly.SENSITIVITY`), so that a
bill three times its usual 40 lira, or a coffee charged twice, is not news. Severity is ``warning`` for a payment that
costs more than expected (or brings less), for a twin and for a first-time payee, and ``info`` for the rest (a lower
bill, a higher salary, a fixed amount that changed).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from financeproject.core import anomaly as an
from financeproject.core.forecast import seasonal_ratios
from financeproject.core.inflation import Deflator
from financeproject.core.recurring import Series
from financeproject.errors import FinanceError
from financeproject.ingest.learn import simple_transactions, words
from financeproject.prices.store import load_index
from financeproject.reports.recurring import recurring

INFO, WARNING = "info", "warning"
MAX_SERIES = 24
"""How many of a series' last amounts it is judged against."""
YEAR = 365
LOOKBACK = 60
"""The days the findings of ``scan`` go back by default."""
SAME = 0.25
"""Two amounts of a varying series within this share of each other are about the same: a payment about the same as the
one before it, which was far the same way, is no news, and neither is one back at the amount usual before that. Nor is a
purchase at a shop that is not more than this share above the most paid there in the last :data:`AGAIN` days."""
AGAIN = 400
"""How many days back a purchase as large makes one at a shop no news: a year and a month, so that what is paid once a
year, not to the day, is remembered the next time."""
BACK = 12
"""How many payments after a change an amount back at the old level is taken as such."""


@dataclass(frozen=True, slots=True)
class Item:
    """A simple transaction as the scan reads it."""

    id: int
    on: date
    size: float
    exact: Decimal
    commodity: str
    direction: int
    """−1 money out, +1 money in."""
    words: frozenset[str]
    label: str
    category: str
    account_id: int
    account: str


@dataclass(frozen=True)
class Finding:
    kind: str
    basis: str
    """``amount``: ``fixed``, ``level``, ``season``, ``payee`` or ``few``; the others have none."""
    severity: str
    transaction_id: int
    on: date
    label: str
    category: str
    account: str
    commodity: str
    amount: Decimal
    direction: int
    usual: Decimal | None = None
    """The amount that was expected (not for a twin); of a ``few`` the largest before it, of a first payment the
    household's usual one-off payment."""
    ratio: float | None = None
    """The amount over the expected one."""
    chance: float | None = None
    """An amount: the chance of one at least so far if nothing were unusual (0 for a fixed amount that changed, none
    for a ``few``)."""
    count: int = 0
    """How many earlier amounts the judgment rests on."""
    other_id: int | None = None
    """A twin: the earlier charge it repeats."""
    other_on: date | None = None
    share: float | None = None
    """A first-time payee, or one hardly known: the payment as a share of a month's spending."""


@dataclass
class Report:
    today: date
    days: int
    sensitivity: str
    findings: list[Finding] = field(default_factory=list)
    checked: int = 0
    """Payments in the period."""
    compared: int = 0
    """Of them, those that had a history to be compared with (a series or a payee with enough payments)."""
    matter: float = 0.0
    """The difference, in lira, that mattered at the end of the period (a share of a month's spending)."""
    first: date | None = None
    """The date of the ledger's first payment."""
    chance: dict[str, float] = field(default_factory=dict)
    """The chance of a false alarm a payment of a series (``series``) and one at another payee (``payee``) was given
    on the last day of the period."""
    notes: list[str] = field(default_factory=list)

    @property
    def payments(self) -> int:
        """How many payments were found unusual (one may be so in two ways)."""
        return len({f.transaction_id for f in self.findings})


WHAT = {
    "fixed_up": "It was {usual} the last {n} times; now {amount} (+{percent}).",
    "fixed_down": "It was {usual} the last {n} times; now {amount} (−{percent}).",
    "level_up": "{times}× what to expect from its earlier payments ({usual}).",
    "level_down": "{percent} of what to expect from its earlier payments ({usual}).",
    "season_up": "{times}× what to expect for this month, going by the same month a year before ({usual}).",
    "season_down": "{percent} of what to expect for this month, going by the same month a year before ({usual}).",
    "payee_up": "{times}× the usual payment here ({usual}).",
    "few_up": "{times}× the largest payment made to this payee before ({usual}); {share} of a month's spending.",
    "twin": "The same amount was charged to this payee on {other_on} too.",
    "twin_same_day": "The same amount was charged to this payee twice on {other_on}.",
    "new_payee": "First payment to this payee: {share} of a month's spending, {times}× the usual one-off payment ({usual}).",
}
"""What a finding says, by code; ``{...}`` are filled by :func:`what`."""
KIND_LABELS = {
    "fixed": "Amount changed",
    "level": "Far from its usual",
    "season": "Far from its season",
    "payee": "Large for this payee",
    "few": "Large for this payee",
    "duplicate": "Charged twice",
    "new_payee": "New payee, large",
}
"""The heading of a finding, by its basis (or, for the others, its kind)."""


def label_of(f: Finding) -> str:
    return KIND_LABELS[f.basis or f.kind]


def what(f: Finding, money, percent) -> tuple[str, dict]:
    """The code of what a finding says (a key of :data:`WHAT`) and its numbers, formatted by ``money(value, decimals)``
    and ``percent(fraction, decimals)`` (the caller's own, for its language and number format)."""
    if f.kind == "duplicate":
        return ("twin_same_day" if f.other_on == f.on else "twin"), {"other_on": f.other_on.isoformat()}
    usual = money(f.usual, 2)
    times = money(f.ratio, 1)
    if f.kind == "new_payee" or f.basis == "few":
        return ("few_up" if f.basis else "new_payee"), {"share": percent(f.share, 0), "times": times, "usual": usual}
    up = f.ratio >= 1
    if f.basis == "fixed":
        return ("fixed_up" if up else "fixed_down"), {
            "usual": usual, "n": f.count, "amount": money(f.amount, 2), "percent": percent(abs(f.ratio - 1), 0),
        }
    return f"{f.basis}_{'up' if up else 'down'}", {"times": times, "percent": percent(f.ratio, 0), "usual": usual}


def read_items(simple: list) -> list[Item]:
    """The payments of the ledger, oldest first (what ``ingest.learn.simple_transactions`` gives)."""
    out = []
    for tx, bs, category in simple:
        name = tx.payee or tx.description
        key = frozenset(words(name))
        if not key:
            continue
        out.append(
            Item(
                tx.id, tx.date, float(abs(bs.amount)), abs(bs.amount), bs.commodity_code, 1 if bs.amount > 0 else -1, key,
                " ".join(name.split()), category.account.path, bs.account_id, bs.account.path,
            )
        )
    return out


class Matter:
    """The size of a month's spending before any day, in each commodity: what a difference is measured against."""

    def __init__(self, items: list[Item]):
        self.first = items[0].on if items else None
        self.days: dict[str, list[date]] = defaultdict(list)
        self.total: dict[str, list[float]] = defaultdict(lambda: [0.0])
        for item in items:
            if item.direction < 0:
                self.days[item.commodity].append(item.on)
                self.total[item.commodity].append(self.total[item.commodity][-1] + item.size)

    def month(self, commodity: str, on: date) -> float:
        """The average monthly outflow of the year before ``on`` (of the time there is, if less), 0 if none."""
        days = self.days.get(commodity)
        if not days or self.first is None:
            return 0.0
        end = bisect_left(days, on)
        start = bisect_left(days, on - timedelta(days=YEAR))
        spent = self.total[commodity][end] - self.total[commodity][start]
        months = min(12.0, max(1.0, (on - self.first).days / 30.4375))
        return spent / months


class Prices:
    """The price level of a day, to put amounts of different days in the same prices (all 1 without a CPI series).

    The index is the Turkish CPI, so it is applied to lira only: an amount in another commodity is left as it is."""

    def __init__(self, deflator: Deflator | None):
        self.deflator = deflator

    def level(self, on: date, commodity: str = "TRY") -> float:
        return self.deflator.level(on) if self.deflator is not None and commodity == "TRY" else 1.0

    def real(self, amount: float, on: date, commodity: str = "TRY") -> float:
        return amount / self.level(on, commodity)

    def nominal(self, amount: float, on: date, commodity: str = "TRY") -> float:
        return amount * self.level(on, commodity)


class Chances:
    """The chance of a false alarm to give a payment of a day: the sensitivity's budget, shared among the payments
    judged in the year up to it."""

    def __init__(self, level: an.Sensitivity, judged: list[date], first: date):
        self.level, self.judged, self.first = level, sorted(judged), first

    def on(self, day: date) -> float:
        year = bisect_right(self.judged, day) - bisect_right(self.judged, day - timedelta(days=YEAR))
        return an.level_for(self.level, year, min(YEAR, (day - self.first).days + 1))


def _decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))


def _severity(direction: int, ratio: float) -> str:
    """Costing more or bringing less is a warning; the other way, information."""
    return WARNING if (direction < 0) == (ratio > 1) else INFO


def _nominal(verdict: an.Verdict, prices: Prices, on: date, commodity: str) -> an.Verdict:
    """A verdict reached in the prices of the base month, in the prices of day ``on``."""
    return an.Verdict(
        verdict.basis, prices.nominal(verdict.usual, on, commodity), verdict.ratio, verdict.z, verdict.count, verdict.upward,
        verdict.least,
    )


def _amount(item: Item, verdict: an.Verdict, severity: str) -> Finding:
    return Finding(
        "amount", verdict.basis, severity, item.id, item.on, item.label, item.category, item.account, item.commodity,
        item.exact, item.direction, _decimal(verdict.usual), verdict.ratio, verdict.chance, verdict.count,
    )


def scan(
    session: Session, today: date, days: int = LOOKBACK, sensitivity: str = "normal", *, simple: list | None = None
) -> Report:
    """The unusual payments of the last ``days`` days up to ``today``, each compared with the ones before it.

    ``simple`` is ``ingest.learn.simple_transactions(session)``, when the caller has read it already."""
    if sensitivity not in an.SENSITIVITY:
        raise FinanceError(f"The sensitivity is one of {', '.join(an.SENSITIVITY)}.")
    if days < 1:
        raise FinanceError("The period must be at least one day.")
    level = an.SENSITIVITY[sensitivity]
    start = today - timedelta(days=days - 1)
    simple = [row for row in (simple if simple is not None else simple_transactions(session)) if row[0].date <= today]
    items = read_items(simple)
    report = Report(today, days, sensitivity)
    if not items:
        return report
    report.first = items[0].on
    if (today - report.first).days < an.NEW_MIN_DAYS:
        report.notes.append("short")
    report.checked = sum(1 for i in items if i.on >= start)
    matter = Matter(items)
    report.matter = level.share * matter.month("TRY", today + timedelta(days=1))
    index = load_index(session)
    prices = Prices(Deflator(index) if index else None)
    by_id = {i.id: i for i in items}

    def matters(item: Item, difference: float) -> bool:
        return difference >= level.share * matter.month(item.commodity, item.on)

    # the payments of recurring series, against the series' own history
    judged = [_judge_series(s, by_id, prices) for s in recurring(session, simple=simple)]
    in_series = {item.id for payments in judged for item, _ in payments}
    known = {item.id for payments in judged for item, verdict in payments if verdict is not None}
    varying = [item.on for payments in judged for item, verdict in payments if verdict is not None and verdict.basis != "fixed"]
    chances = Chances(level, varying, report.first)
    report.chance["series"] = chances.on(today)
    findings = [f for payments in judged for f in _series_findings(payments, start, chances, matters)]
    report.compared = sum(1 for payments in judged for item, verdict in payments if verdict is not None and item.on >= start)

    # the other payments out, against the last ones at their payee
    groups: dict[tuple, list[Item]] = defaultdict(list)
    for item in items:
        if item.direction < 0 and item.id not in in_series:
            groups[(item.commodity, item.words)].append(item)
    chances = Chances(level, [i.on for group in groups.values() for i in group[an.MIN_PAYEE :]], report.first)
    report.chance["payee"] = chances.on(today)
    for group in groups.values():
        if group[-1].on < start:
            continue
        real = [prices.real(item.size, item.on, item.commodity) for item in group]
        days_paid = [item.on for item in group]
        for k, item in enumerate(group):
            if item.on < start:
                continue
            verdict = an.judge_payee(real[max(0, k - an.MAX_PAYEE) : k], real[k])
            if verdict is None:
                continue
            report.compared += 1
            known.add(item.id)
            verdict = _nominal(verdict, prices, item.on, item.commodity)
            if verdict.far(chances.on(item.on)) and matters(item, item.size - verdict.usual):
                most = max(real[bisect_left(days_paid, item.on - timedelta(days=AGAIN)) : k], default=0.0)
                if real[k] > (1 + SAME) * most:
                    findings.append(_amount(item, verdict, WARNING))

    findings += _twins(items, start, matters)
    findings += _without_history(items, known, in_series, start, prices, matter, level.new)
    report.findings = sorted(
        findings, key=lambda f: (f.severity != WARNING, -f.on.toordinal(), f.chance or 0.0, f.transaction_id, f.kind)
    )
    return report


def _judge_series(s: Series, by_id: dict[int, Item], prices: Prices) -> list[tuple[Item, an.Verdict | None]]:
    """The payments of a series, oldest first, each with what the ones before it say of it (``None``: too few)."""
    amounts = [float(o.amount) for o in s.occurrences]
    out = []
    for k, o in enumerate(s.occurrences):
        prior = amounts[max(0, k - MAX_SERIES) : k]
        verdict = an.judge_fixed(prior, amounts[k])
        if verdict is None and s.period.months == 1:
            verdict = _season(s, k, amounts, prices)
        out.append((by_id[o.ref], verdict or an.judge_level(prior, amounts[k])))
    return out


def _about(amount: float, other: float) -> bool:
    return abs(amount / other - 1) <= SAME


def _series_findings(
    payments: list[tuple[Item, an.Verdict | None]], start: date, chances: Chances, matters
) -> list[Finding]:
    """The payments of a series that are far from what to expect, in the period.

    A change is told once. The next payments about as large as the first that was far are the same news, until the
    usual amount has caught up (the new price, the high bills of a first winter); and a varying amount that comes back
    to what was usual before the change is far from the new level, but no news either."""
    out = []
    before: tuple[bool, float] | None = None
    """The payment before, if it was far: whether it was above, and its amount."""
    change: tuple[int, float] | None = None
    """The last change told: which payment, and the amount that was expected of it."""
    for k, (item, verdict) in enumerate(payments):
        far = verdict is not None and verdict.far(chances.on(item.on))
        if far and verdict.basis != "fixed":
            far = matters(item, abs(item.size - verdict.usual))
        if not far:
            before = None
            continue
        above = verdict.ratio > 1
        if verdict.basis != "fixed" and change is not None and k - change[0] <= BACK and _about(item.size, change[1]):
            before = None
            continue
        told = before is not None and before[0] == above and _about(item.size, before[1])
        before = (above, item.size)
        if told:
            continue
        change = (k, verdict.usual)
        if item.on >= start:
            out.append(_amount(item, verdict, INFO if verdict.basis == "fixed" else _severity(item.direction, verdict.ratio)))
    return out


def _season(s: Series, k: int, amounts: list[float], prices: Prices) -> an.Verdict | None:
    """The monthly series' payment ``k`` against the same month a year before, if the series has a season."""
    occurrences = s.occurrences
    by_month: dict[tuple[int, int], float] = defaultdict(float)
    for j in range(k):
        on = occurrences[j].on
        by_month[(on.year, on.month)] += prices.real(amounts[j], on, s.commodity)
    on = occurrences[k].on
    before = by_month.get((on.year - 1, on.month))
    if (on.year, on.month) in by_month or not before:
        return None
    ratios = seasonal_ratios(by_month)
    if ratios is None:
        return None
    verdict = an.judge_season(ratios, before, prices.real(amounts[k], on, s.commodity))
    return None if verdict is None else _nominal(verdict, prices, on, s.commodity)


def _twins(items: list[Item], start: date, matters) -> list[Finding]:
    """The charges that repeat the one before: the same account, payee and amount within three days."""
    by_id = {i.id: i for i in items if i.direction < 0}
    pairs = an.twins([(i.id, i.on, (i.account_id, i.commodity, i.words), i.exact) for i in by_id.values()])
    earlier: dict[tuple, list[date]] = defaultdict(list)
    out = []
    for t in pairs:
        item = by_id[t.second]
        dates = earlier[(item.commodity, item.words)]
        if t.on >= start and matters(item, item.size) and not an.habitual(dates, t.on):
            out.append(
                Finding(
                    "duplicate", "", WARNING, item.id, item.on, item.label, item.category, item.account, item.commodity,
                    item.exact, item.direction, other_id=t.first, other_on=t.first_on,
                )
            )
        dates.append(t.on)
    return out


def _without_history(
    items: list[Item], known: set[int], in_series: set[int], start: date, prices: Prices, matter: Matter, share: float
) -> list[Finding]:
    """The large payments in the period whose payee was not paid before, or not often enough to say what is usual.

    ``known`` are the payments that were compared with a history of their own. A payment is large when it is at least
    ``share`` of a month's spending and at least :data:`core.anomaly.NEW_LEAST` times the household's usual one-off
    payment of the year before it; when the payee, or one of nearly the same name, was paid before, it must also be
    that many times the largest of those payments."""
    out: list[Finding] = []
    paid: dict[frozenset[str], dict[str, tuple[int, float]]] = defaultdict(dict)
    """The payees paid so far, each with the number of payments and the largest (in the same prices) by commodity."""
    one_off: dict[str, list[tuple[date, float]]] = defaultdict(list)
    first = items[0].on
    for item in items:
        if item.direction > 0:
            continue
        real = prices.real(item.size, item.on, item.commodity)
        asked = item.on >= start and item.id not in known and (item.on - first).days >= an.NEW_MIN_DAYS
        month = matter.month(item.commodity, item.on) if asked else 0.0
        if 0 < share * month <= item.size:
            window = one_off[item.commodity]
            low = bisect_left(window, (item.on - timedelta(days=YEAR), -math.inf))
            high = bisect_left(window, (item.on, -math.inf))
            usual = an.usual_one_off([size for _, size in window[low:high]])
            if usual is not None and real >= an.NEW_LEAST * usual:
                earlier = [sums for other, sums in paid.items() if an.same_payee(item.words, other)]
                same = [sums[item.commodity] for sums in earlier if item.commodity in sums]
                if not earlier:
                    kind, basis, count = "new_payee", "", high - low
                else:
                    kind, basis, count = "amount", "few", sum(n for n, _ in same)
                    usual = max((largest for _, largest in same), default=math.inf)
                if real >= an.NEW_LEAST * usual:
                    out.append(
                        Finding(
                            kind, basis, WARNING, item.id, item.on, item.label, item.category, item.account, item.commodity,
                            item.exact, item.direction, _decimal(prices.nominal(usual, item.on, item.commodity)), real / usual,
                            count=count, share=item.size / month,
                        )
                    )
        number, largest = paid[item.words].get(item.commodity, (0, 0.0))
        paid[item.words][item.commodity] = (number + 1, max(largest, real))
        if item.id not in in_series and item.on >= start - timedelta(days=YEAR):
            one_off[item.commodity].append((item.on, real))
    return out
