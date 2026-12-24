"""Made-up households to try the comparison of the weekly and monthly summary on: does it lean to one side?

The summary says how many of the earlier weeks (52 of them) or months (12) spent less. When a household simply goes on
as before, a week should be at any place among the others as often as at any other: among the highest tenth in one week
of ten, and over the average about as often as spending with now and then a large purchase is. Rising prices spoil this,
for they make every week dearer than the ones before it; so the summary puts earlier spending in the prices of the
period's end. The households are those of ``forecast_bench``, whose spending rises with the published consumer prices.
Each is stood in after several weeks and months of its second and third year, and compared as ``reports.summary`` does
it, the regular payments it finds by itself left out of the weeks; once with the prices and once without.

The tests use a few households; the table of docs/METHOD.md comes from

    python tests/summary_bench.py --households 96
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import forecast_bench
import numpy as np

from financeproject.core.compare import Comparison
from financeproject.core.dates import add_months
from financeproject.core.inflation import Deflator
from financeproject.ingest.learn import simple_transactions
from financeproject.ledger.accounts import create_account
from financeproject.ledger.db import init_db, make_engine, session_scope
from financeproject.ledger.models import Posting, Transaction
from financeproject.prices.update import load_bundled_cpi
from financeproject.reports import summary as rs
from financeproject.reports.context import load_market_data
from financeproject.reports.recurring import recurring

MONTHS = 30
PRICES, AS_PAID = "in the period's prices", "as it was paid"


def write(session, home: forecast_bench.Household) -> None:
    """The household's spending as a ledger."""
    paid = {
        "bank": create_account(session, "Assets:Bank:Checking", kind="checking", commodity="TRY"),
        "card": create_account(session, "Liabilities:Credit Card:Card", kind="credit_card", commodity="TRY"),
    }
    rng = np.random.default_rng(len(home.flows))
    spent = [(f.on, -f.value, f.account, f.label, "bank") for f in home.flows if f.line == "expenses"]
    bought = [*home.bought, *((p.on, p.total) for p in home.parts)]
    spent += [(on, value, "Expenses:Shopping", f"STORE {rng.integers(60)}", "card") for on, value in bought]
    categories = {path: create_account(session, path) for path in sorted({path for _, _, path, _, _ in spent})}
    session.flush()
    for on, value, path, who, paid_from in sorted(spent):
        amount = Decimal(f"{value:.2f}")
        legs = [Posting(account=categories[path], commodity_code="TRY", amount=amount),
                Posting(account=paid[paid_from], commodity_code="TRY", amount=-amount)]
        session.add(Transaction(date=on, description=who, source="manual", postings=legs))
    session.flush()


def compared(session, period: rs.Period, market, simple: list) -> dict[str, Comparison | None]:
    """The comparison of the summary (:func:`reports.summary.summary`), in the period's prices and as it was paid."""
    known = [row for row in simple if row[0].date <= period.end]
    regular, _ = rs._regular(session, recurring(session, simple=known), period)
    spending, _, _ = rs._entries(session, rs.earlier(period, rs.MOST[period.kind]).start, period.end, market)
    entries = [e for e in spending if e.id not in regular] if period.kind == rs.WEEK else spending
    return {
        PRICES: rs._compared(session, period, entries, market, []),
        AS_PAID: rs._compared(session, period, entries, replace(market, deflator=None), []),
    }


def run(seeds: range, weeks: int = 8, months: int = 4) -> dict[tuple[str, str], list[tuple[float, int, float]]]:
    """(week or month, which prices) → for each comparison its rank, among how many, and how far it is from the average
    (as a share of it)."""
    out: dict[tuple[str, str], list[tuple[float, int, float]]] = {}
    index = forecast_bench.bundled_index()
    first, last = add_months(forecast_bench.START, 13), add_months(forecast_bench.START, MONTHS)
    for seed in seeds:
        home = forecast_bench.household(seed, Deflator(index), MONTHS)
        rng = np.random.default_rng([seed, 1])
        engine = make_engine(":memory:")
        init_db(engine)
        with session_scope(engine) as session:
            load_bundled_cpi(session)
            write(session, home)
            market, simple = load_market_data(session), simple_transactions(session)
            for kind, count in ((rs.WEEK, weeks), (rs.MONTH, months)):
                for k in range(count):  # spread over the time, each on a day of its own part of it
                    day = first + timedelta(days=int(((last - first).days - 8) * (k + rng.random()) / count))
                    period = rs.period_of(kind, day, date(2100, 1, 1))
                    for prices, c in compared(session, period, market, simple).items():
                        if c is not None and c.average > 0:
                            out.setdefault((kind, prices), []).append((c.rank, c.count, c.difference / c.average))
        engine.dispose()
    return out


def places(found: list[tuple[float, int, float]]) -> dict[str, float]:
    """Shares of the comparisons: among the highest and the lowest tenth of the places, what these would be if every
    place were as likely as any other, and over the average; and the mean difference from the average."""
    where = np.array([(rank + 0.5) / (count + 1) for rank, count, _ in found])
    even = np.mean([np.mean((np.arange(count + 1) + 0.5) / (count + 1) > 0.9) for _, count, _ in found])
    return {
        "highest": float(np.mean(where > 0.9)), "lowest": float(np.mean(where < 0.1)), "even": float(even),
        "over": float(np.mean([d > 0 for _, _, d in found])), "difference": float(np.mean([d for _, _, d in found])),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="How the places of weeks and months among the earlier ones are spread.")
    parser.add_argument("--households", type=int, default=16)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--processes", type=int, default=6)
    args = parser.parse_args()
    parts = [range(args.seed + k, args.seed + args.households, args.processes) for k in range(args.processes)]
    with ProcessPoolExecutor(args.processes) as pool:
        found = list(pool.map(run, parts))
    print(f"{args.households} households\n")
    print(f"{'':32}{'number':>8}{'highest tenth':>15}{'lowest tenth':>14}{'if even':>9}{'over the average':>18}{'difference':>12}")
    for kind in rs.KINDS:
        for prices in (PRICES, AS_PAID):
            rows = [row for part in found for row in part.get((kind, prices), [])]
            p = places(rows)
            print(f"{kind + ', ' + prices:32}{len(rows):8}{p['highest']:15.1%}{p['lowest']:14.1%}{p['even']:9.1%}{p['over']:18.1%}{p['difference']:+12.1%}")


if __name__ == "__main__":
    main()
