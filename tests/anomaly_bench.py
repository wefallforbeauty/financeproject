"""A made-up household with known anomalies: how many of them the scan finds, and how often it is wrong.

Nobody can say which payments of a real ledger were unusual, so the scan is tested on payments that are drawn: rent,
salary and subscriptions that are the same every month, bills that vary (two of them with a season), and purchases at
forty shops, all rising with the published consumer prices. Anomalies are planted in it by hand, at most one for a
payee, so that none spoils the history another is judged on:

- a bill that is so many times what it would have been;
- a purchase that is so many times what it would have been;
- a purchase charged twice, up to two days apart.

How many of them are found is measured on households with anomalies; how often the scan is wrong, on households
without any (no step in the rent or a subscription either), where everything it finds is a false alarm. The noise of
the amounts is log-normal, as the scan assumes, or with the heavy tails of Student's t with four degrees of freedom
(scaled to the same standard deviation), which it does not; or the baskets of the busiest shops are small with a big
one once a month, which it does not assume either.

The tests use small households; the tables of the README and docs/METHOD.md come from

    python tests/anomaly_bench.py --seeds 40
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import numpy as np

from financeproject.core.dates import add_months, month_end, month_start
from financeproject.core.inflation import Deflator
from financeproject.ledger.db import init_db, make_engine, session_scope
from financeproject.prices.store import load_index
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports.anomalies import Report, scan

START = date(2023, 10, 1)
CHECKING, CARD = "Assets:Bank:Checking", "Liabilities:Credit Card:Card"
SUBSCRIPTIONS = (("VIDEO STREAMING", 229.99, 2), ("MUSIC STREAMING", 99.99, 12), ("CLOUD STORAGE", 59.99, 20))
BILLS = (
    # payee, category, amount at the start, spread of its logarithm, day, season
    ("ELECTRICITY COMPANY", "Electricity", 900.0, 0.18, 10, "summer"),
    ("GAS COMPANY", "Natural Gas", 450.0, 0.20, 12, "winter"),
    ("WATER UTILITY", "Water", 260.0, 0.10, 14, ""),
    ("MOBILE OPERATOR", "Phone", 380.0, 0.12, 9, ""),
    ("BUILDING MANAGEMENT", "Building", 1100.0, 0.05, 5, ""),
)
STEADY = ("ELECTRICITY COMPANY", "WATER UTILITY", "MOBILE OPERATOR", "BUILDING MANAGEMENT")
"""The bills anomalies are planted in: the gas bill's own winter is the larger change."""
SHOP_CATEGORIES = ("Food:Groceries", "Food:Restaurants", "Clothing", "Transport", "Health", "Home")
BILL_FACTORS = (2.0, 3.0, 5.0, 1 / 3)
SHOP_FACTORS = (3.0, 5.0, 10.0)
TWICE = "charged twice"
BIG = 8.0
"""How many times the usual one the big basket of the month is."""
LEVELS = ("low", "normal", "high")


@dataclass
class Payment:
    on: date
    amount: float
    payee: str
    category: str
    account: str = CARD
    income: bool = False
    tag: str = ""
    """The anomaly planted here, or empty."""
    id: int = 0


@dataclass
class Household:
    start: date
    end: date
    payments: list[Payment] = field(default_factory=list)

    def number(self) -> Household:
        """The payments in the order of their days, numbered from 1 as a ledger would."""
        self.payments.sort(key=lambda p: p.on)
        for k, p in enumerate(self.payments, 1):
            p.id = k
        return self

    def rows(self) -> list[tuple]:
        """The payments as ``ingest.learn.simple_transactions`` gives those of a ledger."""
        accounts = {CHECKING: SimpleNamespace(path=CHECKING), CARD: SimpleNamespace(path=CARD)}
        numbers: dict[str, int] = {CHECKING: 1, CARD: 2}
        out = []
        for p in self.payments:
            amount = Decimal(f"{p.amount:.2f}") * (1 if p.income else -1)
            category = numbers.setdefault(p.category, len(numbers) + 1)
            out.append(
                (
                    SimpleNamespace(id=p.id, date=p.on, payee=p.payee, description=f"POS {p.payee}"),
                    SimpleNamespace(amount=amount, commodity_code="TRY", account_id=numbers[p.account], account=accounts[p.account]),
                    SimpleNamespace(account_id=category, account=SimpleNamespace(path=p.category)),
                )
            )
        return out


def household(
    seed: int, deflator: Deflator, *, months: int = 36, purchases: int = 110, shops: int = 40, spread: float = 0.5,
    heavy: bool = False, steps: bool = True, big: bool = False,
) -> Household:
    """A household of ``months`` months with ``purchases`` purchases a month.

    ``steps`` raises the rent and the salary by 30 % every year and two subscriptions once; ``heavy`` draws the noise
    of bills and purchases from Student's t with four degrees of freedom instead of the normal distribution; ``big`` adds
    a purchase :data:`BIG` times the usual one, once a month, at the five shops visited most."""
    rng = np.random.default_rng(seed)
    first = month_start(START)
    out = Household(first, month_end(add_months(first, months - 1)))

    def noise(size: float) -> float:
        draw = rng.standard_t(4) / np.sqrt(2.0) if heavy else rng.normal()
        return float(np.exp(size * draw))

    usual = np.exp(rng.normal(np.log(450), 1.0, shops))
    visits = 1.0 / np.arange(1, shops + 1)
    visits /= visits.sum()
    names = [f"{('MARKET', 'CAFE', 'STORE')[k % 3]} {chr(65 + k // 26)}{chr(65 + k % 26)}{chr(90 - k % 26)}" for k in range(shops)]
    rent, salary = 18000.0, 52000.0
    for index in range(months):
        month = add_months(first, index)
        prices = deflator.level(month) / deflator.level(first)
        if steps and index and index % 12 == 0:
            rent, salary = rent * 1.3, salary * 1.3

        def day(number: int, month: date = month) -> date:
            return min(month + timedelta(days=number - 1), month_end(month))

        out.payments.append(Payment(day(1), salary, "EMPLOYER LTD", "Income:Salary", CHECKING, True))
        out.payments.append(Payment(day(3), rent, "LANDLORD", "Expenses:Rent", CHECKING))
        for payee, price, on in SUBSCRIPTIONS:
            raised = steps and index >= 7 and payee == "VIDEO STREAMING"
            out.payments.append(Payment(day(on), price * (1.25 if raised else 1.0), payee, "Expenses:Subscriptions"))
        internet = 520.0 * (1.6 if steps and index >= 12 else 1.0)
        out.payments.append(Payment(day(18), internet, "INTERNET PROVIDER", "Expenses:Bills:Internet", CHECKING))
        for payee, name, price, size, on, season in BILLS:
            factor = {"winter": 6.0 if month.month in (11, 12, 1, 2, 3) else 1.0, "summer": 1.4 if month.month in (7, 8) else 1.0}
            amount = price * prices * factor.get(season, 1.0) * noise(size)
            out.payments.append(Payment(day(on), amount, payee, f"Expenses:Bills:{name}", CHECKING))
        for shop in rng.choice(shops, size=rng.poisson(purchases), p=visits):
            amount = max(usual[shop] * prices * noise(spread), 5.0)
            category = SHOP_CATEGORIES[shop % len(SHOP_CATEGORIES)]
            out.payments.append(Payment(day(int(rng.integers(1, 29))), amount, names[shop], f"Expenses:{category}"))
        for shop in range(5 if big else 0):
            amount = BIG * usual[shop] * prices * noise(0.25)
            category = SHOP_CATEGORIES[shop % len(SHOP_CATEGORIES)]
            out.payments.append(Payment(day(int(rng.integers(1, 29))), amount, names[shop], f"Expenses:{category}"))
    return out.number()


def plant(home: Household, seed: int, *, shops: int = 9, twice: int = 6) -> Household:
    """The household with anomalies: one in each steady bill, ``shops`` large purchases and ``twice`` charged twice.

    Only payments from the second year on are changed, with at least a dozen earlier ones at the payee, and no
    payee is changed twice."""
    rng = np.random.default_rng(seed + 10_000)
    payments = [replace(p) for p in home.payments]
    earlier: Counter[str] = Counter()
    ready: dict[str, list[int]] = defaultdict(list)
    for k, p in enumerate(payments):
        if earlier[p.payee] >= 12 and p.on >= add_months(home.start, 12):
            ready[p.payee].append(k)
        earlier[p.payee] += 1
    for payee in STEADY:
        factor = BILL_FACTORS[rng.integers(len(BILL_FACTORS))]
        p = payments[rng.choice(ready[payee])]
        p.amount, p.tag = p.amount * factor, f"bill ×{factor:.2g}"
    places = [payee for payee in ready if payee.split()[0] in ("MARKET", "CAFE", "STORE")]
    chosen = [places[k] for k in rng.permutation(len(places))[: shops + twice]]
    for k, payee in enumerate(chosen):
        p = payments[rng.choice(ready[payee])]
        if k < shops:
            factor = SHOP_FACTORS[k % len(SHOP_FACTORS)]
            p.amount, p.tag = p.amount * factor, f"purchase ×{factor:.2g}"
        else:
            payments.append(replace(p, on=p.on + timedelta(days=int(rng.integers(0, 3))), tag=TWICE))
    return Household(home.start, home.end, payments).number()


def check(session, home: Household, sensitivity: str) -> Report:
    """The scan of the whole household, as on its last day."""
    return scan(session, home.end, (home.end - home.start).days + 1, sensitivity, simple=home.rows())


def found(home: Household, report: Report) -> tuple[Counter, Counter]:
    """How many anomalies of each kind were planted, and how many of them the report has (for the right reason)."""
    tags = {p.id: p.tag for p in home.payments if p.tag}
    hits = {
        f.transaction_id for f in report.findings
        if f.transaction_id in tags and f.kind == ("duplicate" if tags[f.transaction_id] == TWICE else "amount")
    }
    return Counter(tags.values()), Counter(tags[i] for i in hits)


def cpi_session():
    """An empty ledger with the published consumer prices, for the scan to read them from."""
    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
    return session_scope(engine)


def main() -> None:
    parser = argparse.ArgumentParser(description="How many planted anomalies the scan finds, and how often it is wrong.")
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--purchases", type=int, default=110, help="purchases a month")
    args = parser.parse_args()
    years = 3.0
    with cpi_session() as s:
        deflator = Deflator(load_index(s))
        print(f"{args.seeds} households, {years:g} years, {args.purchases} purchases a month\n")
        print("False alarms a year (no anomalies)        " + "".join(f"{level:>9}" for level in LEVELS))
        worlds = {"log-normal amounts": {}, "heavy tails (Student t, 4)": {"heavy": True}, "a big basket once a month": {"big": True}}
        for label, world in worlds.items():
            homes = [household(k, deflator, purchases=args.purchases, steps=False, **world) for k in range(args.seeds)]
            rates = [sum(len(check(s, h, level).findings) for h in homes) / years / len(homes) for level in LEVELS]
            print(f"  {label:40}" + "".join(f"{rate:9.1f}" for rate in rates))
        planted: Counter[str] = Counter()
        hits = {level: Counter() for level in LEVELS}
        for k in range(args.seeds):
            home = plant(household(k, deflator, purchases=args.purchases), k)
            for level in LEVELS:
                there, got = found(home, check(s, home, level))
                hits[level] += got
            planted += there
        print("\nAnomalies found                     planted" + "".join(f"{level:>9}" for level in LEVELS))
        order = [f"bill ×{f:.2g}" for f in BILL_FACTORS] + [f"purchase ×{f:.2g}" for f in SHOP_FACTORS] + [TWICE]
        for tag in order:
            if planted[tag]:
                print(f"  {tag:33}{planted[tag]:8}" + "".join(f"{hits[level][tag] / planted[tag]:9.0%}" for level in LEVELS))


if __name__ == "__main__":
    main()
