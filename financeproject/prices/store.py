"""Reading and writing prices and index values in the database.

Source priority: a manual price is never overwritten by a fetched one, and for
the CPI the official EVDS levels replace the chained TCMB table, which replaces
the snapshot shipped with the package.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from financeproject.core import coicop
from financeproject.core.prices import PriceBook, Quote
from financeproject.core.rates import RateSteps
from financeproject.ledger.models import IndexValue, Meta, Price, StockSplit

MANUAL = "manual"
CPI = "CPI"
POLICY_RATE = "POLICY_RATE"
BUNDLED_RATES = "policy_rate_tcmb.csv"
NO_BULLETIN = "tcmb_no_bulletin"
"""The key of the ledger's notes (``meta``) that lists the weekdays TCMB published no bulletin on."""
CPI_SOURCE_PRIORITY = {"evds": 3, "tcmb-table": 2, "tcmb-rates": 2, "hmb": 2, "bundled": 1}
CPI_GROUP = "CPI_GROUP:"
"""The series of the CPI's groups: ``CPI_GROUP:01`` … ``CPI_GROUP:13``, and ``CPI_GROUP:cpi`` for the CPI of the same
table (levels, 2025=100)."""
CPI_WEIGHT = "CPI_WEIGHT:"
"""The series of the groups' weights in the CPI: ``CPI_WEIGHT:01`` …, a value a year (January 1st), in per cent."""
BUNDLED_GROUPS = "cpi_groups_monthly.csv"
BUNDLED_WEIGHTS = "cpi_group_weights.csv"

ADDED, UPDATED, SAME, KEPT = "added", "updated", "unchanged", "kept"


def upsert_price(session: Session, commodity: str, quote: str, on: date, value: Decimal, source: str) -> str:
    existing = session.scalar(
        select(Price).where(Price.commodity_code == commodity, Price.quote_code == quote, Price.date == on)
    )
    if existing is None:
        session.add(Price(commodity_code=commodity, quote_code=quote, date=on, value=value, source=source))
        return ADDED
    if existing.source == MANUAL and source != MANUAL:
        return KEPT
    if existing.value == value and existing.source == source:
        return SAME
    existing.value, existing.source, existing.fetched_at = value, source, datetime.now()
    return UPDATED


def price_dates(session: Session, commodity: str, quote: str) -> set[date]:
    return set(
        session.scalars(select(Price.date).where(Price.commodity_code == commodity, Price.quote_code == quote))
    )


def days_without_bulletin(session: Session) -> set[date]:
    """The weekdays known to have no TCMB bulletin: holidays, which need not be asked for again."""
    note = session.get(Meta, NO_BULLETIN)
    return {date.fromisoformat(d) for d in json.loads(note.value)} if note else set()


def remember_days_without_bulletin(session: Session, days: set[date]) -> None:
    value = json.dumps(sorted(d.isoformat() for d in days_without_bulletin(session) | days))
    note = session.get(Meta, NO_BULLETIN)
    if note is None:
        session.add(Meta(key=NO_BULLETIN, value=value))
    else:
        note.value = value
    session.flush()


def price_range(session: Session, commodity: str, quote: str) -> tuple[date | None, date | None]:
    return session.execute(
        select(func.min(Price.date), func.max(Price.date)).where(
            Price.commodity_code == commodity, Price.quote_code == quote
        )
    ).one()


def load_pricebook(session: Session, base: str = "TRY") -> PriceBook:
    quotes = (
        Quote(p.commodity_code, p.quote_code, p.date, p.value, p.source)
        for p in session.scalars(select(Price))
    )
    return PriceBook(quotes, base)


def upsert_index(
    session: Session, series: str, period: date, value: Decimal, source: str, base: str | None = None
) -> str:
    existing = session.scalar(select(IndexValue).where(IndexValue.series == series, IndexValue.period == period))
    if existing is None:
        session.add(IndexValue(series=series, period=period, value=value, source=source, base=base))
        return ADDED
    old_rank = CPI_SOURCE_PRIORITY.get(existing.source, 0)
    new_rank = CPI_SOURCE_PRIORITY.get(source, 0)
    if new_rank < old_rank:
        return KEPT
    if existing.value == value and existing.source == source:
        return SAME
    existing.value, existing.source, existing.base, existing.fetched_at = value, source, base, datetime.now()
    return UPDATED


def load_index(session: Session, series: str = CPI) -> dict[date, float]:
    rows = session.execute(
        select(IndexValue.period, IndexValue.value).where(IndexValue.series == series).order_by(IndexValue.period)
    )
    return {period: float(value) for period, value in rows}


def index_sources(session: Session, series: str = CPI) -> dict[str, int]:
    rows = session.execute(
        select(IndexValue.source, func.count()).where(IndexValue.series == series).group_by(IndexValue.source)
    )
    return dict(rows.all())


def bundled_rates() -> dict[date, float]:
    """The policy rate snapshot shipped with the package."""
    import csv
    from importlib import resources

    text = resources.files("financeproject.data").joinpath(BUNDLED_RATES).read_text(encoding="utf-8")
    return {date.fromisoformat(row["from"]): float(row["rate_pct"]) for row in csv.DictReader(text.splitlines())}


BUNDLED_MARKET = "market_monthly.csv"


def bundled_market() -> dict[str, dict[date, float]]:
    """The month-end prices shipped with the package: ``usd_try``, ``eur_try`` and ``xau_usd`` (per ounce), by month."""
    import csv
    from importlib import resources

    text = resources.files("financeproject.data").joinpath(BUNDLED_MARKET).read_text(encoding="utf-8")
    out: dict[str, dict[date, float]] = {"usd_try": {}, "eur_try": {}, "xau_usd": {}}
    for row in csv.DictReader(text.splitlines()):
        month = date.fromisoformat(row["month"] + "-01")
        for key in out:
            out[key][month] = float(row[key])
    return out


def _bundled_csv(name: str) -> list[dict[str, str]]:
    import csv
    from importlib import resources

    text = resources.files("financeproject.data").joinpath(name).read_text(encoding="utf-8")
    return list(csv.DictReader(text.splitlines()))


@lru_cache(maxsize=1)
def bundled_group_prices() -> coicop.GroupPrices:
    """The CPI and its thirteen groups shipped with the package (do not change what it returns: it is shared)."""
    keys = (coicop.CPI, *coicop.CODES)
    changes: dict[str, dict[date, float]] = {key: {} for key in keys}
    for row in _bundled_csv(BUNDLED_GROUPS):
        month = date.fromisoformat(row["month"] + "-01")
        for key in keys:
            changes[key][month] = float(row[key])
    weights = {int(row["year"]): {g: float(row[g]) for g in coicop.CODES} for row in _bundled_csv(BUNDLED_WEIGHTS)}
    return coicop.GroupPrices.of(changes, weights, "bundled")


def load_group_prices(session: Session) -> coicop.GroupPrices:
    """The CPI's groups: those ``finance price update`` stored when they reach as far as the copy shipped with the
    package, otherwise that copy; the weights of every year either has, the stored ones first."""
    bundled = bundled_group_prices()
    stored = {key: load_index(session, CPI_GROUP + key) for key in (coicop.CPI, *coicop.CODES)}
    use_stored = all(stored.values()) and max(stored[coicop.CPI]) >= bundled.last
    weights = {year: dict(w) for year, w in bundled.weights.items()}
    rows = session.execute(
        select(IndexValue.series, IndexValue.period, IndexValue.value).where(IndexValue.series.like(CPI_WEIGHT + "%"))
    )
    by_year: dict[int, dict[str, float]] = {}
    for series, period, value in rows:
        by_year.setdefault(period.year, {})[series.removeprefix(CPI_WEIGHT)] = float(value)
    for year, w in by_year.items():
        total = sum(w.values())
        if len(w) == len(coicop.CODES) and total > 0:
            weights[year] = {g: v / total for g, v in w.items()}
    if use_stored:
        return coicop.GroupPrices(stored, weights, "hmb")
    return coicop.GroupPrices(bundled.levels, weights, bundled.source)


def load_rates(session: Session) -> tuple[RateSteps, str]:
    """The policy rate steps and where the latest come from: the snapshot shipped with the package,
    with the ledger's own (``finance price update``) on top."""
    steps = bundled_rates()
    stored = load_index(session, POLICY_RATE)
    steps.update({day: float(rate) for day, rate in stored.items()})
    return RateSteps(steps), "tcmb-rates" if stored else "bundled"


def upsert_split(session: Session, commodity: str, on: date, ratio: Decimal, source: str) -> str:
    existing = session.scalar(select(StockSplit).where(StockSplit.commodity_code == commodity, StockSplit.date == on))
    if existing is None:
        session.add(StockSplit(commodity_code=commodity, date=on, ratio=ratio, source=source))
        return ADDED
    if existing.ratio == ratio:
        return SAME
    existing.ratio, existing.source = ratio, source
    return UPDATED


def stored_splits(session: Session, commodity: str) -> list[tuple[date, float]]:
    rows = session.execute(
        select(StockSplit.date, StockSplit.ratio).where(StockSplit.commodity_code == commodity).order_by(StockSplit.date)
    )
    return [(on, float(ratio)) for on, ratio in rows]
