"""How often the markets of the past fell inside the ranges the scenarios give them.

A scenario draws the months of the markets from their past in blocks of a year around a central path (prices rise as in
the last twelve months, the dollar and the euro keep their value beyond that, less the inflation abroad, and gold its
value in dollars); each block's inflation goes on from where the path's had come to (``core.scenario.chain``). Here the
scenario stands on every month from 2010 on, knowing only the history up to it, and the bench counts how often what came
next (consumer prices, the dollar and gold in lira 6 to 60 months later) fell inside its 50, 80 and 90 % ranges; then
the same with every block over the central path, and with single months, which forget that a bad month tends to be
followed by another.

The origins overlap: a 24-month horizon from consecutive months shares 23 of them, so a few hundred origins are a dozen
or so independent periods, and one crisis weighs on many of them. Read the shares as rough.

    python tests/scenario_bench.py
"""

from __future__ import annotations

import argparse
from datetime import date

import numpy as np

from financeproject.core import scenario as sc
from financeproject.core.dates import add_months
from financeproject.core.rates import RateSteps
from financeproject.prices.store import bundled_market, bundled_rates

LEVELS = (0.5, 0.8, 0.9)
HORIZONS = (6, 12, 24, 36, 60)
WAYS = (
    (sc.BLOCK, True, "Blocks of a year, each over the inflation its path came to (the scenarios')"),
    (sc.BLOCK, False, "Blocks of a year, each over the central path"),
    (1, False, "Single months over the central path"),
)
ERA = 2020
"""The origins are also split at this year: what came after it the history before it had never seen."""
VARIABLES = (("prices", (sc.CPI,)), ("dollar", (sc.USD,)), ("gold in lira", (sc.USD, sc.GOLD)))
FIRST = date(2010, 1, 1)


def bundled_history() -> sc.MarketHistory:
    """The markets as shipped with the program: the CPI, the month-end prices and the policy rate."""
    from financeproject.ledger.db import init_db, make_engine, session_scope
    from financeproject.prices.store import load_index
    from financeproject.prices.update import load_bundled_cpi

    engine = make_engine(":memory:")
    init_db(engine)
    with session_scope(engine) as s:
        load_bundled_cpi(s)
        index = load_index(s)
    market = bundled_market()
    return sc.MarketHistory.of(index, market["usd_try"], market["eur_try"], market["xau_usd"], RateSteps(bundled_rates()).at)


def run(history: sc.MarketHistory, block: int, draws: int, seed: int, chained: bool = True) -> dict:
    """Per variable and horizon: whether each origin's outcome fell inside each range, under or over the 80 % one, the
    width of the 80 % range (as a rise: 0.5 is 50 % from its low to its high) and the share of draws under the outcome."""
    rng = np.random.default_rng(seed)
    found: dict = {}
    longest = max(HORIZONS)
    for b, base in enumerate(history.months):
        if base < FIRST or b + min(HORIZONS) >= len(history):
            continue
        known = history.until(add_months(base, 1))
        inflation = float(np.exp(np.mean(known.values[-12:, sc.CPI])) - 1.0)
        central = sc.Central.of(inflation, 0.0)
        surprises = sc.bootstrap(known, longest, draws, rng, block)
        if chained:
            surprises = sc.chain(surprises, block)
        paths = np.cumsum(central.changes + surprises[:, :, : sc.CHANGES], axis=1)
        for h in HORIZONS:
            if b + h >= len(history):
                continue
            came = history.values[b + 1 : b + h + 1, : sc.CHANGES].sum(axis=0)
            for name, columns in VARIABLES:
                drawn = paths[:, h - 1, list(columns)].sum(axis=1)
                outcome = float(came[list(columns)].sum())
                for key in ((name, h), (name, h, base.year >= ERA)):
                    tally = found.setdefault(key, {"inside": {level: [] for level in LEVELS}, "under": [], "over": [], "width": []})
                    for level in LEVELS:
                        low, high = np.quantile(drawn, [(1 - level) / 2, (1 + level) / 2])
                        tally["inside"][level].append(low <= outcome <= high)
                    low, high = np.quantile(drawn, [0.1, 0.9])
                    tally["under"].append(outcome < low)
                    tally["over"].append(outcome > high)
                    tally["width"].append(float(np.exp(high - low) - 1.0))
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="How often the markets fell inside the ranges of the scenarios.")
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    history = bundled_history()
    print(f"History {history.months[0]:%Y-%m} to {history.months[-1]:%Y-%m}; origins from {FIRST:%Y-%m}\n")
    for k, (block, chained, title) in enumerate(WAYS):
        found = run(history, block, args.draws, args.seed, chained)
        print(title)
        print(f"{'':14}{'months':>7}{'origins':>8}" + "".join(f"{level:>7.0%}" for level in LEVELS) + "  under   over  80 % range")
        for name, _ in VARIABLES:
            for h in HORIZONS:
                t = found.get((name, h))
                if t is None:
                    continue
                row = "".join(f"{np.mean(t['inside'][level]):7.0%}" for level in LEVELS)
                print(f"{name:14}{h:7}{len(t['under']):8}{row}{np.mean(t['under']):7.0%}{np.mean(t['over']):7.0%}  {np.median(t['width']):6.0%} wide")
        if k == 0:
            print(f"\n  the 80 % range by when the origin was: before {ERA} / from {ERA}")
            for name, _ in VARIABLES:
                cells = []
                for h in HORIZONS:
                    parts = [found.get((name, h, after)) for after in (False, True)]
                    cells.append("/".join(f"{np.mean(t['inside'][0.8]):.0%}" if t else "-" for t in parts))
                print(f"  {name:14}" + "".join(f"{h:>4} mo {cell:<10}" for h, cell in zip(HORIZONS, cells)))
        print()


if __name__ == "__main__":
    main()
