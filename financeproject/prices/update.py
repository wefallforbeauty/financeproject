"""Fetch prices and the CPI and store them.

- Foreign currencies: TCMB daily bulletins (one request per business day), or
  one EVDS request per range when a key is set.
- Gold: Frankfurter XAU/USD in yearly chunks, stored per gram in USD.
- CPI: EVDS ``TP.TUKFIY2025.GENEL`` with a key, otherwise the TCMB table.
  A snapshot of the table ships with the package so real TRY works offline.
- The policy rate: the TCMB one-week repo page (a snapshot ships with the
  package too).
- The CPI's thirteen groups and their weights: the price workbook of the
  Ministry of Treasury and Finance (a snapshot ships with the package too).
- Funds: TEFAS, one request per fund (price source ``tefas``).
- Shares: Yahoo Finance, one request per share (price source ``yahoo``), with
  a warning when a split happened while the ledger held the share and no
  ``finance split`` was recorded for it. Every split Yahoo reports since the
  first stored price is kept (table ``stock_splits``), so that a share's
  returns can be followed through splits from before the ledger held it.

Funds and shares are fetched from the start date, or from a week before the
last stored price when the start is already covered.

A source that does not answer does not stop the others (``update_all``): what
it gave before it failed is kept, and the next update gets the rest.
"""

from __future__ import annotations

import csv
import time
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from importlib import resources

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from financeproject.core.dates import business_days, parse_month
from financeproject.core.inflation import chain_index
from financeproject.errors import SourceError
from financeproject.ledger.models import Account, Commodity, Posting, Price, Transaction
from financeproject.ledger.transactions import SPLIT_SOURCE
from financeproject.prices import (
    evds,
    frankfurter,
    hmb,
    tcmb,
    tcmb_cpi,
    tcmb_rates,
    tefas,
    yahoo,
)
from financeproject.prices.store import (
    ADDED,
    CPI,
    CPI_GROUP,
    CPI_WEIGHT,
    POLICY_RATE,
    UPDATED,
    days_without_bulletin,
    price_dates,
    price_range,
    remember_days_without_bulletin,
    upsert_index,
    upsert_price,
    upsert_split,
)

CPI_BASE_LABEL = "2025=100"
INDEX_DECIMALS = Decimal("0.000001")
BUNDLED_CPI = "cpi_tcmb_monthly.csv"

Progress = Callable[[str], None]
NO_ANSWER = (SourceError, httpx.HTTPError)
"""What a source raises when it cannot be reached or sends something else than expected."""
REFRESH_DAYS = 7
"""The last days are asked for again: they can still change, or come late."""
HOLIDAY_DAYS = timedelta(days=14)
"""A holiday has a bulletin no further away than this on either side (in July 2021 nine days passed without one)."""


@dataclass
class UpdateReport:
    added: int = 0
    updated: int = 0
    messages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def count(self, status: str) -> None:
        if status == ADDED:
            self.added += 1
        elif status == UPDATED:
            self.updated += 1

    def merge(self, other: UpdateReport) -> UpdateReport:
        self.added += other.added
        self.updated += other.updated
        self.messages += other.messages
        self.warnings += other.warnings
        return self


def tcmb_currencies(session: Session) -> list[str]:
    """Currencies priced from TCMB: USD always (it is a reporting unit), plus every
    TCMB-priced currency used by an account or a posting."""
    used = set(session.scalars(select(Account.commodity_code).where(Account.commodity_code.is_not(None))))
    used |= set(session.scalars(select(Posting.commodity_code).distinct()))
    tcmb_codes = set(session.scalars(select(Commodity.code).where(Commodity.price_source == "tcmb")))
    return sorted({"USD"} | (used & tcmb_codes))


def _holidays(absent: list[date], published: set[date]) -> set[date]:
    """The days without a bulletin that were holidays: those between two days that have one. When the days around it have
    none either, the source may be answering "not found" to everything."""
    days = sorted(published)

    def between(day: date) -> bool:
        i = bisect_left(days, day)
        return 0 < i < len(days) and day - days[i - 1] <= HOLIDAY_DAYS and days[i] - day <= HOLIDAY_DAYS

    return {day for day in absent if between(day)}


def update_fx(
    session: Session,
    client: httpx.Client,
    start: date,
    end: date,
    codes: list[str],
    api_key: str | None = None,
    pause: float = 0.25,
    progress: Progress | None = None,
    today: date | None = None,
    report: UpdateReport | None = None,
) -> UpdateReport:
    """The buying rates of ``codes`` on the days the ledger has none. A ``report`` given is filled in: it has what came
    before a failure too."""
    report = report if report is not None else UpdateReport()
    if api_key and set(codes) <= set(evds.FX_BUYING_SERIES) and (end - start).days > 7:
        try:
            series = evds.fetch_series(client, api_key, [evds.FX_BUYING_SERIES[c] for c in codes], start, end)
        except NO_ANSWER as exc:
            report.warnings.append(f"Could not get the rates from EVDS ({exc}); using the TCMB bulletins.")
        else:
            for code in codes:
                for day, value in series[evds.FX_BUYING_SERIES[code]]:
                    report.count(upsert_price(session, code, "TRY", day, value, "evds"))
            report.messages.append(f"Currencies (EVDS): {', '.join(codes)}, {start} – {end}")
            return report

    have = {c: price_dates(session, c, "TRY") for c in codes}
    known = days_without_bulletin(session)
    settled = (today or date.today()) - timedelta(days=REFRESH_DAYS)
    days = [d for d in business_days(start, end) if d not in known and any(d not in have[c] for c in codes)]
    fetched, absent, published = 0, [], set().union(*have.values())
    for i, day in enumerate(days):
        if progress and (i % 20 == 0 or i == len(days) - 1):
            progress(f"TCMB {day} ({i + 1}/{len(days)})")
        bulletin = tcmb.fetch_bulletin(client, day)
        if bulletin is None:
            absent.append(day)
        else:
            fetched += 1
            published.add(day)
            for code in codes:
                price = bulletin.price(code)
                if price is None:
                    report.warnings.append(f"The TCMB bulletin of {day} has no buying rate for {code}.")
                    continue
                report.count(upsert_price(session, code, "TRY", bulletin.date, price, "tcmb"))
        if pause and i < len(days) - 1:
            time.sleep(pause)
    if holidays := _holidays([d for d in absent if d < settled], published):
        remember_days_without_bulletin(session, holidays)
    report.messages.append(
        f"Currencies (TCMB): {', '.join(codes)}; {fetched} bulletins fetched, "
        f"{len(absent)} days without a bulletin (holiday or not published yet)."
    )
    return report


def _gold_ranges(session: Session, start: date, end: date) -> list[tuple[date, date]]:
    first, last = price_range(session, "XAU_G", "USD")
    if first is None or last is None:
        return [(start, end)]
    ranges = []
    if start < first:
        ranges.append((start, first - timedelta(days=1)))
    refresh_from = max(start, last - timedelta(days=REFRESH_DAYS))
    if end >= refresh_from:
        ranges.append((refresh_from, end))
    return ranges


def update_gold(
    session: Session,
    client: httpx.Client,
    start: date,
    end: date,
    providers: str | None = None,
    progress: Progress | None = None,
    report: UpdateReport | None = None,
) -> UpdateReport:
    report = report if report is not None else UpdateReport()
    rows = 0
    for a, b in _gold_ranges(session, start, end):
        chunk = a
        while chunk <= b:
            chunk_end = min(b, date(chunk.year, 12, 31))
            if progress:
                progress(f"Gold {chunk} – {chunk_end}")
            for day, usd_per_gram in frankfurter.fetch_gold_usd_per_gram(client, chunk, chunk_end, providers):
                report.count(upsert_price(session, "XAU_G", "USD", day, usd_per_gram, "frankfurter"))
                rows += 1
            chunk = chunk_end + timedelta(days=1)
    report.messages.append(f"Gold (Frankfurter XAU/USD): {rows} days processed.")
    return report


def _store_cpi(session: Session, levels: dict[date, float | Decimal], source: str, report: UpdateReport) -> None:
    for month, level in levels.items():
        value = Decimal(str(level)).quantize(INDEX_DECIMALS)
        report.count(upsert_index(session, CPI, month, value, source, CPI_BASE_LABEL))


def cpi_from_changes(changes: list[tcmb_cpi.CpiChange]) -> dict[date, float]:
    try:
        return chain_index({c.month: float(c.monthly_pct) for c in changes}, base_year=2025)
    except ValueError as exc:
        raise SourceError(f"Cannot chain the CPI table: {exc}") from exc


def load_bundled_cpi(session: Session) -> UpdateReport:
    """Store the CPI snapshot shipped with the package (lowest priority)."""
    report = UpdateReport()
    text = resources.files("financeproject.data").joinpath(BUNDLED_CPI).read_text(encoding="utf-8")
    changes = [
        tcmb_cpi.CpiChange(
            parse_month(row["month"]), Decimal(row["annual_change_pct"]), Decimal(row["monthly_change_pct"])
        )
        for row in csv.DictReader(text.splitlines())
    ]
    _store_cpi(session, cpi_from_changes(changes), "bundled", report)
    report.messages.append(f"CPI (bundled copy): {changes[0].month:%Y-%m} – {changes[-1].month:%Y-%m}")
    return report


def update_cpi(session: Session, client: httpx.Client, api_key: str | None = None, today: date | None = None) -> UpdateReport:
    report = UpdateReport()
    today = today or date.today()
    if api_key:
        try:
            series = evds.fetch_series(client, api_key, [evds.CPI_SERIES], date(2005, 1, 1), today)
        except NO_ANSWER as exc:
            report.warnings.append(f"Could not get the CPI from EVDS ({exc}); using the TCMB table.")
        else:
            values = series[evds.CPI_SERIES]
            if values:
                _store_cpi(session, {m: v for m, v in values}, "evds", report)
                report.messages.append(f"CPI (EVDS {evds.CPI_SERIES}): {values[0][0]:%Y-%m} – {values[-1][0]:%Y-%m}")
                return report
            report.warnings.append("EVDS returned an empty CPI series; using the TCMB table.")
    changes = tcmb_cpi.fetch_cpi_table(client)
    _store_cpi(session, cpi_from_changes(changes), "tcmb-table", report)
    report.messages.append(f"CPI (TCMB table, chained): {changes[0].month:%Y-%m} – {changes[-1].month:%Y-%m}")
    return report


def update_rates(session: Session, client: httpx.Client) -> UpdateReport:
    """The TCMB policy rate with the day each rate took effect."""
    report = UpdateReport()
    try:
        rows = tcmb_rates.fetch_policy_rates(client)
    except SourceError as exc:
        report.warnings.append(f"Could not get the policy rate ({exc}); the copy shipped with the program is used.")
        return report
    for day, rate in rows:
        report.count(upsert_index(session, POLICY_RATE, day, rate, "tcmb-rates", "% a year"))
    report.messages.append(f"Policy rate (TCMB one-week repo): {rows[0][0]} – {rows[-1][0]}, now {rows[-1][1]} %")
    return report


GROUPS_CHECK = 0.1
"""The largest gap, in points, allowed between the CPI and the CPI rebuilt from its groups (``GroupPrices.rebuild_gap``)."""


def update_groups(session: Session, client: httpx.Client) -> UpdateReport:
    """The CPI's thirteen groups and their weights from the ministry's price workbook, stored when the CPI rebuilt
    from them is the CPI."""
    from financeproject.core.coicop import GroupPrices

    report = UpdateReport()
    try:
        tables = hmb.fetch_groups(client)
    except NO_ANSWER as exc:
        report.warnings.append(f"Could not get the CPI groups ({exc}); the copy shipped with the program is used.")
        return report
    prices = GroupPrices.of(tables.changes, tables.weights, "hmb")
    gap = prices.rebuild_gap()
    if gap > GROUPS_CHECK:
        report.warnings.append(
            f"The CPI groups of the ministry's workbook do not add up to the CPI (off by {gap:.2f} points); "
            "they were not stored."
        )
        return report
    for key, levels in prices.levels.items():
        for month, level in levels.items():
            value = Decimal(str(level)).quantize(INDEX_DECIMALS)
            report.count(upsert_index(session, CPI_GROUP + key, month, value, "hmb", CPI_BASE_LABEL))
    for year, weights in tables.weights.items():
        for group, weight in weights.items():
            report.count(upsert_index(session, CPI_WEIGHT + group, date(year, 1, 1), Decimal(str(weight)), "hmb", "%"))
    years = ", ".join(str(y) for y in sorted(tables.weights))
    report.messages.append(
        f"CPI groups (Ministry of Treasury and Finance): {prices.first:%Y-%m} – {prices.last:%Y-%m}, weights of {years}"
    )
    return report


def priced_by(session: Session, source: str) -> list[str]:
    """Commodities whose prices come from ``source``."""
    return list(session.scalars(select(Commodity.code).where(Commodity.price_source == source).order_by(Commodity.code)))


def _fetch_from(session: Session, code: str, source: str, start: date) -> date:
    """``start``, or a week before the last stored price when ``start`` is already covered."""
    first, last = session.execute(
        select(func.min(Price.date), func.max(Price.date)).where(Price.commodity_code == code, Price.source == source)
    ).one()
    if first is None or start < first:
        return start
    return max(start, last - timedelta(days=REFRESH_DAYS))


def update_tefas(
    session: Session,
    client: httpx.Client,
    start: date,
    end: date,
    today: date | None = None,
    pause: float = 0.3,
    progress: Progress | None = None,
) -> UpdateReport:
    report = UpdateReport()
    today = today or date.today()
    codes = priced_by(session, "tefas")
    for i, code in enumerate(codes):
        if pause and i:
            time.sleep(pause)
        fund = tefas.fund_code(code)
        if progress:
            progress(f"TEFAS {fund}")
        since = _fetch_from(session, code, "tefas", start)
        oldest = tefas.months_back(today, tefas.PERIODS[-1])
        if since < oldest:
            report.warnings.append(f"TEFAS gives five years of prices: {code} gets none before {oldest}.")
        try:
            rows = tefas.fetch_fund_prices(client, fund, since, today)
        except SourceError as exc:
            report.warnings.append(f"{code}: {exc}")
            continue
        if not rows:
            report.warnings.append(f"TEFAS has no prices for {fund} since {since}; is the fund code right?")
        for day, price in rows:
            if day <= end:
                report.count(upsert_price(session, code, "TRY", day, price, "tefas"))
    if codes:
        report.messages.append(f"Funds (TEFAS): {', '.join(codes)}")
    return report


def _held_on(session: Session, code: str, on: date) -> bool:
    """True if asset accounts held some of ``code`` at the end of the day before ``on``."""
    amounts = session.scalars(
        select(Posting.amount)
        .join(Transaction)
        .join(Account, Account.id == Posting.account_id)
        .where(Posting.commodity_code == code, Transaction.date < on, Account.type == "asset")
    )
    return sum(amounts, Decimal(0)) != 0


def _split_recorded(session: Session, code: str, on: date) -> bool:
    return (
        session.scalar(
            select(func.count())
            .select_from(Transaction)
            .join(Posting)
            .where(
                Transaction.source == SPLIT_SOURCE,
                Posting.commodity_code == code,
                Transaction.date >= on - timedelta(days=REFRESH_DAYS),
                Transaction.date <= on + timedelta(days=REFRESH_DAYS),
            )
        )
        > 0
    )


def update_yahoo(
    session: Session,
    client: httpx.Client,
    start: date,
    end: date,
    today: date | None = None,
    pause: float = 0.3,
    progress: Progress | None = None,
) -> UpdateReport:
    report = UpdateReport()
    codes = priced_by(session, "yahoo")
    for i, code in enumerate(codes):
        if pause and i:
            time.sleep(pause)
        symbol = yahoo.symbol_of(code)
        if progress:
            progress(f"Yahoo {symbol}")
        since = _fetch_from(session, code, "yahoo", start)
        stored_from = session.scalar(select(func.min(Price.date)).where(Price.commodity_code == code, Price.source == "yahoo"))
        try:
            # from the first stored price, so that every split since then is reported
            chart = yahoo.fetch_chart(client, symbol, min(since, stored_from or since), end, today)
        except SourceError as exc:
            report.warnings.append(f"{code}: {exc}")
            continue
        if session.get(Commodity, chart.currency) is None:
            report.warnings.append(f"{code} is quoted in {chart.currency}, which is not a commodity of the ledger.")
            continue
        for day, price in chart.prices:
            if day >= since:
                report.count(upsert_price(session, code, chart.currency, day, price, "yahoo"))
        for split in chart.splits:
            upsert_split(session, code, split.on, split.ratio, "yahoo")
            if split.on >= since and _held_on(session, code, split.on) and not _split_recorded(session, code, split.on):
                report.warnings.append(
                    f"{code}: a {split.ratio.normalize():f}-for-1 split on {split.on}. If the ledger still has the old "
                    f"number of shares, record the new ones: finance split ACCOUNT {split.ratio.normalize():f} --date {split.on}"
                )
    if codes:
        report.messages.append(f"Shares (Yahoo Finance): {', '.join(codes)}")
    return report


SOURCES = ("fx", "gold", "cpi", "rates", "groups", "tefas", "yahoo")
SOURCE_NAMES = {"fx": "Currencies (TCMB)", "gold": "Gold (Frankfurter)", "cpi": "CPI (TCMB)"}
"""The sources that raise when they do not answer; the others warn and go on by themselves."""


def update_range(session: Session, start: date | None, end: date | None, today: date) -> tuple[date, date]:
    """The days to update: from ``start`` (default: the first transaction, or 30 days ago) to ``end`` (today)."""
    from financeproject.ledger.queries import transaction_date_range

    first, _ = transaction_date_range(session)
    start_day = start or first or today - timedelta(days=30)
    end_day = end or today
    if end_day < start_day:
        raise SourceError("The end date is before the start date.")
    return start_day, end_day


def update_all(
    session: Session,
    client: httpx.Client,
    start: date,
    end: date,
    *,
    only: str | None = None,
    api_key: str | None = None,
    today: date | None = None,
    progress: Progress | None = None,
) -> UpdateReport:
    """Every source in turn (or ``only`` one), committing after each.

    A source that fails leaves a warning and the next one runs. The failure is
    raised when it is the one asked for, or when none of them answered.
    """
    if only is not None and only not in SOURCES:
        raise SourceError(f"Unknown price source {only!r}; one of: {', '.join(SOURCES)}")
    today = today or date.today()
    report = UpdateReport()
    failures: list[Exception] = []

    def say(text: str) -> None:
        if progress:
            progress(text)

    def fx(part: UpdateReport) -> None:
        update_fx(session, client, start, end, tcmb_currencies(session), api_key, progress=progress, today=today, report=part)

    def gold(part: UpdateReport) -> None:
        update_gold(session, client, start, end, progress=progress, report=part)

    def cpi(part: UpdateReport) -> None:
        say("CPI")
        part.merge(update_cpi(session, client, api_key, today))

    def rates(part: UpdateReport) -> None:
        say("Policy rate")
        part.merge(update_rates(session, client))

    def groups(part: UpdateReport) -> None:
        say("CPI groups")
        part.merge(update_groups(session, client))

    def funds(part: UpdateReport) -> None:
        part.merge(update_tefas(session, client, start, end, today, progress=progress))

    def shares(part: UpdateReport) -> None:
        part.merge(update_yahoo(session, client, start, end, today, progress=progress))

    for source, fetch in zip(SOURCES, (fx, gold, cpi, rates, groups, funds, shares), strict=True):
        if only not in (None, source):
            continue
        part = UpdateReport()
        try:
            fetch(part)
        except NO_ANSWER as exc:
            failures.append(exc)
            if part.added or part.updated:
                part.messages.append(f"{SOURCE_NAMES[source]}: {part.added} new, {part.updated} updated before it stopped.")
            part.warnings.append(f"{SOURCE_NAMES[source]} did not answer ({exc}); the next update gets the rest.")
        session.commit()
        report.merge(part)
    if failures and (only is not None or len(failures) == len(SOURCE_NAMES)):
        raise failures[0]
    return report
