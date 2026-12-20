"""Made-up households to try the cash forecast on: how often the real balance stays inside the ranges it gives.

A backtest on one ledger says little: the forecasts overlap, and one household is one household. Here there are as
many as one likes, each drawn with its own habits: a salary with a raise once or twice a year (or whenever), a rent that
rises with the contract, subscriptions that cost more every now and then, bills (one or two with a season), purchases
paid at once, a credit card with a statement day and perhaps purchases in installments, a surplus moved to savings in
some, and now and then something large that nobody planned. All amounts rise with the published consumer prices. Every
household is stood in on several past days; the forecast knows what its ledger held by then, and the cash that followed
is known too.

The share of the real balances inside the 50, 80, 90 and 95 % ranges should be 50, 80, 90 and 95 %. The table also
says how often the balance ended under and over the 80 % range (10 % each if the forecast leans to neither side), and
a second one how often each line (the income, the card payments …) ended inside its own.

The tests use a few households; the table of docs/METHOD.md comes from

    python tests/forecast_bench.py --households 200
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from financeproject.core import forecast as fc
from financeproject.core.dates import add_months, days_in_month, month_start
from financeproject.core.inflation import Deflator
from financeproject.ledger.installments import Installment
from financeproject.reports import forecast as rf

START = date(2023, 10, 1)
MONTHS = 36
HORIZONS = (7, 14, 30, 60, 90)
CHECKING, CARD = 1, 2
CARD_PATH = "Liabilities:Credit Card:Card"


@dataclass
class Purchase:
    """An installment purchase on the card: ``count`` equal parts, the first billed in the month ``first``."""

    on: date
    total: float
    count: int
    first: date


@dataclass
class Household:
    flows: list[rf.Flow] = field(default_factory=list)
    """What moved the cash of the household."""
    bought: list[tuple[date, float]] = field(default_factory=list)
    """Card purchases billed at once."""
    parts: list[Purchase] = field(default_factory=list)


def _price_path(deflator: Deflator, on: date) -> float:
    return deflator.level(on) / deflator.level(START)


def household(seed: int, deflator: Deflator, months: int = MONTHS) -> Household:
    """One household, with habits of its own."""
    rng = np.random.default_rng(seed)
    out = Household()
    end = add_months(START, months)
    accounts: dict[str, int] = {}

    def cash(on: date, amount: float, label: str, line: str, account: str, kind: str = "plain", card: int | None = None) -> None:
        if START <= on < end and abs(amount) >= 1:
            number = CARD if card else accounts.setdefault(account, len(accounts) + 10)
            out.flows.append(rf.Flow(on, round(amount, 2), line, number, CARD_PATH if card else account, label, kind, card))

    def noise(size: float) -> float:
        """Log-normal, now and then (one in ten) with twice the spread."""
        return float(np.exp(rng.normal(0.0, size * (2.0 if rng.random() < 0.1 else 1.0))))

    def near(month: date, day: int, shift: bool = True) -> date:
        """Day ``day`` of ``month``; at a weekend, the Monday after."""
        d = month.replace(day=min(day, days_in_month(month)))
        return d + timedelta(days=(7 - d.weekday()) % 7 if d.weekday() >= 5 else 0) if shift else d

    scale = float(np.exp(rng.normal(0.0, 0.35)))
    income = 60_000.0 * scale
    raises = [{1, 7}, {int(rng.integers(1, 13))}, set()][int(rng.choice(3, p=[0.4, 0.4, 0.2]))]  # the last: whenever
    salary_day = int(rng.choice([1, 5, 15, 31]))
    rent_month = int(rng.integers(1, 13))
    rents = rng.random() < 0.6
    rent = income * rng.uniform(0.2, 0.35)
    rent_day = int(rng.choice([1, 3, 5, 10, 31]))
    subscriptions = [(f"SUBSCRIPTION {chr(65 + k)}", rng.uniform(60, 400), int(rng.integers(1, 29)))
                     for k in range(int(rng.integers(1, 5)))]
    bills = [
        ("ELECTRICITY", 800 * scale, rng.uniform(0.1, 0.25), int(rng.integers(2, 28)), "summer"),
        ("GAS", 450 * scale, rng.uniform(0.1, 0.25), int(rng.integers(2, 28)), "winter"),
        ("WATER", 250 * scale, rng.uniform(0.08, 0.2), int(rng.integers(2, 28)), ""),
        ("PHONE", 400 * scale, rng.uniform(0.03, 0.2), int(rng.integers(2, 28)), ""),
    ][: int(rng.integers(2, 5))]
    has_card = rng.random() < 0.75
    cut, gap = int(rng.choice([2, 8, 14, 20, 25, 31])), 10
    card_week = income * rng.uniform(0.03, 0.09) if has_card else 0.0
    parts_month = rng.uniform(0.2, 0.9) if has_card and rng.random() < 0.6 else 0.0
    cash_week = income * rng.uniform(0.02, 0.07)
    saves = rng.random() < 0.35

    salary, level, last_raise, last_rent = income, {}, START, START
    for k in range(months):
        month = add_months(START, k)
        prices = _price_path(deflator, month)
        if k and (month.month in raises or not raises and month >= add_months(last_raise, 4) and rng.random() < 0.15):
            salary *= max(prices / _price_path(deflator, last_raise) * rng.uniform(0.85, 1.15), 1.0)
            last_raise = month
        if k and month.month == rent_month:
            rent *= max(prices / _price_path(deflator, last_rent) * rng.uniform(0.7, 1.1), 1.0)
            last_rent = month
        cash(near(month, salary_day), salary, "EMPLOYER", "income", "Income:Salary")
        if rents:
            cash(near(month, rent_day), -rent, "LANDLORD", "expenses", "Expenses:Rent")
        for name, price, day in subscriptions:
            if name not in level or rng.random() < 0.1:
                level[name] = max(price * prices * rng.uniform(0.9, 1.1), level.get(name, 0.0))
            cash(near(month, day, False), -level[name], name, "expenses", "Expenses:Subscriptions")
        for name, price, size, day, season in bills:
            factor = {"winter": 5.0 if month.month in (11, 12, 1, 2, 3) else 1.0, "summer": 1.5 if month.month in (7, 8) else 1.0}
            cash(near(month, day), -price * prices * factor.get(season, 1.0) * noise(size), name, "expenses", f"Expenses:Bills:{name}")

    day = START
    while day < end:
        prices = _price_path(deflator, day)
        # a few purchases a week paid at once; the size of a week's spending wanders a little
        for _ in range(rng.poisson(3 / 7)):
            cash(day, -cash_week / 3 * prices * noise(0.6), f"SHOP {rng.integers(40)}", "expenses", "Expenses:Food")
        if has_card:
            for _ in range(rng.poisson(5 / 7)):
                out.bought.append((day, round(card_week / 5 * prices * noise(0.7), 2)))
            if rng.random() < parts_month / 30:
                count = int(rng.choice([3, 6, 9, 12]))
                total = round(income * prices * rng.uniform(0.08, 0.5), 2)
                out.parts.append(Purchase(day, total, count, add_months(month_start(day), 1)))
        # something nobody planned: a repair, a gift, a journey; less often, money that comes in
        if rng.random() < 0.6 / 30:
            cash(day, -income * prices * 0.08 * noise(0.8), f"ONE OFF {rng.integers(1000)}", "expenses", "Expenses:Other")
        if rng.random() < 0.12 / 30:
            cash(day, income * prices * 0.25 * noise(0.6), f"WINDFALL {rng.integers(1000)}", "income", "Income:Other")
        day += timedelta(days=1)

    if has_card:
        parts: dict[date, float] = defaultdict(float)
        for p in out.parts:
            for j in range(p.count):
                parts[add_months(p.first, j)] += p.total / p.count
        closing = [near(add_months(START, k), cut, False) for k in range(months)]
        for before, here in zip(closing, closing[1:]):
            on = near(month_start(here), here.day, False) + timedelta(days=gap)
            bill = sum(a for d, a in out.bought if before < d <= here) + parts.get(month_start(on), 0.0)
            cash(on + timedelta(days=int(rng.choice([-2, -1, 0, 0, 0]))), -bill, "CARD PAYMENT", "cards", CARD_PATH, "card", CARD)
    if saves:
        # what is left over goes to savings the week after the salary
        daily: dict[date, float] = defaultdict(float)
        for f in out.flows:
            daily[f.on] += f.value
        held, moves = income, []
        for k in range((end - START).days):
            on = START + timedelta(days=k)
            held += daily[on]
            if on.day == min(salary_day, 22) + 5 and held > income * _price_path(deflator, on):
                moves.append((on, 0.6 * (held - income * _price_path(deflator, on))))
                held -= moves[-1][1]
        for on, amount in moves:
            cash(on, -amount, "SAVINGS", "investing", "Assets:Savings")
    out.flows.sort(key=lambda f: f.on)
    return out


def history_of(home: Household, index: dict[date, float]) -> rf.History:
    """The household as ``read_history`` gives a ledger: without a database, so that hundreds can be made."""
    hist = rf.History(None, index)  # type: ignore[arg-type]
    hist._valuer = lambda code, on: Decimal(1)  # type: ignore[assignment]
    hist.flows = home.flows
    hist.cash_log = [(f.on, {"TRY": Decimal(str(f.value))}) for f in home.flows]
    if home.bought:
        card = rf.CardRecord(CARD, CARD_PATH, "TRY")
        card.payments = [(f.on, -f.value) for f in home.flows if f.card_id == CARD]
        card.purchases = list(home.bought)
        hist.cards[CARD] = card
        owed = [*home.bought, *((p.on, p.total) for p in home.parts), *((d, -a) for d, a in card.payments)]
        hist.debts[CARD] = sorted(owed)
        hist.installments = sorted(
            (
                Installment(
                    plan_id=0, number=j + 1, count=p.count, month=add_months(p.first, j), amount=Decimal(f"{p.total / p.count:.2f}"),
                    account=CARD_PATH, description="", purchased_on=p.on,
                )
                for p in home.parts for j in range(p.count)
            ),
            key=lambda i: i.month,
        )
    hist.tx_dates = sorted([f.on for f in home.flows] + [d for d, _ in home.bought] + [p.on for p in home.parts])
    return hist


@dataclass
class Tally:
    """Forecasts against what happened, at each of the horizons."""

    inside: dict[int, dict[float, list[bool]]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(list)))
    under: dict[int, list[bool]] = field(default_factory=lambda: defaultdict(list))
    over: dict[int, list[bool]] = field(default_factory=lambda: defaultdict(list))
    score: dict[int, list[float]] = field(default_factory=lambda: defaultdict(list))
    """The interval score of the 80 % range, in months of the household's income."""
    lines: dict[tuple[str, int], list[bool]] = field(default_factory=lambda: defaultdict(list))
    """Whether what flowed in a line by a horizon was inside the line's 80 % range."""

    def coverage(self, horizon: int, share: float) -> float:
        return float(np.mean(self.inside[horizon][share]))


def run(
    homes: list[Household], index: dict[date, float], *, origins: int = 6, days: int = 90, draws: int = 1000, after: int = 180,
) -> Tally:
    """``origins`` forecasts of each household, evenly spread from ``after`` days of history on."""
    tally = Tally()
    for number, home in enumerate(homes):
        hist = history_of(home, index)
        first, last = hist.tx_dates[0], hist.tx_dates[-1]
        span = (last - first).days - days - after
        income = float(np.median([f.value for f in home.flows if f.label == "EMPLOYER"]))
        for k in range(origins):
            origin = first + timedelta(days=after + int(span * (k + 0.5) / origins))
            built = rf.build_plan(None, hist, origin, days)  # type: ignore[arg-type]
            sim = fc.simulate(built.plan, draws, seed=1000 * number + k)
            balance = sim.balance(built.start)
            paths = fc.quantile_paths(balance)
            actual = hist.cash_path(origin, days).path
            for h in HORIZONS:
                if h > days:
                    continue
                real = actual[h - 1]
                for share, (lo, hi) in rf.INTERVALS.items():
                    tally.inside[h][share].append(bool(paths[lo][h - 1] <= real <= paths[hi][h - 1]))
                tally.under[h].append(bool(real < paths[0.1][h - 1]))
                tally.over[h].append(bool(real > paths[0.9][h - 1]))
                tally.score[h].append(fc.interval_score(paths[0.1][h - 1], paths[0.9][h - 1], real, 0.2) / income)
                for line in sim.flows:
                    low, high = np.quantile(sim.line_total(line, 1, h), rf.INTERVALS[0.8])
                    flowed = sum(f.value for f in home.flows if f.line == line and 0 < (f.on - origin).days <= h)
                    tally.lines[(line, h)].append(bool(low - 0.01 <= flowed <= high + 0.01))
    return tally


def bundled_index() -> dict[date, float]:
    """The consumer price index shipped with the program, by month."""
    from financeproject.ledger.db import init_db, make_engine, session_scope
    from financeproject.prices.store import load_index
    from financeproject.prices.update import load_bundled_cpi

    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
        return load_index(s)


def main() -> None:
    parser = argparse.ArgumentParser(description="How often the real balance stays inside the ranges of the forecast.")
    parser.add_argument("--households", type=int, default=40)
    parser.add_argument("--origins", type=int, default=6)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--draws", type=int, default=1000)
    args = parser.parse_args()
    index = bundled_index()
    deflator = Deflator(index)
    homes = [household(args.seed + k, deflator) for k in range(args.households)]
    tally = run(homes, index, origins=args.origins, draws=args.draws)
    print(f"{args.households} households, {args.origins} forecasts each\n")
    print("Days ahead" + "".join(f"{share:>8.0%}" for share in rf.INTERVALS) + "   under    over   score")
    for h in HORIZONS:
        row = "".join(f"{tally.coverage(h, share):8.0%}" for share in rf.INTERVALS)
        print(f"{h:10}{row}{np.mean(tally.under[h]):8.0%}{np.mean(tally.over[h]):8.0%}{np.mean(tally.score[h]):8.3f}")
    print("\n80 % range of each line, days ahead" + "".join(f"{h:6}" for h in HORIZONS))
    for line in sorted({line for line, _ in tally.lines}):
        print(f"  {line:32}" + "".join(f"{np.mean(tally.lines[(line, h)]):6.0%}" for h in HORIZONS))


if __name__ == "__main__":
    main()
