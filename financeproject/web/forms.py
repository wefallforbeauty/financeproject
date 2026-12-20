"""Reading form values and offering accounts to choose from."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from financeproject.core.dates import add_months, month_start, parse_date, parse_month
from financeproject.core.kinds import ASSET, EXPENSE, INCOME, KINDS, LIABILITY
from financeproject.core.money import (
    format_amount,
    is_ambiguous_amount,
    parse_decimal,
    typed_amount,
)
from financeproject.errors import AmountError, FinanceError
from financeproject.ledger.db import TRADING_ROOT
from financeproject.ledger.models import Account, Commodity


def day_value(text: str | None, field: str = "date") -> date:
    """A date from a form (``2026-10-18`` from a date input, or the other formats ``parse_date`` reads)."""
    if not text or not text.strip():
        return date.today()
    try:
        return parse_date(text.strip())
    except (FinanceError, ValueError) as exc:
        raise FinanceError(f"Cannot read the {field} {text!r}.") from exc


def amount_value(text: str | None, field: str = "amount", positive: bool = True) -> Decimal:
    """An amount typed into a form, read by :func:`core.money.typed_amount`: only one separator with three digits after
    it (``10.000``) depends on the number format chosen in Settings."""
    if not text or not text.strip():
        raise FinanceError(f"The {field} is missing.")
    try:
        value = typed_amount(text)
    except AmountError as exc:
        hint = f" {exc}" if is_ambiguous_amount(text) else ""
        raise FinanceError(f"Cannot read the {field} {text!r}.{hint}") from exc
    if positive and value <= 0:
        raise FinanceError(f"The {field} must be more than zero.")
    return value


def whole_value(text: str | None, field: str, least: int = 0, default: int | None = None) -> int:
    """A whole number typed into a form; ``default`` is what an empty field means (``None``: it must be filled in)."""
    typed = (text or "").strip()
    if not typed and default is not None:
        return default
    if not typed.isdecimal() or int(typed) < least:
        raise FinanceError(f"The {field} must be a whole number, {least} or more.")
    return int(typed)


def exact_text(value: Decimal, decimals: int = 2) -> str:
    """An amount to fill a form with: all its decimals, so that saving the form unchanged changes nothing."""
    exponent = value.normalize().as_tuple().exponent
    return format_amount(value, max(decimals, -exponent if isinstance(exponent, int) else 0))


def month_value(text: str | None, field: str = "month") -> date:
    """The first day of a month from a form (``2026-10`` from a month input)."""
    try:
        return parse_month((text or "").strip())
    except (FinanceError, ValueError) as exc:
        raise FinanceError(f"Cannot read the {field} {text!r}.") from exc


def month_range(start: str | None, end: str | None, months: int, today: date) -> tuple[date, date]:
    """The first and last month of a report: ``end`` (default this month) and ``months`` back, or ``start``."""
    last = month_value(end, "last month") if optional(end) else month_start(today)
    first = month_value(start, "first month") if optional(start) else add_months(last, -(months - 1))
    if first > last:
        raise FinanceError("The first month is after the last one.")
    return first, last


def bounded(value: int | None, default: int, low: int, high: int) -> int:
    return default if value is None else max(low, min(high, value))


def percent_value(text: str | None, field: str, negative: bool = False) -> Decimal:
    """A rate typed in per cent (``3.49`` or ``3,49``) as a fraction (``0.0349``). There are no thousands in a rate:
    ``3.495`` is three and a half per cent, whatever the number format is."""
    if not text or not text.strip():
        raise FinanceError(f"The {field} is missing.")
    try:
        value = parse_decimal(text)
    except AmountError as exc:
        raise FinanceError(f"Cannot read the {field} {text!r}.") from exc
    if value < 0 and not negative:
        raise FinanceError(f"The {field} cannot be negative.")
    return value / 100


def optional(text: str | None) -> str | None:
    return text.strip() if text and text.strip() else None


def short(path: str) -> str:
    """An account path without its root: ``Expenses:Food:Groceries`` → ``Food:Groceries``."""
    return path.split(":", 1)[1] if ":" in path else path


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    commodity: str | None = None


@dataclass(frozen=True)
class Choices:
    money: list[Option]
    """Open asset and liability accounts."""
    expense: list[Option]
    income: list[Option]

    @property
    def categories(self) -> list[Option]:
        return self.expense + self.income


def choices(session: Session) -> Choices:
    accounts = list(session.scalars(select(Account).where(Account.closed_on.is_(None)).order_by(Account.path)))

    def options(types) -> list[Option]:
        return [Option(a.path, short(a.path), a.commodity_code) for a in accounts if a.type in types]

    return Choices(
        [o for o in options((ASSET, LIABILITY)) if not o.value.startswith(TRADING_ROOT)],
        options((EXPENSE,)),
        options((INCOME,)),
    )


def commodities(session: Session) -> list[Commodity]:
    return list(session.scalars(select(Commodity).order_by(Commodity.kind, Commodity.code)))


PARENTS = {
    "cash": "Assets:Cash",
    "checking": "Assets:Bank",
    "time_deposit": "Assets:Bank",
    "fx": "Assets:FX",
    "gold": "Assets:Gold",
    "fund": "Assets:Investments",
    "stock": "Assets:Investments",
    "pension": "Assets:Pension",
    "receivable": "Assets:Receivables",
    "real_estate": "Assets:Property",
    "vehicle": "Assets:Property",
    "other_asset": "Assets:Other",
    "credit_card": "Liabilities:Credit Card",
    "overdraft": "Liabilities:Overdraft",
    "personal_debt": "Liabilities:Personal",
    "consumer_loan": "Liabilities:Loans",
    "mortgage": "Liabilities:Loans",
    "vehicle_loan": "Liabilities:Loans",
    "other_debt": "Liabilities:Other",
    "expense": "Expenses",
    "income": "Income",
}
"""Where a new account of each kind goes; ``expense`` and ``income`` are categories."""


def account_path(kind: str, name: str) -> str:
    """The path of a new account: ``checking`` and ``Ziraat`` → ``Assets:Bank:Ziraat``.

    A name that already starts with a root (``Assets:…``) is taken as it is.
    """
    name = name.strip().strip(":")
    if not name:
        raise FinanceError("The name is missing.")
    if name.split(":")[0] in ("Assets", "Liabilities", "Equity", "Income", "Expenses"):
        return name
    if kind not in PARENTS:
        raise FinanceError(f"Unknown kind {kind!r}.")
    return f"{PARENTS[kind]}:{name}"


def kind_groups() -> list[tuple[str, list[tuple[str, str]]]]:
    """The kinds of a new account by group, as (key, label) pairs."""
    assets = [(k.key, k.label) for k in KINDS.values() if k.type == ASSET]
    debts = [(k.key, k.label) for k in KINDS.values() if k.type == LIABILITY]
    return [("Money and assets", assets), ("Debts", debts), ("Categories", [("expense", "Expense category"), ("income", "Income category")])]
